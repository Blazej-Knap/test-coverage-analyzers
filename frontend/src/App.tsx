/**
 * Główny komponent aplikacji klienckiej React (Thin Client).
 *
 * Koordynuje zlecanie analiz, automatyczny polling statusu (`PENDING`/`RUNNING`),
 * pobieranie pełnego raportu po zakończeniu, przełączanie się między rekordami
 * z historii oraz wybór motywu jasnego/ciemnego bez wykonywania jakichkolwiek
 * obliczeń pokrycia po stronie klienta.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  createAnalysis,
  fetchAnalyses,
  fetchAnalysisDetail,
} from "./api/analysesApi";
import { AnalysisForm } from "./components/AnalysisForm";
import { AnalysisHistoryPanel } from "./components/AnalysisHistoryPanel";
import { AnalysisProgressBanner } from "./components/AnalysisProgressBanner";
import { ReportDashboard } from "./components/ReportDashboard";
import { useAnalysisPolling } from "./hooks/useAnalysisPolling";
import { useTheme } from "./hooks/useTheme";
import type {
  AnalysisDetailResponse,
  AnalysisListItemResponse,
  AnalysisStatus,
  AnalysisStatusResponse,
  PaginatedResponse,
} from "./types/analysis";
import { isActiveAnalysisStatus } from "./utils/formatting";

const HISTORY_PAGE_SIZE = 5;

/** Buduje tymczasowy obiekt szczegółów po HTTP 202 dla aktywnej analizy (`PENDING` / `RUNNING`). */
function buildActiveDetail(
  analysisId: string,
  repoUrl: string,
  status: AnalysisStatus,
): AnalysisDetailResponse {
  return {
    analysis_id: analysisId,
    repo_url: repoUrl,
    commit_hash: null,
    language: "python",
    status,
    created_at: new Date().toISOString(),
    execution_time_ms: null,
    error_message: null,
    summary: null,
    files: [],
  };
}

/** Zwraca pustą strukturę odpowiedzi stronicowanej historii analiz. */
function createEmptyHistoryPage(): PaginatedResponse<AnalysisListItemResponse> {
  return {
    items: [],
    total: 0,
    page: 1,
    page_size: HISTORY_PAGE_SIZE,
    total_pages: 0,
  };
}

/** Wyodrębnia czytelny komunikat błędu API lub zwraca domyślny komunikat zastępczy. */
function toErrorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export default function App() {
  const { isDark, toggleTheme } = useTheme();

  const [historyData, setHistoryData] = useState<PaginatedResponse<AnalysisListItemResponse>>(
    createEmptyHistoryPage,
  );
  const [isHistoryLoading, setIsHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [selectedReport, setSelectedReport] = useState<AnalysisDetailResponse | null>(null);
  const [isDetailLoading, setIsDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitErrorStatus, setSubmitErrorStatus] = useState<number | null>(null);

  const detailAbortRef = useRef<AbortController | null>(null);
  const historyAbortRef = useRef<AbortController | null>(null);
  const historyPageRef = useRef(1);
  historyPageRef.current = historyData.page;

  /** Pobiera pełny raport wybranej analizy, anulując ewentualne poprzednie żądanie w locie. */
  const loadAnalysisDetail = useCallback(async (analysisId: string): Promise<void> => {
    detailAbortRef.current?.abort();
    const controller = new AbortController();
    detailAbortRef.current = controller;

    setIsDetailLoading(true);
    setDetailError(null);
    try {
      const detail = await fetchAnalysisDetail(analysisId, controller.signal);
      if (!controller.signal.aborted) {
        setSelectedReport(detail);
      }
    } catch (error: unknown) {
      if (error instanceof DOMException && error.name === "AbortError") {
        return;
      }
      setDetailError(toErrorMessage(error, "Nie udało się pobrać szczegółów wybranego raportu."));
    } finally {
      if (!controller.signal.aborted) {
        setIsDetailLoading(false);
      }
    }
  }, []);

  /** Pobiera wybraną stronę historii analiz z backendu (`GET /api/analyses?page=...&page_size=5`). */
  const loadHistory = useCallback(async (page = 1): Promise<AnalysisListItemResponse[]> => {
    historyAbortRef.current?.abort();
    const controller = new AbortController();
    historyAbortRef.current = controller;

    setIsHistoryLoading(true);
    setHistoryError(null);
    try {
      const response = await fetchAnalyses(page, HISTORY_PAGE_SIZE, controller.signal);
      if (!controller.signal.aborted) {
        setHistoryData(response);
      }
      return response.items;
    } catch (error: unknown) {
      if (error instanceof DOMException && error.name === "AbortError") {
        return [];
      }
      setHistoryError(toErrorMessage(error, "Nie udało się pobrać historii analiz."));
      return [];
    } finally {
      if (!controller.signal.aborted) {
        setIsHistoryLoading(false);
      }
    }
  }, []);

  // Ładowanie 1. strony historii przy starcie oraz automatyczne otwarcie najnowszego zapisu.
  useEffect(() => {
    let active = true;
    const bootstrap = async (): Promise<void> => {
      const items = await loadHistory(1);
      const latest = items[0];
      if (active && latest) {
        await loadAnalysisDetail(latest.analysis_id);
      }
    };
    void bootstrap();

    return () => {
      active = false;
      detailAbortRef.current?.abort();
      historyAbortRef.current?.abort();
    };
  }, [loadHistory, loadAnalysisDetail]);

  /** Aktualizuje lokalny status aktywnej analizy i wpisu na bieżącej stronie historii. */
  const handleStatusUpdate = useCallback((statusUpdate: AnalysisStatusResponse): void => {
    setSelectedReport((prev) =>
      prev && prev.analysis_id === statusUpdate.analysis_id
        ? {
            ...prev,
            status: statusUpdate.status,
            error_message: statusUpdate.error_message,
          }
        : prev,
    );
    setHistoryData((prev) => ({
      ...prev,
      items: prev.items.map((item) =>
        item.analysis_id === statusUpdate.analysis_id
          ? { ...item, status: statusUpdate.status }
          : item,
      ),
    }));
  }, []);

  /** Po osiągnięciu `COMPLETED` lub `FAILED` dociąga kompletny raport i odświeża historię. */
  const handleTerminalStatus = useCallback(
    (statusUpdate: AnalysisStatusResponse): void => {
      void loadAnalysisDetail(statusUpdate.analysis_id);
      void loadHistory(historyPageRef.current);
    },
    [loadAnalysisDetail, loadHistory],
  );

  const { isPolling, pollingError } = useAnalysisPolling({
    analysisId: selectedReport?.analysis_id ?? null,
    status: selectedReport?.status ?? null,
    onStatusUpdate: handleStatusUpdate,
    onTerminalStatus: handleTerminalStatus,
  });

  /** Zleca analizę (`POST /api/analyses`); dla zdeduplikowanego `COMPLETED` od razu pobiera raport. */
  const handleCreateAnalysis = async (repoUrl: string): Promise<boolean> => {
    setIsSubmitting(true);
    setSubmitError(null);
    setSubmitErrorStatus(null);
    setDetailError(null);

    try {
      const created = await createAnalysis(repoUrl);
      if (!isActiveAnalysisStatus(created.status)) {
        // Backend zwrócił istniejący wynik (np. COMPLETED dla tego samego commita) — bez pollingu.
        await loadAnalysisDetail(created.analysis_id);
      } else {
        setSelectedReport(buildActiveDetail(created.analysis_id, repoUrl, created.status));
      }
      void loadHistory(1);
      return true;
    } catch (error: unknown) {
      if (error instanceof ApiError) {
        setSubmitError(error.message);
        setSubmitErrorStatus(error.status);
      } else {
        setSubmitError("Wystąpił nieoczekiwany błąd podczas zlecania analizy.");
        setSubmitErrorStatus(null);
      }
      return false;
    } finally {
      setIsSubmitting(false);
    }
  };

  const historyPanel = (
    <AnalysisHistoryPanel
      items={historyData.items}
      total={historyData.total}
      page={historyData.page}
      totalPages={historyData.total_pages}
      selectedAnalysisId={selectedReport?.analysis_id ?? null}
      isLoading={isHistoryLoading}
      error={historyError}
      onSelect={(analysisId) => void loadAnalysisDetail(analysisId)}
      onRefresh={() => void loadHistory(historyData.page)}
      onPageChange={(nextPage) => void loadHistory(nextPage)}
    />
  );

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 transition-colors duration-200 dark:bg-slate-950 dark:text-slate-100">
      <header className="border-b border-slate-200 bg-white transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-4 sm:px-6 lg:px-8">
          <h1 className="text-xl font-bold tracking-tight text-slate-900 dark:text-slate-100">
            Analizator Pokrycia Kodu Testami
          </h1>

          {/* Kompaktowy przełącznik motywu jasnego/ciemnego */}
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={isDark ? "Przełącz na motyw jasny" : "Przełącz na motyw ciemny"}
            title={isDark ? "Przełącz na motyw jasny" : "Przełącz na motyw ciemny"}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition-colors duration-200 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700 dark:focus:ring-offset-slate-900"
          >
            {isDark ? (
              <>
                <svg
                  className="h-4 w-4 text-amber-400"
                  viewBox="0 0 20 20"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.75"
                  aria-hidden="true"
                >
                  <circle cx="10" cy="10" r="3.5" />
                  <path
                    strokeLinecap="round"
                    d="M10 2.5v1.75M10 15.75v1.75M4.7 4.7l1.25 1.25M14.05 14.05l1.25 1.25M2.5 10h1.75M15.75 10h1.75M4.7 15.3l1.25-1.25M14.05 5.95l1.25-1.25"
                  />
                </svg>
                <span className="hidden sm:inline">Jasny</span>
              </>
            ) : (
              <>
                <svg
                  className="h-4 w-4 text-slate-600"
                  viewBox="0 0 20 20"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.75"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    d="M16.5 12.25A6.75 6.75 0 017.75 3.5a6.75 6.75 0 108.75 8.75z"
                  />
                </svg>
                <span className="hidden sm:inline">Ciemny</span>
              </>
            )}
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6 lg:px-8">
        <AnalysisForm
          isSubmitting={isSubmitting}
          apiError={submitError}
          apiErrorStatus={submitErrorStatus}
          onClearApiError={() => {
            setSubmitError(null);
            setSubmitErrorStatus(null);
          }}
          onSubmit={handleCreateAnalysis}
        />

        {detailError !== null && (
          <div
            role="alert"
            className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800 transition-colors duration-200 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-200"
          >
            {detailError}
          </div>
        )}

        {selectedReport?.status === "COMPLETED" ? (
          <ReportDashboard
            key={selectedReport.analysis_id}
            report={selectedReport}
            historyPanel={historyPanel}
          />
        ) : (
          <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
            <section className="space-y-4 lg:col-span-8">
              {isDetailLoading && !selectedReport ? (
                <div className="rounded-lg border border-slate-200 bg-white p-10 text-center text-sm text-slate-500 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
                  Wczytywanie raportu analizy...
                </div>
              ) : !selectedReport ? (
                <div className="rounded-lg border border-dashed border-slate-300 bg-white p-10 text-center shadow-sm transition-colors duration-200 dark:border-slate-700 dark:bg-slate-900">
                  <h2 className="text-base font-semibold text-slate-800 dark:text-slate-100">
                    Brak wybranego raportu
                  </h2>
                  <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                    Zleć nową analizę repozytorium GitHub powyżej lub wybierz zapisany raport z
                    panelu historii po prawej stronie.
                  </p>
                </div>
              ) : (
                <AnalysisProgressBanner
                  analysis={selectedReport}
                  isPolling={isPolling}
                  pollingError={pollingError}
                />
              )}
            </section>

            <div className="lg:col-span-4">{historyPanel}</div>
          </div>
        )}
      </main>
    </div>
  );
}
