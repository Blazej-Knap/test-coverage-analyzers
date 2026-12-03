"""Testy integracyjne REST API (FastAPI + SQLite + wstrzykiwanie kolejki).

Testy wykorzystują `fastapi.testclient.TestClient` oraz izolowaną tymczasową bazę
SQLite dla każdego przypadku testowego. Sprawdzają:
- walidację i kanonizację adresów URL GitHuba (poprzez `GitHubLoader.validate_url`),
- stan pośredni `PENDING` (nadpisanie `get_analysis_enqueuer` funkcją no-op),
- pełny cykl życia `PENDING -> RUNNING -> COMPLETED` z prawdziwym `PythonCoverageAnalyzer`
  na lokalnym projekcie `sample_repos/mini_calc/`,
- strukturę pól i typów pełnego raportu JSON zwracanego przez API,
- obsługę błędów ze statusem `FAILED` i czytelnym komunikatem `error_message`,
- lekkie odpowiedzi historii i pollingu (bez ciężkich pól raportu), obsługę 404 oraz CORS.
"""

import dataclasses
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.database import create_db_engine, get_db, init_db
from backend.app.main import create_app
from backend.app.models import Analysis
from backend.app.routes import (
    AnalysisEnqueuer,
    RemoteHeadResolver,
    get_analysis_enqueuer,
    get_remote_head_resolver,
)
from backend.app.tasks import AnalysisRunner, run_coverage_analysis
from engine.base import NoTestsFoundError
from engine.github_loader import RepositoryCloneError
from engine.models import AnalysisReport, AnalysisStatus
from engine.python_analyzer import PythonCoverageAnalyzer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MINI_CALC_PATH = PROJECT_ROOT / "sample_repos" / "mini_calc"
VALID_REPO_URL = "https://github.com/example-user/sample-python-project"
FAKE_COMMIT_HASH = "a1b2c3d4e5f6789012345678901234567890abcd"


def _noop_enqueuer(_analysis_id: str, _repo_url: str) -> None:
    """Pusta funkcja zlecająca (no-op) do testowania stanu pośredniego PENDING."""
    return None


def _offline_remote_head_resolver(_repo_url: str) -> str:
    """Domyślny offline'owy stub `git ls-remote` symulujący brak dostępu do sieci w testach."""
    raise RepositoryCloneError("Tryb testowy offline: pominięto wywołanie git ls-remote.")


@pytest.fixture
def isolated_session_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """Tworzy izolowaną tymczasową bazę SQLite dla pojedynczego testu."""
    db_file = tmp_path / "test_coverage_api.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(bind_engine=test_engine)
    factory: sessionmaker[Session] = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_engine,
        class_=Session,
    )
    try:
        yield factory
    finally:
        test_engine.dispose()


@contextmanager
def _build_test_client(
    session_factory: sessionmaker[Session],
    enqueuer: AnalysisEnqueuer,
    remote_head_resolver: RemoteHeadResolver | None = None,
) -> Iterator[TestClient]:
    """Konfiguruje aplikację FastAPI z wstrzykniętą bazą testową, kolejką i resolverem HEAD."""
    test_app = create_app(db_initializer=lambda: None)
    active_resolver = remote_head_resolver or _offline_remote_head_resolver

    def _override_get_db() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    test_app.dependency_overrides[get_db] = _override_get_db
    test_app.dependency_overrides[get_analysis_enqueuer] = lambda: enqueuer
    test_app.dependency_overrides[get_remote_head_resolver] = lambda: active_resolver

    try:
        with TestClient(test_app) as client:
            yield client
    finally:
        test_app.dependency_overrides.clear()


def _make_bound_task(
    session_factory: sessionmaker[Session],
    runner: AnalysisRunner,
) -> AnalysisEnqueuer:
    """Wiąże produkcyjną funkcję `run_coverage_analysis` z testową bazą i runnerem."""

    def _bound(analysis_id: str, repo_url: str) -> None:
        run_coverage_analysis(
            analysis_id,
            repo_url,
            session_factory=session_factory,
            analysis_runner=runner,
        )

    return _bound


def _make_mini_calc_runner(
    observed_statuses: list[str] | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> AnalysisRunner:
    """Tworzy runner uruchamiający prawdziwy PythonCoverageAnalyzer na `mini_calc`."""

    def _runner(repo_url: str) -> AnalysisReport:
        if observed_statuses is not None and session_factory is not None:
            with session_factory() as check_session:
                records = check_session.query(Analysis).all()
                observed_statuses.extend(record.status for record in records)
        analyzer = PythonCoverageAnalyzer(timeout_seconds=30.0)
        report = analyzer.analyze(MINI_CALC_PATH)
        return dataclasses.replace(
            report,
            repo_url=repo_url,
            commit_hash=FAKE_COMMIT_HASH,
        )

    return _runner


@pytest.mark.parametrize(
    "invalid_url",
    [
        "",
        "   ",
        "http://github.com/owner/repo",
        "https://gitlab.com/owner/repo",
        "https://user:pass@github.com/owner/repo",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/only-owner",
        "https://github.com/owner/repo?tab=readme",
    ],
)
def test_create_analysis_rejects_invalid_github_url(
    isolated_session_factory: sessionmaker[Session],
    invalid_url: str,
) -> None:
    """Niepoprawne adresy URL są odrzucane natychmiast kodem 422 bez zapisu do bazy."""
    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        response = client.post("/api/analyses", json={"repo_url": invalid_url})

    assert response.status_code == 422
    with isolated_session_factory() as session:
        assert session.query(Analysis).count() == 0


def test_create_analysis_pending_state_with_noop_enqueuer(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Nadpisanie `get_analysis_enqueuer` funkcją no-op pozwala zweryfikować stan PENDING."""
    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        create_resp = client.post(
            "/api/analyses",
            json={"repo_url": f"{VALID_REPO_URL}.git/"},
        )
        assert create_resp.status_code == 202
        created = create_resp.json()
        assert set(created.keys()) == {"analysis_id", "status"}
        assert created["status"] == AnalysisStatus.PENDING.value
        analysis_id = created["analysis_id"]

        # Sprawdzenie lekkiego endpointu pollingu (wyłącznie id, status i error_message).
        status_resp = client.get(f"/api/analyses/{analysis_id}/status")
        assert status_resp.status_code == 200
        status_data = status_resp.json()
        assert set(status_data.keys()) == {"analysis_id", "status", "error_message"}
        assert status_data == {
            "analysis_id": analysis_id,
            "status": "PENDING",
            "error_message": None,
        }

        # Sprawdzenie pełnego endpointu przed ukończeniem analizy i kanonizacji URL.
        detail_resp = client.get(f"/api/analyses/{analysis_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["analysis_id"] == analysis_id
        assert detail["repo_url"] == VALID_REPO_URL
        assert detail["status"] == "PENDING"
        assert detail["commit_hash"] is None
        assert detail["execution_time_ms"] is None
        assert detail["error_message"] is None
        assert detail["summary"] is None
        assert detail["files"] == []


def test_full_analysis_lifecycle_and_strict_json_contract(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Weryfikuje przejście PENDING -> RUNNING -> COMPLETED oraz pełny schemat JSON odpowiedzi."""
    observed_statuses: list[str] = []
    runner = _make_mini_calc_runner(observed_statuses, isolated_session_factory)
    bound_task = _make_bound_task(isolated_session_factory, runner)

    with _build_test_client(isolated_session_factory, bound_task) as client:
        create_resp = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        assert create_resp.status_code == 202
        created = create_resp.json()
        assert created["status"] == "PENDING"
        analysis_id = created["analysis_id"]

        # W trakcie wykonania runnera w bazie musi być widoczny status RUNNING.
        assert observed_statuses == [AnalysisStatus.RUNNING.value]

        status_resp = client.get(f"/api/analyses/{analysis_id}/status")
        assert status_resp.status_code == 200
        assert status_resp.json() == {
            "analysis_id": analysis_id,
            "status": "COMPLETED",
            "error_message": None,
        }

        detail_resp = client.get(f"/api/analyses/{analysis_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()

    # Kontrola dokładnego zestawu kluczy głównego obiektu kontraktu JSON.
    assert set(detail.keys()) == {
        "analysis_id",
        "repo_url",
        "commit_hash",
        "language",
        "status",
        "created_at",
        "execution_time_ms",
        "error_message",
        "summary",
        "files",
    }
    assert detail["analysis_id"] == analysis_id
    assert detail["repo_url"] == VALID_REPO_URL
    assert detail["commit_hash"] == FAKE_COMMIT_HASH
    assert detail["language"] == "python"
    assert detail["status"] == "COMPLETED"
    assert detail["created_at"].endswith("Z")
    assert isinstance(detail["execution_time_ms"], int)
    assert detail["execution_time_ms"] >= 0
    assert detail["error_message"] is None

    # Kontrola kluczy obiektu `summary`.
    summary = detail["summary"]
    assert set(summary.keys()) == {
        "total_files",
        "total_executable_lines",
        "covered_lines",
        "uncovered_lines",
        "coverage_percent",
        "tests_executed",
        "tests_passed",
        "tests_failed",
    }
    assert summary["total_files"] >= 1
    assert summary["tests_executed"] >= 1
    assert summary["covered_lines"] + summary["uncovered_lines"] == summary["total_executable_lines"]

    # Kontrola struktury `files`, `functions` oraz `lines` dla wszystkich plików raportu.
    assert len(detail["files"]) == summary["total_files"]
    expected_file_keys = {
        "path",
        "total_lines",
        "executable_lines",
        "covered_lines",
        "uncovered_lines",
        "coverage_percent",
        "functions",
        "lines",
    }
    expected_function_keys = {
        "name",
        "start_line",
        "end_line",
        "executable_lines",
        "covered_lines",
        "coverage_percent",
    }
    allowed_line_statuses = {"covered", "uncovered", "non_executable"}

    for file_item in detail["files"]:
        assert set(file_item.keys()) == expected_file_keys
        assert len(file_item["lines"]) == file_item["total_lines"]
        for fn_item in file_item["functions"]:
            assert set(fn_item.keys()) == expected_function_keys
        for line_item in file_item["lines"]:
            assert set(line_item.keys()) == {"line_number", "content", "status"}
            assert line_item["status"] in allowed_line_statuses

    calculator_files = [f for f in detail["files"] if f["path"].endswith("calculator.py")]
    assert len(calculator_files) == 1
    assert len(calculator_files[0]["functions"]) >= 1


@pytest.mark.parametrize(
    ("raised_error", "expected_fragment"),
    [
        (
            RepositoryCloneError("Nie udało się sklonować repozytorium: repository not found"),
            "Nie udało się sklonować repozytorium",
        ),
        (
            NoTestsFoundError("Nie znaleziono żadnych testów jednostkowych w projekcie."),
            "Nie znaleziono żadnych testów",
        ),
    ],
)
def test_analysis_failure_sets_failed_status_and_error_message(
    isolated_session_factory: sessionmaker[Session],
    raised_error: Exception,
    expected_fragment: str,
) -> None:
    """Błędy wykonania w tle muszą zapisywać status FAILED i czytelny error_message."""

    def _failing_runner(_repo_url: str) -> AnalysisReport:
        raise raised_error

    bound_task = _make_bound_task(isolated_session_factory, _failing_runner)

    with _build_test_client(isolated_session_factory, bound_task) as client:
        create_resp = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        assert create_resp.status_code == 202
        analysis_id = create_resp.json()["analysis_id"]

        status_resp = client.get(f"/api/analyses/{analysis_id}/status")
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["status"] == "FAILED"
        assert expected_fragment in (status_body["error_message"] or "")

        detail_resp = client.get(f"/api/analyses/{analysis_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["status"] == "FAILED"
        assert expected_fragment in (detail["error_message"] or "")
        assert isinstance(detail["execution_time_ms"], int)
        assert detail["summary"] is None
        assert detail["files"] == []


def test_list_analyses_returns_history_sorted_newest_first_and_lightweight(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """GET /api/analyses zwraca lekką historię posortowaną malejąco po `created_at`."""
    base_time = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    with isolated_session_factory() as session:
        session.add_all(
            [
                Analysis(
                    id="older-id",
                    repo_url="https://github.com/user/older-repo",
                    commit_hash="1" * 40,
                    status=AnalysisStatus.COMPLETED.value,
                    coverage_percent=62.5,
                    created_at=base_time,
                ),
                Analysis(
                    id="newest-id",
                    repo_url="https://github.com/user/newest-repo",
                    commit_hash="2" * 40,
                    status=AnalysisStatus.COMPLETED.value,
                    coverage_percent=91.0,
                    created_at=base_time + timedelta(minutes=10),
                ),
                Analysis(
                    id="middle-id",
                    repo_url="https://github.com/user/middle-repo",
                    commit_hash=None,
                    status=AnalysisStatus.FAILED.value,
                    coverage_percent=None,
                    created_at=base_time + timedelta(minutes=5),
                ),
            ]
        )
        session.commit()

    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        response = client.get("/api/analyses")

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"items", "total", "page", "page_size", "total_pages"}
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 3
    assert body["total_pages"] == 1
    items = body["items"]
    assert [item["analysis_id"] for item in items] == ["newest-id", "middle-id", "older-id"]

    # Lista historii zwraca wyłącznie metadane — bez ciężkich pól `summary` i `files`.
    expected_item_keys = {
        "analysis_id",
        "repo_url",
        "commit_hash",
        "status",
        "coverage_percent",
        "created_at",
    }
    for item in items:
        assert set(item.keys()) == expected_item_keys
        assert item["created_at"].endswith("Z")


def test_nonexistent_analysis_returns_404(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Żądanie nieistniejącego `analysis_id` zwraca HTTP 404 na endpointach szczegółowych."""
    missing_id = "00000000-0000-0000-0000-000000000000"
    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        status_resp = client.get(f"/api/analyses/{missing_id}/status")
        detail_resp = client.get(f"/api/analyses/{missing_id}")
        files_resp = client.get(f"/api/analyses/{missing_id}/files")
        functions_resp = client.get(
            f"/api/analyses/{missing_id}/functions",
            params={"file_path": "src/app.py"},
        )

    assert status_resp.status_code == 404
    assert detail_resp.status_code == 404
    assert files_resp.status_code == 404
    assert functions_resp.status_code == 404


@pytest.mark.parametrize(
    ("existing_status", "submitted_url_variant"),
    [
        (AnalysisStatus.COMPLETED, f"{VALID_REPO_URL}.git/"),
        (AnalysisStatus.RUNNING, f"{VALID_REPO_URL}/"),
        (AnalysisStatus.PENDING, f"{VALID_REPO_URL}.git"),
    ],
)
def test_create_analysis_deduplicates_existing_commit_across_url_variants(
    isolated_session_factory: sessionmaker[Session],
    existing_status: AnalysisStatus,
    submitted_url_variant: str,
) -> None:
    """Ponowne zlecenie tego samego `(repo_url, commit_hash)` zwraca istniejący rekord bez kolejkowania."""
    existing_id = f"existing-{existing_status.value.lower()}"
    with isolated_session_factory() as session:
        session.add(
            Analysis(
                id=existing_id,
                repo_url=VALID_REPO_URL,
                commit_hash=FAKE_COMMIT_HASH,
                status=existing_status.value,
            )
        )
        session.commit()

    enqueued_calls: list[tuple[str, str]] = []

    def _recording_enqueuer(analysis_id: str, repo_url: str) -> None:
        enqueued_calls.append((analysis_id, repo_url))

    with _build_test_client(
        isolated_session_factory,
        _recording_enqueuer,
        remote_head_resolver=lambda _url: FAKE_COMMIT_HASH,
    ) as client:
        response = client.post("/api/analyses", json={"repo_url": submitted_url_variant})

    assert response.status_code == 202
    assert response.json() == {
        "analysis_id": existing_id,
        "status": existing_status.value,
    }
    assert enqueued_calls == []
    with isolated_session_factory() as session:
        assert session.query(Analysis).count() == 1


def test_create_analysis_stores_commit_hash_on_pending_and_deduplicates_immediate_retry(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Pierwsze zlecenie zapisuje `commit_hash` w `PENDING`, a natychmiastowe drugie zwraca ten sam ID."""
    enqueued_calls: list[tuple[str, str]] = []

    def _recording_enqueuer(analysis_id: str, repo_url: str) -> None:
        enqueued_calls.append((analysis_id, repo_url))

    with _build_test_client(
        isolated_session_factory,
        _recording_enqueuer,
        remote_head_resolver=lambda _url: FAKE_COMMIT_HASH,
    ) as client:
        first_resp = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        second_resp = client.post("/api/analyses", json={"repo_url": f"{VALID_REPO_URL}.git/"})

    assert first_resp.status_code == 202
    assert second_resp.status_code == 202
    first_body = first_resp.json()
    second_body = second_resp.json()
    assert first_body["status"] == "PENDING"
    assert second_body == first_body
    assert len(enqueued_calls) == 1

    with isolated_session_factory() as session:
        records = session.query(Analysis).all()
        assert len(records) == 1
        assert records[0].commit_hash == FAKE_COMMIT_HASH


def test_create_analysis_creates_new_record_on_new_commit_or_after_failed(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Nowy commit lub poprzedni rekord `FAILED` uruchamiają nową analizę w kolejce RQ."""
    old_commit = "1" * 40
    new_commit = "2" * 40
    failed_commit = "3" * 40

    with isolated_session_factory() as session:
        session.add_all(
            [
                Analysis(
                    id="completed-old-commit",
                    repo_url=VALID_REPO_URL,
                    commit_hash=old_commit,
                    status=AnalysisStatus.COMPLETED.value,
                ),
                Analysis(
                    id="failed-same-commit",
                    repo_url=VALID_REPO_URL,
                    commit_hash=failed_commit,
                    status=AnalysisStatus.FAILED.value,
                    error_message="Poprzedni błąd sieciowy",
                ),
            ]
        )
        session.commit()

    enqueued_calls: list[tuple[str, str]] = []
    current_head = {"hash": new_commit}

    def _recording_enqueuer(analysis_id: str, repo_url: str) -> None:
        enqueued_calls.append((analysis_id, repo_url))

    with _build_test_client(
        isolated_session_factory,
        _recording_enqueuer,
        remote_head_resolver=lambda _url: current_head["hash"],
    ) as client:
        # Przypadek 1: nowy commit w repozytorium -> nowa analiza.
        resp_new_commit = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        assert resp_new_commit.status_code == 202
        new_id_1 = resp_new_commit.json()["analysis_id"]
        assert new_id_1 != "completed-old-commit"

        # Przypadek 2: ten sam commit co poprzednia analiza FAILED -> nowa próba analizy.
        current_head["hash"] = failed_commit
        resp_after_failed = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        assert resp_after_failed.status_code == 202
        new_id_2 = resp_after_failed.json()["analysis_id"]
        assert new_id_2 not in {"completed-old-commit", "failed-same-commit", new_id_1}

    assert len(enqueued_calls) == 2


def test_list_analyses_pagination_and_validation(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """`GET /api/analyses` stronicuje historię w SQL (`OFFSET`/`LIMIT`) z poprawnym `total_pages`."""
    base_time = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    with isolated_session_factory() as session:
        session.add_all(
            [
                Analysis(
                    id=f"analysis-{idx:02d}",
                    repo_url=f"https://github.com/user/repo-{idx:02d}",
                    commit_hash=f"{idx:040x}",
                    status=AnalysisStatus.COMPLETED.value,
                    coverage_percent=float(idx * 5),
                    created_at=base_time + timedelta(minutes=idx),
                )
                for idx in range(1, 13)
            ]
        )
        session.commit()

    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        page1 = client.get("/api/analyses", params={"page": 1, "page_size": 5})
        page2 = client.get("/api/analyses", params={"page": 2, "page_size": 5})
        page3 = client.get("/api/analyses", params={"page": 3, "page_size": 5})
        page4 = client.get("/api/analyses", params={"page": 4, "page_size": 5})
        invalid_page = client.get("/api/analyses", params={"page": 0})
        invalid_size = client.get("/api/analyses", params={"page_size": 51})

    assert page1.status_code == 200
    assert page1.json()["total"] == 12
    assert page1.json()["total_pages"] == 3
    assert page1.json()["page"] == 1
    assert page1.json()["page_size"] == 5
    assert [item["analysis_id"] for item in page1.json()["items"]] == [
        "analysis-12",
        "analysis-11",
        "analysis-10",
        "analysis-09",
        "analysis-08",
    ]

    assert page2.status_code == 200
    assert [item["analysis_id"] for item in page2.json()["items"]] == [
        "analysis-07",
        "analysis-06",
        "analysis-05",
        "analysis-04",
        "analysis-03",
    ]

    assert page3.status_code == 200
    assert [item["analysis_id"] for item in page3.json()["items"]] == [
        "analysis-02",
        "analysis-01",
    ]

    assert page4.status_code == 200
    assert page4.json()["items"] == []
    assert page4.json()["total"] == 12
    assert page4.json()["total_pages"] == 3

    assert invalid_page.status_code == 422
    assert invalid_size.status_code == 422


def test_list_analysis_files_and_functions_pagination(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Endpointy `/files` i `/functions` zwracają poprawne strony i obsługują ścieżki z `/`."""
    analysis_id = "paginated-report-id"
    nested_file_path = "src/pkg/escape_helper.py"
    functions_payload = [
        {
            "name": "_MarkupEscapeHelper.__float__" if idx == 1 else f"helper_fn_{idx:02d}",
            "start_line": idx * 10,
            "end_line": idx * 10 + 4,
            "executable_lines": 4,
            "covered_lines": 3,
            "coverage_percent": 75.0,
        }
        for idx in range(1, 13)
    ]
    files_payload = [
        {
            "path": nested_file_path if idx == 1 else f"src/module_{idx:02d}.py",
            "total_lines": 20,
            "executable_lines": 10,
            "covered_lines": 8,
            "uncovered_lines": 2,
            "coverage_percent": 80.0,
            "functions": functions_payload if idx == 1 else [],
            "lines": [
                {"line_number": 1, "content": "x = 1", "status": "covered"},
            ],
        }
        for idx in range(1, 8)
    ]
    report_payload = {
        "summary": {
            "total_files": len(files_payload),
            "total_executable_lines": 70,
            "covered_lines": 56,
            "uncovered_lines": 14,
            "coverage_percent": 80.0,
            "tests_executed": 10,
            "tests_passed": 10,
            "tests_failed": 0,
        },
        "files": files_payload,
    }

    with isolated_session_factory() as session:
        session.add(
            Analysis(
                id=analysis_id,
                repo_url=VALID_REPO_URL,
                commit_hash=FAKE_COMMIT_HASH,
                status=AnalysisStatus.COMPLETED.value,
                coverage_percent=80.0,
                report_json=json.dumps(report_payload),
            )
        )
        session.commit()

    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        files_p1 = client.get(f"/api/analyses/{analysis_id}/files")
        files_p2 = client.get(
            f"/api/analyses/{analysis_id}/files",
            params={"page": 2, "page_size": 5},
        )
        fns_p1 = client.get(
            f"/api/analyses/{analysis_id}/functions",
            params={"file_path": nested_file_path},
        )
        fns_p2 = client.get(
            f"/api/analyses/{analysis_id}/functions",
            params={"file_path": nested_file_path, "page": 2, "page_size": 10},
        )
        fns_missing_file = client.get(
            f"/api/analyses/{analysis_id}/functions",
            params={"file_path": "src/does_not_exist.py"},
        )
        fns_empty_path = client.get(
            f"/api/analyses/{analysis_id}/functions",
            params={"file_path": ""},
        )
        # Kontrola regresji: pełny raport `GET /api/analyses/{id}` nadal zwraca wszystkie 7 plików.
        full_detail = client.get(f"/api/analyses/{analysis_id}")

    assert files_p1.status_code == 200
    assert files_p1.json()["total"] == 7
    assert files_p1.json()["page"] == 1
    assert files_p1.json()["page_size"] == 5
    assert files_p1.json()["total_pages"] == 2
    assert len(files_p1.json()["items"]) == 5
    assert files_p1.json()["items"][0]["path"] == nested_file_path

    assert files_p2.status_code == 200
    assert len(files_p2.json()["items"]) == 2
    assert [item["path"] for item in files_p2.json()["items"]] == [
        "src/module_06.py",
        "src/module_07.py",
    ]

    assert fns_p1.status_code == 200
    assert fns_p1.json()["total"] == 12
    assert fns_p1.json()["page"] == 1
    assert fns_p1.json()["page_size"] == 10
    assert fns_p1.json()["total_pages"] == 2
    assert len(fns_p1.json()["items"]) == 10
    assert fns_p1.json()["items"][0]["name"] == "_MarkupEscapeHelper.__float__"

    assert fns_p2.status_code == 200
    assert len(fns_p2.json()["items"]) == 2
    assert [fn["name"] for fn in fns_p2.json()["items"]] == [
        "helper_fn_11",
        "helper_fn_12",
    ]

    assert fns_missing_file.status_code == 404
    assert fns_empty_path.status_code == 422

    assert full_detail.status_code == 200
    assert len(full_detail.json()["files"]) == 7


def test_cors_headers_allow_local_frontend_origin(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Middleware CORS dopuszcza lokalny serwer developerski frontendu Vite."""
    frontend_origin = "http://localhost:5173"
    with _build_test_client(isolated_session_factory, _noop_enqueuer) as client:
        response = client.options(
            "/api/analyses",
            headers={
                "Origin": frontend_origin,
                "Access-Control-Request-Method": "POST",
            },
        )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == frontend_origin
