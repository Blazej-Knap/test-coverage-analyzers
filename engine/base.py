"""Abstrakcyjny interfejs strategii analizy pokrycia kodu oraz rejestr strategii.

Moduł definiuje bazowy kontrakt `CoverageAnalyzer` (wzorzec Strategia) oraz
rejestr `AnalyzerRegistry`, który dobiera odpowiedni analizator na podstawie
nazwy języka. Dzięki temu dodanie obsługi kolejnego języka polega na rejestracji
nowej podklasy bez ingerencji w pozostałe warstwy systemu.
"""

from abc import ABC, abstractmethod
from pathlib import Path

from engine.models import AnalysisReport, LineStatus


class CoverageAnalysisError(Exception):
    """Bazowy wyjątek domenowy zgłaszany podczas analizy pokrycia kodu."""


class NoSourceFilesError(CoverageAnalysisError):
    """Zgłaszany, gdy w analizowanym projekcie brak plików źródłowych."""


class NoTestsFoundError(CoverageAnalysisError):
    """Zgłaszany, gdy w analizowanym projekcie nie wykryto żadnych testów."""


class AnalysisTimeoutError(CoverageAnalysisError):
    """Zgłaszany po przekroczeniu maksymalnego dozwolonego czasu analizy."""


class CoverageAnalyzer(ABC):
    """Abstrakcyjna strategia analizy pokrycia kodu dla wybranego języka."""

    @abstractmethod
    def analyze(self, project_path: Path) -> AnalysisReport:
        """Uruchamia analizę pokrycia projektu i zwraca kompletny raport."""

    @abstractmethod
    def get_supported_language(self) -> str:
        """Zwraca identyfikator języka obsługiwanego przez strategię (np. 'python')."""

    @staticmethod
    def calculate_coverage_percent(
        covered_lines: int,
        executable_lines: int,
    ) -> float:
        """Wylicza procent pokrycia kodu zaokrąglony do dwóch miejsc po przecinku.

        Dla plików lub funkcji bez linii wykonywalnych (np. pusty `__init__.py`
        zawierający sam docstring) zwraca `100.0`, aby nie zaniżać wyniku projektu.
        """
        if covered_lines < 0 or executable_lines < 0:
            raise ValueError("Liczba linii pokrytych i wykonywalnych musi być nieujemna.")
        if covered_lines > executable_lines:
            raise ValueError("Liczba linii pokrytych nie może przekraczać linii wykonywalnych.")
        if executable_lines == 0:
            return 100.0
        return round((covered_lines / executable_lines) * 100.0, 2)

    @staticmethod
    def classify_line_status(
        line_number: int,
        executable_lines: frozenset[int],
        executed_lines: frozenset[int],
    ) -> LineStatus:
        """Klasyfikuje pojedynczą linię jako covered, uncovered lub non_executable."""
        if line_number not in executable_lines:
            return LineStatus.NON_EXECUTABLE
        if line_number in executed_lines:
            return LineStatus.COVERED
        return LineStatus.UNCOVERED


class AnalyzerRegistry:
    """Rejestr strategii dobierający właściwy analizator dla danego języka."""

    def __init__(self) -> None:
        self._analyzers: dict[str, CoverageAnalyzer] = {}

    def register(self, analyzer: CoverageAnalyzer) -> None:
        """Rejestruje strategię analizy dla obsługiwanego przez nią języka."""
        language = analyzer.get_supported_language().strip().lower()
        if not language:
            raise ValueError("Nazwa obsługiwanego języka nie może być pusta.")
        self._analyzers[language] = analyzer

    def get(self, language: str) -> CoverageAnalyzer:
        """Zwraca zarejestrowaną strategię lub zgłasza ValueError dla nieznanego języka."""
        normalized = language.strip().lower()
        analyzer = self._analyzers.get(normalized)
        if analyzer is None:
            raise ValueError(f"Brak zarejestrowanego analizatora dla języka: {language}")
        return analyzer

    def supported_languages(self) -> tuple[str, ...]:
        """Zwraca posortowaną krotkę nazw obsługiwanych języków."""
        return tuple(sorted(self._analyzers.keys()))
