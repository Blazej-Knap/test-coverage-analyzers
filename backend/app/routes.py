"""Endpointy REST API dla zlecania i pobierania wyników analiz pokrycia kodu.

Moduł obsługuje warstwę HTTP, walidację parametrów zapytań, deduplikację rewizji,
stronicowanie oraz mapowanie danych ORM <-> Pydantic. Logika statycznej i dynamicznej
analizy pokrycia pozostaje w pakiecie `engine/`, a wykonywanie zadań w tle jest
delegowane do kolejki Redis + RQ (`backend/app/queue.py`).
"""

import json
import math
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Analysis, format_utc_iso
from backend.app.queue import QueueUnavailableError, enqueue_coverage_analysis
from backend.app.schemas import (
    AnalysisCreatedResponse,
    AnalysisCreateRequest,
    AnalysisDetailResponse,
    AnalysisListItemResponse,
    AnalysisStatusResponse,
    CoverageSummarySchema,
    FileCoverageSchema,
    FunctionCoverageSchema,
    PaginatedResponse,
)
from engine.github_loader import GitHubLoader, GitHubLoaderError
from engine.models import AnalysisStatus

T = TypeVar("T")
AnalysisEnqueuer = Callable[[str, str], object]
RemoteHeadResolver = Callable[[str], str]

_REMOTE_HEAD_TIMEOUT_SECONDS = 10.0
_DEDUPLICABLE_STATUSES: tuple[str, ...] = (
    AnalysisStatus.COMPLETED.value,
    AnalysisStatus.RUNNING.value,
    AnalysisStatus.PENDING.value,
)

router = APIRouter(prefix="/api/analyses", tags=["analyses"])


def get_analysis_enqueuer() -> AnalysisEnqueuer:
    """Dostarcza funkcję zlecającą zadanie do kolejki RQ (nadpisywalną w testach przez Depends)."""
    return enqueue_coverage_analysis


def get_remote_head_resolver() -> RemoteHeadResolver:
    """Dostarcza funkcję odczytującą hash zdalnego HEAD przez `git ls-remote` (nadpisywalną w testach)."""
    loader = GitHubLoader(timeout_seconds=_REMOTE_HEAD_TIMEOUT_SECONDS)
    return loader.get_remote_head_commit


def _resolve_remote_head_commit(
    repo_url: str,
    resolve_head: RemoteHeadResolver,
) -> str | None:
    """Odczytuje aktualny hash zdalnego HEAD na potrzeby deduplikacji analiz.

    W przypadku błędu `git ls-remote` (np. przejściowy problem sieciowy lub prywatne
    repozytorium) zwraca `None`, dzięki czemu żądanie nadal trafia do workera, który
    wykona pełną próbę klonowania i zapisze szczegółowy powód błędu w statusie `FAILED`.
    """
    try:
        return resolve_head(repo_url)
    except GitHubLoaderError:
        return None


def _find_existing_analysis(
    db: Session,
    canonical_repo_url: str,
    commit_hash: str,
) -> Analysis | None:
    """Wyszukuje istniejący rekord analizy dla tej samej rewizji (bez statusu `FAILED`)."""
    statement = (
        select(Analysis)
        .where(
            Analysis.repo_url == canonical_repo_url,
            Analysis.commit_hash == commit_hash,
            Analysis.status.in_(_DEDUPLICABLE_STATUSES),
        )
        .order_by(Analysis.created_at.desc(), Analysis.id.desc())
        .limit(1)
    )
    return db.scalars(statement).first()


def _calculate_total_pages(total: int, page_size: int) -> int:
    """Wylicza łączną liczbę stron dla podanej liczby elementów i rozmiaru strony."""
    return math.ceil(total / page_size) if total > 0 else 0


def _paginate_sequence(
    items: Sequence[T],
    page: int,
    page_size: int,
) -> PaginatedResponse[T]:
    """Wycina pojedynczą stronę z sekwencji w pamięci i wylicza metadane paginacji."""
    total = len(items)
    offset = (page - 1) * page_size
    page_items = list(items[offset : offset + page_size])
    return PaginatedResponse[T](
        items=page_items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_calculate_total_pages(total, page_size),
    )


def _mark_enqueue_failed(
    db: Session,
    analysis: Analysis,
    error: QueueUnavailableError,
) -> None:
    """Oznacza rekord jako `FAILED`, gdy nie udało się wstawić zadania do kolejki Redis."""
    analysis.status = AnalysisStatus.FAILED.value
    analysis.error_message = str(error)
    db.commit()


def _get_analysis_or_404(db: Session, analysis_id: str) -> Analysis:
    """Pobiera rekord analizy po identyfikatorze lub zwraca HTTP 404 Not Found."""
    analysis = db.get(Analysis, analysis_id)
    if analysis is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Nie znaleziono analizy o identyfikatorze: {analysis_id}.",
        )
    return analysis


def _parse_stored_report(analysis: Analysis) -> tuple[CoverageSummarySchema | None, list[FileCoverageSchema]]:
    """Deserializuje zapisany raport JSON do struktur podsumowania i listy plików."""
    if not analysis.report_json:
        return None, []
    try:
        payload: dict[str, Any] = json.loads(analysis.report_json)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Zapisany raport analizy w bazie danych ma uszkodzony format JSON.",
        ) from error

    raw_summary = payload.get("summary")
    summary = CoverageSummarySchema.model_validate(raw_summary) if raw_summary is not None else None
    raw_files = payload.get("files") or []
    files = [FileCoverageSchema.model_validate(item) for item in raw_files]
    return summary, files


def _to_list_item(analysis: Analysis) -> AnalysisListItemResponse:
    """Mapuje rekord ORM na lekki element listy historii (bez ciężkich pól `summary` i `files`)."""
    return AnalysisListItemResponse(
        analysis_id=analysis.id,
        repo_url=analysis.repo_url,
        commit_hash=analysis.commit_hash,
        status=AnalysisStatus(analysis.status),
        coverage_percent=analysis.coverage_percent,
        created_at=format_utc_iso(analysis.created_at),
    )


def _to_detail_response(analysis: Analysis) -> AnalysisDetailResponse:
    """Mapuje rekord ORM wraz z raportem JSON na pełny kontrakt odpowiedzi API."""
    summary, files = _parse_stored_report(analysis)
    return AnalysisDetailResponse(
        analysis_id=analysis.id,
        repo_url=analysis.repo_url,
        commit_hash=analysis.commit_hash,
        language=analysis.language,
        status=AnalysisStatus(analysis.status),
        created_at=format_utc_iso(analysis.created_at),
        execution_time_ms=analysis.execution_time_ms,
        error_message=analysis.error_message,
        summary=summary,
        files=files,
    )


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AnalysisCreatedResponse,
    summary="Zleć nową analizę repozytorium GitHub",
)
def create_analysis(
    payload: AnalysisCreateRequest,
    db: Session = Depends(get_db),
    enqueue_task: AnalysisEnqueuer = Depends(get_analysis_enqueuer),
    resolve_remote_head: RemoteHeadResolver = Depends(get_remote_head_resolver),
) -> AnalysisCreatedResponse:
    """Waliduje URL, deduplikuje analizy tego samego commita lub zleca nowe zadanie RQ."""
    # Jawna kanonizacja (bez końcowego `/` oraz `.git`) jako gwarancja spójności klucza w SQLite.
    canonical_repo_url = GitHubLoader.validate_url(payload.repo_url)
    remote_commit_hash = _resolve_remote_head_commit(canonical_repo_url, resolve_remote_head)

    if remote_commit_hash is not None:
        existing = _find_existing_analysis(db, canonical_repo_url, remote_commit_hash)
        if existing is not None:
            return AnalysisCreatedResponse(
                analysis_id=existing.id,
                status=AnalysisStatus(existing.status),
            )

    analysis = Analysis(
        repo_url=canonical_repo_url,
        commit_hash=remote_commit_hash,
        language="python",
        status=AnalysisStatus.PENDING.value,
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)

    try:
        enqueue_task(analysis.id, analysis.repo_url)
    except QueueUnavailableError as error:
        _mark_enqueue_failed(db, analysis, error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error

    return AnalysisCreatedResponse(
        analysis_id=analysis.id,
        status=AnalysisStatus.PENDING,
    )


@router.get(
    "",
    response_model=PaginatedResponse[AnalysisListItemResponse],
    summary="Pobierz stronicowaną historię analiz",
)
def list_analyses(
    page: int = Query(1, ge=1, description="Numer strony historii (liczony od 1)."),
    page_size: int = Query(3, ge=1, le=50, description="Liczba analiz na pojedynczej stronie."),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AnalysisListItemResponse]:
    """Zwraca stronę historii analiz posortowaną malejąco po dacie utworzenia.

    Paginacja odbywa się bezpośrednio na poziomie SQL (`COUNT(*)` + `OFFSET`/`LIMIT`),
    a drugorzędne sortowanie po `Analysis.id DESC` gwarantuje stabilną kolejność stron
    przy rekordach utworzonych w tej samej sekundzie.
    """
    total = int(db.scalar(select(func.count()).select_from(Analysis)) or 0)
    offset = (page - 1) * page_size
    statement = (
        select(Analysis)
        .order_by(Analysis.created_at.desc(), Analysis.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    records = db.scalars(statement).all()
    return PaginatedResponse[AnalysisListItemResponse](
        items=[_to_list_item(record) for record in records],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_calculate_total_pages(total, page_size),
    )


@router.get(
    "/{analysis_id}/status",
    response_model=AnalysisStatusResponse,
    summary="Sprawdź lekki status analizy (polling)",
)
def get_analysis_status(
    analysis_id: str,
    db: Session = Depends(get_db),
) -> AnalysisStatusResponse:
    """Zwraca wyłącznie identyfikator, status oraz ewentualny komunikat błędu analizy."""
    analysis = _get_analysis_or_404(db, analysis_id)
    return AnalysisStatusResponse(
        analysis_id=analysis.id,
        status=AnalysisStatus(analysis.status),
        error_message=analysis.error_message,
    )


@router.get(
    "/{analysis_id}/files",
    response_model=PaginatedResponse[FileCoverageSchema],
    summary="Pobierz stronicowaną listę plików analizy",
)
def list_analysis_files(
    analysis_id: str,
    page: int = Query(1, ge=1, description="Numer strony listy plików (liczony od 1)."),
    page_size: int = Query(5, ge=1, le=50, description="Liczba plików na stronie."),
    db: Session = Depends(get_db),
) -> PaginatedResponse[FileCoverageSchema]:
    """Zwraca pojedynczą stronę listy przeanalizowanych plików dla wskazanego raportu."""
    analysis = _get_analysis_or_404(db, analysis_id)
    _, files = _parse_stored_report(analysis)
    return _paginate_sequence(files, page, page_size)


@router.get(
    "/{analysis_id}/functions",
    response_model=PaginatedResponse[FunctionCoverageSchema],
    summary="Pobierz stronicowaną listę statystyk funkcji w pliku",
)
def list_analysis_functions(
    analysis_id: str,
    file_path: str = Query(
        ...,
        min_length=1,
        description="Względna ścieżka pliku źródłowego w raporcie (przekazywana jako query param).",
    ),
    page: int = Query(1, ge=1, description="Numer strony statystyk funkcji (liczony od 1)."),
    page_size: int = Query(10, ge=1, le=50, description="Liczba funkcji na stronie."),
    db: Session = Depends(get_db),
) -> PaginatedResponse[FunctionCoverageSchema]:
    """Zwraca stronicowaną listę funkcji wraz z metrykami pokrycia dla wybranego pliku."""
    analysis = _get_analysis_or_404(db, analysis_id)
    _, files = _parse_stored_report(analysis)
    target_file = next((file_item for file_item in files if file_item.path == file_path), None)
    if target_file is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Nie znaleziono pliku '{file_path}' w raporcie analizy: {analysis_id}.",
        )
    return _paginate_sequence(target_file.functions, page, page_size)


@router.get(
    "/{analysis_id}",
    response_model=AnalysisDetailResponse,
    summary="Pobierz pełny raport analizy pokrycia kodu",
)
def get_analysis_detail(
    analysis_id: str,
    db: Session = Depends(get_db),
) -> AnalysisDetailResponse:
    """Zwraca kompletny raport analizy zgodny ze sztywnym kontraktem JSON."""
    analysis = _get_analysis_or_404(db, analysis_id)
    return _to_detail_response(analysis)
