"""Testy integracyjne kolejki Redis + RQ oraz procesu Workera (100% offline).

Testy korzystają z `fakeredis.FakeRedis`, prawdziwej kolejki `rq.Queue("coverage_tasks")`,
workera `rq.SimpleWorker` (z `TimerDeathPenalty`) uruchomionego w trybie `burst=True`
oraz izolowanej tymczasowej bazy SQLite (`tmp_path`). Nie wymagają działającego
zewnętrznego serwera Redis podczas uruchomienia `pytest`.
"""

import dataclasses
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from rq import Queue, SimpleWorker, Worker
from rq.timeouts import TimerDeathPenalty
from sqlalchemy.orm import Session, sessionmaker

import backend.app.database as database_module
import backend.app.tasks as tasks_module
from backend.app.database import create_db_engine, get_db, init_db
from backend.app.main import create_app
from backend.app.models import Analysis
from backend.app.queue import (
    COVERAGE_QUEUE_NAME,
    DEFAULT_REDIS_URL,
    QueueUnavailableError,
    enqueue_coverage_analysis,
    get_coverage_queue,
    get_redis_connection,
    get_redis_url,
)
from backend.app.routes import (
    AnalysisEnqueuer,
    get_analysis_enqueuer,
    get_remote_head_resolver,
)
from backend.worker import create_worker, run_worker, select_worker_class
from engine.base import AnalysisTimeoutError, NoTestsFoundError
from engine.github_loader import InvalidGitHubUrlError, RepositoryCloneError
from engine.models import AnalysisReport, AnalysisStatus
from engine.python_analyzer import PythonCoverageAnalyzer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MINI_CALC_PATH = PROJECT_ROOT / "sample_repos" / "mini_calc"
VALID_REPO_URL = "https://github.com/example-user/sample-python-project"
FAKE_COMMIT_HASH = "f0e1d2c3b4a5968778695a4b3c2d1e0f12345678"


@pytest.fixture
def isolated_session_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """Tworzy izolowaną tymczasową bazę SQLite w `tmp_path` dla pojedynczego testu."""
    db_file = tmp_path / "test_queue_worker.db"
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


@pytest.fixture
def fake_redis() -> fakeredis.FakeRedis:
    """Dostarcza wyizolowaną instancję Redis w pamięci (`decode_responses=False`)."""
    return fakeredis.FakeRedis(decode_responses=False)


@contextmanager
def _build_api_client(
    session_factory: sessionmaker[Session],
    enqueuer: AnalysisEnqueuer,
) -> Iterator[TestClient]:
    """Konfiguruje aplikację FastAPI z testową bazą SQLite i wskazaną funkcją kolejkowania."""
    test_app = create_app(db_initializer=lambda: None)

    def _override_get_db() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    def _offline_head_resolver(_repo_url: str) -> str:
        raise RepositoryCloneError("Tryb testowy offline: pominięto git ls-remote.")

    test_app.dependency_overrides[get_db] = _override_get_db
    test_app.dependency_overrides[get_analysis_enqueuer] = lambda: enqueuer
    test_app.dependency_overrides[get_remote_head_resolver] = lambda: _offline_head_resolver

    try:
        with TestClient(test_app) as client:
            yield client
    finally:
        test_app.dependency_overrides.clear()


def _patch_worker_environment(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: sessionmaker[Session],
    fake_run_analysis: Any,
) -> None:
    """Podmienia `SessionLocal` (database + tasks) oraz `run_analysis` na potrzeby RQ.

    RQ deserializuje wywołanie `run_coverage_analysis(analysis_id, repo_url)` bez
    opcjonalnych argumentów testowych, więc worker korzysta z globalnych referencji
    modułów `backend.app.database` oraz `backend.app.tasks`.
    """
    monkeypatch.setattr(database_module, "SessionLocal", session_factory)
    monkeypatch.setattr(tasks_module, "SessionLocal", session_factory)
    monkeypatch.setattr(tasks_module, "run_analysis", fake_run_analysis)


def test_get_redis_url_uses_default_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`get_redis_url()` zwraca adres domyślny lub wartość zmiennej `REDIS_URL`."""
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert get_redis_url() == DEFAULT_REDIS_URL

    custom_url = "redis://redis-broker:6379/2"
    monkeypatch.setenv("REDIS_URL", f"  {custom_url}  ")
    assert get_redis_url() == custom_url


def test_get_redis_connection_disables_response_decoding() -> None:
    """Klient Redis dla RQ musi mieć `decode_responses=False` (serializacja binarna)."""
    connection = get_redis_connection("redis://localhost:6379/0")
    assert connection.connection_pool.connection_kwargs.get("decode_responses") is False


def test_select_worker_class_and_death_penalty_per_platform(
    fake_redis: fakeredis.FakeRedis,
) -> None:
    """Dobór klasy workera: SimpleWorker + TimerDeathPenalty na Windows, Worker na Unix."""
    assert select_worker_class("win32") is SimpleWorker
    assert select_worker_class("linux") is Worker
    assert select_worker_class("darwin") is Worker

    win_worker = create_worker(connection=fake_redis, platform="win32")
    assert isinstance(win_worker, SimpleWorker)
    assert win_worker.death_penalty_class is TimerDeathPenalty
    assert [queue.name for queue in win_worker.queues] == [COVERAGE_QUEUE_NAME]

    linux_worker = create_worker(connection=fake_redis, platform="linux")
    assert type(linux_worker) is Worker
    assert [queue.name for queue in linux_worker.queues] == [COVERAGE_QUEUE_NAME]


def test_rq_end_to_end_pending_running_completed_flow(
    isolated_session_factory: sessionmaker[Session],
    fake_redis: fakeredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pełny asynchroniczny przepływ `POST -> RQ -> SimpleWorker -> COMPLETED` offline."""
    observed_statuses: list[str] = []

    def _local_mini_calc_run_analysis(
        target: str,
        *,
        language: str = "python",
        timeout_seconds: float = 60.0,
    ) -> AnalysisReport:
        assert language == "python"
        assert timeout_seconds > 0
        # W trakcie wykonywania zadania przez RQ Worker rekord w bazie musi mieć status RUNNING.
        with isolated_session_factory() as check_session:
            records = check_session.query(Analysis).all()
            observed_statuses.extend(record.status for record in records)

        analyzer = PythonCoverageAnalyzer(timeout_seconds=30.0)
        report = analyzer.analyze(MINI_CALC_PATH)
        return dataclasses.replace(
            report,
            repo_url=target,
            commit_hash=FAKE_COMMIT_HASH,
        )

    _patch_worker_environment(
        monkeypatch,
        isolated_session_factory,
        _local_mini_calc_run_analysis,
    )

    test_queue = get_coverage_queue(connection=fake_redis)
    assert test_queue.name == COVERAGE_QUEUE_NAME

    def _enqueue_to_fake_redis(analysis_id: str, repo_url: str) -> object:
        return enqueue_coverage_analysis(analysis_id, repo_url, queue=test_queue)

    with _build_api_client(isolated_session_factory, _enqueue_to_fake_redis) as client:
        # 1. Zlecenie analizy przez REST API — natychmiastowe 202 i zadanie w kolejce RQ.
        create_resp = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        assert create_resp.status_code == 202
        created = create_resp.json()
        assert created["status"] == AnalysisStatus.PENDING.value
        analysis_id = created["analysis_id"]

        assert len(test_queue) == 1
        queued_job = test_queue.jobs[0]
        assert queued_job.id == analysis_id
        assert queued_job.args == (analysis_id, VALID_REPO_URL)

        # Przed uruchomieniem Workera status w bazie pozostaje PENDING (prawdziwa asynchroniczność).
        pending_resp = client.get(f"/api/analyses/{analysis_id}/status")
        assert pending_resp.status_code == 200
        assert pending_resp.json() == {
            "analysis_id": analysis_id,
            "status": "PENDING",
            "error_message": None,
        }

        # 2. Przetworzenie kolejki przez niezależny mechanizm RQ SimpleWorker (burst=True).
        monkeypatch.setattr("backend.worker.init_db", lambda: None)
        run_worker(burst=True, connection=fake_redis, platform="win32")

        assert len(test_queue) == 0
        assert observed_statuses == [AnalysisStatus.RUNNING.value]

        # 3. Weryfikacja końcowego statusu COMPLETED oraz raportu JSON w bazie SQLite.
        completed_status = client.get(f"/api/analyses/{analysis_id}/status")
        assert completed_status.status_code == 200
        assert completed_status.json() == {
            "analysis_id": analysis_id,
            "status": "COMPLETED",
            "error_message": None,
        }

        detail_resp = client.get(f"/api/analyses/{analysis_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["analysis_id"] == analysis_id
        assert detail["repo_url"] == VALID_REPO_URL
        assert detail["commit_hash"] == FAKE_COMMIT_HASH
        assert detail["status"] == "COMPLETED"
        assert isinstance(detail["execution_time_ms"], int)
        assert detail["execution_time_ms"] >= 0
        assert detail["error_message"] is None
        assert detail["summary"]["total_files"] >= 1
        assert len(detail["files"]) == detail["summary"]["total_files"]


@pytest.mark.parametrize(
    ("raised_error", "expected_fragment"),
    [
        (
            AnalysisTimeoutError("Przekroczono limit czasu analizy (60 s)."),
            "Przekroczono limit czasu analizy",
        ),
        (
            NoTestsFoundError("Nie znaleziono żadnych testów jednostkowych w projekcie."),
            "Nie znaleziono żadnych testów",
        ),
        (
            SyntaxError("invalid syntax w pliku src/broken.py"),
            "invalid syntax",
        ),
        (
            RepositoryCloneError("Nie udało się sklonować repozytorium: repository not found"),
            "Nie udało się sklonować repozytorium",
        ),
        (
            InvalidGitHubUrlError("Oczekiwano adresu w formacie https://github.com/<owner>/<repo>."),
            "Oczekiwano adresu w formacie",
        ),
    ],
)
def test_rq_worker_marks_analysis_failed_on_engine_exceptions(
    isolated_session_factory: sessionmaker[Session],
    fake_redis: fakeredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
    raised_error: Exception,
    expected_fragment: str,
) -> None:
    """Wyjątki analizy w workerze RQ zapisują `FAILED`, `error_message` i `execution_time_ms`."""

    def _failing_run_analysis(
        target: str,
        *,
        language: str = "python",
        timeout_seconds: float = 60.0,
    ) -> AnalysisReport:
        _ = (target, language, timeout_seconds)
        raise raised_error

    _patch_worker_environment(
        monkeypatch,
        isolated_session_factory,
        _failing_run_analysis,
    )

    test_queue = get_coverage_queue(connection=fake_redis)

    def _enqueue_to_fake_redis(analysis_id: str, repo_url: str) -> object:
        return enqueue_coverage_analysis(analysis_id, repo_url, queue=test_queue)

    with _build_api_client(isolated_session_factory, _enqueue_to_fake_redis) as client:
        create_resp = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})
        assert create_resp.status_code == 202
        analysis_id = create_resp.json()["analysis_id"]

        worker = create_worker(connection=fake_redis, platform="win32")
        worker.work(burst=True)

        status_resp = client.get(f"/api/analyses/{analysis_id}/status")
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["status"] == "FAILED"
        assert expected_fragment in (status_body["error_message"] or "")

        detail_resp = client.get(f"/api/analyses/{analysis_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["status"] == "FAILED"
        assert isinstance(detail["execution_time_ms"], int)
        assert detail["execution_time_ms"] >= 0
        assert detail["summary"] is None
        assert detail["files"] == []


def test_enqueue_coverage_analysis_wraps_redis_connection_error(
    fake_redis: fakeredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`enqueue_coverage_analysis` zamienia `RedisError` na `QueueUnavailableError`."""
    broken_queue = Queue(name=COVERAGE_QUEUE_NAME, connection=fake_redis)

    def _broken_enqueue(*_args: object, **_kwargs: object) -> object:
        raise RedisConnectionError("Connection refused: localhost:6379")

    monkeypatch.setattr(broken_queue, "enqueue", _broken_enqueue)

    with pytest.raises(QueueUnavailableError, match="broker zadań jest niedostępny"):
        enqueue_coverage_analysis("test-analysis-id", VALID_REPO_URL, queue=broken_queue)


def test_post_analyses_returns_503_and_marks_record_failed_when_redis_unavailable(
    isolated_session_factory: sessionmaker[Session],
) -> None:
    """Niedostępność Redisa przy `POST /api/analyses` zwraca 503 i oznacza rekord jako `FAILED`."""

    def _unavailable_enqueuer(_analysis_id: str, _repo_url: str) -> object:
        raise QueueUnavailableError(
            "Nie udało się zlecić zadania do kolejki Redis — broker zadań jest niedostępny."
        )

    with _build_api_client(isolated_session_factory, _unavailable_enqueuer) as client:
        response = client.post("/api/analyses", json={"repo_url": VALID_REPO_URL})

        assert response.status_code == 503
        assert "broker zadań jest niedostępny" in response.json()["detail"]

        # Kontrola, że w bazie nie pozostał osierocony rekord w stanie PENDING.
        history_resp = client.get("/api/analyses")
        assert history_resp.status_code == 200
        history_body = history_resp.json()
        records = history_body["items"]
        assert history_body["total"] == 1
        assert len(records) == 1
        assert records[0]["status"] == AnalysisStatus.FAILED.value

        analysis_id = records[0]["analysis_id"]
        status_resp = client.get(f"/api/analyses/{analysis_id}/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "FAILED"
        assert "broker zadań jest niedostępny" in (status_resp.json()["error_message"] or "")
