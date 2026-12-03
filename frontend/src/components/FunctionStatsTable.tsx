/**
 * Tabela statystyk pokrycia funkcji wewnątrz wybranego pliku źródłowego.
 *
 * Prezentuje nazwy funkcji, zakresy linii (wyznaczone przez AST), liczbę linii
 * pokrytych/wykonywalnych oraz pasek postępu. Kliknięcie funkcji przewija
 * `SourceCodeViewer` do jej linii początkowej (`start_line`).
 */

import type { FunctionCoverage } from "../types/analysis";
import { formatCoveragePercent, getCoverageTone } from "../utils/formatting";
import { CoverageProgressBar } from "./CoverageProgressBar";
import { PaginationControls } from "./PaginationControls";

interface FunctionStatsTableProps {
  readonly filePath: string | null;
  readonly functions: FunctionCoverage[];
  readonly total: number;
  readonly page: number;
  readonly totalPages: number;
  readonly isLoading: boolean;
  readonly error: string | null;
  readonly onPageChange: (nextPage: number) => void;
  readonly onSelectFunction?: (fn: FunctionCoverage) => void;
}

export function FunctionStatsTable({
  filePath,
  functions,
  total,
  page,
  totalPages,
  isLoading,
  error,
  onPageChange,
  onSelectFunction,
}: FunctionStatsTableProps) {
  const isInteractive = onSelectFunction !== undefined;

  return (
    <section
      aria-labelledby="function-stats-heading"
      className="overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="border-b border-slate-200 px-5 py-3.5 transition-colors duration-200 dark:border-slate-800">
        <h3
          id="function-stats-heading"
          className="text-sm font-semibold text-slate-900 dark:text-slate-100"
        >
          Statystyki funkcji
          {filePath !== null && (
            <span className="font-normal text-slate-500 dark:text-slate-400"> ({total})</span>
          )}
        </h3>
        <p className="break-all font-mono text-xs text-slate-500 dark:text-slate-400">
          {filePath !== null
            ? `${filePath}${isInteractive && total > 0 ? " — kliknij funkcję, aby przejść do jej definicji" : ""}`
            : "Wybierz plik z listy, aby wyświetlić pokrycie funkcji"}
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

      {filePath === null ? (
        <div className="px-5 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
          Brak wybranego pliku.
        </div>
      ) : isLoading && functions.length === 0 ? (
        <div className="px-5 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
          Wczytywanie statystyk funkcji...
        </div>
      ) : total === 0 && functions.length === 0 ? (
        <div className="px-5 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
          W pliku{" "}
          <span className="font-mono font-medium text-slate-700 dark:text-slate-300">
            {filePath}
          </span>{" "}
          nie wykryto definicji funkcji ani metod.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full divide-y divide-slate-200 text-left text-sm dark:divide-slate-800">
            <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500 transition-colors duration-200 dark:bg-slate-950/60 dark:text-slate-400">
              <tr>
                <th scope="col" className="px-4 py-3 text-left">
                  Funkcja / Metoda
                </th>
                <th scope="col" className="w-24 whitespace-nowrap px-3 py-3 text-left">
                  Zakres linii
                </th>
                <th scope="col" className="w-20 whitespace-nowrap px-3 py-3 text-left">
                  Linie
                </th>
                <th scope="col" className="w-40 whitespace-nowrap px-4 py-3 text-left sm:w-44">
                  Pokrycie
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
              {functions.map((fn) => {
                const tone = getCoverageTone(fn.coverage_percent);
                return (
                  <tr
                    key={`${fn.name}:${fn.start_line}-${fn.end_line}`}
                    onClick={isInteractive ? () => onSelectFunction(fn) : undefined}
                    className={`transition-colors duration-150 ${
                      isInteractive
                        ? "cursor-pointer hover:bg-indigo-50/60 dark:hover:bg-indigo-950/40"
                        : "hover:bg-slate-50/70 dark:hover:bg-slate-800/50"
                    }`}
                  >
                    <td className="px-4 py-2.5 text-left align-middle font-mono text-xs font-semibold text-slate-900 dark:text-slate-100">
                      {isInteractive ? (
                        <button
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation();
                            onSelectFunction(fn);
                          }}
                          className="block w-full break-words rounded text-left text-indigo-700 underline-offset-2 transition-colors duration-150 [overflow-wrap:anywhere] hover:text-indigo-900 hover:underline focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:text-indigo-400 dark:hover:text-indigo-300"
                          title={`Przewiń kod do linii ${fn.start_line}: ${fn.name}`}
                        >
                          {fn.name}
                        </button>
                      ) : (
                        <span className="block break-words [overflow-wrap:anywhere]">{fn.name}</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 align-middle font-mono text-xs text-slate-600 dark:text-slate-400">
                      {fn.start_line}–{fn.end_line}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 align-middle font-mono text-xs text-slate-700 dark:text-slate-300">
                      {fn.covered_lines}/{fn.executable_lines}
                    </td>
                    <td className="w-40 px-4 py-2.5 align-middle sm:w-44">
                      <div className="flex items-center gap-2.5">
                        <div className="min-w-[64px] flex-1">
                          <CoverageProgressBar
                            percent={fn.coverage_percent}
                            label={`Pokrycie funkcji ${fn.name}: ${formatCoveragePercent(fn.coverage_percent)}`}
                          />
                        </div>
                        <span
                          className={`w-11 shrink-0 text-right font-mono text-xs font-bold ${tone.textClass}`}
                        >
                          {formatCoveragePercent(fn.coverage_percent)}
                        </span>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {filePath !== null && (
        <PaginationControls
          page={page}
          totalPages={totalPages}
          total={total}
          isLoading={isLoading}
          ariaLabel="Paginacja statystyk funkcji"
          onPageChange={onPageChange}
        />
      )}
    </section>
  );
}
