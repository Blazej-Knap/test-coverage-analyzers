"""Punkt wejścia wiersza poleceń (CLI) dla autorskiego silnika analizy pokrycia.

Moduł uruchamia analizę projektu z lokalnego katalogu lub publicznego repozytorium
GitHub poprzez rejestr `AnalyzerRegistry` i abstrakcję `CoverageAnalyzer`,
wypisując na `stdout` wyłącznie czysty raport JSON. Wszystkie komunikaty błędów
kierowane są na `stderr` wraz z niezerowym kodem wyjścia.
"""

import argparse
import contextlib
import dataclasses
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from engine.base import AnalyzerRegistry, CoverageAnalysisError, CoverageAnalyzer
from engine.github_loader import GitHubLoader, InvalidGitHubUrlError
from engine.models import AnalysisReport
from engine.python_analyzer import PythonCoverageAnalyzer, TestRunnerMode

_EXIT_OK = 0
_EXIT_ANALYSIS_ERROR = 1
_EXIT_INPUT_ERROR = 2


def _build_argument_parser() -> argparse.ArgumentParser:
    """Buduje parser argumentów wiersza poleceń dla silnika analizy."""
    parser = argparse.ArgumentParser(
        prog="python -m engine.cli",
        description=(
            "Uruchamia autorski silnik analizy pokrycia kodu dla lokalnego katalogu "
            "lub publicznego repozytorium GitHub i zwraca raport JSON na stdout."
        ),
    )
    parser.add_argument(
        "target",
        help="Ścieżka do lokalnego katalogu projektu lub publiczny adres URL GitHub.",
    )
    parser.add_argument(
        "--language",
        default="python",
        help="Język analizowanego projektu (domyślnie: python).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Limit czasu w sekundach dla klonowania i uruchomienia testów (domyślnie: 60).",
    )
    parser.add_argument(
        "--test-runner",
        choices=("auto", "unittest", "pytest"),
        default="auto",
        help="Sposób uruchamiania testów jednostkowych (domyślnie: auto).",
    )
    return parser


def _is_remote_target(target: str) -> bool:
    """Rozpoznaje, czy argument wygląda na zdalny adres URL zamiast ścieżki lokalnej."""
    stripped = target.strip()
    lower = stripped.lower()
    return (
        "://" in stripped
        or lower.startswith("git@")
        or lower.startswith("github.com/")
        or lower.startswith("www.github.com/")
    )


def _ensure_utf8_stream(stream: TextIO) -> None:
    """Wymusza kodowanie UTF-8 w standardowych strumieniach na Windowsie."""
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8")


def build_default_registry(
    timeout_seconds: float = 60.0,
    test_runner: TestRunnerMode = "auto",
) -> AnalyzerRegistry:
    """Tworzy domyślny rejestr strategii analizy pokrycia kodu."""
    registry = AnalyzerRegistry()
    registry.register(
        PythonCoverageAnalyzer(
            timeout_seconds=timeout_seconds,
            test_runner=test_runner,
        )
    )
    return registry


def run_analysis(
    target: str,
    *,
    language: str = "python",
    timeout_seconds: float = 60.0,
    test_runner: TestRunnerMode = "auto",
    registry: AnalyzerRegistry | None = None,
    github_loader: GitHubLoader | None = None,
) -> AnalysisReport:
    """Orkiestruje analizę lokalnego katalogu lub publicznego repozytorium GitHub."""
    if timeout_seconds <= 0:
        raise ValueError("Limit czasu (--timeout) musi być liczbą dodatnią.")

    active_registry = (
        registry
        if registry is not None
        else build_default_registry(
            timeout_seconds=timeout_seconds,
            test_runner=test_runner,
        )
    )
    # Polimorficzne pobranie konkretnej strategii przez abstrakcję CoverageAnalyzer.
    analyzer: CoverageAnalyzer = active_registry.get(language)

    if _is_remote_target(target):
        loader = (
            github_loader
            if github_loader is not None
            else GitHubLoader(timeout_seconds=timeout_seconds)
        )
        with loader.temporary_clone(target) as cloned:
            report = analyzer.analyze(cloned.path)
        return dataclasses.replace(
            report,
            repo_url=cloned.repo_url,
            commit_hash=cloned.commit_hash,
        )

    return analyzer.analyze(Path(target))


def _parse_cli_args(
    argv: Sequence[str] | None,
    out_stream: TextIO,
    err_stream: TextIO,
) -> argparse.Namespace | int:
    """Parsuje argumenty CLI, kierując komunikaty parsera na przekazane strumienie."""
    parser = _build_argument_parser()
    try:
        with (
            contextlib.redirect_stdout(out_stream),
            contextlib.redirect_stderr(err_stream),
        ):
            return parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exit_exc:
        return exit_exc.code if isinstance(exit_exc.code, int) else _EXIT_INPUT_ERROR


def main(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    registry: AnalyzerRegistry | None = None,
    github_loader: GitHubLoader | None = None,
) -> int:
    """Główna funkcja CLI: wypisuje wyłącznie JSON na stdout lub błąd na stderr."""
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr
    if stdout is None:
        _ensure_utf8_stream(out_stream)
    if stderr is None:
        _ensure_utf8_stream(err_stream)

    parsed = _parse_cli_args(argv, out_stream, err_stream)
    if isinstance(parsed, int):
        return parsed

    try:
        report = run_analysis(
            target=parsed.target,
            language=parsed.language,
            timeout_seconds=parsed.timeout,
            test_runner=parsed.test_runner,
            registry=registry,
            github_loader=github_loader,
        )
    except (InvalidGitHubUrlError, FileNotFoundError, ValueError) as error:
        print(f"Błąd wejścia: {error}", file=err_stream)
        return _EXIT_INPUT_ERROR
    except (CoverageAnalysisError, SyntaxError, RuntimeError, OSError) as error:
        print(f"Błąd analizy: {error}", file=err_stream)
        return _EXIT_ANALYSIS_ERROR

    out_stream.write(report.to_json() + "\n")
    return _EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
