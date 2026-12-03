"""Testy jednostkowe i integracyjne warstwy Docker Sandbox (100% offline).

Wszystkie testy mockują klienta Docker SDK oraz proces klonowania GitHub, dzięki czemu
działają natychmiastowo i deterministycznie bez uruchomionego demona Dockera ani dostępu
do sieci. Weryfikują:
- konfigurację `SandboxConfig.from_env()` oraz walidację parametrów wejściowych,
- parametry izolacji bezpieczeństwa (`network_mode="none"`, limity RAM/CPU/PIDs,
  `read_only=True`, `cap_drop=["ALL"]`, `no-new-privileges`, wolumen `:ro`),
- parsowanie czystego raportu JSON wyłącznie ze `stdout` kontenera,
- obsługę timeoutów, błędów wykonania (w tym OOMKill / kod 137) i uszkodzonego JSON-a,
- gwarantowane usunięcie kontenera (`remove(force=True)`) i podkatalogu w wolumenie,
- przełączanie trybu `EXECUTION_MODE=local|docker` w `backend/app/tasks.py`,
- niezmienniki utwardzenia w `sandbox/Dockerfile.sandbox` i `docker-compose.yml`.
"""

import dataclasses
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import requests
import yaml
from sqlalchemy.orm import Session, sessionmaker

import backend.app.sandbox as sandbox_module
import backend.app.tasks as tasks_module
from backend.app.database import create_db_engine, init_db
from backend.app.models import Analysis
from backend.app.sandbox import (
    DEFAULT_SANDBOX_CONTAINER_MOUNT_PATH,
    DEFAULT_SANDBOX_CPU_LIMIT,
    DEFAULT_SANDBOX_DEPS_TIMEOUT_SECONDS,
    DEFAULT_SANDBOX_IMAGE,
    DEFAULT_SANDBOX_MEM_LIMIT,
    DEFAULT_SANDBOX_PIDS_LIMIT,
    DEFAULT_SANDBOX_REPOS_VOLUME,
    DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    DependencyInstallError,
    DockerSandboxRunner,
    SandboxConfig,
    SandboxExecutionError,
    install_repo_dependencies,
)
from backend.app.tasks import (
    EXECUTION_MODE_DOCKER,
    EXECUTION_MODE_LOCAL,
    get_execution_mode,
    run_coverage_analysis,
)
from engine.base import AnalysisTimeoutError
from engine.github_loader import ClonedRepository, GitHubLoader
from engine.models import AnalysisReport, AnalysisStatus
from engine.python_analyzer import PythonCoverageAnalyzer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MINI_CALC_PATH = PROJECT_ROOT / "sample_repos" / "mini_calc"
SANDBOX_DOCKERFILE_PATH = PROJECT_ROOT / "sandbox" / "Dockerfile.sandbox"
BACKEND_DOCKERFILE_PATH = PROJECT_ROOT / "backend" / "Dockerfile"
DOCKER_COMPOSE_PATH = PROJECT_ROOT / "docker-compose.yml"

VALID_REPO_URL = "https://github.com/example-user/sample-python-project"
FAKE_COMMIT_HASH = "a1b2c3d4e5f6789012345678901234567890abcd"


class _FakeDockerNotFoundError(Exception):
    """Lekki odpowiednik `docker.errors.NotFound` do testów sprzątania kontenera."""

    status_code = 404


class _FakeContainer:
    """Mock pojedynczego efemerycznego kontenera zwracanego przez Docker SDK."""

    def __init__(
        self,
        *,
        exit_code: int = 0,
        stdout: bytes | str = b"",
        stderr: bytes | str = b"",
        wait_error: Exception | None = None,
        remove_error: Exception | None = None,
    ) -> None:
        self._exit_code = exit_code
        self._stdout = stdout
        self._stderr = stderr
        self._wait_error = wait_error
        self._remove_error = remove_error
        self.wait_timeouts: list[float] = []
        self.logs_calls: list[tuple[bool, bool]] = []
        self.remove_calls: list[bool] = []

    def wait(self, *, timeout: float) -> dict[str, int]:
        """Symuluje oczekiwanie na zakończenie kontenera z limitem czasu."""
        self.wait_timeouts.append(timeout)
        if self._wait_error is not None:
            raise self._wait_error
        return {"StatusCode": self._exit_code}

    def logs(self, *, stdout: bool = True, stderr: bool = True) -> bytes | str:
        """Zwraca osobne strumienie `stdout` i `stderr` kontenera."""
        self.logs_calls.append((stdout, stderr))
        if stdout and not stderr:
            return self._stdout
        if stderr and not stdout:
            return self._stderr
        raise AssertionError("Oczekiwano rozdzielonego odczytu stdout i stderr.")

    def remove(self, *, force: bool = False) -> None:
        """Rejestruje usunięcie kontenera w bloku `finally`."""
        self.remove_calls.append(force)
        if self._remove_error is not None:
            raise self._remove_error


class _FakeContainersManager:
    """Mock menedżera `client.containers` przechwytujący parametry uruchomienia."""

    def __init__(
        self,
        container: _FakeContainer | None = None,
        *,
        run_error: Exception | None = None,
    ) -> None:
        self._container = container
        self._run_error = run_error
        self.run_kwargs_history: list[dict[str, Any]] = []

    def run(self, **kwargs: Any) -> _FakeContainer:
        """Zapisuje wszystkie przekazane flagi bezpieczeństwa i zwraca mock kontenera."""
        self.run_kwargs_history.append(kwargs)
        if self._run_error is not None:
            raise self._run_error
        assert self._container is not None
        return self._container


class _FakeDockerClient:
    """Mock klienta Docker SDK śledzący zamknięcie zasobu (`close()`)."""

    def __init__(
        self,
        container: _FakeContainer | None = None,
        *,
        run_error: Exception | None = None,
    ) -> None:
        self.containers = _FakeContainersManager(container, run_error=run_error)
        self.closed = False

    def close(self) -> None:
        """Oznacza zamknięcie połączenia klienta Dockera."""
        self.closed = True


class _OfflineGitHubLoader(GitHubLoader):
    """Podklasa `GitHubLoader` tworząca lokalny plik zamiast wywoływać zewnętrzny `git`."""

    def __init__(self, *, commit_hash: str = FAKE_COMMIT_HASH) -> None:
        super().__init__(timeout_seconds=30.0)
        self._commit_hash = commit_hash
        self.observed_destinations: list[Path] = []

    def clone_to(self, repo_url: str, destination: Path) -> ClonedRepository:
        """Tworzy przykładowy plik repozytorium w docelowym podkatalogu wolumenu."""
        canonical_url = self.validate_url(repo_url)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "sample.py").write_text("VALUE = 42\n", encoding="utf-8")
        self.observed_destinations.append(destination)
        return ClonedRepository(
            path=destination,
            repo_url=canonical_url,
            commit_hash=self._commit_hash,
        )


def _generate_mini_calc_report() -> AnalysisReport:
    """Generuje prawdziwy obiekt `AnalysisReport` na lokalnym projekcie `mini_calc`."""
    return PythonCoverageAnalyzer(timeout_seconds=30.0).analyze(MINI_CALC_PATH)


@pytest.fixture
def isolated_session_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """Tworzy izolowaną tymczasową bazę SQLite dla pojedynczego testu."""
    db_file = tmp_path / "test_sandbox_tasks.db"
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


def test_sandbox_config_from_env_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`SandboxConfig.from_env()` wczytuje wartości domyślne, nadpisania oraz waliduje błędy."""
    env_vars = (
        "SANDBOX_IMAGE",
        "SANDBOX_REPOS_VOLUME",
        "SANDBOX_SHARED_DIR",
        "SANDBOX_CONTAINER_MOUNT_PATH",
        "SANDBOX_TIMEOUT_SECONDS",
        "SANDBOX_DEPS_TIMEOUT_SECONDS",
        "SANDBOX_MEM_LIMIT",
        "SANDBOX_CPU_LIMIT",
        "SANDBOX_PIDS_LIMIT",
        "SANDBOX_TMPFS_SIZE",
    )
    for var in env_vars:
        monkeypatch.delenv(var, raising=False)

    default_cfg = SandboxConfig.from_env()
    assert default_cfg.image == DEFAULT_SANDBOX_IMAGE
    assert default_cfg.repos_volume == DEFAULT_SANDBOX_REPOS_VOLUME
    assert default_cfg.container_mount_path == DEFAULT_SANDBOX_CONTAINER_MOUNT_PATH
    assert default_cfg.timeout_seconds == DEFAULT_SANDBOX_TIMEOUT_SECONDS
    assert default_cfg.deps_timeout_seconds == DEFAULT_SANDBOX_DEPS_TIMEOUT_SECONDS
    assert default_cfg.mem_limit == DEFAULT_SANDBOX_MEM_LIMIT
    assert default_cfg.cpu_limit == DEFAULT_SANDBOX_CPU_LIMIT
    assert default_cfg.pids_limit == DEFAULT_SANDBOX_PIDS_LIMIT

    monkeypatch.setenv("SANDBOX_IMAGE", "custom-sandbox:1.0")
    monkeypatch.setenv("SANDBOX_REPOS_VOLUME", "my_shared_vol")
    monkeypatch.setenv("SANDBOX_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("SANDBOX_DEPS_TIMEOUT_SECONDS", "150")
    monkeypatch.setenv("SANDBOX_MEM_LIMIT", "256m")
    monkeypatch.setenv("SANDBOX_CPU_LIMIT", "0.5")
    monkeypatch.setenv("SANDBOX_PIDS_LIMIT", "32")

    custom_cfg = SandboxConfig.from_env()
    assert custom_cfg.image == "custom-sandbox:1.0"
    assert custom_cfg.repos_volume == "my_shared_vol"
    assert custom_cfg.timeout_seconds == 45.0
    assert custom_cfg.deps_timeout_seconds == 150.0
    assert custom_cfg.mem_limit == "256m"
    assert custom_cfg.cpu_limit == 0.5
    assert custom_cfg.pids_limit == 32

    # Odrzucenie niepoprawnych wartości liczbowych (niedodatnie limity zasobów).
    monkeypatch.setenv("SANDBOX_PIDS_LIMIT", "0")
    with pytest.raises(ValueError, match="SANDBOX_PIDS_LIMIT"):
        SandboxConfig.from_env()

    monkeypatch.setenv("SANDBOX_PIDS_LIMIT", "64")
    monkeypatch.setenv("SANDBOX_CPU_LIMIT", "-1")
    with pytest.raises(ValueError, match="SANDBOX_CPU_LIMIT"):
        SandboxConfig.from_env()


def test_build_container_kwargs_enforces_security_isolation_flags(tmp_path: Path) -> None:
    """Weryfikuje komplet flag izolacji: `--network none`, `:ro`, RAM, CPU, PIDs, read_only."""
    config = SandboxConfig(
        image="coverage-sandbox:latest",
        repos_volume="coverage_shared_repos",
        shared_dir=tmp_path / "shared_repos",
        container_mount_path="/workspace",
        timeout_seconds=60.0,
        mem_limit="512m",
        cpu_limit=1.0,
        pids_limit=64,
        tmpfs_size="64m",
    )
    runner = DockerSandboxRunner(config=config)

    kwargs = runner.build_container_kwargs("coverage_analyzer_abc/repo", language="python")

    assert kwargs["image"] == "coverage-sandbox:latest"
    assert kwargs["command"] == [
        "/workspace/coverage_analyzer_abc/repo",
        "--language",
        "python",
        "--timeout",
        "60",
    ]
    assert kwargs["detach"] is True
    assert kwargs["network_mode"] == "none"
    assert kwargs["mem_limit"] == "512m"
    assert kwargs["memswap_limit"] == "512m"
    assert kwargs["nano_cpus"] == 1_000_000_000
    assert kwargs["pids_limit"] == 64
    assert kwargs["read_only"] is True
    assert kwargs["cap_drop"] == ["ALL"]
    assert kwargs["security_opt"] == ["no-new-privileges:true"]
    assert kwargs["tmpfs"] == {"/tmp": "rw,noexec,nosuid,size=64m"}
    assert kwargs["volumes"] == {
        "coverage_shared_repos": {
            "bind": "/workspace",
            "mode": "ro",
        }
    }
    assert kwargs["environment"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert kwargs["environment"]["PYTHONPATH"] == (
        "/workspace/coverage_analyzer_abc/repo:/workspace/coverage_analyzer_abc/repo/.deps:/app"
    )
    assert kwargs["environment"]["TMPDIR"] == "/tmp"
    assert kwargs["environment"]["HOME"] == "/tmp"

    # Gdy repozytorium zawiera `src/`, trafia on przed `.deps`, a `/app` zawsze na koniec
    # (bez hardkodowania nazw podprojektów typu `backend`).
    src_repo_dir = config.shared_dir / "coverage_analyzer_src" / "repo" / "src"
    src_repo_dir.mkdir(parents=True)
    (config.shared_dir / "coverage_analyzer_src" / "repo" / "backend").mkdir(parents=True)
    src_kwargs = runner.build_container_kwargs("coverage_analyzer_src/repo", language="python")
    assert src_kwargs["environment"]["PYTHONPATH"] == (
        "/workspace/coverage_analyzer_src/repo:"
        "/workspace/coverage_analyzer_src/repo/src:"
        "/workspace/coverage_analyzer_src/repo/.deps:"
        "/app"
    )

    # Odrzucenie ścieżki próbującej wyjść poza zamontowany wolumen (path traversal).
    with pytest.raises(ValueError, match="Niepoprawna względna ścieżka"):
        runner.build_container_kwargs("../etc/passwd")


def test_docker_sandbox_runner_parses_json_stdout_and_cleans_up(tmp_path: Path) -> None:
    """Parsuje czysty JSON ze `stdout`, ignoruje `stderr`, usuwa kontener i katalog w wolumenie."""
    shared_dir = tmp_path / "shared_repos"
    real_report = _generate_mini_calc_report()
    fake_container = _FakeContainer(
        exit_code=0,
        stdout=real_report.to_json().encode("utf-8"),
        # Nieszkodliwy komunikat na stderr nie może psuć parsowania JSON ze stdout.
        stderr=b"DeprecationWarning: sample diagnostic line\n",
    )
    fake_client = _FakeDockerClient(fake_container)
    fake_loader = _OfflineGitHubLoader(commit_hash=FAKE_COMMIT_HASH)

    config = SandboxConfig(shared_dir=shared_dir, timeout_seconds=45.0)
    runner = DockerSandboxRunner(
        config=config,
        docker_client_factory=lambda: fake_client,
        github_loader=fake_loader,
    )

    result = runner.run_repo_analysis(VALID_REPO_URL)

    # Kontrola wyniku i nadpisania metadanych z GitHubLoader.
    assert result.repo_url == VALID_REPO_URL
    assert result.commit_hash == FAKE_COMMIT_HASH
    assert result.status is AnalysisStatus.COMPLETED
    assert result.summary == real_report.summary
    assert result.files == real_report.files

    # Kontrola wywołania Dockera, osobnego odczytu logów oraz sprzątania `--rm`.
    assert len(fake_client.containers.run_kwargs_history) == 1
    run_kwargs = fake_client.containers.run_kwargs_history[0]
    assert run_kwargs["network_mode"] == "none"
    assert run_kwargs["volumes"][config.repos_volume]["mode"] == "ro"
    assert run_kwargs["command"][0].startswith("/workspace/coverage_analyzer_")
    assert run_kwargs["command"][0].endswith("/repo")

    assert fake_container.wait_timeouts == [45.0]
    assert fake_container.logs_calls == [(True, False), (False, True)]
    assert fake_container.remove_calls == [True]
    assert fake_client.closed is True

    # Tymczasowy podkatalog repozytorium w wolumenie musi być usunięty w bloku finally.
    assert len(fake_loader.observed_destinations) == 1
    assert not fake_loader.observed_destinations[0].parent.exists()
    assert list(shared_dir.iterdir()) == []


@pytest.mark.parametrize(
    "timeout_exc",
    [
        TimeoutError("timed out"),
        requests.exceptions.ReadTimeout("HTTPConnectionPool: Read timed out."),
    ],
)
def test_docker_sandbox_runner_handles_timeout_removes_container_and_cleans_volume(
    tmp_path: Path,
    timeout_exc: Exception,
) -> None:
    """Przekroczenie twardego timeoutu zgłasza `AnalysisTimeoutError` i zawsze sprząta zasoby."""
    shared_dir = tmp_path / "shared_repos"
    fake_container = _FakeContainer(wait_error=timeout_exc)
    fake_client = _FakeDockerClient(fake_container)
    fake_loader = _OfflineGitHubLoader()

    runner = DockerSandboxRunner(
        config=SandboxConfig(shared_dir=shared_dir, timeout_seconds=15.0),
        docker_client_factory=lambda: fake_client,
        github_loader=fake_loader,
    )

    with pytest.raises(AnalysisTimeoutError, match=r"Przekroczono limit czasu analizy w sandboxie \(15 s\)"):
        runner.run_repo_analysis(VALID_REPO_URL)

    # Kontener został przymusowo zatrzymany i usunięty, a wolumen posprzątany.
    assert fake_container.remove_calls == [True]
    assert fake_client.closed is True
    assert list(shared_dir.iterdir()) == []


@pytest.mark.parametrize(
    ("exit_code", "stderr_bytes", "expected_exc", "expected_fragment"),
    [
        (
            1,
            "Błąd analizy: Nie znaleziono żadnych testów jednostkowych w katalogu.".encode("utf-8"),
            SandboxExecutionError,
            "Nie znaleziono żadnych testów jednostkowych",
        ),
        (
            1,
            "Błąd analizy: Przekroczono limit czasu analizy (60.0 s).".encode("utf-8"),
            AnalysisTimeoutError,
            "Przekroczono limit czasu analizy",
        ),
        (
            137,
            b"",
            SandboxExecutionError,
            r"Przekroczono limit pamięci sandboxa \(512m\)",
        ),
    ],
)
def test_docker_sandbox_runner_handles_nonzero_exit_and_oom_kill(
    tmp_path: Path,
    exit_code: int,
    stderr_bytes: bytes,
    expected_exc: type[Exception],
    expected_fragment: str,
) -> None:
    """Błędy wykonania oraz OOMKill (137) mapują się na domenowe wyjątki i sprzątają wolumen."""
    shared_dir = tmp_path / "shared_repos"
    fake_container = _FakeContainer(
        exit_code=exit_code,
        stdout=b"",
        stderr=stderr_bytes,
        # Sprawdzamy również odporność na 404 NotFound podczas cleanupu.
        remove_error=_FakeDockerNotFoundError("already removed"),
    )
    fake_client = _FakeDockerClient(fake_container)
    fake_loader = _OfflineGitHubLoader()

    runner = DockerSandboxRunner(
        config=SandboxConfig(shared_dir=shared_dir, mem_limit="512m"),
        docker_client_factory=lambda: fake_client,
        github_loader=fake_loader,
    )

    with pytest.raises(expected_exc, match=expected_fragment):
        runner.run_repo_analysis(VALID_REPO_URL)

    assert fake_container.remove_calls == [True]
    assert fake_client.closed is True
    assert list(shared_dir.iterdir()) == []


@pytest.mark.parametrize("bad_stdout", [b"", b"not-json-output", b'{"partial": true}'])
def test_docker_sandbox_runner_rejects_invalid_or_empty_stdout_json(
    tmp_path: Path,
    bad_stdout: bytes,
) -> None:
    """Puste lub uszkodzone `stdout` sandboxa zgłasza `SandboxExecutionError`."""
    shared_dir = tmp_path / "shared_repos"
    fake_container = _FakeContainer(exit_code=0, stdout=bad_stdout, stderr=b"")
    fake_client = _FakeDockerClient(fake_container)
    fake_loader = _OfflineGitHubLoader()

    runner = DockerSandboxRunner(
        config=SandboxConfig(shared_dir=shared_dir),
        docker_client_factory=lambda: fake_client,
        github_loader=fake_loader,
    )

    with pytest.raises(SandboxExecutionError, match="niepoprawny raport JSON"):
        runner.run_repo_analysis(VALID_REPO_URL)

    assert fake_container.remove_calls == [True]
    assert list(shared_dir.iterdir()) == []


def test_docker_sandbox_runner_wraps_docker_daemon_unavailable_and_cleans_volume(
    tmp_path: Path,
) -> None:
    """Niedostępność demona Dockera zgłasza `SandboxExecutionError` i sprząta sklonowany katalog."""
    shared_dir = tmp_path / "shared_repos"
    fake_loader = _OfflineGitHubLoader()

    def _broken_docker_factory() -> Any:
        raise ConnectionError("Cannot connect to the Docker daemon")

    runner = DockerSandboxRunner(
        config=SandboxConfig(shared_dir=shared_dir),
        docker_client_factory=_broken_docker_factory,
        github_loader=fake_loader,
    )

    with pytest.raises(SandboxExecutionError, match="Nie udało się połączyć z demonem Dockera"):
        runner.run_repo_analysis(VALID_REPO_URL)

    assert list(shared_dir.iterdir()) == []


def test_execution_mode_switching_and_worker_task_integration(
    isolated_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Weryfikuje `EXECUTION_MODE=local|docker|invalid` oraz zapis wyniku w SQLite."""
    monkeypatch.delenv("EXECUTION_MODE", raising=False)
    assert get_execution_mode() == EXECUTION_MODE_LOCAL

    monkeypatch.setenv("EXECUTION_MODE", "LOCAL")
    assert get_execution_mode() == EXECUTION_MODE_LOCAL

    monkeypatch.setenv("EXECUTION_MODE", "docker")
    assert get_execution_mode() == EXECUTION_MODE_DOCKER

    # 1. Tryb `docker` w run_coverage_analysis wywołuje sandbox i zapisuje COMPLETED w SQLite.
    report = dataclasses.replace(
        _generate_mini_calc_report(),
        repo_url=VALID_REPO_URL,
        commit_hash=FAKE_COMMIT_HASH,
    )
    sandbox_calls: list[tuple[str, str, float | None]] = []

    def _fake_sandbox_call(
        repo_url: str,
        *,
        language: str = "python",
        timeout_seconds: float | None = None,
    ) -> AnalysisReport:
        sandbox_calls.append((repo_url, language, timeout_seconds))
        return report

    monkeypatch.setattr(tasks_module, "run_analysis_in_sandbox", _fake_sandbox_call)

    with isolated_session_factory() as session:
        record = Analysis(id="docker-mode-ok", repo_url=VALID_REPO_URL)
        session.add(record)
        session.commit()

    run_coverage_analysis(
        "docker-mode-ok",
        VALID_REPO_URL,
        session_factory=isolated_session_factory,
    )

    assert sandbox_calls == [(VALID_REPO_URL, "python", 60.0)]
    with isolated_session_factory() as session:
        stored = session.get(Analysis, "docker-mode-ok")
        assert stored is not None
        assert stored.status == AnalysisStatus.COMPLETED.value
        assert stored.commit_hash == FAKE_COMMIT_HASH
        assert stored.coverage_percent == report.summary.coverage_percent
        assert stored.report_json is not None

    # 2. Niepoprawna wartość EXECUTION_MODE jest natychmiast odrzucana i zapisuje FAILED.
    monkeypatch.setenv("EXECUTION_MODE", "kubernetes")
    with pytest.raises(ValueError, match="Nieobsługiwany tryb wykonania EXECUTION_MODE"):
        get_execution_mode()

    with isolated_session_factory() as session:
        bad_record = Analysis(id="docker-mode-bad", repo_url=VALID_REPO_URL)
        session.add(bad_record)
        session.commit()

    run_coverage_analysis(
        "docker-mode-bad",
        VALID_REPO_URL,
        session_factory=isolated_session_factory,
    )

    with isolated_session_factory() as session:
        failed = session.get(Analysis, "docker-mode-bad")
        assert failed is not None
        assert failed.status == AnalysisStatus.FAILED.value
        assert "Nieobsługiwany tryb wykonania EXECUTION_MODE" in (failed.error_message or "")


def test_dockerfiles_and_compose_security_invariants() -> None:
    """Weryfikuje statyczne niezmienniki utwardzenia `Dockerfile.sandbox` i `docker-compose.yml`."""
    sandbox_dockerfile = SANDBOX_DOCKERFILE_PATH.read_text(encoding="utf-8")
    sandbox_instructions = "\n".join(
        line
        for line in sandbox_dockerfile.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    backend_dockerfile = BACKEND_DOCKERFILE_PATH.read_text(encoding="utf-8")

    # Sandbox: użytkownik non-root, wyłącznie engine + pytest, bez narzędzi coverage i git.
    assert "USER sandbox" in sandbox_instructions
    assert 'ENTRYPOINT ["python", "-m", "engine.cli"]' in sandbox_instructions
    assert "COPY engine /app/engine" in sandbox_instructions
    assert "COPY backend" not in sandbox_instructions
    assert "apt-get" not in sandbox_instructions
    assert "pytest-cov" not in sandbox_instructions
    assert "coverage" not in sandbox_instructions

    # Backend/Worker Dockerfile: zawiera git, backend i engine.
    assert "git" in backend_dockerfile
    assert "COPY engine /app/engine" in backend_dockerfile
    assert "COPY backend /app/backend" in backend_dockerfile

    # docker-compose.yml: struktura wszystkich 5 usług systemu oraz wolumenów współdzielonych.
    compose_data = yaml.safe_load(DOCKER_COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose_data["services"]
    assert set(services.keys()) == {"redis", "coverage-sandbox", "backend", "worker", "frontend"}

    assert services["coverage-sandbox"]["image"] == "coverage-sandbox:latest"
    assert services["coverage-sandbox"]["restart"] == "no"
    assert services["coverage-sandbox"]["entrypoint"] == [
        "python",
        "-c",
        "print('coverage-sandbox ready')",
    ]

    assert "8000:8000" in services["backend"]["ports"]
    assert "ports" not in services["redis"]

    worker_cfg = services["worker"]
    assert worker_cfg["environment"]["EXECUTION_MODE"] == "docker"
    assert worker_cfg["environment"]["SANDBOX_REPOS_VOLUME"] == "coverage_shared_repos"
    assert worker_cfg["environment"]["SANDBOX_DEPS_TIMEOUT_SECONDS"] == "120"
    assert worker_cfg["depends_on"]["coverage-sandbox"]["condition"] == "service_completed_successfully"
    assert "/var/run/docker.sock:/var/run/docker.sock" in worker_cfg["volumes"]
    assert "shared_repos:/shared_repos" in worker_cfg["volumes"]
    assert compose_data["volumes"]["shared_repos"]["name"] == "coverage_shared_repos"


def test_install_repo_dependencies_requirements_and_manifest_priority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Instaluje zależności z `requirements.txt` (priorytetowo nad `pyproject.toml`) lub pomija brak manifestu."""
    recorded_calls: list[tuple[list[str], float]] = []

    def _fake_subprocess_run(
        command: list[str],
        *,
        timeout: float,
        **_kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        recorded_calls.append((command, timeout))
        return subprocess.CompletedProcess(command, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_module.subprocess, "run", _fake_subprocess_run)

    # 1. Brak manifestów -> brak wywołania `pip`.
    empty_repo = tmp_path / "plain_repo"
    empty_repo.mkdir()
    assert install_repo_dependencies(empty_repo) is None
    assert recorded_calls == []

    # 2. Obecność obu plików -> priorytet dla `requirements.txt`.
    req_repo = tmp_path / "req_repo"
    req_repo.mkdir()
    (req_repo / "requirements.txt").write_text("requests==2.32.0\n", encoding="utf-8")
    (req_repo / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")

    deps_path = install_repo_dependencies(req_repo, timeout_seconds=120.0)

    assert deps_path == req_repo / ".deps"
    assert len(recorded_calls) == 1
    cmd, used_timeout = recorded_calls[0]
    assert used_timeout == 120.0
    assert cmd == [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "--target",
        str(req_repo / ".deps"),
        "-r",
        str(req_repo / "requirements.txt"),
    ]

    # 3. `requirements.txt` w katalogu głównym i bezpośrednich podkatalogach instalowane razem.
    multi_repo = tmp_path / "multi_req_repo"
    (multi_repo / "api_service").mkdir(parents=True)
    (multi_repo / "worker_service").mkdir(parents=True)
    (multi_repo / "tests").mkdir(parents=True)
    (multi_repo / "requirements.txt").write_text("pydantic>=2.0\n", encoding="utf-8")
    (multi_repo / "api_service" / "requirements.txt").write_text("fastapi>=0.115\n", encoding="utf-8")
    (multi_repo / "worker_service" / "requirements.txt").write_text("redis>=5.0\n", encoding="utf-8")
    # Katalog testowy musi zostać zignorowany przy wyszukiwaniu manifestów.
    (multi_repo / "tests" / "requirements.txt").write_text("ignored-pkg\n", encoding="utf-8")

    recorded_calls.clear()
    multi_deps = install_repo_dependencies(multi_repo, timeout_seconds=120.0)

    assert multi_deps == multi_repo / ".deps"
    assert len(recorded_calls) == 1
    multi_cmd, _ = recorded_calls[0]
    assert multi_cmd == [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "--target",
        str(multi_repo / ".deps"),
        "-r",
        str(multi_repo / "requirements.txt"),
        "-r",
        str(multi_repo / "api_service" / "requirements.txt"),
        "-r",
        str(multi_repo / "worker_service" / "requirements.txt"),
    ]


def test_install_repo_dependencies_pyproject_prunes_shadowed_project_and_dist_info(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Po instalacji z `pyproject.toml` usuwa kopię badanego projektu i jej `*.dist-info` z `.deps/`."""
    repo_dir = tmp_path / "src_layout_repo"
    (repo_dir / "src" / "demo_pkg").mkdir(parents=True)
    (repo_dir / "src" / "demo_pkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo_dir / "standalone_mod.py").write_text("FLAG = True\n", encoding="utf-8")
    (repo_dir / "pyproject.toml").write_text(
        '[project]\nname = "demo-app"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )

    recorded_commands: list[list[str]] = []

    def _fake_pip_install(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded_commands.append(command)
        deps_dir = repo_dir / ".deps"
        # Symulacja skopiowania samego projektu przez `pip install --target .deps <repo>`.
        (deps_dir / "demo_pkg").mkdir(parents=True, exist_ok=True)
        (deps_dir / "demo_pkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
        (deps_dir / "standalone_mod.py").write_text("FLAG = True\n", encoding="utf-8")
        own_dist_info = deps_dir / "demo_app-0.1.0.dist-info"
        own_dist_info.mkdir(parents=True, exist_ok=True)
        (own_dist_info / "top_level.txt").write_text("demo_pkg\nstandalone_mod\n", encoding="utf-8")

        # Symulacja zewnętrznej zależności, która musi pozostać w `.deps/`.
        (deps_dir / "external_lib").mkdir(parents=True, exist_ok=True)
        (deps_dir / "external_lib" / "__init__.py").write_text("OK = True\n", encoding="utf-8")
        ext_dist_info = deps_dir / "external_lib-2.3.0.dist-info"
        ext_dist_info.mkdir(parents=True, exist_ok=True)
        (ext_dist_info / "top_level.txt").write_text("external_lib\n", encoding="utf-8")

        return subprocess.CompletedProcess(command, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_module.subprocess, "run", _fake_pip_install)

    deps_dir = install_repo_dependencies(repo_dir, timeout_seconds=90.0)

    assert deps_dir == repo_dir / ".deps"
    assert recorded_commands == [
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-cache-dir",
            "--disable-pip-version-check",
            "--target",
            str(repo_dir / ".deps"),
            str(repo_dir),
        ]
    ]
    # Kopie samego projektu i jego `*.dist-info` zostały usunięte z `.deps/`.
    assert not (deps_dir / "demo_pkg").exists()
    assert not (deps_dir / "standalone_mod.py").exists()
    assert not (deps_dir / "demo_app-0.1.0.dist-info").exists()
    # Zewnętrzna biblioteka i jej metadane pozostały nienaruszone.
    assert (deps_dir / "external_lib" / "__init__.py").is_file()
    assert (deps_dir / "external_lib-2.3.0.dist-info").is_dir()


def test_install_repo_dependencies_reports_pip_errors_and_timeouts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Niepowodzenie `pip` oraz timeout zgłaszają domenowy wyjątek `DependencyInstallError`."""
    repo_dir = tmp_path / "broken_deps_repo"
    repo_dir.mkdir()
    (repo_dir / "requirements.txt").write_text("nieistniejaca-paczka-xyz==9.9.9\n", encoding="utf-8")

    def _failing_pip(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command,
            returncode=1,
            stdout="",
            stderr=(
                "Collecting nieistniejaca-paczka-xyz==9.9.9\n"
                "ERROR: Could not find a version that satisfies the requirement nieistniejaca-paczka-xyz==9.9.9\n"
            ),
        )

    monkeypatch.setattr(sandbox_module.subprocess, "run", _failing_pip)
    with pytest.raises(DependencyInstallError, match="Could not find a version"):
        install_repo_dependencies(repo_dir)

    def _timeout_pip(command: list[str], *, timeout: float, **_kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=command, timeout=timeout)

    monkeypatch.setattr(sandbox_module.subprocess, "run", _timeout_pip)
    with pytest.raises(DependencyInstallError, match=r"Przekroczono limit czasu instalacji zależności.*120 s"):
        install_repo_dependencies(repo_dir, timeout_seconds=120.0)


def test_dependency_install_failure_aborts_sandbox_cleans_volume_and_marks_task_failed(
    tmp_path: Path,
    isolated_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Błąd instalacji zależności nie uruchamia kontenera, sprząta wolumen i ustawia `FAILED` w SQLite."""
    shared_dir = tmp_path / "shared_repos"
    fake_container = _FakeContainer(exit_code=0, stdout=b"{}")
    fake_client = _FakeDockerClient(fake_container)
    fake_loader = _OfflineGitHubLoader()

    def _broken_installer(_repo_dir: Path) -> Path | None:
        raise DependencyInstallError(
            "Nie udało się zainstalować zależności repozytorium (requirements.txt): "
            "ERROR: Failed building wheel for heavy-c-ext"
        )

    runner = DockerSandboxRunner(
        config=SandboxConfig(shared_dir=shared_dir),
        docker_client_factory=lambda: fake_client,
        github_loader=fake_loader,
        dependency_installer=_broken_installer,
    )

    monkeypatch.setenv("EXECUTION_MODE", "docker")
    monkeypatch.setattr(
        tasks_module,
        "run_analysis_in_sandbox",
        lambda repo_url, *, language="python", timeout_seconds=None: runner.run_repo_analysis(
            repo_url, language=language
        ),
    )

    with isolated_session_factory() as session:
        session.add(Analysis(id="deps-fail-job", repo_url=VALID_REPO_URL))
        session.commit()

    run_coverage_analysis(
        "deps-fail-job",
        VALID_REPO_URL,
        session_factory=isolated_session_factory,
    )

    # Kontener sandboxa nie został nawet uruchomiony, a wolumen został posprzątany.
    assert fake_client.containers.run_kwargs_history == []
    assert list(shared_dir.iterdir()) == []

    # Zadanie w SQLite zostało oznaczone jako FAILED z czytelnym komunikatem.
    with isolated_session_factory() as session:
        record = session.get(Analysis, "deps-fail-job")
        assert record is not None
        assert record.status == AnalysisStatus.FAILED.value
        assert "Failed building wheel for heavy-c-ext" in (record.error_message or "")
