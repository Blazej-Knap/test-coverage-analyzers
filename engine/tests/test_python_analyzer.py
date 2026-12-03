"""Testy jednostkowe dla wzorca Strategia i analizatora `PythonCoverageAnalyzer`."""

import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from engine.base import (
    AnalysisTimeoutError,
    AnalyzerRegistry,
    CoverageAnalyzer,
    NoSourceFilesError,
    NoTestsFoundError,
)
from engine.models import AnalysisStatus, LineStatus
from engine.python_analyzer import PythonCoverageAnalyzer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MINI_CALC_PATH = PROJECT_ROOT / "sample_repos" / "mini_calc"


class TestCoverageStrategyBase(unittest.TestCase):
    """Weryfikuje klasę bazową `CoverageAnalyzer` oraz rejestr `AnalyzerRegistry`."""

    def test_abstract_base_cannot_be_instantiated(self) -> None:
        """Abstrakcyjna strategia `CoverageAnalyzer` nie może być tworzona bezpośrednio."""
        with self.assertRaises(TypeError):
            CoverageAnalyzer()  # type: ignore[abstract]

    def test_calculate_coverage_percent_and_validation(self) -> None:
        """Sprawdza zaokrąglanie procentów, przypadek 0/0 oraz odrzucanie błędnych danych."""
        self.assertEqual(CoverageAnalyzer.calculate_coverage_percent(0, 0), 100.0)
        self.assertEqual(CoverageAnalyzer.calculate_coverage_percent(17, 19), 89.47)
        self.assertEqual(CoverageAnalyzer.calculate_coverage_percent(0, 5), 0.0)
        self.assertEqual(CoverageAnalyzer.calculate_coverage_percent(4, 4), 100.0)

        with self.assertRaises(ValueError):
            CoverageAnalyzer.calculate_coverage_percent(-1, 5)
        with self.assertRaises(ValueError):
            CoverageAnalyzer.calculate_coverage_percent(6, 5)

    def test_classify_line_status(self) -> None:
        """Weryfikuje spójną klasyfikację linii na covered, uncovered i non_executable."""
        executable = frozenset({2, 3})
        executed = frozenset({2})

        self.assertEqual(
            CoverageAnalyzer.classify_line_status(1, executable, executed),
            LineStatus.NON_EXECUTABLE,
        )
        self.assertEqual(
            CoverageAnalyzer.classify_line_status(2, executable, executed),
            LineStatus.COVERED,
        )
        self.assertEqual(
            CoverageAnalyzer.classify_line_status(3, executable, executed),
            LineStatus.UNCOVERED,
        )

    def test_registry_registers_and_resolves_strategy(self) -> None:
        """Sprawdza polimorficzny dostęp do strategii poprzez `AnalyzerRegistry`."""
        registry = AnalyzerRegistry()
        analyzer = PythonCoverageAnalyzer()
        registry.register(analyzer)

        self.assertEqual(registry.supported_languages(), ("python",))
        resolved: CoverageAnalyzer = registry.get("Python")
        self.assertIs(resolved, analyzer)

        with self.assertRaises(ValueError):
            registry.get("rust")


class TestPythonCoverageAnalyzer(unittest.TestCase):
    """Testy dynamicznego śledzenia `sys.settrace` i generowania raportów."""

    def setUp(self) -> None:
        """Tworzy nową instancję analizatora przed każdym testem."""
        self.analyzer = PythonCoverageAnalyzer()

    def test_analyze_sample_mini_calc_end_to_end(self) -> None:
        """Weryfikuje kompletne pokrycie projektu, plików, funkcji i linii na mini_calc."""
        report = self.analyzer.analyze(MINI_CALC_PATH)

        # Weryfikacja metadanych raportu.
        self.assertEqual(report.language, "python")
        self.assertEqual(report.status, AnalysisStatus.COMPLETED)
        self.assertEqual(report.repo_url, "")
        self.assertIsNone(report.commit_hash)
        self.assertIsNone(report.error_message)
        self.assertTrue(report.created_at.endswith("Z"))
        self.assertGreaterEqual(report.execution_time_ms, 0)

        # Weryfikacja podsumowania projektu (src/__init__.py + src/calculator.py).
        self.assertEqual(report.summary.total_files, 2)
        self.assertEqual(report.summary.total_executable_lines, 19)
        self.assertEqual(report.summary.covered_lines, 17)
        self.assertEqual(report.summary.uncovered_lines, 2)
        self.assertEqual(report.summary.coverage_percent, 89.47)
        self.assertEqual(report.summary.tests_executed, 5)
        self.assertEqual(report.summary.tests_passed, 5)
        self.assertEqual(report.summary.tests_failed, 0)

        # Ścieżki plików w raporcie muszą być w formacie POSIX i bez katalogu tests/.
        files_by_path = {file_cov.path: file_cov for file_cov in report.files}
        self.assertEqual(
            list(files_by_path.keys()),
            ["src/__init__.py", "src/calculator.py"],
        )

        # Pusty __init__.py (sam docstring) ma 0 linii wykonywalnych i 100.0% pokrycia.
        init_cov = files_by_path["src/__init__.py"]
        self.assertEqual(init_cov.executable_lines, 0)
        self.assertEqual(init_cov.covered_lines, 0)
        self.assertEqual(init_cov.uncovered_lines, 0)
        self.assertEqual(init_cov.coverage_percent, 100.0)

        # Szczegółowa weryfikacja src/calculator.py.
        calc_cov = files_by_path["src/calculator.py"]
        self.assertEqual(calc_cov.total_lines, 49)
        self.assertEqual(calc_cov.executable_lines, 19)
        self.assertEqual(calc_cov.covered_lines, 17)
        self.assertEqual(calc_cov.uncovered_lines, 2)
        self.assertEqual(calc_cov.coverage_percent, 89.47)

        # Weryfikacja pokrycia poszczególnych funkcji (wyłącznie ciało bez nagłówka `def`).
        functions_by_name = {fn.name: fn for fn in calc_cov.functions}
        self.assertEqual(functions_by_name["add"].executable_lines, 1)
        self.assertEqual(functions_by_name["add"].covered_lines, 1)
        self.assertEqual(functions_by_name["add"].coverage_percent, 100.0)
        self.assertEqual(functions_by_name["divide"].executable_lines, 3)
        self.assertEqual(functions_by_name["divide"].covered_lines, 2)
        self.assertEqual(functions_by_name["divide"].coverage_percent, 66.67)
        self.assertEqual(functions_by_name["weighted_sum"].executable_lines, 2)
        self.assertEqual(functions_by_name["weighted_sum"].covered_lines, 2)
        self.assertEqual(functions_by_name["weighted_sum"].coverage_percent, 100.0)
        self.assertEqual(functions_by_name["classify_number"].executable_lines, 5)
        self.assertEqual(functions_by_name["classify_number"].covered_lines, 4)
        self.assertEqual(functions_by_name["classify_number"].coverage_percent, 80.0)
        self.assertEqual(functions_by_name["MemoryCalculator.power"].start_line, 46)
        self.assertEqual(functions_by_name["MemoryCalculator.power"].executable_lines, 1)
        self.assertEqual(functions_by_name["MemoryCalculator.power"].covered_lines, 1)
        self.assertEqual(
            functions_by_name["MemoryCalculator.power"].coverage_percent, 100.0
        )

        # Weryfikacja statusów kluczowych linii (import-time, pokryte, niepokryte, docstring).
        lines_by_no = {line.line_number: line for line in calc_cov.lines}
        self.assertEqual(lines_by_no[1].status, LineStatus.NON_EXECUTABLE)
        self.assertEqual(lines_by_no[7].status, LineStatus.NON_EXECUTABLE)
        self.assertEqual(lines_by_no[11].status, LineStatus.COVERED)
        self.assertEqual(lines_by_no[13].status, LineStatus.COVERED)
        self.assertEqual(lines_by_no[19].status, LineStatus.UNCOVERED)
        self.assertEqual(lines_by_no[38].status, LineStatus.UNCOVERED)
        self.assertEqual(lines_by_no[43].status, LineStatus.COVERED)
        self.assertEqual(lines_by_no[46].status, LineStatus.COVERED)
        self.assertEqual(lines_by_no[47].status, LineStatus.COVERED)

        # Weryfikacja poprawności serializacji JSON i czyszczenia tracera.
        parsed_json = json.loads(report.to_json())
        self.assertEqual(parsed_json["summary"]["coverage_percent"], 89.47)
        self.assertIsNone(sys.gettrace())

    def test_repeated_analysis_isolates_sys_modules_and_sys_path(self) -> None:
        """Wielokrotna analiza tego samego projektu zwraca identyczny wynik bez wycieków."""
        path_before = list(sys.path)

        first = self.analyzer.analyze(MINI_CALC_PATH)
        second = self.analyzer.analyze(MINI_CALC_PATH)

        self.assertEqual(first.summary, second.summary)
        self.assertEqual(first.files, second.files)
        self.assertEqual(sys.path, path_before)
        self.assertNotIn("src.calculator", sys.modules)
        self.assertIsNone(sys.gettrace())

    def test_excludes_test_files_and_ignored_directories(self) -> None:
        """Pomija katalogi tests/, venv/, .git/ oraz pliki test_*.py i *_test.py."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "math_ops.py").write_text(
                textwrap.dedent(
                    """\
                    def double(x: int) -> int:
                        return x * 2
                    """
                ),
                encoding="utf-8",
            )
            # Plik testowy ze schematem *_test.py w katalogu głównym.
            (root / "math_ops_test.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from math_ops import double

                    class TestMathOps(unittest.TestCase):
                        def test_double(self) -> None:
                            self.assertEqual(double(4), 8)
                    """
                ),
                encoding="utf-8",
            )
            # Katalogi techniczne, które muszą zostać całkowicie pominięte.
            (root / "venv" / "lib").mkdir(parents=True)
            (root / "venv" / "lib" / "third_party.py").write_text(
                "x = 1\n", encoding="utf-8"
            )
            (root / ".git").mkdir()
            (root / ".git" / "hook.py").write_text("y = 2\n", encoding="utf-8")

            report = self.analyzer.analyze(root)

            self.assertEqual([f.path for f in report.files], ["math_ops.py"])
            self.assertEqual(report.summary.coverage_percent, 100.0)
            self.assertEqual(report.summary.tests_executed, 1)
            self.assertEqual(report.summary.tests_passed, 1)

    def test_discovers_tests_in_tests_dir_without_init_file(self) -> None:
        """Odkrywa testy w katalogu `tests/` nawet bez pliku `tests/__init__.py`."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "app.py").write_text(
                "def greet(name: str) -> str:\n    return f'Cześć {name}'\n",
                encoding="utf-8",
            )
            tests_dir = root / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_app.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from app import greet

                    class TestGreet(unittest.TestCase):
                        def test_greet(self) -> None:
                            self.assertEqual(greet("Jan"), "Cześć Jan")
                    """
                ),
                encoding="utf-8",
            )

            report = self.analyzer.analyze(root)

            self.assertEqual(report.summary.tests_executed, 1)
            self.assertEqual(report.summary.tests_passed, 1)
            self.assertEqual(report.summary.coverage_percent, 100.0)

    def test_supports_pep517_src_layout_and_cleans_sys_path(self) -> None:
        """Obsługuje projekty w układzie PEP 517 (`src/` bez `__init__.py`) i czyści `sys.path`."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            pkg_dir = root / "src" / "demo_pkg"
            pkg_dir.mkdir(parents=True)
            (pkg_dir / "__init__.py").write_text(
                '"""Pakiet demonstracyjny w układzie src-layout."""\n',
                encoding="utf-8",
            )
            (pkg_dir / "ops.py").write_text(
                textwrap.dedent(
                    """\
                    def multiply(a: int, b: int) -> int:
                        if b == 0:
                            return 0
                        return a * b
                    """
                ),
                encoding="utf-8",
            )

            tests_dir = root / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_ops.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from demo_pkg.ops import multiply

                    class TestOps(unittest.TestCase):
                        def test_multiply_nonzero(self) -> None:
                            self.assertEqual(multiply(3, 4), 12)
                    """
                ),
                encoding="utf-8",
            )

            path_before = list(sys.path)
            report = self.analyzer.analyze(root)

            files_by_path = {file_cov.path: file_cov for file_cov in report.files}
            self.assertEqual(
                list(files_by_path.keys()),
                ["src/demo_pkg/__init__.py", "src/demo_pkg/ops.py"],
            )
            self.assertEqual(report.summary.tests_executed, 1)
            self.assertEqual(report.summary.tests_passed, 1)
            self.assertEqual(report.summary.tests_failed, 0)
            self.assertEqual(report.summary.total_executable_lines, 4)
            self.assertEqual(report.summary.covered_lines, 3)
            self.assertEqual(report.summary.uncovered_lines, 1)
            self.assertEqual(report.summary.coverage_percent, 75.0)

            ops_lines = {line.line_number: line.status for line in files_by_path["src/demo_pkg/ops.py"].lines}
            self.assertEqual(ops_lines[1], LineStatus.COVERED)
            self.assertEqual(ops_lines[3], LineStatus.UNCOVERED)
            self.assertEqual(ops_lines[4], LineStatus.COVERED)

            # Weryfikacja pełnego sprzątania sys.path, sys.modules oraz sys.settrace.
            self.assertEqual(sys.path, path_before)
            self.assertNotIn(str(root), sys.path)
            self.assertNotIn(str(root / "src"), sys.path)
            self.assertNotIn("demo_pkg", sys.modules)
            self.assertNotIn("demo_pkg.ops", sys.modules)
            self.assertIsNone(sys.gettrace())

    def test_failing_tests_report_failure_counts_and_coverage(self) -> None:
        """Nieudane testy są poprawnie zliczane bez utraty metryk pokrycia."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "logic.py").write_text(
                textwrap.dedent(
                    """\
                    def is_even(n: int) -> bool:
                        if n % 2 == 0:
                            return True
                        return False
                    """
                ),
                encoding="utf-8",
            )
            (root / "test_logic.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from logic import is_even

                    class TestLogic(unittest.TestCase):
                        def test_passing(self) -> None:
                            self.assertTrue(is_even(4))

                        def test_failing(self) -> None:
                            self.assertTrue(is_even(3))
                    """
                ),
                encoding="utf-8",
            )

            report = self.analyzer.analyze(root)

            self.assertEqual(report.summary.tests_executed, 2)
            self.assertEqual(report.summary.tests_passed, 1)
            self.assertEqual(report.summary.tests_failed, 1)
            self.assertEqual(report.summary.coverage_percent, 100.0)
            self.assertIsNone(sys.gettrace())

    def test_timeout_aborts_infinite_loop_and_clears_trace(self) -> None:
        """Przekroczenie timeoutu przerywa nieskończoną pętlę i wyłącza `sys.settrace`."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "looper.py").write_text(
                textwrap.dedent(
                    """\
                    def spin_forever() -> None:
                        counter = 0
                        while True:
                            counter += 1
                    """
                ),
                encoding="utf-8",
            )
            (root / "test_looper.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from looper import spin_forever

                    class TestLooper(unittest.TestCase):
                        def test_infinite(self) -> None:
                            spin_forever()
                    """
                ),
                encoding="utf-8",
            )

            fast_analyzer = PythonCoverageAnalyzer(timeout_seconds=0.15)
            path_before = list(sys.path)

            with self.assertRaises(AnalysisTimeoutError):
                fast_analyzer.analyze(root)

            # Blok finally musi zawsze wyłączyć tracer i przywrócić środowisko.
            self.assertIsNone(sys.gettrace())
            self.assertEqual(sys.path, path_before)
            self.assertNotIn("looper", sys.modules)

    def test_fail_fast_errors_and_guaranteed_trace_cleanup(self) -> None:
        """Weryfikuje jawne błędy dla niepoprawnych wejść oraz brak aktywnego tracera."""
        with self.assertRaises(ValueError):
            PythonCoverageAnalyzer(timeout_seconds=0)

        with self.assertRaises(FileNotFoundError):
            self.analyzer.analyze(Path("nieistniejacy_katalog_projektu_xyz"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)

            # Ścieżka wskazująca plik zamiast katalogu.
            single_file = root / "plik.txt"
            single_file.write_text("dane", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.analyzer.analyze(single_file)

            # Katalog bez plików .py.
            empty_proj = root / "empty_proj"
            empty_proj.mkdir()
            with self.assertRaises(NoSourceFilesError):
                self.analyzer.analyze(empty_proj)

            # Projekt bez testów jednostkowych.
            no_tests_proj = root / "no_tests"
            no_tests_proj.mkdir()
            (no_tests_proj / "mod.py").write_text("x = 1\n", encoding="utf-8")
            with self.assertRaises(NoTestsFoundError):
                self.analyzer.analyze(no_tests_proj)
            self.assertIsNone(sys.gettrace())

            # Błąd składni w pliku źródłowym.
            broken_proj = root / "broken"
            broken_proj.mkdir()
            (broken_proj / "bad.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
            with self.assertRaises(SyntaxError):
                self.analyzer.analyze(broken_proj)
            self.assertIsNone(sys.gettrace())

    def test_excludes_deps_directory_from_ast_scan_and_test_collection(self) -> None:
        """Pomija katalog `.deps/` w analizie AST, raportowaniu i zbieraniu testów."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            # Izolowane zależności w `.deps/` (w tym plik testowy i uszkodzony plik vendor).
            deps_dir = root / ".deps"
            deps_dir.mkdir()
            (deps_dir / "ext_helper_pkg.py").write_text(
                "def triple(value: int) -> int:\n    return value * 3\n",
                encoding="utf-8",
            )
            (deps_dir / "test_ext_helper_pkg.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest

                    class TestVendorShouldBeIgnored(unittest.TestCase):
                        def test_fail_if_collected(self) -> None:
                            self.fail("Test z katalogu .deps nie może zostać uruchomiony.")
                    """
                ),
                encoding="utf-8",
            )
            # Błędna składnia wewnątrz `.deps/` nie może przerwać skanowania AST projektu.
            (deps_dir / "broken_vendor.py").write_text("def broken(:\n", encoding="utf-8")

            # Właściwy kod źródłowy projektu korzystający z zależności z `.deps/`.
            (root / "app.py").write_text(
                textwrap.dedent(
                    """\
                    from ext_helper_pkg import triple

                    def compute(value: int) -> int:
                        return triple(value) + 1
                    """
                ),
                encoding="utf-8",
            )
            tests_dir = root / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_app.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from app import compute

                    class TestApp(unittest.TestCase):
                        def test_compute(self) -> None:
                            self.assertEqual(compute(4), 13)
                    """
                ),
                encoding="utf-8",
            )

            # Symulujemy `PYTHONPATH` z sandboxa udostępniający katalog `.deps/`.
            original_sys_path = list(sys.path)
            sys.path.append(str(deps_dir))
            try:
                for runner_mode in ("unittest", "pytest"):
                    analyzer = PythonCoverageAnalyzer(test_runner=runner_mode)
                    report = analyzer.analyze(root)

                    self.assertEqual([f.path for f in report.files], ["app.py"])
                    self.assertEqual(report.summary.total_files, 1)
                    self.assertEqual(report.summary.tests_executed, 1)
                    self.assertEqual(report.summary.tests_passed, 1)
                    self.assertEqual(report.summary.tests_failed, 0)
                    self.assertEqual(report.summary.coverage_percent, 100.0)
            finally:
                sys.path[:] = original_sys_path
                sys.modules.pop("ext_helper_pkg", None)

    def test_restores_previous_sys_settrace_on_success_and_error(self) -> None:
        """Zapisuje i przywraca zewnętrzny `sys.settrace` po sukcesie oraz błędzie analizy."""
        def outer_trace(frame: object, event: str, arg: object) -> object:
            _ = (frame, event, arg)
            return outer_trace

        sys.settrace(outer_trace)
        try:
            report = self.analyzer.analyze(MINI_CALC_PATH)
            self.assertEqual(report.status, AnalysisStatus.COMPLETED)
            self.assertIs(sys.gettrace(), outer_trace)

            with tempfile.TemporaryDirectory() as tmp_dir:
                no_tests_dir = Path(tmp_dir)
                (no_tests_dir / "only_src.py").write_text("x = 1\n", encoding="utf-8")
                with self.assertRaises(NoTestsFoundError):
                    self.analyzer.analyze(no_tests_dir)
                self.assertIs(sys.gettrace(), outer_trace)
        finally:
            sys.settrace(None)

    def test_universal_subdir_sys_path_resilient_collection_and_sys_modules_isolation(
        self,
    ) -> None:
        """Automatycznie dodaje `<subdir>` dla `<subdir>/tests`, izoluje `sys.modules` i omija błędy kolekcji."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)

            # 1. Dowolny podprojekt z własnym katalogiem `tests/` importujący `app.*`.
            service_app = root / "billing_service" / "app"
            service_app.mkdir(parents=True)
            (service_app / "__init__.py").write_text("", encoding="utf-8")
            (service_app / "calc.py").write_text(
                "def add_tax(amount: int) -> int:\n    return amount + 23\n",
                encoding="utf-8",
            )
            service_tests = root / "billing_service" / "tests"
            service_tests.mkdir(parents=True)
            (service_tests / "test_calc.py").write_text(
                textwrap.dedent(
                    """\
                    from app.calc import add_tax

                    def test_add_tax() -> None:
                        assert add_tax(100) == 123
                    """
                ),
                encoding="utf-8",
            )

            # 2. Pakiet o nazwie `engine` kolidujący z pakietem samego analizatora w `sys.modules`.
            target_engine = root / "engine"
            target_engine.mkdir()
            (target_engine / "__init__.py").write_text("", encoding="utf-8")
            (target_engine / "custom_mod.py").write_text(
                "def ping() -> str:\n    return 'pong'\n",
                encoding="utf-8",
            )
            root_tests = root / "tests"
            root_tests.mkdir()
            (root_tests / "test_custom_engine.py").write_text(
                textwrap.dedent(
                    """\
                    from engine.custom_mod import ping

                    def test_ping() -> None:
                        assert ping() == 'pong'
                    """
                ),
                encoding="utf-8",
            )

            # 3. Uszkodzony plik testowy nie może zablokować kolekcji pozostałych testów.
            examples_dir = root / "examples"
            examples_dir.mkdir()
            (examples_dir / "test_broken_example.py").write_text(
                "import nonexistent_demo_dependency_xyz\n\ndef test_never_runs() -> None:\n    pass\n",
                encoding="utf-8",
            )

            host_engine_module = sys.modules["engine"]
            path_before = list(sys.path)

            report = PythonCoverageAnalyzer(test_runner="pytest").analyze(root)

            files_by_path = {file_cov.path: file_cov for file_cov in report.files}
            self.assertEqual(files_by_path["billing_service/app/calc.py"].coverage_percent, 100.0)
            self.assertEqual(files_by_path["engine/custom_mod.py"].coverage_percent, 100.0)
            self.assertEqual(report.summary.tests_executed, 2)
            self.assertEqual(report.summary.tests_passed, 2)
            self.assertEqual(report.summary.tests_failed, 0)

            # Pełne przywrócenie środowiska procesu po analizie.
            self.assertIs(sys.modules["engine"], host_engine_module)
            self.assertNotIn("app", sys.modules)
            self.assertNotIn("engine.custom_mod", sys.modules)
            self.assertEqual(sys.path, path_before)
            self.assertIsNone(sys.gettrace())

    def test_uncalled_imported_functions_report_zero_percent_while_file_keeps_def_headers(
        self,
    ) -> None:
        """Niewywołane funkcje (w tym `@classmethod` i wieloliniowe `def`) mają 0.0% pokrycia."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "sample_mod.py").write_text(
                textwrap.dedent(
                    '''\
                    def called_helper(value: int) -> int:
                        return value + 1


                    def unused_simple(x: int) -> int:
                        """Funkcja nigdy niewywołana."""
                        doubled = x * 2
                        return doubled


                    def unused_multiline(
                        first: int,
                        second: int,
                    ) -> int:
                        total = first + second
                        return total


                    class Factory:
                        @classmethod
                        def unused_classmethod(
                            cls,
                            raw: str,
                        ) -> str:
                            """Metoda klasowa niewywołana."""
                            cleaned = raw.strip()
                            return cleaned
                    '''
                ),
                encoding="utf-8",
            )
            (root / "test_sample_mod.py").write_text(
                textwrap.dedent(
                    """\
                    import unittest
                    from sample_mod import called_helper

                    class TestSampleMod(unittest.TestCase):
                        def test_called_helper(self) -> None:
                            self.assertEqual(called_helper(4), 5)
                    """
                ),
                encoding="utf-8",
            )

            report = self.analyzer.analyze(root)

            self.assertEqual(len(report.files), 1)
            file_cov = report.files[0]
            functions_by_name = {fn.name: fn for fn in file_cov.functions}

            # Wywołana funkcja ma 100% pokrycia.
            self.assertEqual(functions_by_name["called_helper"].start_line, 1)
            self.assertEqual(functions_by_name["called_helper"].executable_lines, 1)
            self.assertEqual(functions_by_name["called_helper"].covered_lines, 1)
            self.assertEqual(functions_by_name["called_helper"].coverage_percent, 100.0)

            # Zwykła niewywołana funkcja ma 0.0%, ale `start_line` wskazuje linię `def`.
            self.assertEqual(functions_by_name["unused_simple"].start_line, 5)
            self.assertEqual(functions_by_name["unused_simple"].executable_lines, 2)
            self.assertEqual(functions_by_name["unused_simple"].covered_lines, 0)
            self.assertEqual(functions_by_name["unused_simple"].coverage_percent, 0.0)

            # Funkcja z wieloliniową sygnaturą `def` ma 0.0% i `start_line` na początku `def`.
            self.assertEqual(functions_by_name["unused_multiline"].start_line, 11)
            self.assertEqual(functions_by_name["unused_multiline"].executable_lines, 2)
            self.assertEqual(functions_by_name["unused_multiline"].covered_lines, 0)
            self.assertEqual(functions_by_name["unused_multiline"].coverage_percent, 0.0)

            # Metoda z `@classmethod` i wieloliniowym `def` ma 0.0%, a `start_line` wskazuje dekorator.
            cls_method = functions_by_name["Factory.unused_classmethod"]
            self.assertEqual(cls_method.start_line, 20)
            self.assertEqual(cls_method.end_line, 27)
            self.assertEqual(cls_method.executable_lines, 2)
            self.assertEqual(cls_method.covered_lines, 0)
            self.assertEqual(cls_method.coverage_percent, 0.0)

            # Poziom pliku nadal wlicza nagłówki `def`, `class` i dekoratory jako pokryte linie modułu.
            self.assertEqual(file_cov.executable_lines, 13)
            self.assertEqual(file_cov.covered_lines, 7)
            self.assertEqual(file_cov.uncovered_lines, 6)
            lines_by_no = {line.line_number: line.status for line in file_cov.lines}
            self.assertEqual(lines_by_no[5], LineStatus.COVERED)
            self.assertEqual(lines_by_no[11], LineStatus.COVERED)
            self.assertEqual(lines_by_no[20], LineStatus.COVERED)
            self.assertEqual(lines_by_no[21], LineStatus.COVERED)
            self.assertEqual(lines_by_no[7], LineStatus.UNCOVERED)
            self.assertEqual(lines_by_no[15], LineStatus.UNCOVERED)
            self.assertEqual(lines_by_no[26], LineStatus.UNCOVERED)


if __name__ == "__main__":
    unittest.main()
