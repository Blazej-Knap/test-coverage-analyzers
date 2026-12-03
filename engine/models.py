"""Modele danych raportu pokrycia kodu oraz ich serializacja do i z formatu JSON.

Wszystkie klasy są niemutowalnymi strukturami `dataclass` opartymi wyłącznie na
bibliotece standardowej Pythona 3.11+. Zapewniają deterministyczną serializację
do słowników i JSON oraz walidację typów przy odczycie wyjścia z CLI lub sandboxa.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Self


def _require_mapping(data: Any, label: str) -> Mapping[str, Any]:
    """Weryfikuje, czy deserializowany fragment JSON jest obiektem słownikowym."""
    if not isinstance(data, Mapping):
        raise ValueError(f"Oczekiwano obiektu JSON dla '{label}'.")
    return data


def _require_key(mapping: Mapping[str, Any], key: str, label: str) -> Any:
    """Pobiera wymagane pole z obiektu JSON lub zgłasza ValueError."""
    if key not in mapping:
        raise ValueError(f"Brak wymaganego pola '{key}' w obiekcie '{label}'.")
    return mapping[key]


def _require_int(mapping: Mapping[str, Any], key: str, label: str) -> int:
    """Waliduje i zwraca pole całkowite (odrzucając wartości bool)."""
    value = _require_key(mapping, key, label)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Pole '{key}' w '{label}' musi być liczbą całkowitą.")
    return value


def _require_float(mapping: Mapping[str, Any], key: str, label: str) -> float:
    """Waliduje i zwraca pole zmiennoprzecinkowe (akceptując również int)."""
    value = _require_key(mapping, key, label)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Pole '{key}' w '{label}' musi być liczbą.")
    return float(value)


def _require_str(mapping: Mapping[str, Any], key: str, label: str) -> str:
    """Waliduje i zwraca wymagane pole tekstowe."""
    value = _require_key(mapping, key, label)
    if not isinstance(value, str):
        raise ValueError(f"Pole '{key}' w '{label}' musi być napisem.")
    return value


def _require_optional_str(mapping: Mapping[str, Any], key: str, label: str) -> str | None:
    """Waliduje i zwraca opcjonalne pole tekstowe (`str | None`)."""
    value = mapping.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"Pole '{key}' w '{label}' musi być napisem lub null.")
    return value


def _require_list(mapping: Mapping[str, Any], key: str, label: str) -> list[Any]:
    """Waliduje i zwraca wymagane pole listowe."""
    value = _require_key(mapping, key, label)
    if not isinstance(value, list):
        raise ValueError(f"Pole '{key}' w '{label}' musi być listą.")
    return value


class AnalysisStatus(StrEnum):
    """Dozwolone statusy cyklu życia zadania analizy pokrycia."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class LineStatus(StrEnum):
    """Dozwolone statusy pokrycia pojedynczej linii kodu źródłowego."""

    COVERED = "covered"
    UNCOVERED = "uncovered"
    NON_EXECUTABLE = "non_executable"


@dataclass(frozen=True)
class LineCoverage:
    """Wynik analizy pokrycia pojedynczej linii pliku źródłowego."""

    line_number: int
    content: str
    status: LineStatus

    def to_dict(self) -> dict[str, Any]:
        """Serializuje linię kodu do słownika zgodnego z kontraktem JSON."""
        return {
            "line_number": self.line_number,
            "content": self.content,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Deserializuje i waliduje pojedynczą linię kodu ze słownika JSON."""
        mapping = _require_mapping(data, "LineCoverage")
        return cls(
            line_number=_require_int(mapping, "line_number", "LineCoverage"),
            content=_require_str(mapping, "content", "LineCoverage"),
            status=LineStatus(_require_str(mapping, "status", "LineCoverage")),
        )


@dataclass(frozen=True)
class FunctionCoverage:
    """Metryki pokrycia pojedynczej funkcji lub metody."""

    name: str
    start_line: int
    end_line: int
    executable_lines: int
    covered_lines: int
    coverage_percent: float

    def to_dict(self) -> dict[str, Any]:
        """Serializuje metryki funkcji do słownika zgodnego z kontraktem JSON."""
        return {
            "name": self.name,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "executable_lines": self.executable_lines,
            "covered_lines": self.covered_lines,
            "coverage_percent": self.coverage_percent,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Deserializuje i waliduje metryki funkcji ze słownika JSON."""
        mapping = _require_mapping(data, "FunctionCoverage")
        return cls(
            name=_require_str(mapping, "name", "FunctionCoverage"),
            start_line=_require_int(mapping, "start_line", "FunctionCoverage"),
            end_line=_require_int(mapping, "end_line", "FunctionCoverage"),
            executable_lines=_require_int(mapping, "executable_lines", "FunctionCoverage"),
            covered_lines=_require_int(mapping, "covered_lines", "FunctionCoverage"),
            coverage_percent=_require_float(mapping, "coverage_percent", "FunctionCoverage"),
        )


@dataclass(frozen=True)
class FileCoverage:
    """Metryki i szczegółowe pokrycie pojedynczego pliku źródłowego."""

    path: str
    total_lines: int
    executable_lines: int
    covered_lines: int
    uncovered_lines: int
    coverage_percent: float
    functions: tuple[FunctionCoverage, ...]
    lines: tuple[LineCoverage, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serializuje raport pliku do słownika zgodnego z kontraktem JSON."""
        return {
            "path": self.path,
            "total_lines": self.total_lines,
            "executable_lines": self.executable_lines,
            "covered_lines": self.covered_lines,
            "uncovered_lines": self.uncovered_lines,
            "coverage_percent": self.coverage_percent,
            "functions": [fn.to_dict() for fn in self.functions],
            "lines": [line.to_dict() for line in self.lines],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Deserializuje i waliduje raport pokrycia pliku ze słownika JSON."""
        mapping = _require_mapping(data, "FileCoverage")
        raw_functions = _require_list(mapping, "functions", "FileCoverage")
        raw_lines = _require_list(mapping, "lines", "FileCoverage")
        return cls(
            path=_require_str(mapping, "path", "FileCoverage"),
            total_lines=_require_int(mapping, "total_lines", "FileCoverage"),
            executable_lines=_require_int(mapping, "executable_lines", "FileCoverage"),
            covered_lines=_require_int(mapping, "covered_lines", "FileCoverage"),
            uncovered_lines=_require_int(mapping, "uncovered_lines", "FileCoverage"),
            coverage_percent=_require_float(mapping, "coverage_percent", "FileCoverage"),
            functions=tuple(FunctionCoverage.from_dict(item) for item in raw_functions),
            lines=tuple(LineCoverage.from_dict(item) for item in raw_lines),
        )


@dataclass(frozen=True)
class CoverageSummary:
    """Zagregowane metryki pokrycia oraz statystyki testów całego projektu."""

    total_files: int
    total_executable_lines: int
    covered_lines: int
    uncovered_lines: int
    coverage_percent: float
    tests_executed: int
    tests_passed: int
    tests_failed: int

    def to_dict(self) -> dict[str, Any]:
        """Serializuje podsumowanie projektu do słownika zgodnego z kontraktem JSON."""
        return {
            "total_files": self.total_files,
            "total_executable_lines": self.total_executable_lines,
            "covered_lines": self.covered_lines,
            "uncovered_lines": self.uncovered_lines,
            "coverage_percent": self.coverage_percent,
            "tests_executed": self.tests_executed,
            "tests_passed": self.tests_passed,
            "tests_failed": self.tests_failed,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Deserializuje i waliduje zagregowane podsumowanie pokrycia z JSON."""
        mapping = _require_mapping(data, "CoverageSummary")
        return cls(
            total_files=_require_int(mapping, "total_files", "CoverageSummary"),
            total_executable_lines=_require_int(
                mapping, "total_executable_lines", "CoverageSummary"
            ),
            covered_lines=_require_int(mapping, "covered_lines", "CoverageSummary"),
            uncovered_lines=_require_int(mapping, "uncovered_lines", "CoverageSummary"),
            coverage_percent=_require_float(mapping, "coverage_percent", "CoverageSummary"),
            tests_executed=_require_int(mapping, "tests_executed", "CoverageSummary"),
            tests_passed=_require_int(mapping, "tests_passed", "CoverageSummary"),
            tests_failed=_require_int(mapping, "tests_failed", "CoverageSummary"),
        )


@dataclass(frozen=True)
class AnalysisReport:
    """Kompletny raport analizy pokrycia kodu zgodny ze sztywnym kontraktem API."""

    analysis_id: str
    repo_url: str
    commit_hash: str | None
    language: str
    status: AnalysisStatus
    created_at: str
    execution_time_ms: int
    error_message: str | None
    summary: CoverageSummary
    files: tuple[FileCoverage, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serializuje cały raport analizy do słownika gotowego pod JSON."""
        return {
            "analysis_id": self.analysis_id,
            "repo_url": self.repo_url,
            "commit_hash": self.commit_hash,
            "language": self.language,
            "status": self.status.value,
            "created_at": self.created_at,
            "execution_time_ms": self.execution_time_ms,
            "error_message": self.error_message,
            "summary": self.summary.to_dict(),
            "files": [file_cov.to_dict() for file_cov in self.files],
        }

    def to_json(self, indent: int | None = 2) -> str:
        """Serializuje raport do sformatowanego ciągu JSON (UTF-8 bez eskejpowania)."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: Any) -> Self:
        """Deserializuje i waliduje pełny raport analizy ze słownika JSON."""
        mapping = _require_mapping(data, "AnalysisReport")
        raw_files = _require_list(mapping, "files", "AnalysisReport")
        return cls(
            analysis_id=_require_str(mapping, "analysis_id", "AnalysisReport"),
            repo_url=_require_str(mapping, "repo_url", "AnalysisReport"),
            commit_hash=_require_optional_str(mapping, "commit_hash", "AnalysisReport"),
            language=_require_str(mapping, "language", "AnalysisReport"),
            status=AnalysisStatus(_require_str(mapping, "status", "AnalysisReport")),
            created_at=_require_str(mapping, "created_at", "AnalysisReport"),
            execution_time_ms=_require_int(mapping, "execution_time_ms", "AnalysisReport"),
            error_message=_require_optional_str(mapping, "error_message", "AnalysisReport"),
            summary=CoverageSummary.from_dict(
                _require_key(mapping, "summary", "AnalysisReport")
            ),
            files=tuple(FileCoverage.from_dict(item) for item in raw_files),
        )

    @classmethod
    def from_json(cls, raw_json: str) -> Self:
        """Parsuje i waliduje ciąg JSON, zwracając instancję `AnalysisReport`."""
        if not isinstance(raw_json, str) or not raw_json.strip():
            raise ValueError("Wyjście JSON raportu jest puste.")
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError as error:
            raise ValueError(f"Niepoprawny format JSON raportu: {error.msg}") from error
        return cls.from_dict(payload)
