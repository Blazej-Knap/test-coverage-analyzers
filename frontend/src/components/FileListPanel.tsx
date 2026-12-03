/**
 * Klikalna lista przeanalizowanych plików z paskami postępu pokrycia.
 * Wybór pliku steruje zawartością tabeli statystyk funkcji (`FunctionStatsTable`)
 * oraz podglądu kodu źródłowego (`SourceCodeViewer`).
 */

import type { FileCoverage } from "../types/analysis";
import { formatCoveragePercent, getCoverageTone } from "../utils/formatting";
import { CoverageProgressBar } from "./CoverageProgressBar";
import { PaginationControls } from "./PaginationControls";

interface FileListPanelProps {
  readonly files: FileCoverage[];
  readonly total: number;
  readonly page: number;
  readonly totalPages: number;
  readonly isLoading: boolean;
  readonly error: string | null;
  readonly selectedFilePath: string | null;
  readonly onSelectFile: (file: FileCoverage) => void;
  readonly onPageChange: (nextPage: number) => void;
}

export function FileListPanel({
  files,
  total,
  page,
  totalPages,
  isLoading,
  error,
  selectedFilePath,
  onSelectFile,
  onPageChange,
}: FileListPanelProps) {
  return (
    <section
      aria-labelledby="files-list-heading"
      className="overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="border-b border-slate-200 px-5 py-3.5 transition-colors duration-200 dark:border-slate-800">
        <h3
          id="files-list-heading"
          className="text-sm font-semibold text-slate-900 dark:text-slate-100"
        >
          Pokrycie według plików{" "}
          <span className="font-normal text-slate-500 dark:text-slate-400">({total})</span>
        </h3>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Wybierz plik, aby zobaczyć statystyki funkcji i podgląd kodu źródłowego.
        </p>
      </div>

      {error !== null && (
        <div
          role="alert"
          className="m-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 transition-colors duration-200 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-200"
        >
          {error}
        </div>
      )}

      {isLoading && files.length === 0 ? (
        <div className="px-5 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
          Wczytywanie listy plików...
        </div>
      ) : files.length === 0 ? (
        <div className="px-5 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
          Raport nie zawiera żadnych plików źródłowych do wyświetlenia.
        </div>
      ) : (
        <ul className="divide-y divide-slate-100 dark:divide-slate-800/80">
          {files.map((file) => {
            const isSelected = file.path === selectedFilePath;
            const tone = getCoverageTone(file.coverage_percent);

            return (
              <li key={file.path}>
                <button
                  type="button"
                  onClick={() => onSelectFile(file)}
                  aria-current={isSelected ? "true" : undefined}
                  className={`w-full px-5 py-3.5 text-left transition-colors duration-200 ${
                    isSelected
                      ? "bg-indigo-50/70 ring-1 ring-inset ring-indigo-200 dark:bg-indigo-950/50 dark:ring-indigo-800"
                      : "hover:bg-slate-50 dark:hover:bg-slate-800/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-3">
                    <span
                      className={`min-w-0 truncate font-mono text-xs font-semibold sm:text-sm ${
                        isSelected
                          ? "text-indigo-900 dark:text-indigo-200"
                          : "text-slate-900 dark:text-slate-100"
                      }`}
                      title={file.path}
                    >
                      {file.path}
                    </span>
                    <span className={`shrink-0 font-mono text-sm font-bold ${tone.textClass}`}>
                      {formatCoveragePercent(file.coverage_percent)}
                    </span>
                  </div>

                  <div className="mt-2">
                    <CoverageProgressBar
                      percent={file.coverage_percent}
                      label={`Pokrycie pliku ${file.path}: ${formatCoveragePercent(file.coverage_percent)}`}
                    />
                  </div>

                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500 dark:text-slate-400">
                    <span>
                      Pokryte linie:{" "}
                      <strong className="font-semibold text-slate-700 dark:text-slate-200">
                        {file.covered_lines}/{file.executable_lines}
                      </strong>{" "}
                      (niepokryte: {file.uncovered_lines})
                    </span>
                    <span>
                      Funkcje:{" "}
                      <strong className="font-semibold text-slate-700 dark:text-slate-200">
                        {file.functions.length}
                      </strong>
                    </span>
                  </div>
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
        ariaLabel="Paginacja listy plików"
        onPageChange={onPageChange}
      />
    </section>
  );
}
