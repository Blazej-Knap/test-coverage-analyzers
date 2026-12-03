"""Funkcja zadania w tle wykonywana przez niezależny proces RQ Worker.

Zadanie `run_coverage_analysis(analysis_id, repo_url)` jest zlecane przez API
do kolejki Redis + RQ (`backend/app/queue.py`) i przetwarzane poza procesem
serwera HTTP. Samodzielnie otwiera i zamyka sesję SQLAlchemy, zarządza przejściami
stanów `PENDING -> RUNNING -> COMPLETED / FAILED` oraz mierzy `execution_time_ms`.
"""

import json
import os
import time
from collections.abc import Callable
from typing import Any, Literal

from sqlalchemy.orm import Session, sessionmaker

from backend.app.database import SessionLocal
from backend.app.models import Analysis, format_utc_iso
from backend.app.sandbox import run_analysis_in_sandbox
from engine.base import CoverageAnalysisError
from engine.cli import run_analysis
from engine.models import AnalysisReport, AnalysisStatus

AnalysisRunner = Callable[[str], AnalysisReport]
ExecutionMode = Literal["local", "docker"]

EXECUTION_MODE_LOCAL: ExecutionMode = "local"
EXECUTION_MODE_DOCKER: ExecutionMode = "docker"
_DEFAULT_ANALYSIS_TIMEOUT_SECONDS = 60.0


def get_execution_mode() -> ExecutionMode:
    """Odczytuje tryb wykonania analizy ze zmiennej `EXECUTION_MODE` (`local` lub `docker`)."""
    raw = os.getenv("EXECUTION_MODE", EXECUTION_MODE_LOCAL).strip().lower()
    if not raw or raw == EXECUTION_MODE_LOCAL:
        return EXECUTION_MODE_LOCAL
    if raw == EXECUTION_MODE_DOCKER:
        return EXECUTION_MODE_DOCKER
    raise ValueError(
        f"Nieobsługiwany tryb wykonania EXECUTION_MODE='{raw}'. "
        "Dozwolone wartości: 'local', 'docker'."
    )


def _default_analysis_runner(repo_url: str) -> AnalysisReport:
    """Uruchamia analizę lokalnie lub w potoku Worker (klon + `.deps`) -> Docker Sandbox."""
    if get_execution_mode() == EXECUTION_MODE_DOCKER:
        return run_analysis_in_sandbox(
            repo_url,
            language="python",
            timeout_seconds=_DEFAULT_ANALYSIS_TIMEOUT_SECONDS,
        )
    return run_analysis(
        target=repo_url,
        language="python",
        timeout_seconds=_DEFAULT_ANALYSIS_TIMEOUT_SECONDS,
    )


def _format_error_message(error: Exception) -> str:
    """Buduje czytelny komunikat błędu do zapisania w kolumnie `error_message`."""
    detail = str(error).strip()
    expected_types = (
        CoverageAnalysisError,
        ValueError,
        FileNotFoundError,
        SyntaxError,
        RuntimeError,
        OSError,
    )
    if isinstance(error, expected_types) and detail:
        return detail
    return f"Nieoczekiwany błąd podczas analizy ({type(error).__name__}): {detail or 'brak szczegółów'}"


def _build_report_json(
    analysis: Analysis,
    report: AnalysisReport,
    execution_time_ms: int,
) -> str:
    """Buduje kompletny raport JSON zsynchronizowany z metadanymi rekordu w bazie."""
    payload: dict[str, Any] = {
        "analysis_id": analysis.id,
        "repo_url": analysis.repo_url,
        "commit_hash": report.commit_hash,
        "language": report.language,
        "status": AnalysisStatus.COMPLETED.value,
        "created_at": format_utc_iso(analysis.created_at),
        "execution_time_ms": execution_time_ms,
        "error_message": None,
        "summary": report.summary.to_dict(),
        "files": [file_cov.to_dict() for file_cov in report.files],
    }
    return json.dumps(payload, ensure_ascii=False)


def _mark_running(session: Session, analysis: Analysis) -> None:
    """Oznacza zadanie jako uruchomione (`RUNNING`) przed rozpoczęciem analizy."""
    analysis.status = AnalysisStatus.RUNNING.value
    analysis.error_message = None
    session.commit()


def _mark_completed(
    session: Session,
    analysis: Analysis,
    report: AnalysisReport,
    execution_time_ms: int,
) -> None:
    """Zapisuje kompletny raport JSON oraz metryki zakończonej analizy (`COMPLETED`)."""
    analysis.commit_hash = report.commit_hash
    analysis.language = report.language
    analysis.status = AnalysisStatus.COMPLETED.value
    analysis.execution_time_ms = execution_time_ms
    analysis.error_message = None
    analysis.coverage_percent = report.summary.coverage_percent
    analysis.report_json = _build_report_json(analysis, report, execution_time_ms)
    session.commit()


def _mark_failed(
    session: Session,
    analysis_id: str,
    error: Exception,
    execution_time_ms: int,
) -> None:
    """Wycofuje przerwaną transakcję i zapisuje status `FAILED` z opisem błędu."""
    session.rollback()
    analysis = session.get(Analysis, analysis_id)
    if analysis is None:
        return
    analysis.status = AnalysisStatus.FAILED.value
    analysis.execution_time_ms = execution_time_ms
    analysis.error_message = _format_error_message(error)
    session.commit()


def run_coverage_analysis(
    analysis_id: str,
    repo_url: str,
    *,
    session_factory: sessionmaker[Session] | None = None,
    analysis_runner: AnalysisRunner | None = None,
) -> None:
    """Wykonuje pojedyncze zadanie analizy pokrycia kodu i aktualizuje rekord w SQLite.

    Parametry `session_factory` i `analysis_runner` umożliwiają wstrzyknięcie
    izolowanej bazy oraz atrapy runnera w testach automatycznych. Wywołanie
    produkcyjne przekazuje wyłącznie argumenty pozycyjne `(analysis_id, repo_url)`.
    """
    active_session_factory = session_factory if session_factory is not None else SessionLocal
    active_runner = analysis_runner if analysis_runner is not None else _default_analysis_runner
    session = active_session_factory()
    started_at = time.perf_counter()

    try:
        analysis = session.get(Analysis, analysis_id)
        if analysis is None:
            return
        _mark_running(session, analysis)
        report = active_runner(repo_url)
        elapsed_ms = max(0, int((time.perf_counter() - started_at) * 1000))
        _mark_completed(session, analysis, report, elapsed_ms)
    except Exception as error:
        elapsed_ms = max(0, int((time.perf_counter() - started_at) * 1000))
        _mark_failed(session, analysis_id, error, elapsed_ms)
    finally:
        session.close()
