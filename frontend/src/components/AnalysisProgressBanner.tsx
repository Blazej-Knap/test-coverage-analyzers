/**
 * Baner postępu dla zadań w stanie `PENDING` / `RUNNING` oraz komunikat błędu dla `FAILED`.
 *
 * Informuje użytkownika o trwającym pollingu statusu i wyświetla szczegóły błędu
 * zwrócone z backendu po niepowodzeniu analizy.
 */

import type { AnalysisDetailResponse } from "../types/analysis";
import { extractRepoDisplayName } from "../utils/githubUrl";
import { StatusBadge } from "./StatusBadge";

interface AnalysisProgressBannerProps {
  readonly analysis: AnalysisDetailResponse;
  readonly isPolling: boolean;
  readonly pollingError: string | null;
}

export function AnalysisProgressBanner({
  analysis,
  isPolling,
  pollingError,
}: AnalysisProgressBannerProps) {
  const repoLabel = extractRepoDisplayName(analysis.repo_url);

  if (analysis.status === "FAILED") {
    return (
      <section
        role="alert"
        className="rounded-lg border border-rose-200 bg-rose-50 p-5 shadow-sm transition-colors duration-200 dark:border-rose-900 dark:bg-rose-950/50"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <StatusBadge status="FAILED" />
            <h3 className="text-base font-semibold text-rose-950 dark:text-rose-200">
              Analiza zakończyła się błędem — {repoLabel}
            </h3>
          </div>
          <span className="font-mono text-xs text-rose-700 dark:text-rose-400">
            ID: {analysis.analysis_id}
          </span>
        </div>

        <p className="mt-3 rounded-lg border border-rose-200 bg-white/80 p-3 font-mono text-xs text-rose-900 transition-colors duration-200 dark:border-rose-900/80 dark:bg-slate-950/70 dark:text-rose-200">
          {analysis.error_message ?? "Nie otrzymano szczegółowego opisu błędu z serwera."}
        </p>
      </section>
    );
  }

  const stageDescription =
    analysis.status === "PENDING"
      ? "Zadanie oczekuje w kolejce Redis na podjęcie przez workera RQ..."
      : "Worker klonuje repozytorium i uruchamia testy z analizą AST + sys.settrace w sandboxie Docker...";

  return (
    <section
      aria-live="polite"
      className="rounded-lg border border-sky-200 bg-sky-50/70 p-5 shadow-sm transition-colors duration-200 dark:border-sky-900/80 dark:bg-sky-950/40"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <span
            className="h-5 w-5 shrink-0 animate-spin rounded-full border-2 border-sky-200 border-t-sky-600 dark:border-sky-800 dark:border-t-sky-400"
            aria-hidden="true"
          />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Analiza w toku: {repoLabel}
              </h3>
              <StatusBadge status={analysis.status} />
            </div>
            <p className="mt-0.5 text-sm text-slate-700 dark:text-slate-300">{stageDescription}</p>
          </div>
        </div>

        <div className="text-right">
          <p className="font-mono text-xs text-slate-500 dark:text-slate-400">
            ID: {analysis.analysis_id.slice(0, 8)}…
          </p>
          {isPolling && (
            <p className="text-xs font-medium text-sky-700 dark:text-sky-400">
              Automatyczne odświeżanie statusu co 2 s
            </p>
          )}
        </div>
      </div>

      {/* Wizualny pasek aktywności dla stanów niekońcowych */}
      <div className="mt-4 h-1.5 w-full overflow-hidden rounded bg-sky-200/80 dark:bg-sky-950">
        <div
          className={`h-full rounded bg-sky-600 transition-all duration-500 dark:bg-sky-400 ${
            analysis.status === "PENDING" ? "w-1/3 animate-pulse" : "w-2/3 animate-pulse"
          }`}
        />
      </div>

      {pollingError !== null && (
        <p className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 transition-colors duration-200 dark:border-amber-800/80 dark:bg-amber-950/60 dark:text-amber-200">
          Ostrzeżenie podczas odpytywania statusu: {pollingError} (ponawiam próbę automatycznie...)
        </p>
      )}
    </section>
  );
}
