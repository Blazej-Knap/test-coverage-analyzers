"""Izolowane uruchamianie analizy pokrycia kodu w efemerycznym kontenerze Docker.

Moduł orkiestruje warstwę sandboxa z poziomu procesu `worker`:
- odczyt i walidację konfiguracji zasobów oraz wolumenów (`SandboxConfig`),
- klonowanie repozytorium do współdzielonego nazwanego wolumenu (`shared_repos`)
  z gwarantowanym sprzątaniem w bloku `finally` (zgodnym z Windows WSL2),
- opcjonalną instalację zależności repozytorium (`requirements.txt` lub `pyproject.toml`)
  do izolowanego katalogu `<repo>/.deps` po stronie workera przed startem sandboxa
  (wraz z usunięciem kopii samego projektu po instalacji z `pyproject.toml`),
- uruchomienie jednorazowego kontenera `coverage-sandbox` przez Docker SDK z twardymi
  flagami bezpieczeństwa (`network_mode="none"`, `:ro`, limity RAM/CPU/PIDs,
  `read_only=True`, `cap_drop=["ALL"]`, `no-new-privileges`, twardy timeout)
  i zmienną `PYTHONPATH` udostępniającą kod projektu oraz `.deps`,
- rozdzielony odczyt `stdout`/`stderr`, walidację i deserializację raportu JSON
  do obiektu `AnalysisReport` oraz gwarantowane usunięcie kontenera (`force=True`).
"""

import dataclasses
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from engine.base import AnalysisTimeoutError, CoverageAnalysisError
from engine.github_loader import GitHubLoader
from engine.models import AnalysisReport
from engine.python_analyzer import DEPS_DIR_NAME, IGNORED_DIRS, TEST_DIRS

DEFAULT_SANDBOX_IMAGE = "coverage-sandbox:latest"
DEFAULT_SANDBOX_REPOS_VOLUME = "coverage_shared_repos"
DEFAULT_SANDBOX_SHARED_DIR = "/shared_repos"
DEFAULT_SANDBOX_CONTAINER_MOUNT_PATH = "/workspace"
DEFAULT_SANDBOX_TIMEOUT_SECONDS = 60.0
DEFAULT_SANDBOX_DEPS_TIMEOUT_SECONDS = 120.0
DEFAULT_SANDBOX_MEM_LIMIT = "512m"
DEFAULT_SANDBOX_CPU_LIMIT = 1.0
DEFAULT_SANDBOX_PIDS_LIMIT = 64
DEFAULT_SANDBOX_TMPFS_SIZE = "64m"

_NANO_CPUS_PER_CORE = 1_000_000_000
_EXIT_SIGKILL_OOM = 137
_CLI_ERROR_PREFIXES = ("Błąd analizy:", "Błąd wejścia:")
_SANDBOX_APP_PATH = "/app"
_DIST_NAME_NORMALIZE_RE = re.compile(r"[-_.]+")

DockerClientFactory = Callable[[], Any]
DependencyInstaller = Callable[[Path], Path | None]


class SandboxExecutionError(CoverageAnalysisError):
    """Wyjątek domenowy zgłaszany przy błędzie wykonania lub komunikacji z sandboxem."""


class DependencyInstallError(CoverageAnalysisError):
    """Wyjątek domenowy zgłaszany przy niepowodzeniu instalacji zależności repozytorium."""


def _parse_positive_float_env(name: str, default: float) -> float:
    """Odczytuje dodatnią liczbę zmiennoprzecinkową ze zmiennej środowiskowej."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"Zmienna {name} musi być poprawną liczbą (otrzymano: '{raw}').") from error
    if value <= 0:
        raise ValueError(f"Zmienna {name} musi być liczbą dodatnią (otrzymano: {value}).")
    return value


def _parse_positive_int_env(name: str, default: int) -> int:
    """Odczytuje dodatnią liczbę całkowitą ze zmiennej środowiskowej."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(
            f"Zmienna {name} musi być poprawną liczbą całkowitą (otrzymano: '{raw}')."
        ) from error
    if value <= 0:
        raise ValueError(f"Zmienna {name} musi być liczbą całkowitą dodatnią (otrzymano: {value}).")
    return value


def _parse_nonempty_env(name: str, default: str) -> str:
    """Odczytuje niepusty ciąg znaków ze zmiennej środowiskowej lub zwraca wartość domyślną."""
    raw = os.getenv(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"Zmienna środowiskowa {name} nie może być pusta.")
    return cleaned


@dataclass(frozen=True)
class SandboxConfig:
    """Niemutowalna konfiguracja parametrów bezpieczeństwa i wolumenów sandboxa."""

    image: str = DEFAULT_SANDBOX_IMAGE
    repos_volume: str = DEFAULT_SANDBOX_REPOS_VOLUME
    shared_dir: Path = Path(DEFAULT_SANDBOX_SHARED_DIR)
    container_mount_path: str = DEFAULT_SANDBOX_CONTAINER_MOUNT_PATH
    timeout_seconds: float = DEFAULT_SANDBOX_TIMEOUT_SECONDS
    deps_timeout_seconds: float = DEFAULT_SANDBOX_DEPS_TIMEOUT_SECONDS
    mem_limit: str = DEFAULT_SANDBOX_MEM_LIMIT
    cpu_limit: float = DEFAULT_SANDBOX_CPU_LIMIT
    pids_limit: int = DEFAULT_SANDBOX_PIDS_LIMIT
    tmpfs_size: str = DEFAULT_SANDBOX_TMPFS_SIZE

    def __post_init__(self) -> None:
        """Waliduje spójność parametrów zasobów i ścieżek sandboxa przy tworzeniu obiektu."""
        if not self.image.strip():
            raise ValueError("Nazwa obrazu sandboxa (image) nie może być pusta.")
        if not self.repos_volume.strip():
            raise ValueError("Nazwa współdzielonego wolumenu (repos_volume) nie może być pusta.")
        if not self.container_mount_path.startswith("/"):
            raise ValueError("Ścieżka montowania w kontenerze musi być ścieżką bezwzględną POSIX.")
        if self.timeout_seconds <= 0:
            raise ValueError("Limit czasu sandboxa (timeout_seconds) musi być dodatni.")
        if self.deps_timeout_seconds <= 0:
            raise ValueError(
                "Limit czasu instalacji zależności (deps_timeout_seconds) musi być dodatni."
            )
        if not self.mem_limit.strip():
            raise ValueError("Limit pamięci sandboxa (mem_limit) nie może być pusty.")
        if self.cpu_limit <= 0:
            raise ValueError("Limit CPU sandboxa (cpu_limit) musi być dodatni.")
        if self.pids_limit <= 0:
            raise ValueError("Limit procesów sandboxa (pids_limit) musi być dodatni.")
        if not self.tmpfs_size.strip():
            raise ValueError("Rozmiar tmpfs sandboxa (tmpfs_size) nie może być pusty.")

    @classmethod
    def from_env(cls, *, timeout_override: float | None = None) -> "SandboxConfig":
        """Tworzy konfigurację sandboxa na podstawie zmiennych środowiskowych `SANDBOX_*`."""
        timeout_seconds = (
            timeout_override
            if timeout_override is not None
            else _parse_positive_float_env(
                "SANDBOX_TIMEOUT_SECONDS", DEFAULT_SANDBOX_TIMEOUT_SECONDS
            )
        )
        return cls(
            image=_parse_nonempty_env("SANDBOX_IMAGE", DEFAULT_SANDBOX_IMAGE),
            repos_volume=_parse_nonempty_env(
                "SANDBOX_REPOS_VOLUME", DEFAULT_SANDBOX_REPOS_VOLUME
            ),
            shared_dir=Path(
                _parse_nonempty_env("SANDBOX_SHARED_DIR", DEFAULT_SANDBOX_SHARED_DIR)
            ),
            container_mount_path=_parse_nonempty_env(
                "SANDBOX_CONTAINER_MOUNT_PATH", DEFAULT_SANDBOX_CONTAINER_MOUNT_PATH
            ),
            timeout_seconds=timeout_seconds,
            deps_timeout_seconds=_parse_positive_float_env(
                "SANDBOX_DEPS_TIMEOUT_SECONDS", DEFAULT_SANDBOX_DEPS_TIMEOUT_SECONDS
            ),
            mem_limit=_parse_nonempty_env("SANDBOX_MEM_LIMIT", DEFAULT_SANDBOX_MEM_LIMIT),
            cpu_limit=_parse_positive_float_env("SANDBOX_CPU_LIMIT", DEFAULT_SANDBOX_CPU_LIMIT),
            pids_limit=_parse_positive_int_env("SANDBOX_PIDS_LIMIT", DEFAULT_SANDBOX_PIDS_LIMIT),
            tmpfs_size=_parse_nonempty_env("SANDBOX_TMPFS_SIZE", DEFAULT_SANDBOX_TMPFS_SIZE),
        )


def _create_default_docker_client() -> Any:
    """Tworzy domyślnego klienta Docker SDK z otoczenia (`/var/run/docker.sock`)."""
    try:
        import docker  # Leniwy import: tryb `local` nie wymaga obecności Docker SDK.
    except ImportError as error:
        raise SandboxExecutionError(
            "Pakiet 'docker' (Docker SDK dla Pythona) nie jest zainstalowany."
        ) from error
    return docker.from_env()


def _decode_stream_output(raw: bytes | str | None) -> str:
    """Dekoduje surowy strumień logów kontenera do tekstu UTF-8."""
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return raw


def _is_timeout_exception(error: Exception) -> bool:
    """Rozpoznaje wyjątki przekroczenia czasu z `container.wait()` (stdlib, requests, urllib3)."""
    if isinstance(error, TimeoutError):
        return True
    class_names = {cls.__name__ for cls in type(error).__mro__}
    if class_names & {"Timeout", "ReadTimeout", "ReadTimeoutError", "TimeoutError"}:
        return True
    message = str(error).lower()
    return "read timed out" in message or "timed out" in message


def _is_not_found_exception(error: Exception) -> bool:
    """Rozpoznaje wyjątek braku kontenera (`404 NotFound`) podczas sprzątania."""
    if getattr(error, "status_code", None) == 404:
        return True
    return "NotFound" in {cls.__name__ for cls in type(error).__mro__}


def _clean_stderr_message(stderr_text: str) -> str:
    """Wydobywa zwięzły, czytelny opis błędu z wyjścia `stderr` kontenera sandboxa."""
    lines = [line.strip() for line in stderr_text.splitlines() if line.strip()]
    if not lines:
        return ""
    first_line = lines[0]
    for prefix in _CLI_ERROR_PREFIXES:
        if first_line.startswith(prefix):
            return first_line.removeprefix(prefix).strip()
    return " | ".join(lines[:3])


def _normalize_dist_name(name: str) -> str:
    """Normalizuje nazwę dystrybucji Pythona (PEP 503/wheel) do porównań z `*.dist-info`."""
    return _DIST_NAME_NORMALIZE_RE.sub("_", name.strip()).lower()


def _is_non_source_py_file(filename: str) -> bool:
    """Rozpoznaje pliki testowe i pomocnicze, których nie należy traktować jako pakiet projektu."""
    lower = filename.lower()
    return (
        lower.startswith("test_")
        or lower.endswith("_test.py")
        or lower in {"conftest.py", "setup.py"}
    )


def _collect_top_level_names_in_dir(
    directory: Path,
    *,
    require_python_files: bool,
) -> set[str]:
    """Zbiera nazwy top-level pakietów i modułów `.py` z pojedynczego katalogu."""
    names: set[str] = set()
    for entry in directory.iterdir():
        if entry.is_dir():
            lower = entry.name.lower()
            if lower in IGNORED_DIRS or lower in TEST_DIRS or not entry.name.isidentifier():
                continue
            if not require_python_files or any(entry.rglob("*.py")):
                names.add(entry.name)
        elif entry.is_file() and entry.suffix == ".py" and not _is_non_source_py_file(entry.name):
            names.add(entry.stem)
    return names


def _collect_repo_source_top_level_names(repo_dir: Path) -> set[str]:
    """Zbiera nazwy top-level pakietów/modułów źródłowych w `<repo>` i `<repo>/src`."""
    names = _collect_top_level_names_in_dir(repo_dir, require_python_files=True)
    src_dir = repo_dir / "src"
    if src_dir.is_dir() and not (src_dir / "__init__.py").exists():
        # Układ PEP 517 `src/`: katalog `src` nie jest pakietem, lecz kontenerem pakietów.
        names.discard("src")
        names.update(_collect_top_level_names_in_dir(src_dir, require_python_files=False))
    return names


def _read_pyproject_dist_name(repo_dir: Path) -> str | None:
    """Odczytuje znormalizowaną nazwę dystrybucji z `pyproject.toml` (PEP 621 / Poetry)."""
    pyproject_file = repo_dir / "pyproject.toml"
    if not pyproject_file.is_file():
        return None
    try:
        data = tomllib.loads(pyproject_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None

    project_table = data.get("project")
    if isinstance(project_table, dict) and isinstance(project_table.get("name"), str):
        return _normalize_dist_name(project_table["name"])

    poetry_table = data.get("tool", {}).get("poetry")
    if isinstance(poetry_table, dict) and isinstance(poetry_table.get("name"), str):
        return _normalize_dist_name(poetry_table["name"])
    return None


def _dist_info_matches_project(
    dist_info_dir: Path,
    project_names: set[str],
    project_dist_name: str | None,
) -> bool:
    """Sprawdza, czy katalog `*.dist-info` odpowiada samemu analizowanemu projektowi."""
    dist_stem = dist_info_dir.name.removesuffix(".dist-info")
    dist_prefix = _normalize_dist_name(dist_stem.rsplit("-", 1)[0])
    normalized_project_names = {_normalize_dist_name(name) for name in project_names}
    if project_dist_name and dist_prefix == project_dist_name:
        return True
    if dist_prefix in normalized_project_names:
        return True

    top_level_file = dist_info_dir / "top_level.txt"
    if top_level_file.is_file():
        lines = top_level_file.read_text(encoding="utf-8", errors="replace").splitlines()
        if any(line.strip() in project_names for line in lines if line.strip()):
            return True

    record_file = dist_info_dir / "RECORD"
    if record_file.is_file():
        for line in record_file.read_text(encoding="utf-8", errors="replace").splitlines():
            rel_path = line.split(",", 1)[0].strip()
            if not rel_path:
                continue
            top_segment = rel_path.split("/", 1)[0] if "/" in rel_path else rel_path.removesuffix(".py")
            if top_segment in project_names:
                return True
    return False


def _remove_shadowed_project_from_deps(repo_dir: Path, deps_dir: Path) -> None:
    """Usuwa z `.deps/` kopię samego badanego projektu po instalacji z `pyproject.toml`.

    Zapobiega przysłanianiu właściwych plików źródłowych repozytorium przez kopię
    zainstalowaną przez `pip --target`, którą silnik `sys.settrace` by zignorował.
    """
    if not deps_dir.is_dir():
        return
    project_names = _collect_repo_source_top_level_names(repo_dir)
    project_dist_name = _read_pyproject_dist_name(repo_dir)

    for name in project_names:
        pkg_dir = deps_dir / name
        if pkg_dir.is_dir():
            shutil.rmtree(pkg_dir)
        mod_file = deps_dir / f"{name}.py"
        if mod_file.is_file():
            mod_file.unlink()

    for entry in list(deps_dir.iterdir()):
        if entry.is_dir() and entry.name.endswith(".dist-info"):
            if _dist_info_matches_project(entry, project_names, project_dist_name):
                shutil.rmtree(entry)


def _discover_requirements_files(repo_dir: Path) -> list[Path]:
    """Wyszukuje `requirements.txt` w katalogu głównym i bezpośrednich podkatalogach repozytorium."""
    found: list[Path] = []
    root_req = repo_dir / "requirements.txt"
    if root_req.is_file():
        found.append(root_req)

    for entry in sorted(repo_dir.iterdir(), key=lambda path: path.name):
        if not entry.is_dir():
            continue
        lower = entry.name.lower()
        if lower in IGNORED_DIRS or lower in TEST_DIRS:
            continue
        sub_req = entry / "requirements.txt"
        if sub_req.is_file():
            found.append(sub_req)
    return found


def _resolve_dependency_manifest(
    repo_dir: Path,
    deps_dir: Path,
) -> tuple[str, list[str]] | None:
    """Wybiera manifest zależności repozytorium i buduje polecenie `pip install --target`."""
    base_cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "--disable-pip-version-check",
        "--target",
        str(deps_dir),
    ]
    requirements_files = _discover_requirements_files(repo_dir)
    if requirements_files:
        command = [*base_cmd]
        for req_file in requirements_files:
            command.extend(["-r", str(req_file)])
        label = ", ".join(
            req_file.relative_to(repo_dir).as_posix() for req_file in requirements_files
        )
        return (label, command)

    pyproject_file = repo_dir / "pyproject.toml"
    if pyproject_file.is_file():
        return ("pyproject.toml", [*base_cmd, str(repo_dir)])
    return None


def _extract_pip_error_detail(result: subprocess.CompletedProcess[str]) -> str:
    """Wydobywa zwięzłą przyczynę błędu `pip` (priorytet dla linii `ERROR:`)."""
    raw = (result.stderr or result.stdout or "").strip()
    if not raw:
        return f"kod wyjścia {result.returncode}"
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    error_lines = [line for line in lines if line.startswith("ERROR:")]
    selected = error_lines[:3] if error_lines else lines[-3:]
    return " | ".join(selected)


def _ensure_world_readable_tree(root: Path) -> None:
    """Nadaje uprawnienia `a+rX` na POSIX, aby użytkownik `sandbox` (UID 10001) mógł czytać `.deps`."""
    if os.name != "posix" or not root.exists():
        return
    dir_bits = stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH
    file_bits = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH

    os.chmod(root, stat.S_IMODE(root.stat().st_mode) | dir_bits)
    for current_root, dirnames, filenames in os.walk(root):
        current_path = Path(current_root)
        for dirname in dirnames:
            target = current_path / dirname
            if not target.is_symlink():
                os.chmod(target, stat.S_IMODE(target.stat().st_mode) | dir_bits)
        for filename in filenames:
            target = current_path / filename
            if not target.is_symlink():
                os.chmod(target, stat.S_IMODE(target.stat().st_mode) | file_bits)


def install_repo_dependencies(
    repo_dir: Path,
    *,
    timeout_seconds: float = DEFAULT_SANDBOX_DEPS_TIMEOUT_SECONDS,
) -> Path | None:
    """Instaluje zależności repozytorium do `<repo_dir>/.deps` po stronie workera.

    Obsługuje pliki `requirements.txt` (priorytetowo) oraz `pyproject.toml`.
    Przy instalacji z `pyproject.toml` usuwa z `.deps/` skopiowane pakiety samego
    projektu i ich `*.dist-info`, aby nie przysłaniały właściwych plików źródłowych.
    """
    if timeout_seconds <= 0:
        raise ValueError("Limit czasu instalacji zależności (timeout_seconds) musi być dodatni.")

    deps_dir = repo_dir / DEPS_DIR_NAME
    resolved = _resolve_dependency_manifest(repo_dir, deps_dir)
    if resolved is None:
        return None

    manifest_name, command = resolved
    deps_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise DependencyInstallError(
            f"Przekroczono limit czasu instalacji zależności ({manifest_name}, {timeout_seconds:g} s)."
        ) from error
    except OSError as error:
        raise DependencyInstallError(
            f"Nie udało się uruchomić instalacji zależności ({manifest_name}): {error}"
        ) from error

    if result.returncode != 0:
        detail = _extract_pip_error_detail(result)
        raise DependencyInstallError(
            f"Nie udało się zainstalować zależności repozytorium ({manifest_name}): {detail}"
        )

    if manifest_name == "pyproject.toml":
        _remove_shadowed_project_from_deps(repo_dir, deps_dir)

    _ensure_world_readable_tree(deps_dir)
    return deps_dir


class DockerSandboxRunner:
    """Orkiestrator uruchamiający silnik analizy pokrycia w izolowanym kontenerze Docker."""

    def __init__(
        self,
        config: SandboxConfig | None = None,
        *,
        docker_client_factory: DockerClientFactory | None = None,
        github_loader: GitHubLoader | None = None,
        dependency_installer: DependencyInstaller | None = None,
    ) -> None:
        """Inicjalizuje runner z wstrzykiwaną konfiguracją, klientem Dockera i instalatorem zależności."""
        self._config = config if config is not None else SandboxConfig.from_env()
        self._docker_client_factory = (
            docker_client_factory
            if docker_client_factory is not None
            else _create_default_docker_client
        )
        self._github_loader = (
            github_loader
            if github_loader is not None
            else GitHubLoader(timeout_seconds=self._config.timeout_seconds)
        )
        self._dependency_installer = (
            dependency_installer
            if dependency_installer is not None
            else self._default_dependency_installer
        )

    def _default_dependency_installer(self, repo_dir: Path) -> Path | None:
        """Domyślny instalator zależności korzystający z limitu czasu w `SandboxConfig`."""
        return install_repo_dependencies(
            repo_dir,
            timeout_seconds=self._config.deps_timeout_seconds,
        )

    @property
    def config(self) -> SandboxConfig:
        """Zwraca aktywną konfigurację sandboxa."""
        return self._config

    def build_container_kwargs(
        self,
        relative_repo_path: str,
        *,
        language: str = "python",
        include_src_path: bool | None = None,
    ) -> dict[str, Any]:
        """Buduje słownik parametrów kontenera z pełnym zestawem flag izolacji i `PYTHONPATH`."""
        clean_relative = relative_repo_path.strip().lstrip("/")
        if not clean_relative or ".." in clean_relative.split("/"):
            raise ValueError(
                f"Niepoprawna względna ścieżka repozytorium w wolumenie: '{relative_repo_path}'."
            )
        container_repo_path = posixpath.join(self._config.container_mount_path, clean_relative)
        container_deps_path = posixpath.join(container_repo_path, DEPS_DIR_NAME)
        has_src_dir = (
            include_src_path
            if include_src_path is not None
            else (self._config.shared_dir / clean_relative / "src").is_dir()
        )
        pythonpath_entries = [container_repo_path]
        if has_src_dir:
            pythonpath_entries.append(posixpath.join(container_repo_path, "src"))
        pythonpath_entries.append(container_deps_path)
        pythonpath_entries.append(_SANDBOX_APP_PATH)
        nano_cpus = int(round(self._config.cpu_limit * _NANO_CPUS_PER_CORE))

        return {
            "image": self._config.image,
            "command": [
                container_repo_path,
                "--language",
                language,
                "--timeout",
                f"{self._config.timeout_seconds:g}",
            ],
            # detach=True + finally: container.remove(force=True) zapewnia efekt `--rm`
            # bez wyścigu 404 przed odczytem rozdzielonych strumieni stdout/stderr.
            "detach": True,
            # Twarda izolacja uruchamianego kodu z zewnętrznego repozytorium:
            # brak sieci, twardy limit RAM bez swapu (memswap_limit == mem_limit),
            # limit CPU i procesów (ochrona przed fork-bombą), system plików tylko
            # do odczytu z ograniczonym tmpfs `/tmp` (`noexec,nosuid`) oraz odebrane
            # wszystkie Linux capabilities z blokadą eskalacji uprawnień.
            "network_mode": "none",
            "mem_limit": self._config.mem_limit,
            "memswap_limit": self._config.mem_limit,
            "nano_cpus": nano_cpus,
            "pids_limit": self._config.pids_limit,
            "read_only": True,
            "tmpfs": {"/tmp": f"rw,noexec,nosuid,size={self._config.tmpfs_size}"},
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "volumes": {
                self._config.repos_volume: {
                    "bind": self._config.container_mount_path,
                    "mode": "ro",
                }
            },
            "environment": {
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                # Kolejność: kod repozytorium (plus opcjonalne `src/`),
                # izolowane zależności `.deps`, a na końcu `/app` dla `engine.cli`.
                "PYTHONPATH": ":".join(pythonpath_entries),
                "TMPDIR": "/tmp",
                "HOME": "/tmp",
            },
        }

    def run_repo_analysis(
        self,
        repo_url: str,
        *,
        language: str = "python",
    ) -> AnalysisReport:
        """Klonuje repozytorium, instaluje zależności do `.deps`, uruchamia sandbox i sprząta."""
        shared_dir = self._config.shared_dir
        with self._github_loader.temporary_clone(
            repo_url,
            base_dir=shared_dir,
            world_readable=True,
        ) as cloned:
            # Krok po stronie workera (z dostępem do sieci) przed odciętym sandboxem.
            self._dependency_installer(cloned.path)
            relative_repo_path = cloned.path.resolve().relative_to(
                shared_dir.resolve()
            ).as_posix()
            container_kwargs = self.build_container_kwargs(
                relative_repo_path,
                language=language,
                include_src_path=(cloned.path / "src").is_dir(),
            )
            exit_code, stdout_text, stderr_text = self._execute_in_container(container_kwargs)

        if exit_code != 0:
            self._raise_for_container_failure(exit_code, stderr_text)

        report = self._parse_sandbox_output(stdout_text)
        return dataclasses.replace(
            report,
            repo_url=cloned.repo_url,
            commit_hash=cloned.commit_hash,
        )

    def _open_docker_client(self) -> Any:
        """Nawiązuje połączenie z demonem Dockera lub zgłasza domenowy błąd SandboxExecutionError."""
        try:
            return self._docker_client_factory()
        except SandboxExecutionError:
            raise
        except Exception as error:
            raise SandboxExecutionError(
                f"Nie udało się połączyć z demonem Dockera: {error}"
            ) from error

    def _execute_in_container(
        self,
        container_kwargs: dict[str, Any],
    ) -> tuple[int, str, str]:
        """Uruchamia kontener sandboxa z twardym timeoutem i gwarantowanym usunięciem."""
        client = self._open_docker_client()
        container: Any | None = None
        try:
            try:
                container = client.containers.run(**container_kwargs)
            except Exception as error:
                raise SandboxExecutionError(
                    f"Nie udało się uruchomić kontenera sandboxa '{self._config.image}': {error}"
                ) from error

            exit_code = self._wait_for_container(container)
            stdout_text = _decode_stream_output(container.logs(stdout=True, stderr=False))
            stderr_text = _decode_stream_output(container.logs(stdout=False, stderr=True))
            return exit_code, stdout_text, stderr_text
        finally:
            self._cleanup_container(container)
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                close_fn()

    def _wait_for_container(self, container: Any) -> int:
        """Czeka na zakończenie kontenera w limicie czasu, mapując timeout na AnalysisTimeoutError."""
        try:
            wait_result = container.wait(timeout=self._config.timeout_seconds)
        except Exception as error:
            if _is_timeout_exception(error):
                raise AnalysisTimeoutError(
                    f"Przekroczono limit czasu analizy w sandboxie ({self._config.timeout_seconds:g} s)."
                ) from error
            raise SandboxExecutionError(
                f"Błąd podczas oczekiwania na zakończenie kontenera sandboxa: {error}"
            ) from error

        if not isinstance(wait_result, dict) or "StatusCode" not in wait_result:
            raise SandboxExecutionError(
                "Demon Dockera zwrócił niepoprawny wynik oczekiwania na kontener sandboxa."
            )
        return int(wait_result["StatusCode"])

    @staticmethod
    def _cleanup_container(container: Any | None) -> None:
        """Wymusza zatrzymanie i usunięcie jednorazowego kontenera sandboxa (odpowiednik `--rm`)."""
        if container is None:
            return
        try:
            container.remove(force=True)
        except Exception as error:
            if not _is_not_found_exception(error):
                raise SandboxExecutionError(
                    f"Nie udało się usunąć kontenera sandboxa po zakończeniu pracy: {error}"
                ) from error

    def _raise_for_container_failure(self, exit_code: int, stderr_text: str) -> NoReturn:
        """Przekłada niezerowy kod wyjścia i `stderr` sandboxa na czytelny wyjątek domenowy."""
        detail = _clean_stderr_message(stderr_text)
        if exit_code == _EXIT_SIGKILL_OOM:
            raise SandboxExecutionError(
                f"Przekroczono limit pamięci sandboxa ({self._config.mem_limit}) "
                f"lub proces analizy został przymusowo zatrzymany (kod wyjścia {exit_code})."
            )
        if "przekroczono limit czasu" in detail.lower():
            raise AnalysisTimeoutError(detail)
        if detail:
            raise SandboxExecutionError(detail)
        raise SandboxExecutionError(
            f"Kontener sandboxa zakończył pracę błędem (kod wyjścia {exit_code})."
        )

    @staticmethod
    def _parse_sandbox_output(stdout_text: str) -> AnalysisReport:
        """Parsuje czysty raport JSON ze strumienia `stdout` kontenera sandboxa."""
        try:
            return AnalysisReport.from_json(stdout_text)
        except ValueError as error:
            raise SandboxExecutionError(
                f"Kontener sandboxa zwrócił niepoprawny raport JSON na stdout: {error}"
            ) from error


def run_analysis_in_sandbox(
    repo_url: str,
    *,
    language: str = "python",
    timeout_seconds: float | None = None,
) -> AnalysisReport:
    """Funkcja fasadowa uruchamiająca analizę repozytorium w kontenerze `coverage-sandbox`."""
    config = SandboxConfig.from_env(timeout_override=timeout_seconds)
    runner = DockerSandboxRunner(config=config)
    return runner.run_repo_analysis(repo_url, language=language)
