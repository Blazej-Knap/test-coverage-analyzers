/**
 * Hook zarządzający motywem jasnym i ciemnym aplikacji.
 *
 * Synchronizuje klasę `dark` na elemencie `<html>` (`darkMode: "class"` w Tailwind CSS)
 * oraz utrwala wybór użytkownika w `localStorage`.
 */

import { useCallback, useEffect, useState } from "react";

/** Dozwolone warianty motywu kolorystycznego aplikacji. */
export type Theme = "light" | "dark";

const THEME_STORAGE_KEY = "coverage-analyzer-theme";

/** Wyznacza początkowy motyw spójny ze skryptem inicjalizującym w `index.html`. */
function resolveInitialTheme(): Theme {
  if (typeof document !== "undefined" && document.documentElement.classList.contains("dark")) {
    return "dark";
  }
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === "light" || stored === "dark") {
      return stored;
    }
  } catch {
    // Brak dostępu do localStorage — korzystamy z preferencji systemowych.
  }
  if (typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches) {
    return "dark";
  }
  return "light";
}

export interface UseThemeResult {
  readonly theme: Theme;
  readonly isDark: boolean;
  readonly toggleTheme: () => void;
}

/** Udostępnia aktualny motyw kolorystyczny oraz funkcję jego przełączania. */
export function useTheme(): UseThemeResult {
  const [theme, setTheme] = useState<Theme>(resolveInitialTheme);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", theme === "dark");
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Ignorujemy błąd zapisu w środowiskach z zablokowanym storage.
    }
  }, [theme]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);

  return {
    theme,
    isDark: theme === "dark",
    toggleTheme,
  };
}
