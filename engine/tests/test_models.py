"""Testy jednostkowe modeli danych i serializacji JSON (`engine.models`)."""

import json
import unittest

from engine.models import (
    AnalysisReport,
    AnalysisStatus,
    CoverageSummary,
    FileCoverage,
    FunctionCoverage,
    LineCoverage,
    LineStatus,
)


class TestModels(unittest.TestCase):
    """Weryfikuje strukturę pól, typy danych i serializację JSON modeli raportu."""

    def test_enum_values_match_contract(self) -> None:
        """Sprawdza dokładne wartości tekstowe enumeracji statusów."""
        self.assertEqual(AnalysisStatus.PENDING.value, "PENDING")
        self.assertEqual(AnalysisStatus.RUNNING.value, "RUNNING")
        self.assertEqual(AnalysisStatus.COMPLETED.value, "COMPLETED")
        self.assertEqual(AnalysisStatus.FAILED.value, "FAILED")

        self.assertEqual(LineStatus.COVERED.value, "covered")
        self.assertEqual(LineStatus.UNCOVERED.value, "uncovered")
        self.assertEqual(LineStatus.NON_EXECUTABLE.value, "non_executable")

    def test_analysis_report_to_dict_and_json_match_strict_contract(self) -> None:
        """Weryfikuje wszystkie klucze, typy i obsługę UTF-8 w serializacji raportu."""
        report = AnalysisReport(
            analysis_id="550e8400-e29b-41d4-a716-446655440000",
            repo_url="https://github.com/example-user/sample-python-project",
            commit_hash=None,
            language="python",
            status=AnalysisStatus.COMPLETED,
            created_at="2026-12-05T14:30:00Z",
            execution_time_ms=1420,
            error_message=None,
            summary=CoverageSummary(
                total_files=1,
                total_executable_lines=2,
                covered_lines=1,
                uncovered_lines=1,
                coverage_percent=50.0,
                tests_executed=2,
                tests_passed=2,
                tests_failed=0,
            ),
            files=(
                FileCoverage(
                    path="src/calculator.py",
                    total_lines=3,
                    executable_lines=2,
                    covered_lines=1,
                    uncovered_lines=1,
                    coverage_percent=50.0,
                    functions=(
                        FunctionCoverage(
                            name="add",
                            start_line=2,
                            end_line=3,
                            executable_lines=2,
                            covered_lines=1,
                            coverage_percent=50.0,
                        ),
                    ),
                    lines=(
                        LineCoverage(
                            line_number=1,
                            content='"""Moduł kalkulatora."""',
                            status=LineStatus.NON_EXECUTABLE,
                        ),
                        LineCoverage(
                            line_number=2,
                            content="def add(a: int, b: int) -> int:",
                            status=LineStatus.COVERED,
                        ),
                        LineCoverage(
                            line_number=3,
                            content="    return a + b",
                            status=LineStatus.UNCOVERED,
                        ),
                    ),
                ),
            ),
        )

        payload = report.to_dict()
        self.assertEqual(
            set(payload.keys()),
            {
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
            },
        )
        self.assertIsNone(payload["commit_hash"])
        self.assertIsNone(payload["error_message"])
        self.assertEqual(payload["status"], "COMPLETED")
        self.assertIsInstance(payload["files"], list)
        self.assertIsInstance(payload["files"][0]["functions"], list)
        self.assertIsInstance(payload["files"][0]["lines"], list)

        self.assertEqual(
            set(payload["summary"].keys()),
            {
                "total_files",
                "total_executable_lines",
                "covered_lines",
                "uncovered_lines",
                "coverage_percent",
                "tests_executed",
                "tests_passed",
                "tests_failed",
            },
        )
        self.assertEqual(
            set(payload["files"][0].keys()),
            {
                "path",
                "total_lines",
                "executable_lines",
                "covered_lines",
                "uncovered_lines",
                "coverage_percent",
                "functions",
                "lines",
            },
        )
        self.assertEqual(
            set(payload["files"][0]["functions"][0].keys()),
            {
                "name",
                "start_line",
                "end_line",
                "executable_lines",
                "covered_lines",
                "coverage_percent",
            },
        )
        self.assertEqual(
            set(payload["files"][0]["lines"][0].keys()),
            {"line_number", "content", "status"},
        )

        # Weryfikacja pełnego roundtripu JSON i zachowania polskich znaków.
        serialized = report.to_json()
        self.assertIn("Moduł kalkulatora.", serialized)
        parsed = json.loads(serialized)
        self.assertEqual(parsed, payload)
        self.assertEqual(AnalysisReport.from_json(serialized), report)

    def test_analysis_report_from_json_rejects_invalid_payloads_fail_fast(self) -> None:
        """`from_json()` natychmiast odrzuca pusty napis, uszkodzony JSON i niekompletny kontrakt."""
        invalid_payloads = [
            "",
            "   ",
            "{niepoprawny-json",
            "[]",
            json.dumps({"analysis_id": "abc"}),
            json.dumps({"analysis_id": 123, "files": []}),
        ]
        for raw in invalid_payloads:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    AnalysisReport.from_json(raw)


if __name__ == "__main__":
    unittest.main()
