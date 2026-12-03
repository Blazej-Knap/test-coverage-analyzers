/**
 * Panel historii ostatnich analiz pobranych z `GET /api/analyses`.
 * Umożliwia szybkie przełączanie się między zapisanymi raportami i odświeżanie listy.
 */

import type { AnalysisListItemResponse } from "../types/analysis";
import {
  formatCoveragePercent,
  formatShortCommit,
  formatTimestamp,
  getCoverageTone,
} from "../utils/formatting";
import { extractRepoDisplayName } from "../utils/githubUrl";
import { PaginationControls } from "./PaginationControls";
import { StatusBadge } from "./StatusBadge";

interface AnalysisHistoryPanelProps {
  readonly items: AnalysisListItemResponse[];
  readonly total: number;
  readonly page: number;
  readonly totalPages: number;
  readonly selectedAnalysisId: string | null;
  readonly isLoading: boolean;
  readonly error: string | null;
  readonly onSelect: (analysisId: string) => void;
  readonly onRefresh: () => void;
  readonly onPageChange: (nextPage: number) => void;
}

export function AnalysisHistoryPanel({
  items,
  total,
  page,
  totalPages,
  selectedAnalysisId,
  isLoading,
  error,
  onSelect,
  onRefresh,
  onPageChange,
}: AnalysisHistoryPanelProps) {
  return (
    <aside
      aria-labelledby="history-heading"
      className="flex flex-col overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5 transition-colors duration-200 dark:border-slate-800">
        <div>
          <h2
            id="history-heading"
            className="text-sm font-semibold text-slate-900 dark:text-slate-100"
          >
            Historia analiz{" "}
            <span className="font-normal text-slate-500 dark:text-slate-400">({total})</span>
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">Ostatnie zapisane raporty</p>
        </div>

        <button
          type="button"
          onClick={onRefresh}
          disabled={isLoading}
          className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition-colors duration-200 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          {isLoading ? "Ładowanie..." : "Odśwież"}
        </button>
      </div>

      {error !== null && (
        <div
          role="alert"
          className="m-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 transition-colors duration-200 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-200"
        >
          {error}
        </div>
      )}

      {isLoading && items.length === 0 ? (
        <div className="px-4 py-8 text-center text-xs text-slate-500 dark:text-slate-400">
          Pobieranie historii analiz...
        </div>
      ) : items.length === 0 ? (
        <div className="px-4 py-8 text-center text-xs text-slate-500 dark:text-slate-400">
          Brak zapisanych analiz. Wklej adres repozytorium GitHub powyżej, aby uruchomić pierwszą.
        </div>
      ) : (
        <ul className="divide-y divide-slate-100 dark:divide-slate-800/80">
          {items.map((item) => {
            const isSelected = item.analysis_id === selectedAnalysisId;
            const repoName = extractRepoDisplayName(item.repo_url);
            const coverageColor =
              item.coverage_percent !== null
                ? getCoverageTone(item.coverage_percent).textClass
                : "text-slate-400 dark:text-slate-500";

            return (
              <li key={item.analysis_id}>
                <button
                  type="button"
                  onClick={() => onSelect(item.analysis_id)}
                  aria-current={isSelected ? "true" : undefined}
                  className={`w-full px-4 py-3 text-left transition-colors duration-200 ${
                    isSelected
                      ? "bg-indigo-50/70 ring-1 ring-inset ring-indigo-200 dark:bg-indigo-950/50 dark:ring-indigo-800"
                      : "hover:bg-slate-50 dark:hover:bg-slate-800/60"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span
                      className={`truncate text-sm font-semibold ${
                        isSelected
                          ? "text-indigo-900 dark:text-indigo-200"
                          : "text-slate-900 dark:text-slate-100"
                      }`}
                      title={item.repo_url}
                    >
                      {repoName}
                    </span>
                    <span className={`shrink-0 font-mono text-sm font-bold ${coverageColor}`}>
                      {formatCoveragePercent(item.coverage_percent)}
                    </span>
                  </div>

                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <StatusBadge status={item.status} />
                    <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                      {formatShortCommit(item.commit_hash)}
                    </span>
                  </div>

                  <p className="mt-1.5 text-[11px] text-slate-400 dark:text-slate-500">
                    {formatTimestamp(item.created_at)}
                  </p>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      <PaginationControls
        page={page}
        totalPages={totalPages}
        total={total}
        isLoading={isLoading}
        ariaLabel="Paginacja historii analiz"
        onPageChange={onPageChange}
      />
    </aside>
  );
}
