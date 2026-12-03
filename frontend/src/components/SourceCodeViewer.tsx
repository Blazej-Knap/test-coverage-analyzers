/**
 * Interaktywny podgląd kodu źródłowego wybranego pliku linia po linii.
 *
 * Komponent prezentuje gotową tablicę `file.lines` zwróconą przez REST API
 * bez obliczania pokrycia po stronie klienta. Obsługuje legendę statusów,
 * filtrowanie linii niepokrytych oraz płynne przewijanie do linii początkowej
 * funkcji wybranej w `FunctionStatsTable`.
 */

import { useEffect, useRef, useState } from "react";
import type { FileCoverage, LineStatus } from "../types/analysis";
import { LINE_STATUS_META } from "../utils/formatting";

/** Cel przewijania przekazywany z tabeli funkcji (requestId pozwala powtórzyć skok). */
export interface LineScrollTarget {
  readonly lineNumber: number;
  readonly requestId: number;
}

type LineFilterMode = "all" | "uncovered";

interface SourceCodeViewerProps {
  readonly file: FileCoverage | null;
  readonly scrollTarget: LineScrollTarget | null;
}

const LEGEND_ORDER: readonly LineStatus[] = ["covered", "uncovered", "non_executable"];

export function SourceCodeViewer({ file, scrollTarget }: SourceCodeViewerProps) {
  const [filterMode, setFilterMode] = useState<LineFilterMode>("all");
  const [highlightedLine, setHighlightedLine] = useState<number | null>(null);

  const rowRefs = useRef<Map<number, HTMLTableRowElement>>(new Map());
  const lastHandledRequestIdRef = useRef<number | null>(null);

  // Obsługa przewinięcia podglądu do linii początkowej wybranej funkcji.
  useEffect(() => {
    if (scrollTarget === null || lastHandledRequestIdRef.current === scrollTarget.requestId) {
      return;
    }
    if (filterMode !== "all") {
      setFilterMode("all");
      return;
    }

    lastHandledRequestIdRef.current = scrollTarget.requestId;
    setHighlightedLine(scrollTarget.lineNumber);

    const targetRow = rowRefs.current.get(scrollTarget.lineNumber);
    if (targetRow) {
      targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [scrollTarget, filterMode]);

  /** Rejestruje lub usuwa referencję wiersza DOM w mapie numerów linii. */
  const registerRowRef = (lineNumber: number, node: HTMLTableRowElement | null): void => {
    if (node) {
      rowRefs.current.set(lineNumber, node);
    } else {
      rowRefs.current.delete(lineNumber);
    }
  };

  const visibleLines =
    file === null
      ? []
      : filterMode === "uncovered"
        ? file.lines.filter((line) => line.status === "uncovered")
        : file.lines;

  return (
    <section
      aria-labelledby="source-code-heading"
      className="rounded-lg border border-slate-200 bg-white shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900"
    >
      {/* Nagłówek podglądu kodu z przełącznikiem filtra */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 transition-colors duration-200 dark:border-slate-800">
        <div className="min-w-0">
          <h3
            id="source-code-heading"
            className="text-sm font-semibold text-slate-900 dark:text-slate-100"
          >
            Podgląd kodu źródłowego
          </h3>
          <p className="truncate font-mono text-xs text-slate-500 dark:text-slate-400">
            {file ? file.path : "Wybierz plik z listy powyżej, aby obejrzeć pokrycie linia po linii"}
          </p>
        </div>

        {file !== null && (
          <div
            role="group"
            aria-label="Filtr linii kodu"
            className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 transition-colors duration-200 dark:border-slate-700 dark:bg-slate-800"
          >
            <button
              type="button"
              onClick={() => setFilterMode("all")}
              aria-pressed={filterMode === "all"}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors duration-200 ${
                filterMode === "all"
                  ? "bg-white text-slate-900 shadow-sm dark:bg-slate-900 dark:text-slate-100"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100"
              }`}
            >
              Wszystkie linie ({file.total_lines})
            </button>
            <button
              type="button"
              onClick={() => setFilterMode("uncovered")}
              aria-pressed={filterMode === "uncovered"}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors duration-200 ${
                filterMode === "uncovered"
                  ? "bg-white text-rose-700 shadow-sm dark:bg-slate-900 dark:text-rose-400"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100"
              }`}
            >
              Tylko niepokryte ({file.uncovered_lines})
            </button>
          </div>
        )}
      </div>

      {/* Legenda statusów pokrycia linii (źródło prawdy: LINE_STATUS_META) */}
      {file !== null && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/70 px-5 py-2.5 text-xs transition-colors duration-200 dark:border-slate-800 dark:bg-slate-950/50">
          <div className="flex flex-wrap items-center gap-4">
            {LEGEND_ORDER.map((status) => {
              const meta = LINE_STATUS_META[status];
              return (
                <span
                  key={status}
                  title={meta.description}
                  className="inline-flex items-center gap-1.5 text-slate-600 dark:text-slate-300"
                >
                  <span
                    className={`inline-flex h-5 w-5 items-center justify-center rounded border font-mono text-[11px] font-bold ${meta.legendSwatchClass}`}
                    aria-hidden="true"
                  >
                    {meta.shortBadge}
                  </span>
                  <span>{meta.label}</span>
                </span>
              );
            })}
          </div>

          <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
            Pokryte: {file.covered_lines} | Niepokryte: {file.uncovered_lines} | Wykonywalne:{" "}
            {file.executable_lines}
          </span>
        </div>
      )}

      {/* Treść kodu źródłowego lub komunikaty dla stanów pustych */}
      {file === null ? (
        <div className="px-5 py-10 text-center text-sm text-slate-500 dark:text-slate-400">
          Brak wybranego pliku.
        </div>
      ) : file.lines.length === 0 ? (
        <div className="px-5 py-10 text-center text-sm text-slate-500 dark:text-slate-400">
          Wybrany plik źródłowy nie zawiera żadnych linii kodu.
        </div>
      ) : visibleLines.length === 0 ? (
        <div className="px-5 py-10 text-center">
          <p className="text-sm font-medium text-emerald-700 dark:text-emerald-400">
            Wszystkie linie wykonywalne w tym pliku są pokryte testami.
          </p>
          <button
            type="button"
            onClick={() => setFilterMode("all")}
            className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors duration-200 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            Pokaż wszystkie linie
          </button>
        </div>
      ) : (
        <div className="max-h-[720px] overflow-auto">
          <table className="w-full border-collapse font-mono text-xs leading-6">
            <caption className="sr-only">
              Kod źródłowy pliku {file.path} z oznaczeniem pokrycia testami dla każdej linii
            </caption>
            <tbody>
              {visibleLines.map((line) => {
                const meta = LINE_STATUS_META[line.status];
                const isHighlighted = highlightedLine === line.line_number;

                return (
                  <tr
                    key={line.line_number}
                    ref={(node) => registerRowRef(line.line_number, node)}
                    data-line-number={line.line_number}
                    data-line-status={line.status}
                    className={`transition-colors duration-150 ${meta.rowClass} ${
                      isHighlighted
                        ? "ring-2 ring-inset ring-indigo-500 dark:ring-indigo-400"
                        : ""
                    }`}
                  >
                    <td
                      className={`w-12 select-none border-r border-slate-200/80 px-2.5 py-0.5 text-right align-top dark:border-slate-800 ${meta.gutterClass}`}
                    >
                      {line.line_number}
                    </td>
                    <td
                      className={`w-7 select-none px-1.5 py-0.5 text-center align-top ${meta.badgeClass}`}
                      title={`${meta.label}: ${meta.description}`}
                      aria-label={meta.label}
                    >
                      {meta.shortBadge}
                    </td>
                    <td className={`px-3 py-0.5 align-top ${meta.codeClass}`}>
                      <span className="whitespace-pre">
                        {line.content.length > 0 ? line.content : " "}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
