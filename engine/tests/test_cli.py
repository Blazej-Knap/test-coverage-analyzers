"""Testy jednostkowe dla punktu wejścia CLI (`engine.cli`)."""

import contextlib
import io
import json
import subprocess
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

from engine.base import AnalyzerRegistry, CoverageAnalyzer
from engine.cli import main
from engine.github_loader import (
    ClonedRepository,
    GitHubLoader,
    RepositoryCloneError,
)
from engine.models import AnalysisReport, AnalysisStatus, CoverageSummary

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MINI_CALC_PATH = PROJECT_ROOT / "sample_repos" / "mini_calc"
SAMPLE_COMMIT_HASH = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"


class _StubCoverageAnalyzer(CoverageAnalyzer):
    """Atrapa strategii używana do weryfikacji wstrzykiwania analizatora w CLI."""

    def __init__(self) -> None:
        self.received_path: Path | None = None

    def get_supported_language(self) -> str:
        """Zwraca identyfikator testowego języka."""
        return "stub"

    def analyze(self, project_path: Path) -> AnalysisReport:
        """Zwraca deterministyczny raport testowy i zapamiętuje przekazaną ścieżkę."""
        self.received_path = project_path
        return AnalysisReport(
            analysis_id="stub-analysis-id",
            repo_url="",
            commit_hash=None,
            language=self.get_supported_language(),
            status=AnalysisStatus.COMPLETED,
            created_at="2026-12-01T12:00:00Z",
            execution_time_ms=12,
            error_message=None,
            summary=CoverageSummary(
                total_files=0,
                total_executable_lines=0,
                covered_lines=0,
                uncovered_lines=0,
                coverage_percent=100.0,
                tests_executed=1,
                tests_passed=1,
                tests_failed=0,
            ),
            files=(),
        )


class TestCli(unittest.TestCase):
    """Weryfikuje zachowanie CLI dla projektów lokalnych, GitHub URL i błędów."""

    def test_main_analyzes_local_project_and_outputs_pure_json(self) -> None:
        """Analiza lokalnego projektu wypisuje wyłącznie poprawny JSON na stdout."""
        stdout = io.StringIO()
        stderr = io.StringIO()

        exit_code = main([str(MINI_CALC_PATH)], stdout=stdout, stderr=stderr)

        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr.getvalue(), "")

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "COMPLETED")
        self.assertEqual(payload["language"], "python")
        self.assertEqual(payload["repo_url"], "")
        self.assertIsNone(payload["commit_hash"])
        self.assertIsNone(payload["error_message"])
        self.assertEqual(payload["summary"]["coverage_percent"], 89.47)
        self.assertEqual(payload["summary"]["tests_executed"], 5)
        self.assertEqual(
            [item["path"] for item in payload["files"]],
            ["src/__init__.py", "src/calculator.py"],
        )

    def test_main_analyzes_github_url_and_populates_repo_url_and_commit_hash(self) -> None:
        """Dla URL GitHub CLI klonuje przez `GitHubLoader` i uzupełnia metadane raportu."""
        stdout = io.StringIO()
        stderr = io.StringIO()
        loader = GitHubLoader()

        @contextlib.contextmanager
        def fake_temporary_clone(url: str) -> Iterator[ClonedRepository]:
            canonical = loader.validate_url(url)
            yield ClonedRepository(
                path=MINI_CALC_PATH,
                repo_url=canonical,
                commit_hash=SAMPLE_COMMIT_HASH,
            )

        with patch.object(loader, "temporary_clone", side_effect=fake_temporary_clone):
            exit_code = main(
                ["https://github.com/example-user/mini-calc.git"],
                stdout=stdout,
                stderr=stderr,
                github_loader=loader,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr.getvalue(), "")

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["repo_url"], "https://github.com/example-user/mini-calc")
        self.assertEqual(payload["commit_hash"], SAMPLE_COMMIT_HASH)
        self.assertEqual(payload["status"], "COMPLETED")
        self.assertEqual(payload["summary"]["coverage_percent"], 89.47)

    def test_main_uses_injected_analyzer_registry_polymorphically(self) -> None:
        """CLI zależy od abstrakcji `CoverageAnalyzer` pobieranej z `AnalyzerRegistry`."""
        stdout = io.StringIO()
        stderr = io.StringIO()
        stub = _StubCoverageAnalyzer()
        registry = AnalyzerRegistry()
        registry.register(stub)

        exit_code = main(
            ["lokalny_projekt", "--language", "stub"],
            stdout=stdout,
            stderr=stderr,
            registry=registry,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(stub.received_path, Path("lokalny_projekt"))

        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["analysis_id"], "stub-analysis-id")
        self.assertEqual(payload["language"], "stub")

    def test_main_writes_input_errors_only_to_stderr_with_empty_stdout(self) -> None:
        """Błędne wejścia kierują komunikat wyłącznie na stderr i zwracają kod != 0."""
        error_cases = [
            ["http://github.com/example/repo"],
            ["https://gitlab.com/example/repo"],
            ["nieistniejacy_katalog_xyz_12345"],
            [str(MINI_CALC_PATH), "--language", "rust"],
            [str(MINI_CALC_PATH), "--timeout", "0"],
        ]
        for argv in error_cases:
            with self.subTest(argv=argv):
                stdout = io.StringIO()
                stderr = io.StringIO()
                exit_code = main(argv, stdout=stdout, stderr=stderr)

                self.assertEqual(exit_code, 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertTrue(stderr.getvalue().strip())

    def test_main_handles_repository_clone_error_on_stderr(self) -> None:
        """Błąd klonowania GitHub trafia na stderr z kodem wyjścia 1 i pustym stdout."""
        stdout = io.StringIO()
        stderr = io.StringIO()
        loader = GitHubLoader()

        with patch.object(
            loader,
            "temporary_clone",
            side_effect=RepositoryCloneError("Nie udało się sklonować repozytorium."),
        ):
            exit_code = main(
                ["https://github.com/example/private-repo"],
                stdout=stdout,
                stderr=stderr,
                github_loader=loader,
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("Nie udało się sklonować repozytorium.", stderr.getvalue())

    def test_subprocess_module_execution_emits_pure_json_without_runtime_warning(
        self,
    ) -> None:
        """Uruchomienie `python -m engine.cli` nie generuje `RuntimeWarning` i zwraca JSON."""
        result = subprocess.run(
            [
                sys.executable,
                "-W",
                "error::RuntimeWarning",
                "-m",
                "engine.cli",
                str(MINI_CALC_PATH),
            ],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["summary"]["coverage_percent"], 89.47)


if __name__ == "__main__":
    unittest.main()
