"""Testy jednostkowe dla modułu `engine.ast_analyzer`."""

import tempfile
import textwrap
import unittest
from pathlib import Path

from engine.ast_analyzer import AstAnalyzer, FunctionInfo

# Ścieżka do przykładowego pliku źródłowego w sample_repos/mini_calc/.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_CALCULATOR_PATH = PROJECT_ROOT / "sample_repos" / "mini_calc" / "src" / "calculator.py"


class TestAstAnalyzer(unittest.TestCase):
    """Zestaw testów weryfikujących poprawność statycznej analizy AST."""

    def setUp(self) -> None:
        """Przygotowuje instancję analizatora przed każdym testem."""
        self.analyzer = AstAnalyzer()

    def test_analyze_sample_mini_calc_file(self) -> None:
        """Sprawdza precyzyjne wykrycie linii i funkcji w sample_repos/mini_calc."""
        result = self.analyzer.analyze_file(SAMPLE_CALCULATOR_PATH)

        expected_lines = frozenset(
            {11, 13, 16, 18, 19, 20, 23, 26, 30, 33, 35, 36, 37, 38, 40, 43, 46, 47, 49}
        )
        expected_functions = (
            FunctionInfo(name="add", start_line=11, end_line=13, body_start_line=12),
            FunctionInfo(name="divide", start_line=16, end_line=20, body_start_line=17),
            FunctionInfo(name="weighted_sum", start_line=23, end_line=30, body_start_line=24),
            FunctionInfo(name="classify_number", start_line=33, end_line=40, body_start_line=34),
            FunctionInfo(
                name="MemoryCalculator.power",
                start_line=46,
                end_line=49,
                body_start_line=48,
            ),
        )

        self.assertEqual(result.total_lines, 49)
        self.assertEqual(result.executable_lines, expected_lines)
        self.assertEqual(result.functions, expected_functions)

    def test_ignores_docstrings_comments_and_blank_lines(self) -> None:
        """Odfiltrowuje puste linie, komentarze oraz docstringi modułu, klasy i funkcji."""
        source = textwrap.dedent(
            '''\
            """Docstring modułu
            rozbity na dwie linie.
            """

            # Komentarz globalny
            class Sample:
                """Docstring klasy."""

                def run(self) -> int:
                    """Docstring metody."""
                    # Komentarz w metodzie
                    return 42
            '''
        )

        result = self.analyzer.analyze_source(source)

        # Wykonywalne wyłącznie: class (6), def (9), return (12).
        self.assertEqual(result.executable_lines, frozenset({6, 9, 12}))
        self.assertEqual(
            result.functions,
            (FunctionInfo(name="Sample.run", start_line=9, end_line=12, body_start_line=10),),
        )

    def test_multiline_statement_counts_only_start_line(self) -> None:
        """Dla instrukcji wieloliniowej rejestruje wyłącznie linię początkową."""
        source = textwrap.dedent(
            """\
            def compute(a: int, b: int) -> int:
                total = (
                    a
                    + b
                )
                return max(
                    total,
                    0,
                )
            """
        )

        result = self.analyzer.analyze_source(source)

        # Wykonywalne: def (1), total = (2), return max( (6).
        self.assertEqual(result.executable_lines, frozenset({1, 2, 6}))

    def test_try_and_try_star_headers_are_excluded(self) -> None:
        """Pomija nagłówki `try:` (ast.Try i ast.TryStar), analizując ich wnętrze."""
        source = textwrap.dedent(
            """\
            def safe_ops(value: str) -> int:
                try:
                    parsed = int(value)
                except ValueError:
                    parsed = 0
                else:
                    parsed += 1
                finally:
                    done = True
                try:
                    raise ExceptionGroup("grupa", [ValueError("błąd")])
                except* ValueError:
                    parsed -= 1
                return parsed if done else 0
            """
        )

        result = self.analyzer.analyze_source(source)

        # Pominięte: try (2), else (6), finally (8), try (10).
        # Wliczone: def (1), parsed = int (3), except (4), parsed = 0 (5),
        # parsed += 1 (7), done = True (9), raise (11), except* (12),
        # parsed -= 1 (13), return (14).
        self.assertEqual(
            result.executable_lines,
            frozenset({1, 3, 4, 5, 7, 9, 11, 12, 13, 14}),
        )

    def test_future_import_is_excluded_while_regular_imports_remain(self) -> None:
        """Pomija `from __future__ import ...`, ale zachowuje zwykłe importy."""
        source = textwrap.dedent(
            """\
            from __future__ import annotations
            from __future__ import division
            import math
            from pathlib import Path

            value = math.sqrt(4)
            """
        )

        result = self.analyzer.analyze_source(source)

        # Pominięte linie 1 i 2 (__future__); wliczone linie 3, 4 i 6.
        self.assertEqual(result.executable_lines, frozenset({3, 4, 6}))

    def test_if_elif_else_loops_and_match_case(self) -> None:
        """Obsługuje pętle, rozgałęzienia if/elif/else oraz instrukcję match/case."""
        source = textwrap.dedent(
            """\
            def evaluate(items: list[int]) -> int:
                total = 0
                for item in items:
                    match item:
                        case 0:
                            continue
                        case _:
                            total += item
                if total > 10:
                    return 10
                elif total < 0:
                    return 0
                else:
                    return total
            """
        )

        result = self.analyzer.analyze_source(source)

        # Pominięte wyłącznie `else:` (13).
        self.assertEqual(
            result.executable_lines,
            frozenset({1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14}),
        )

    def test_decorators_async_and_nested_functions(self) -> None:
        """Obsługuje dekoratory, funkcje asynchroniczne i funkcje zagnieżdżone."""
        source = textwrap.dedent(
            """\
            def identity(fn):
                return fn

            @identity
            async def fetch(x: int) -> int:
                def inner(y: int) -> int:
                    return y + 1
                return inner(x)
            """
        )

        result = self.analyzer.analyze_source(source)

        self.assertEqual(result.executable_lines, frozenset({1, 2, 4, 5, 6, 7, 8}))
        self.assertEqual(
            result.functions,
            (
                FunctionInfo(name="identity", start_line=1, end_line=2, body_start_line=2),
                FunctionInfo(name="fetch", start_line=4, end_line=8, body_start_line=6),
                FunctionInfo(name="fetch.inner", start_line=6, end_line=7, body_start_line=7),
            ),
        )

    def test_body_start_line_skips_decorators_and_multiline_def_signature(self) -> None:
        """Rozdziela `start_line` (dekorator/`def`) od `body_start_line` dla wieloliniowego `def`."""
        source = textwrap.dedent(
            '''\
            class Box:
                @classmethod
                def build(
                    cls,
                    x: int,
                    y: int,
                ) -> int:
                    """Docstring."""
                    return x + y
            '''
        )

        result = self.analyzer.analyze_source(source)

        self.assertEqual(result.executable_lines, frozenset({1, 2, 3, 9}))
        self.assertEqual(
            result.functions,
            (
                FunctionInfo(
                    name="Box.build",
                    start_line=2,
                    end_line=9,
                    body_start_line=8,
                ),
            ),
        )

    def test_empty_and_comments_only_source(self) -> None:
        """Zwraca puste zbiory dla pustego kodu oraz pliku z samymi komentarzami."""
        empty_result = self.analyzer.analyze_source("")
        self.assertEqual(empty_result.total_lines, 0)
        self.assertEqual(empty_result.executable_lines, frozenset())
        self.assertEqual(empty_result.functions, ())

        comments_only = '"""Tylko docstring."""\n# I komentarz\n\n'
        comments_result = self.analyzer.analyze_source(comments_only)
        self.assertEqual(comments_result.executable_lines, frozenset())
        self.assertEqual(comments_result.functions, ())

    def test_fail_fast_on_syntax_error(self) -> None:
        """Zgłasza SyntaxError natychmiast dla niepoprawnego kodu Pythona."""
        with self.assertRaises(SyntaxError):
            self.analyzer.analyze_source("def broken(:\n    pass\n")

    def test_fail_fast_on_missing_file_or_directory(self) -> None:
        """Zgłasza FileNotFoundError dla braku pliku i ValueError dla katalogu."""
        with self.assertRaises(FileNotFoundError):
            self.analyzer.analyze_file(Path("nieistniejacy_plik_xyz.py"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            with self.assertRaises(ValueError):
                self.analyzer.analyze_file(Path(tmp_dir))


if __name__ == "__main__":
    unittest.main()
