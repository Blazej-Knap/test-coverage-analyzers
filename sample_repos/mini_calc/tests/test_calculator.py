"""Testy jednostkowe modułu calculator (celowo z częściowym pokryciem gałęzi)."""

import unittest

from src.calculator import (
    MemoryCalculator,
    add,
    classify_number,
    divide,
    weighted_sum,
)


class TestCalculator(unittest.TestCase):
    """Zestaw podstawowych testów dla przykładowego kalkulatora."""

    def test_add_returns_sum(self) -> None:
        """Sprawdza poprawność dodawania dwóch liczb."""
        self.assertEqual(add(2, 3), 5)

    def test_divide_valid_numbers(self) -> None:
        """Sprawdza poprawne dzielenie (gałąź dzielenia przez zero celowo pominięta)."""
        self.assertEqual(divide(10, 2), 5.0)

    def test_weighted_sum_multiline_statement(self) -> None:
        """Sprawdza obliczenie sumy ważonej dla instrukcji wieloliniowej."""
        self.assertAlmostEqual(weighted_sum(10.0, 20.0, 0.25), 17.5)

    def test_classify_positive_and_zero(self) -> None:
        """Sprawdza klasyfikację dla liczby dodatniej i zera (ujemna celowo pominięta)."""
        self.assertEqual(classify_number(5), "positive")
        self.assertEqual(classify_number(0), "zero")

    def test_memory_calculator_power(self) -> None:
        """Sprawdza działanie metody statycznej w klasie MemoryCalculator."""
        self.assertEqual(MemoryCalculator.power(2, 4), 16)


if __name__ == "__main__":
    unittest.main()
