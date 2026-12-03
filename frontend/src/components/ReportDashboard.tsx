/**
 * Dashboard ukończonego raportu pokrycia kodu (`status === "COMPLETED"`).
 *
 * Układ 3-sekcyjny:
 * 1. Górna sekcja (`8:4`): metadane raportu + eksport JSON, wykres pierścieniowy
 *    i karty metryk po lewej oraz panel spaginowanej historii analiz po prawej.
 * 2. Środkowa sekcja (`5:7` na 100% szerokości): spaginowana po stronie backendu
 *    lista plików (`/files`) oraz tabela statystyk funkcji (`/functions`).
 * 3. Dolna sekcja (`12/12`, 100% szerokości bez panelu bocznego): `SourceCodeViewer`.
 *
 * Uwaga: komponent otrzymuje `key={report.analysis_id}` w `App.tsx`, dzięki czemu
 * stan wybranego pliku i numerów stron resetuje się automatycznie przy zmianie raportu.
 */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, fetchAnalysisFiles, fetchAnalysisFunctions } from "../api/analysesApi";
import type {
  AnalysisDetailResponse,
  FileCoverage,
  FunctionCoverage,
  PaginatedResponse,
} from "../types/analysis";
import { downloadReportAsJson } from "../utils/exportReport";
import { formatShortCommit, formatTimestamp } from "../utils/formatting";
import { extractRepoDisplayName } from "../utils/githubUrl";
import { CoverageDonutChart } from "./CoverageDonutChart";
import { FileListPanel } from "./FileListPanel";
import { FunctionStatsTable } from "./FunctionStatsTable";
import { SourceCodeViewer, type LineScrollTarget } from "./SourceCodeViewer";
import { StatusBadge } from "./StatusBadge";
import { SummaryCards } from "./SummaryCards";

const FILES_PAGE_SIZE = 5;
const FUNCTIONS_PAGE_SIZE = 10;

interface ReportDashboardProps {
  readonly report: AnalysisDetailResponse;
  /** Slot na panel historii analiz umieszczony obok górnej sekcji podsumowania (`8:4`). */
  readonly historyPanel?: ReactNode;
}

/** Buduje początkowy pusty stan odpowiedzi stronicowanej przed odpowiedzią z API. */
function createEmptyPage<T>(pageSize: number): PaginatedResponse<T> {
  return {
    items: [],
    total: 0,
    page: 1,
    page_size: pageSize,
    total_pages: 0,
  };
}

/** Wyodrębnia czytelny komunikat błędu dla paneli paginowanych. */
function formatApiError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function ReportDashboard({ report, historyPanel }: ReportDashboardProps) {
  // Wybrany plik inicjalizujemy z pełnego raportu; zmiana strony listy plików nie resetuje go.
  const [selectedFile, setSelectedFile] = useState<FileCoverage | null>(
    () => report.files[0] ?? null,
  );
  const [scrollTarget, setScrollTarget] = useState<LineScrollTarget | null>(null);
  const scrollRequestCounterRef = useRef(0);

  // Stan stronicowanej listy plików (`GET /api/analyses/{id}/files`).
  const [filesPage, setFilesPage] = useState(1);
  const [filesData, setFilesData] = useState<PaginatedResponse<FileCoverage>>(() =>
    createEmptyPage<FileCoverage>(FILES_PAGE_SIZE),
  );
  const [isFilesLoading, setIsFilesLoading] = useState(true);
  const [filesError, setFilesError] = useState<string | null>(null);

  // Stan stronicowanej tabeli funkcji (`GET /api/analyses/{id}/functions`).
  const [functionsPage, setFunctionsPage] = useState(1);
  const [functionsData, setFunctionsData] = useState<PaginatedResponse<FunctionCoverage>>(() =>
    createEmptyPage<FunctionCoverage>(FUNCTIONS_PAGE_SIZE),
  );
  const [isFunctionsLoading, setIsFunctionsLoading] = useState(false);
  const [functionsError, setFunctionsError] = useState<string | null>(null);

  const selectedFilePath = selectedFile?.path ?? null;
  const repoLabel = extractRepoDisplayName(report.repo_url);

  // Pobieranie bieżącej strony plików wyłącznie z backendu (zero lokalnego `.slice()`).
  useEffect(() => {
    const controller = new AbortController();
    setIsFilesLoading(true);
    setFilesError(null);

    const loadFilesPage = async (): Promise<void> => {
      try {
        const response = await fetchAnalysisFiles(
          report.analysis_id,
          filesPage,
          FILES_PAGE_SIZE,
          controller.signal,
        );
        if (!controller.signal.aborted) {
          setFilesData(response);
        }
      } catch (error: unknown) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        setFilesError(formatApiError(error, "Nie udało się pobrać listy plików analizy."));
      } finally {
        if (!controller.signal.aborted) {
          setIsFilesLoading(false);
        }
      }
    };

    void loadFilesPage();
    return () => {
      controller.abort();
    };
  }, [report.analysis_id, filesPage]);

  // Pobieranie bieżącej strony statystyk funkcji wybranego pliku wyłącznie z backendu.
  useEffect(() => {
    if (selectedFilePath === null) {
      setFunctionsData(createEmptyPage<FunctionCoverage>(FUNCTIONS_PAGE_SIZE));
      setFunctionsError(null);
      setIsFunctionsLoading(false);
      return;
    }

    const controller = new AbortController();
    setIsFunctionsLoading(true);
    setFunctionsError(null);

    const loadFunctionsPage = async (): Promise<void> => {
      try {
        const response = await fetchAnalysisFunctions(
          report.analysis_id,
          selectedFilePath,
          functionsPage,
          FUNCTIONS_PAGE_SIZE,
          controller.signal,
        );
        if (!controller.signal.aborted) {
          setFunctionsData(response);
        }
      } catch (error: unknown) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        setFunctionsError(
          formatApiError(error, "Nie udało się pobrać statystyk funkcji dla wybranego pliku."),
        );
      } finally {
        if (!controller.signal.aborted) {
          setIsFunctionsLoading(false);
        }
      }
    };

    void loadFunctionsPage();
    return () => {
      controller.abort();
    };
  }, [report.analysis_id, selectedFilePath, functionsPage]);

  /** Przełącza aktywny plik, zeruje cel przewijania kodu i wraca na 1. stronę funkcji. */
  const handleSelectFile = (file: FileCoverage): void => {
    setSelectedFile(file);
    setFunctionsPage(1);
    setScrollTarget(null);
  };

  /** Przewija `SourceCodeViewer` do linii początkowej klikniętej funkcji. */
  const handleSelectFunction = (fn: FunctionCoverage): void => {
    scrollRequestCounterRef.current += 1;
    setScrollTarget({
      lineNumber: fn.start_line,
      requestId: scrollRequestCounterRef.current,
    });
  };

  return (
    <div className="space-y-6">
      {/* Górna sekcja (8:4): metadane raportu + podsumowanie po lewej, historia analiz po prawej */}
      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
        <div className={historyPanel ? "space-y-5 lg:col-span-8" : "space-y-5 lg:col-span-12"}>
          {/* Nagłówek metadanych raportu oraz przycisk eksportu JSON */}
          <header className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-3">
                  <h2 className="text-lg font-bold text-slate-900 dark:text-slate-100">
                    {repoLabel}
                  </h2>
                  <StatusBadge status={report.status} />
                </div>
                <a
                  href={report.repo_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-1 inline-block break-all text-xs text-indigo-600 transition-colors duration-200 hover:text-indigo-800 hover:underline dark:text-indigo-400 dark:hover:text-indigo-300"
                >
                  {report.repo_url}
                </a>
              </div>

              <div className="flex flex-wrap items-center gap-4">
                <dl className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-600 dark:text-slate-400">
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Język</dt>
                    <dd className="font-mono font-semibold uppercase text-slate-800 dark:text-slate-200">
                      {report.language}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Commit</dt>
                    <dd className="font-mono font-semibold text-slate-800 dark:text-slate-200">
                      {formatShortCommit(report.commit_hash)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Data utworzenia</dt>
                    <dd className="font-medium text-slate-800 dark:text-slate-200">
                      {formatTimestamp(report.created_at)}
                    </dd>
                  </div>
                </dl>

                <button
                  type="button"
                  onClick={() => downloadReportAsJson(report)}
                  className="inline-flex items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs font-semibold text-indigo-700 transition-colors duration-200 hover:bg-indigo-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300 dark:hover:bg-indigo-900/70 dark:focus:ring-offset-slate-900"
                >
                  <svg
                    className="h-4 w-4 shrink-0"
                    viewBox="0 0 20 20"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.75"
                    aria-hidden="true"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M10 3.5v9m0 0l-3.5-3.5M10 12.5l3.5-3.5M4 15.5h12"
                    />
                  </svg>
                  Eksportuj raport JSON
                </button>
              </div>
            </div>
          </header>

          {/* Podsumowanie metryk i wykres pokrycia */}
          {report.summary !== null ? (
            <div className="space-y-4">
              <CoverageDonutChart summary={report.summary} />
              <SummaryCards
                summary={report.summary}
                executionTimeMs={report.execution_time_ms}
              />
            </div>
          ) : (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 transition-colors duration-200 dark:border-amber-800/70 dark:bg-amber-950/50 dark:text-amber-200">
              Analiza ma status zakończony, ale raport nie zawiera sekcji podsumowania (`summary`).
            </div>
          )}
        </div>

        {historyPanel && <div className="lg:col-span-4">{historyPanel}</div>}
      </div>

      {/* Środkowa sekcja (5:7 na 100% szerokości): lista plików oraz tabela statystyk funkcji */}
      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <FileListPanel
            files={filesData.items}
            total={filesData.total}
            page={filesData.page}
            totalPages={filesData.total_pages}
            isLoading={isFilesLoading}
            error={filesError}
            selectedFilePath={selectedFilePath}
            onSelectFile={handleSelectFile}
            onPageChange={setFilesPage}
          />
        </div>
        <div className="lg:col-span-7">
          <FunctionStatsTable
            filePath={selectedFilePath}
            functions={functionsData.items}
            total={functionsData.total}
            page={functionsData.page}
            totalPages={functionsData.total_pages}
            isLoading={isFunctionsLoading}
            error={functionsError}
            onPageChange={setFunctionsPage}
            onSelectFunction={handleSelectFunction}
          />
        </div>
      </div>

      {/* Dolna sekcja (12/12 — 100% szerokości bez bocznego panelu): podgląd kodu źródłowego */}
      <SourceCodeViewer
        key={selectedFilePath ?? "no-file"}
        file={selectedFile}
        scrollTarget={scrollTarget}
      />
    </div>
  );
}
