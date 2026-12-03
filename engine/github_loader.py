"""Moduł obsługi publicznych repozytoriów GitHub dla silnika analizy pokrycia.

Moduł odpowiada za:
- ścisłą walidację i kanonizację publicznego adresu URL repozytorium GitHub,
- płytkie klonowanie (`git clone --depth 1`) z limitem czasu i wyłączonymi
  monitami interaktywnymi,
- odczyt skrótu commita (`git rev-parse HEAD`) oraz zdalnego HEAD (`git ls-remote`),
- bezpieczne zarządzanie i sprzątanie katalogu tymczasowego (w tym plików
  tylko-do-odczytu z katalogu `.git` w systemie Windows).
"""

import contextlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.base import CoverageAnalysisError

# Wzorce zgodne z zasadami nazewnictwa kont i repozytoriów na GitHubie.
_OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_COMMIT_HASH_PATTERN = re.compile(r"^[0-9a-fA-F]{40}$")
_GITHUB_HOST = "github.com"
_REV_PARSE_MAX_TIMEOUT_SECONDS = 15.0
_LS_REMOTE_MAX_TIMEOUT_SECONDS = 10.0


class GitHubLoaderError(CoverageAnalysisError):
    """Bazowy wyjątek domenowy zgłaszany podczas pobierania repozytorium GitHub."""


class InvalidGitHubUrlError(GitHubLoaderError):
    """Zgłaszany, gdy przekazany adres URL nie jest poprawnym publicznym linkiem GitHub."""


class RepositoryCloneError(GitHubLoaderError):
    """Zgłaszany w przypadku błędu klonowania lub odczytu metadanych commita Git."""


@dataclass(frozen=True)
class ClonedRepository:
    """Niemutowalne metadane sklonowanego lokalnie repozytorium GitHub."""

    path: Path
    repo_url: str
    commit_hash: str


def _handle_remove_readonly(
    func: Callable[[str], Any],
    path: str,
    _exc: Any,
) -> None:
    """Zdejmuje atrybut tylko-do-odczytu (Windows `.git`) i ponawia usunięcie."""
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


def _remove_tree(path: Path) -> None:
    """Rekurencyjnie usuwa katalog, obsługując pliki tylko-do-odczytu na Windowsie."""
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_remove_readonly)
    else:
        shutil.rmtree(path, onerror=_handle_remove_readonly)


def _build_noninteractive_git_env() -> dict[str, str]:
    """Tworzy kopię środowiska z zablokowanymi monitami o hasło w Git i GCM."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def _extract_error_detail(result: subprocess.CompletedProcess[str]) -> str:
    """Wydobywa zwięzły opis błędu ze strumienia stderr/stdout procesu Git."""
    raw = (result.stderr or result.stdout or "").strip()
    if not raw:
        return f"kod wyjścia {result.returncode}"
    first_lines = [line.strip() for line in raw.splitlines() if line.strip()][:3]
    return " | ".join(first_lines)


def _validate_owner_and_repo(owner: str, raw_repo: str) -> tuple[str, str]:
    """Weryfikuje format nazwy właściciela i repozytorium na GitHubie."""
    if not _OWNER_PATTERN.fullmatch(owner) or "--" in owner:
        raise InvalidGitHubUrlError(
            f"Niepoprawna nazwa właściciela repozytorium GitHub: '{owner}'."
        )

    repo = raw_repo[:-4] if raw_repo.endswith(".git") else raw_repo
    if not repo or repo in {".", ".."} or not _REPO_PATTERN.fullmatch(repo):
        raise InvalidGitHubUrlError(
            f"Niepoprawna nazwa repozytorium GitHub: '{raw_repo}'."
        )
    return owner, repo


class GitHubLoader:
    """Klasa odpowiedzialna za walidację URL i bezpieczne klonowanie repozytoriów GitHub."""

    def __init__(self, timeout_seconds: float = 60.0) -> None:
        """Inicjalizuje loader z limitem czasu dla poleceń Git."""
        if timeout_seconds <= 0:
            raise ValueError("Limit czasu klonowania (timeout_seconds) musi być dodatni.")
        self._timeout_seconds = timeout_seconds

    @staticmethod
    def validate_url(url: str) -> str:
        """Waliduje publiczny adres URL GitHuba i zwraca jego postać kanoniczną.

        Akceptuje wyłącznie adresy HTTPS postaci `https://github.com/<owner>/<repo>`
        (opcjonalnie zakończone `.git` lub `/`). Wszelkie inne schematy, poświadczenia,
        niestandardowe porty, parametry zapytania oraz podścieżki są odrzucane.
        """
        candidate = url.strip() if isinstance(url, str) else ""
        if not candidate:
            raise InvalidGitHubUrlError("Adres URL repozytorium GitHub nie może być pusty.")

        parsed = urlsplit(candidate)
        if parsed.scheme.lower() != "https":
            raise InvalidGitHubUrlError(
                "Dozwolony jest wyłącznie publiczny adres GitHub z protokołem https://."
            )
        if parsed.username is not None or parsed.password is not None:
            raise InvalidGitHubUrlError(
                "Adres URL repozytorium GitHub nie może zawierać danych uwierzytelniających."
            )
        if parsed.netloc.lower() != _GITHUB_HOST:
            raise InvalidGitHubUrlError(
                "Adres URL musi wskazywać bezpośrednio domenę https://github.com."
            )
        if parsed.query or parsed.fragment:
            raise InvalidGitHubUrlError(
                "Adres URL repozytorium GitHub nie może zawierać parametrów ani kotwic."
            )

        segments = [part for part in parsed.path.split("/") if part]
        if len(segments) != 2:
            raise InvalidGitHubUrlError(
                "Oczekiwano adresu w formacie https://github.com/<owner>/<repo>."
            )

        owner, repo = _validate_owner_and_repo(segments[0], segments[1])
        return f"https://{_GITHUB_HOST}/{owner}/{repo}"

    def _run_git(
        self,
        args: list[str],
        timeout_seconds: float,
        operation_label: str,
    ) -> subprocess.CompletedProcess[str]:
        """Uruchamia polecenie Git z przechwyceniem wyjścia i kontrolą limitu czasu."""
        try:
            return subprocess.run(
                ["git", *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                env=_build_noninteractive_git_env(),
                check=False,
            )
        except FileNotFoundError as error:
            raise RepositoryCloneError(
                "Nie znaleziono narzędzia 'git' w zmiennej środowiskowej PATH."
            ) from error
        except subprocess.TimeoutExpired as error:
            raise RepositoryCloneError(
                f"Przekroczono limit czasu ({timeout_seconds} s) podczas: {operation_label}."
            ) from error

    def read_commit_hash(self, repo_path: Path) -> str:
        """Odczytuje pełny 40-znakowy skrót SHA-1 bieżącego commita HEAD."""
        timeout = min(self._timeout_seconds, _REV_PARSE_MAX_TIMEOUT_SECONDS)
        result = self._run_git(
            args=["-C", str(repo_path), "rev-parse", "HEAD"],
            timeout_seconds=timeout,
            operation_label="odczytu commit_hash (git rev-parse HEAD)",
        )
        if result.returncode != 0:
            detail = _extract_error_detail(result)
            raise RepositoryCloneError(
                f"Nie udało się odczytać commit_hash repozytorium: {detail}"
            )

        commit_hash = result.stdout.strip()
        if not _COMMIT_HASH_PATTERN.fullmatch(commit_hash):
            raise RepositoryCloneError(
                f"Otrzymano niepoprawny format commit_hash z git rev-parse: '{commit_hash}'."
            )
        return commit_hash.lower()

    def get_remote_head_commit(self, repo_url: str) -> str:
        """Odczytuje aktualny 40-znakowy hash HEAD zdalnego repozytorium bez klonowania.

        Wykorzystuje lekkie polecenie `git ls-remote <repo_url> HEAD` z krótkim limitem
        czasu, co pozwala wykrywać zduplikowane analizy tej samej rewizji przed
        uruchomieniem kolejki RQ i klonowaniem plików.
        """
        canonical_url = self.validate_url(repo_url)
        timeout = min(self._timeout_seconds, _LS_REMOTE_MAX_TIMEOUT_SECONDS)
        result = self._run_git(
            args=["ls-remote", "--", canonical_url, "HEAD"],
            timeout_seconds=timeout,
            operation_label=f"odczytu zdalnego HEAD (git ls-remote) dla {canonical_url}",
        )
        if result.returncode != 0:
            detail = _extract_error_detail(result)
            raise RepositoryCloneError(
                f"Nie udało się odczytać zdalnego commita HEAD dla {canonical_url}: {detail}"
            )

        first_line = next(
            (line.strip() for line in result.stdout.splitlines() if line.strip()),
            "",
        )
        parts = first_line.split()
        commit_hash = parts[0] if parts else ""
        if not _COMMIT_HASH_PATTERN.fullmatch(commit_hash):
            raise RepositoryCloneError(
                f"Otrzymano niepoprawny format commit_hash z git ls-remote: '{first_line}'."
            )
        return commit_hash.lower()

    def clone_to(self, repo_url: str, destination: Path) -> ClonedRepository:
        """Wykonuje płytkie klonowanie repozytorium do wskazanego katalogu docelowego."""
        canonical_url = self.validate_url(repo_url)
        result = self._run_git(
            args=["clone", "--depth", "1", "--", canonical_url, str(destination)],
            timeout_seconds=self._timeout_seconds,
            operation_label=f"klonowania repozytorium {canonical_url}",
        )
        if result.returncode != 0:
            detail = _extract_error_detail(result)
            raise RepositoryCloneError(
                f"Nie udało się sklonować repozytorium {canonical_url}: {detail}"
            )

        commit_hash = self.read_commit_hash(destination)
        return ClonedRepository(
            path=destination,
            repo_url=canonical_url,
            commit_hash=commit_hash,
        )

    @contextlib.contextmanager
    def temporary_clone(
        self,
        repo_url: str,
        *,
        base_dir: Path | None = None,
        world_readable: bool = False,
    ) -> Iterator[ClonedRepository]:
        """Klonuje repozytorium do katalogu tymczasowego i zawsze po sobie sprząta.

        Parametr `base_dir` pozwala wskazać współdzielony katalog wolumenu (np. dla
        kontenera sandboxa), a `world_readable=True` nadaje katalogowi tymczasowemu
        uprawnienia `0o755` w systemach POSIX, aby nieuprzywilejowany użytkownik
        w sandboxie mógł odczytywać sklonowane pliki w trybie tylko do odczytu (`:ro`).
        """
        # Walidujemy URL przed utworzeniem katalogu tymczasowego na dysku.
        canonical_url = self.validate_url(repo_url)
        if base_dir is not None:
            base_dir.mkdir(parents=True, exist_ok=True)
            temp_root = Path(
                tempfile.mkdtemp(prefix="coverage_analyzer_", dir=str(base_dir))
            )
        else:
            temp_root = Path(tempfile.mkdtemp(prefix="coverage_analyzer_"))

        if world_readable and os.name == "posix":
            # mkdtemp tworzy katalog z uprawnieniami 0o700; 0o755 umożliwia odczyt non-root.
            os.chmod(temp_root, 0o755)

        repo_dir = temp_root / "repo"
        try:
            cloned = self.clone_to(canonical_url, repo_dir)
            yield cloned
        finally:
            _remove_tree(temp_root)
