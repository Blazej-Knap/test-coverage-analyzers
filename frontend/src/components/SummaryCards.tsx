/**
 * Zestaw kart podsumowania raportu pokrycia kodu (`summary` + `execution_time_ms`).
 */

import type { CoverageSummary } from "../types/analysis";
import {
  formatCoveragePercent,
  formatExecutionTime,
  getCoverageTone,
} from "../utils/formatting";

interface SummaryCardsProps {
  readonly summary: CoverageSummary;
  readonly executionTimeMs: number | null;
}

export function SummaryCards({ summary, executionTimeMs }: SummaryCardsProps) {
  const coverageTone = getCoverageTone(summary.coverage_percent);
  const allTestsPassed = summary.tests_failed === 0 && summary.tests_executed > 0;

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <article className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Pokrycie linii
        </p>
        <p className={`mt-1.5 text-2xl font-bold ${coverageTone.textClass}`}>
          {formatCoveragePercent(summary.coverage_percent)}
        </p>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          {summary.covered_lines} z {summary.total_executable_lines} linii
        </p>
      </article>

      <article className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Analizowane pliki
        </p>
        <p className="mt-1.5 text-2xl font-bold text-slate-900 dark:text-slate-100">
          {summary.total_files}
        </p>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          Niepokryte linie:{" "}
          <span className="font-semibold text-rose-700 dark:text-rose-400">
            {summary.uncovered_lines}
          </span>
        </p>
      </article>

      <article className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Testy jednostkowe
        </p>
        <p
          className={`mt-1.5 text-2xl font-bold ${
            summary.tests_failed > 0
              ? "text-rose-700 dark:text-rose-400"
              : allTestsPassed
                ? "text-emerald-700 dark:text-emerald-400"
                : "text-slate-900 dark:text-slate-100"
          }`}
        >
          {summary.tests_passed}/{summary.tests_executed}
        </p>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          {summary.tests_failed > 0
            ? `Nieudane: ${summary.tests_failed}`
            : "Wszystkie zaliczone"}
        </p>
      </article>

      <article className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Czas analizy
        </p>
        <p className="mt-1.5 text-2xl font-bold text-slate-900 dark:text-slate-100">
          {formatExecutionTime(executionTimeMs)}
        </p>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          Pomiar silnika AST + trace
        </p>
      </article>
    </div>
  );
}
