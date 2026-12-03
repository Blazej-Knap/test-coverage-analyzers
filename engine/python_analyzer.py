"""Strategia analizy pokrycia kodu dla projektów w języku Python.

Moduł implementuje klasę `PythonCoverageAnalyzer(CoverageAnalyzer)`, która łączy
statyczną analizę drzewa AST (`AstAnalyzer`) z dynamicznym śledzeniem wykonania
opartym bezpośrednio na wbudowanym mechanizmie `sys.settrace`.
"""

import contextlib
import importlib
import importlib.util
import io
import os
import site
import sys
import sysconfig
import time
import unittest
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any, Callable, Literal

from engine.ast_analyzer import AstAnalysisResult, AstAnalyzer
from engine.base import (
    AnalysisTimeoutError,
    CoverageAnalyzer,
    NoSourceFilesError,
    NoTestsFoundError,
)
from engine.models import (
    AnalysisReport,
    AnalysisStatus,
    CoverageSummary,
    FileCoverage,
    FunctionCoverage,
    LineCoverage,
)

# Typ funkcji zwrotnej dla sys.settrace (rekurencyjna sygnatura z biblioteki standardowej).
TraceFunction = Callable[[FrameType, str, Any], Any]
TestRunnerMode = Literal["auto", "unittest", "pytest"]

# Nazwa izolowanego katalogu zależności przygotowywanego przez workera dla sandboxa.
DEPS_DIR_NAME = ".deps"

# Katalogi techniczne wykluczane ze skanowania plików źródłowych.
IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        "venv",
        ".venv",
        "env",
        ".tox",
        ".pytest_cache",
        ".mypy_cache",
        "node_modules",
        "build",
        "dist",
        "site-packages",
        DEPS_DIR_NAME,
    }
)

# Katalogi traktowane jako zawierające wyłącznie kod testowy.
TEST_DIRS: frozenset[str] = frozenset({"tests", "test"})

# Wzorce nazw plików testowych wykluczanych z raportu pokrycia.
TEST_FILE_PATTERNS: tuple[str, ...] = ("test*.py", "*_test.py")


@dataclass(frozen=True)
class _SourceFileData:
    """Wewnętrzny kontener wiążący treść pliku z wynikiem jego analizy AST."""

    relative_path: str
    normalized_abs_path: str
    source_lines: tuple[str, ...]
    ast_result: AstAnalysisResult


@dataclass(frozen=True)
class _TestRunResult:
    """Wewnętrzny wynik uruchomienia zestawu testów jednostkowych."""

    tests_executed: int
    tests_passed: int
    tests_failed: int


def _normalize_path(path: Path | str) -> str:
    """Normalizuje ścieżkę dla porównań międzyplatformowych (Windows case-insensitive)."""
    return os.path.normcase(os.path.realpath(str(path)))


def _utc_timestamp_iso() -> str:
    """Zwraca bieżący znacznik czasu UTC w formacie ISO-8601 zakończonym literą Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_preserved_sys_prefixes() -> tuple[str, ...]:
    """Wyznacza prefiksy biblioteki standardowej, DLL oraz `site-packages`."""
    candidates: list[str] = []
    paths = sysconfig.get_paths()
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        value = paths.get(key)
        if value:
            candidates.append(_normalize_path(value) + os.sep)
    for prefix in (sys.base_prefix, sys.prefix):
        if prefix:
            candidates.append(_normalize_path(prefix) + os.sep)
    for site_dir in site.getsitepackages():
        if site_dir:
            candidates.append(_normalize_path(site_dir) + os.sep)
    user_site = site.getusersitepackages()
    if user_site:
        candidates.append(_normalize_path(user_site) + os.sep)
    return tuple(dict.fromkeys(candidates))


def _extract_module_paths(module: ModuleType) -> list[str]:
    """Zwraca znormalizowane ścieżki plików lub katalogów powiązanych z modułem."""
    result: list[str] = []
    mod_file = getattr(module, "__file__", None)
    if isinstance(mod_file, str) and mod_file:
        result.append(_normalize_path(mod_file))
    mod_paths = getattr(module, "__path__", None)
    if mod_paths is not None:
        for entry in list(mod_paths):
            if isinstance(entry, str) and entry:
                result.append(_normalize_path(entry))
    return result


class _PytestResultCollector:
    """Lekki plugin zbierający liczniki testów przy opcjonalnym uruchomieniu pytest."""

    def __init__(self) -> None:
        self.executed: int = 0
        self.passed: int = 0
        self.failed: int = 0

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Rejestruje wynik każdego wykonanego testu (bez użycia pluginów coverage)."""
        if report.when == "call":
            self.executed += 1
            if report.passed:
                self.passed += 1
            elif report.failed:
                self.failed += 1
        elif report.when == "setup" and report.failed:
            self.executed += 1
            self.failed += 1


class PythonCoverageAnalyzer(CoverageAnalyzer):
    """Strategia analizy pokrycia kodu Python oparta na `ast` i `sys.settrace`."""

    def __init__(
        self,
        ast_analyzer: AstAnalyzer | None = None,
        timeout_seconds: float = 60.0,
        test_runner: TestRunnerMode = "auto",
    ) -> None:
        """Inicjalizuje analizator z wstrzykiwanym parserem AST i limitem czasu."""
        if timeout_seconds <= 0:
            raise ValueError("Limit czasu analizy (timeout_seconds) musi być dodatni.")
        if test_runner not in ("auto", "unittest", "pytest"):
            raise ValueError(f"Nieobsługiwany tryb uruchamiania testów: {test_runner}")

        self._ast_analyzer = ast_analyzer if ast_analyzer is not None else AstAnalyzer()
        self._timeout_seconds = timeout_seconds
        self._test_runner: TestRunnerMode = test_runner

        # Roboczy stan pojedynczego pomiaru resetowany przed każdym uruchomieniem testów
        # i czyszczony w bloku `finally` po zakończeniu śledzenia.
        self._target_files: dict[str, str] = {}
        self._executed_lines: dict[str, set[int]] = {}
        self._frame_cache: dict[str, tuple[str | None, bool]] = {}
        self._project_root_prefix: str = ""
        self._deps_root_prefix: str = ""
        self._deadline: float = 0.0
        self._timed_out: bool = False

    def get_supported_language(self) -> str:
        """Zwraca identyfikator obsługiwanego języka programowania."""
        return "python"

    def analyze(self, project_path: Path) -> AnalysisReport:
        """Przeprowadza kompletną analizę AST + `sys.settrace` i zwraca raport."""
        start_time = time.perf_counter()
        project_root = self._validate_project_path(project_path)
        source_files = self._discover_source_files(project_root)

        if not source_files:
            raise NoSourceFilesError(
                f"Nie znaleziono plików źródłowych Pythona w katalogu: {project_root}"
            )

        sources_by_rel = self._analyze_sources(project_root, source_files)
        target_files = {
            data.normalized_abs_path: data.relative_path
            for data in sources_by_rel.values()
        }

        test_result, executed_by_rel = self._run_tests_with_trace(
            project_root=project_root,
            target_files=target_files,
        )

        if test_result.tests_executed == 0:
            raise NoTestsFoundError(
                f"Nie znaleziono żadnych testów jednostkowych w katalogu: {project_root}"
            )

        execution_time_ms = int(round((time.perf_counter() - start_time) * 1000))
        return self._build_report(
            sources_by_rel=sources_by_rel,
            executed_by_rel=executed_by_rel,
            test_result=test_result,
            execution_time_ms=execution_time_ms,
        )

    @staticmethod
    def _validate_project_path(project_path: Path) -> Path:
        """Sprawdza istnienie i typ katalogu projektu przed rozpoczęciem analizy."""
        if not project_path.exists():
            raise FileNotFoundError(f"Katalog projektu nie istnieje: {project_path}")
        if not project_path.is_dir():
            raise ValueError(f"Wskazana ścieżka nie jest katalogiem: {project_path}")
        return project_path.resolve()

    @staticmethod
    def _is_test_filename(filename: str) -> bool:
        """Sprawdza, czy nazwa pliku wskazuje na plik testowy."""
        lower = filename.lower()
        return (
            lower.startswith("test_")
            or lower.endswith("_test.py")
            or lower == "conftest.py"
        )

    def _discover_source_files(self, project_root: Path) -> list[Path]:
        """Wyszukuje pliki źródłowe `.py`, pomijając testy i katalogi techniczne."""
        discovered: list[Path] = []
        for current_root, dirnames, filenames in os.walk(project_root):
            # Odfiltrowanie katalogów technicznych i testowych w miejscu (bez schodzenia w głąb).
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name.lower() not in IGNORED_DIRS and name.lower() not in TEST_DIRS
            )
            current_dir = Path(current_root)
            for filename in sorted(filenames):
                if not filename.endswith(".py") or self._is_test_filename(filename):
                    continue
                discovered.append(current_dir / filename)

        discovered.sort(key=lambda path: path.relative_to(project_root).as_posix())
        return discovered

    def _analyze_sources(
        self,
        project_root: Path,
        source_files: list[Path],
    ) -> dict[str, _SourceFileData]:
        """Odczytuje pliki źródłowe UTF-8 i uruchamia dla nich analizę AST."""
        results: dict[str, _SourceFileData] = {}
        for file_path in source_files:
            rel_path = file_path.relative_to(project_root).as_posix()
            try:
                source = file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError as error:
                raise ValueError(
                    f"Nie udało się odczytać pliku źródłowego jako UTF-8: {file_path}"
                ) from error

            ast_result = self._ast_analyzer.analyze_source(source, filename=rel_path)
            results[rel_path] = _SourceFileData(
                relative_path=rel_path,
                normalized_abs_path=_normalize_path(file_path),
                source_lines=tuple(source.splitlines()),
                ast_result=ast_result,
            )
        return results

    def _reset_trace_state(
        self,
        project_root_norm: str,
        target_files: dict[str, str],
    ) -> None:
        """Przygotowuje prywatny stan tracera przed uruchomieniem testów."""
        self._target_files = target_files
        self._executed_lines = {rel_path: set() for rel_path in target_files.values()}
        self._frame_cache = {}
        self._project_root_prefix = project_root_norm + os.sep
        self._deps_root_prefix = (
            os.path.normcase(os.path.join(project_root_norm, DEPS_DIR_NAME)) + os.sep
        )
        self._deadline = time.monotonic() + self._timeout_seconds
        self._timed_out = False

    def _clear_trace_state(self) -> None:
        """Czyści tymczasowy stan pomiaru po zakończeniu śledzenia."""
        self._target_files = {}
        self._frame_cache = {}
        self._project_root_prefix = ""
        self._deps_root_prefix = ""
        self._deadline = 0.0

    def _check_timeout(self) -> None:
        """Przerywa analizę po przekroczeniu skonfigurowanego limitu czasu."""
        if self._timed_out or time.monotonic() > self._deadline:
            self._timed_out = True
            raise AnalysisTimeoutError(
                f"Przekroczono limit czasu analizy ({self._timeout_seconds} s)."
            )

    def _classify_frame_filename(self, co_filename: str) -> tuple[str | None, bool]:
        """Rozpoznaje plik ramki z wykorzystaniem cache i normalizacji Windows."""
        cached = self._frame_cache.get(co_filename)
        if cached is not None:
            return cached

        if not co_filename or co_filename.startswith("<"):
            result: tuple[str | None, bool] = (None, False)
        else:
            normalized = _normalize_path(co_filename)
            tracked_rel = self._target_files.get(normalized)
            in_deps = bool(self._deps_root_prefix) and normalized.startswith(
                self._deps_root_prefix
            )
            in_project = tracked_rel is not None or (
                not in_deps and normalized.startswith(self._project_root_prefix)
            )
            result = (tracked_rel, in_project)

        self._frame_cache[co_filename] = result
        return result

    def _timeout_only_callback(
        self,
        frame: FrameType,
        event: str,
        arg: Any,
    ) -> TraceFunction | None:
        """Kontroluje limit czasu w plikach testowych projektu bez rejestrowania linii."""
        self._check_timeout()
        return self._timeout_only_callback

    def _trace_callback(
        self,
        frame: FrameType,
        event: str,
        arg: Any,
    ) -> TraceFunction | None:
        """Funkcja zwrotna podpinana do `sys.settrace` zbierająca wykonane linie."""
        self._check_timeout()

        if event == "call":
            tracked_rel, in_project = self._classify_frame_filename(
                frame.f_code.co_filename
            )
            if tracked_rel is not None:
                return self._trace_callback
            # Pliki testowe projektu monitorujemy tylko pod kątem timeoutu.
            if in_project:
                return self._timeout_only_callback
            # Ramki spoza projektu (stdlib, unittest) wyłączamy zwracając None.
            return None

        if event == "line":
            tracked_rel, _ = self._classify_frame_filename(frame.f_code.co_filename)
            if tracked_rel is not None:
                self._executed_lines[tracked_rel].add(frame.f_lineno)
            return self._trace_callback

        return self._trace_callback

    @staticmethod
    def _discover_project_sys_paths(project_root: Path) -> list[str]:
        """Automatycznie wyznacza ścieżki źródłowe badanego projektu dla `sys.path`.

        Obejmuje katalog główny, opcjonalny `src/` oraz katalog nadrzędny każdego
        odkrytego katalogu testów (`tests`/`test`) poza katalogami ignorowanymi.
        """
        candidates: list[str] = [str(project_root)]
        src_dir = project_root / "src"
        if src_dir.is_dir():
            candidates.append(str(src_dir))

        for current_root, dirnames, _filenames in os.walk(project_root):
            current_dir = Path(current_root)
            next_dirs: list[str] = []
            for name in sorted(dirnames):
                lower = name.lower()
                if lower in IGNORED_DIRS:
                    continue
                if lower in TEST_DIRS:
                    # Katalog nadrzędny względem `<subdir>/tests` dodajemy do `sys.path`.
                    candidates.append(str(current_dir))
                    continue
                next_dirs.append(name)
            dirnames[:] = next_dirs

        return list(dict.fromkeys(candidates))

    @staticmethod
    def _should_stash_module(
        name: str,
        module: ModuleType | None,
        *,
        deps_root_prefix: str,
        preserved_prefixes: tuple[str, ...],
    ) -> bool:
        """Decyduje, czy moduł w `sys.modules` należy tymczasowo odłożyć przed testami.

        Zachowuje moduły wbudowane, `__main__`, bibliotekę standardową, `site-packages`
        oraz katalog `.deps`. Odkłada wszystkie moduły aplikacyjne spoza tych obszarów
        (w tym `/app/engine`, `backend` oraz wcześniejsze moduły `tests` i moduły projektu),
        aby testy zawsze importowały kod z badanego repozytorium pod aktywnym tracerem.
        """
        if module is None or name == "__main__":
            return False

        mod_paths = _extract_module_paths(module)
        if not mod_paths:
            return False

        if any(path.startswith(deps_root_prefix) for path in mod_paths):
            return False

        if all(
            any(path.startswith(prefix) for prefix in preserved_prefixes)
            for path in mod_paths
        ):
            return False

        return True

    def _stash_conflicting_modules(
        self,
        deps_root_prefix: str,
    ) -> dict[str, ModuleType]:
        """Zapisuje pełną kopię `sys.modules` i usuwa kolidujące moduły aplikacyjne."""
        original_modules = dict(sys.modules)
        preserved_prefixes = _build_preserved_sys_prefixes()

        for name, module in list(sys.modules.items()):
            if self._should_stash_module(
                name,
                module,
                deps_root_prefix=deps_root_prefix,
                preserved_prefixes=preserved_prefixes,
            ):
                sys.modules.pop(name, None)

        importlib.invalidate_caches()
        return original_modules

    @staticmethod
    def _restore_sys_modules(original_modules: dict[str, ModuleType]) -> None:
        """Usuwa moduły załadowane w czasie testów i przywraca pierwotny stan `sys.modules`."""
        for name in list(sys.modules.keys()):
            if name not in original_modules:
                sys.modules.pop(name, None)
        sys.modules.update(original_modules)
        importlib.invalidate_caches()

    def _prepare_sys_path(self, project_root: Path) -> list[str]:
        """Zapisuje bieżący `sys.path` i wstawia na początek ścieżki źródłowe projektu."""
        original_sys_path = list(sys.path)
        paths_to_add = self._discover_project_sys_paths(project_root)

        for path_entry in reversed(paths_to_add):
            sys.path.insert(0, path_entry)
        return original_sys_path

    def _run_tests_with_trace(
        self,
        project_root: Path,
        target_files: dict[str, str],
    ) -> tuple[_TestRunResult, dict[str, frozenset[int]]]:
        """Uruchamia testy z aktywnym `sys.settrace` i gwarantowanym sprzątaniem."""
        project_root_norm = _normalize_path(project_root)
        deps_root_prefix = (
            os.path.normcase(os.path.join(project_root_norm, DEPS_DIR_NAME)) + os.sep
        )

        original_sys_path = self._prepare_sys_path(project_root)
        original_modules = self._stash_conflicting_modules(deps_root_prefix)
        self._reset_trace_state(project_root_norm, target_files)

        previous_trace = sys.gettrace()
        try:
            # Przechwytujemy stdout, aby print() w testowanym kodzie nie psuł wyjścia JSON.
            with contextlib.redirect_stdout(io.StringIO()):
                # KRYTYCZNE: sys.settrace aktywujemy PRZED discover()/importem testów,
                # aby uchwycić linie wykonywane przy imporcie (def, class, import).
                sys.settrace(self._trace_callback)
                test_result = self._execute_test_runner(project_root)
        finally:
            # Gwarantowane przywrócenie poprzedniego tracera i środowiska procesu.
            sys.settrace(previous_trace)
            self._restore_sys_modules(original_modules)
            sys.path[:] = original_sys_path
            executed_snapshot = {
                rel_path: frozenset(lines)
                for rel_path, lines in self._executed_lines.items()
            }
            timed_out = self._timed_out
            self._clear_trace_state()

        if timed_out:
            raise AnalysisTimeoutError(
                f"Przekroczono limit czasu analizy ({self._timeout_seconds} s)."
            )
        return test_result, executed_snapshot

    def _execute_test_runner(self, project_root: Path) -> _TestRunResult:
        """Wybiera i uruchamia runner testów (unittest lub opcjonalny pytest)."""
        if self._test_runner == "pytest":
            return self._run_pytest_suite(project_root)

        unittest_result = self._run_unittest_suite(project_root)
        if unittest_result.tests_executed > 0 or self._test_runner == "unittest":
            return unittest_result

        # Tryb "auto": fallback do pytest wyłącznie, jeśli jest dostępny w środowisku.
        if importlib.util.find_spec("pytest") is not None:
            return self._run_pytest_suite(project_root)
        return unittest_result

    def _discover_unittest_suite(self, project_root: Path) -> unittest.TestSuite:
        """Odkrywa testy `unittest` w głównym katalogu lub katalogach `tests/`/`test/`."""
        loader = unittest.TestLoader()
        search_dirs = [project_root]
        for test_dir_name in ("tests", "test"):
            candidate = project_root / test_dir_name
            if candidate.is_dir():
                search_dirs.append(candidate)

        for start_dir in search_dirs:
            # Jeśli katalog tests/ nie ma __init__.py, musi być własnym top_level_dir.
            if start_dir != project_root and not (start_dir / "__init__.py").exists():
                top_level = start_dir
            else:
                top_level = project_root

            for pattern in TEST_FILE_PATTERNS:
                suite = loader.discover(
                    start_dir=str(start_dir),
                    pattern=pattern,
                    top_level_dir=str(top_level),
                )
                if suite.countTestCases() > 0:
                    return suite
        return unittest.TestSuite()

    def _run_unittest_suite(self, project_root: Path) -> _TestRunResult:
        """Odkrywa i uruchamia testy `unittest` z cichym strumieniem wyjściowym."""
        suite = self._discover_unittest_suite(project_root)
        if suite.countTestCases() == 0:
            return _TestRunResult(tests_executed=0, tests_passed=0, tests_failed=0)

        runner = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0)
        result = runner.run(suite)
        tests_failed = (
            len(result.failures)
            + len(result.errors)
            + len(result.unexpectedSuccesses)
        )
        tests_passed = max(0, result.testsRun - tests_failed - len(result.skipped))
        return _TestRunResult(
            tests_executed=result.testsRun,
            tests_passed=tests_passed,
            tests_failed=tests_failed,
        )

    def _run_pytest_suite(self, project_root: Path) -> _TestRunResult:
        """Uruchamia testy przez `pytest` z wyłączonym pluginem `cov` i cacheproviderem.

        Wyłączenie `-p no:cov` zapobiega nadpisywaniu hooka `sys.settrace` przez
        ewentualne zewnętrzne wtyczki, a `-p no:cacheprovider` umożliwia uruchomienie
        w systemie plików tylko do odczytu (np. wewnątrz kontenera sandbox).
        """
        if importlib.util.find_spec("pytest") is None:
            raise RuntimeError("Wybrano runner pytest, ale pakiet pytest nie jest zainstalowany.")

        import pytest  # Lokalny import: pytest jest całkowicie opcjonalny.

        collector = _PytestResultCollector()
        pytest_args = [
            str(project_root),
            "--rootdir",
            str(project_root),
            "--continue-on-collection-errors",
            "-p",
            "no:cov",
            "-p",
            "no:cacheprovider",
            "-q",
            "-s",
        ]
        deps_dir = project_root / DEPS_DIR_NAME
        if deps_dir.exists():
            pytest_args.extend(["--ignore", str(deps_dir)])
        pytest.main(pytest_args, plugins=[collector])
        return _TestRunResult(
            tests_executed=collector.executed,
            tests_passed=collector.passed,
            tests_failed=collector.failed,
        )

    def _build_function_coverages(
        self,
        ast_result: AstAnalysisResult,
        executed_lines: frozenset[int],
    ) -> tuple[FunctionCoverage, ...]:
        """Wylicza metryki pokrycia dla każdej funkcji wykrytej przez AST."""
        function_coverages: list[FunctionCoverage] = []
        for fn in ast_result.functions:
            # Agregujemy wyłącznie linie ciała funkcji (bez dekoratorów i nagłówka `def`),
            # aby zaimportowane, lecz niewywołane funkcje raportowały 0.0% pokrycia.
            fn_executable = frozenset(
                line
                for line in ast_result.executable_lines
                if fn.body_start_line <= line <= fn.end_line
            )
            fn_covered = fn_executable & executed_lines
            executable_count = len(fn_executable)
            covered_count = len(fn_covered)
            function_coverages.append(
                FunctionCoverage(
                    name=fn.name,
                    start_line=fn.start_line,
                    end_line=fn.end_line,
                    executable_lines=executable_count,
                    covered_lines=covered_count,
                    coverage_percent=self.calculate_coverage_percent(
                        covered_count, executable_count
                    ),
                )
            )
        return tuple(function_coverages)

    def _build_file_coverage(
        self,
        file_data: _SourceFileData,
        executed_lines: frozenset[int],
    ) -> FileCoverage:
        """Buduje kompletny raport pokrycia (metryki, funkcje i linie) dla pliku."""
        executable_set = file_data.ast_result.executable_lines
        covered_set = executable_set & executed_lines

        executable_count = len(executable_set)
        covered_count = len(covered_set)
        uncovered_count = executable_count - covered_count

        line_coverages = tuple(
            LineCoverage(
                line_number=line_number,
                content=content,
                status=self.classify_line_status(
                    line_number, executable_set, covered_set
                ),
            )
            for line_number, content in enumerate(file_data.source_lines, start=1)
        )

        return FileCoverage(
            path=file_data.relative_path,
            total_lines=file_data.ast_result.total_lines,
            executable_lines=executable_count,
            covered_lines=covered_count,
            uncovered_lines=uncovered_count,
            coverage_percent=self.calculate_coverage_percent(
                covered_count, executable_count
            ),
            functions=self._build_function_coverages(file_data.ast_result, covered_set),
            lines=line_coverages,
        )

    def _build_report(
        self,
        sources_by_rel: dict[str, _SourceFileData],
        executed_by_rel: dict[str, frozenset[int]],
        test_result: _TestRunResult,
        execution_time_ms: int,
    ) -> AnalysisReport:
        """Składa końcowy raport analizy zgodny ze sztywnym kontraktem JSON."""
        file_coverages = tuple(
            self._build_file_coverage(
                file_data=sources_by_rel[rel_path],
                executed_lines=executed_by_rel.get(rel_path, frozenset()),
            )
            for rel_path in sorted(sources_by_rel.keys())
        )

        total_executable = sum(file_cov.executable_lines for file_cov in file_coverages)
        total_covered = sum(file_cov.covered_lines for file_cov in file_coverages)
        total_uncovered = total_executable - total_covered

        summary = CoverageSummary(
            total_files=len(file_coverages),
            total_executable_lines=total_executable,
            covered_lines=total_covered,
            uncovered_lines=total_uncovered,
            coverage_percent=self.calculate_coverage_percent(
                total_covered, total_executable
            ),
            tests_executed=test_result.tests_executed,
            tests_passed=test_result.tests_passed,
            tests_failed=test_result.tests_failed,
        )

        return AnalysisReport(
            analysis_id=str(uuid.uuid4()),
            repo_url="",
            commit_hash=None,
            language=self.get_supported_language(),
            status=AnalysisStatus.COMPLETED,
            created_at=_utc_timestamp_iso(),
            execution_time_ms=execution_time_ms,
            error_message=None,
            summary=summary,
            files=file_coverages,
        )
