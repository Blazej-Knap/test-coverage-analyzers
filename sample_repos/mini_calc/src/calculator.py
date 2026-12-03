"""Przykładowy moduł kalkulatora do testów silnika analizy pokrycia.

Zawiera funkcje z docstringami, komentarzami, instrukcją wieloliniową,
rozgałęzieniami oraz prostą klasę z metodą statyczną.
"""

from __future__ import annotations


# Podstawowe operacje arytmetyczne
def add(a: float, b: float) -> float:
    """Zwraca sumę dwóch liczb."""
    return a + b


def divide(a: float, b: float) -> float:
    """Dzieli pierwszą liczbę przez drugą, zgłaszając błąd dla zera."""
    if b == 0:
        raise ValueError("Dzielenie przez zero jest niedozwolone.")
    return a / b


def weighted_sum(a: float, b: float, weight: float) -> float:
    """Oblicza sumę ważoną przy użyciu instrukcji wieloliniowej."""
    # Instrukcja rozbita na wiele linii — AST zlicza tylko linię startową.
    result = (
        a * weight
        + b * (1.0 - weight)
    )
    return result


def classify_number(value: float) -> str:
    """Klasyfikuje liczbę jako dodatnią, ujemną lub równą zero."""
    if value > 0:
        return "positive"
    elif value < 0:
        return "negative"
    else:
        return "zero"


class MemoryCalculator:
    """Prosty kalkulator z metodą statyczną do weryfikacji klas w AST."""

    @staticmethod
    def power(base: float, exponent: int) -> float:
        """Podnosi liczbę do całkowitej potęgi."""
        return base ** exponent
