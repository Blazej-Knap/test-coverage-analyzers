"""Statyczny analizator drzewa składniowego (AST) dla kodu w języku Python.

Moduł wyznacza zbiór numerów linii wykonywalnych oraz listę zdefiniowanych
funkcji i metod (wraz z ich zakresem linii) wyłącznie przy użyciu wbudowanego
modułu `ast`.
"""

import ast
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FunctionInfo:
    """Metadane pojedynczej funkcji lub metody wykrytej w drzewie AST."""

    name: str
    start_line: int
    end_line: int
    body_start_line: int


@dataclass(frozen=True)
class AstAnalysisResult:
    """Wynik statycznej analizy AST pojedynczego pliku źródłowego."""

    file_path: str
    total_lines: int
    executable_lines: frozenset[int]
    functions: tuple[FunctionInfo, ...]


class _AstCodeVisitor(ast.NodeVisitor):
    """Wewnętrzny wizytator AST zbierający linie wykonywalne i zakresy funkcji."""

    def __init__(self) -> None:
        # Zbiory robocze wypełniane podczas jednorazowego przejścia po drzewie AST:
        # numery linii wykonywalnych, metadane funkcji, ID węzłów docstringów do
        # pominięcia oraz stos zakresów do budowania nazw typu `Klasa.metoda`.
        self._executable_lines: set[int] = set()
        self._functions: list[FunctionInfo] = []
        self._docstring_node_ids: set[int] = set()
        self._scope_stack: list[str] = []

    @property
    def executable_lines(self) -> frozenset[int]:
        """Zwraca niemutowalny zbiór wykrytych linii wykonywalnych."""
        return frozenset(self._executable_lines)

    @property
    def functions(self) -> tuple[FunctionInfo, ...]:
        """Zwraca funkcje posortowane deterministycznie po linii początkowej."""
        sorted_functions = sorted(
            self._functions,
            key=lambda fn: (fn.start_line, fn.name),
        )
        return tuple(sorted_functions)

    @staticmethod
    def _is_docstring(node: ast.stmt) -> bool:
        """Sprawdza, czy węzeł instrukcji jest literałem napisowym (docstringiem)."""
        return (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )

    def _mark_body_docstring(self, body: list[ast.stmt]) -> None:
        """Oznacza pierwszą instrukcję ciała jako docstring do pominięcia."""
        if body and self._is_docstring(body[0]):
            self._docstring_node_ids.add(id(body[0]))

    def _record_decorators(self, decorators: list[ast.expr]) -> None:
        """Dodaje numery linii dekoratorów jako linie wykonywalne."""
        for decorator in decorators:
            if hasattr(decorator, "lineno"):
                self._executable_lines.add(decorator.lineno)

    def _build_qualified_name(self, name: str) -> str:
        """Buduje kwalifikowaną nazwę funkcji/metody względem bieżącego zakresu."""
        return ".".join([*self._scope_stack, name])

    def _visit_function_node(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        """Rejestruje funkcję lub metodę wraz z jej dekoratorami i zakresem linii."""
        self._executable_lines.add(node.lineno)
        self._record_decorators(node.decorator_list)

        candidate_starts = [node.lineno] + [
            decorator.lineno
            for decorator in node.decorator_list
            if hasattr(decorator, "lineno")
        ]
        start_line = min(candidate_starts)
        end_line = node.end_lineno if node.end_lineno is not None else node.lineno
        # Początek ciała funkcji pomija dekoratory i nagłówek `def` (także wieloliniowy).
        body_start_line = (
            node.body[0].lineno
            if node.body and hasattr(node.body[0], "lineno")
            else node.lineno
        )

        self._functions.append(
            FunctionInfo(
                name=self._build_qualified_name(node.name),
                start_line=start_line,
                end_line=end_line,
                body_start_line=body_start_line,
            )
        )

        self._mark_body_docstring(node.body)
        self._scope_stack.append(node.name)
        try:
            super().generic_visit(node)
        finally:
            self._scope_stack.pop()

    def visit_Module(self, node: ast.Module) -> None:
        """Oznacza docstring modułu i analizuje jego instrukcje."""
        self._mark_body_docstring(node.body)
        super().generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Rejestruje nagłówek klasy, jej dekoratory oraz wnętrze w nowym zakresie."""
        self._executable_lines.add(node.lineno)
        self._record_decorators(node.decorator_list)
        self._mark_body_docstring(node.body)

        self._scope_stack.append(node.name)
        try:
            super().generic_visit(node)
        finally:
            self._scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Obsługuje definicję zwykłej funkcji lub metody."""
        self._visit_function_node(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Obsługuje definicję funkcji lub metody asynchronicznej."""
        self._visit_function_node(node)

    def visit_Expr(self, node: ast.Expr) -> None:
        """Pomija docstringi, a pozostałe wyrażenia rejestruje jako wykonywalne."""
        if id(node) in self._docstring_node_ids:
            return
        self._executable_lines.add(node.lineno)
        super().generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        """Pomija nagłówek `try:` (zero-cost exceptions w Pythonie 3.11+)."""
        super().generic_visit(node)

    def visit_TryStar(self, node: ast.TryStar) -> None:
        """Pomija nagłówek `try:` dla `except*` (Python 3.11+)."""
        super().generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Pomija dyrektywy kompilatora `from __future__ import ...`."""
        if node.module == "__future__":
            return
        self._executable_lines.add(node.lineno)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        """Rejestruje linię klauzuli `except` i analizuje jej ciało."""
        self._executable_lines.add(node.lineno)
        super().generic_visit(node)

    def visit_match_case(self, node: ast.match_case) -> None:
        """Rejestruje linię wzorca `case` (Python 3.10+) i analizuje ciało gałęzi."""
        if hasattr(node.pattern, "lineno"):
            self._executable_lines.add(node.pattern.lineno)
        super().generic_visit(node)

    def generic_visit(self, node: ast.AST) -> None:
        """Rejestruje linię początkową każdej pozostałej instrukcji `ast.stmt`."""
        if isinstance(node, ast.stmt):
            self._executable_lines.add(node.lineno)
        super().generic_visit(node)


class AstAnalyzer:
    """Statyczny analizator kodu Pythona oparty wyłącznie na module `ast`."""

    def analyze_source(
        self,
        source: str,
        filename: str = "<string>",
    ) -> AstAnalysisResult:
        """Analizuje przekazany kod źródłowy i zwraca linie wykonywalne oraz funkcje."""
        # Błąd składni w analizowanym kodzie natychmiast przerywa analizę przez SyntaxError.
        syntax_tree = ast.parse(source, filename=filename)

        visitor = _AstCodeVisitor()
        visitor.visit(syntax_tree)

        return AstAnalysisResult(
            file_path=filename,
            total_lines=len(source.splitlines()),
            executable_lines=visitor.executable_lines,
            functions=visitor.functions,
        )

    def analyze_file(self, file_path: Path) -> AstAnalysisResult:
        """Wczytuje plik `.py` z dysku i wykonuje statyczną analizę AST."""
        if not file_path.exists():
            raise FileNotFoundError(f"Plik nie istnieje: {file_path}")
        if not file_path.is_file():
            raise ValueError(f"Wskazana ścieżka nie jest plikiem: {file_path}")

        try:
            source = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"Nie udało się odczytać pliku jako UTF-8: {file_path}"
            ) from error

        return self.analyze_source(source, filename=str(file_path))


def _format_cli_output(result: AstAnalysisResult) -> str:
    """Formatuje czytelny raport tekstowy do szybkiej weryfikacji w terminalu."""
    sorted_lines = sorted(result.executable_lines)
    lines = [
        f"Plik: {result.file_path}",
        f"Liczba wszystkich linii: {result.total_lines}",
        f"Liczba linii wykonywalnych: {len(sorted_lines)}",
        f"Linie wykonywalne: {sorted_lines}",
        "Funkcje:",
    ]
    if not result.functions:
        lines.append("  (brak)")
    else:
        for fn in result.functions:
            lines.append(f"  - {fn.name} (linie {fn.start_line}-{fn.end_line})")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(
            "Użycie: python -m engine.ast_analyzer <ścieżka_do_pliku.py>",
            file=sys.stderr,
        )
        sys.exit(1)

    target_path = Path(sys.argv[1])
    analyzer = AstAnalyzer()
    try:
        analysis = analyzer.analyze_file(target_path)
    except (FileNotFoundError, ValueError, SyntaxError) as exc:
        print(f"Błąd analizy: {exc}", file=sys.stderr)
        sys.exit(1)

    print(_format_cli_output(analysis))
