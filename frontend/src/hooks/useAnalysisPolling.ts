/**
 * Hook cyklicznego odpytywania statusu zadania (`GET /api/analyses/{id}/status`).
 *
 * Dla analiz w stanie aktywnym (`PENDING` lub `RUNNING`) wysyła żądanie co 2 sekundy
 * z wykorzystaniem `AbortController`, aby bezpiecznie anulować trwające zapytania przy
 * zmianie wybranego raportu lub odmontowaniu komponentu. Po osiągnięciu stanu końcowego
 * (`COMPLETED` lub `FAILED`) zatrzymuje pętlę i wywołuje callback `onTerminalStatus`.
 */

import { useEffect, useRef, useState } from "react";
import { ApiError, fetchAnalysisStatus } from "../api/analysesApi";
import type { AnalysisStatus, AnalysisStatusResponse } from "../types/analysis";
import { isActiveAnalysisStatus } from "../utils/formatting";

const POLL_INTERVAL_MS = 2000;

interface UseAnalysisPollingOptions {
  /** Identyfikator aktywnie monitorowanej analizy (null wyłącza polling). */
  readonly analysisId: string | null;
  /** Bieżący znany status analizy — polling działa tylko dla `PENDING` / `RUNNING`. */
  readonly status: AnalysisStatus | null;
  /** Wywoływane po każdej udanej odpowiedzi z endpointu statusu. */
  readonly onStatusUpdate: (response: AnalysisStatusResponse) => void;
  /** Wywoływane jednorazowo po przejściu zadania w stan końcowy (`COMPLETED` lub `FAILED`). */
  readonly onTerminalStatus: (response: AnalysisStatusResponse) => void;
}

interface UseAnalysisPollingResult {
  /** Czy pętla pollingu jest obecnie aktywna. */
  readonly isPolling: boolean;
  /** Ewentualny komunikat przejściowego błędu sieci podczas odpytywania statusu. */
  readonly pollingError: string | null;
}

export function useAnalysisPolling({
  analysisId,
  status,
  onStatusUpdate,
  onTerminalStatus,
}: UseAnalysisPollingOptions): UseAnalysisPollingResult {
  const [pollingError, setPollingError] = useState<string | null>(null);
  const shouldPoll = Boolean(analysisId && status && isActiveAnalysisStatus(status));

  // Przechowujemy aktualne callbacki w refach, aby zmiana funkcji nie restartowała timera.
  const onStatusUpdateRef = useRef(onStatusUpdate);
  const onTerminalStatusRef = useRef(onTerminalStatus);
  onStatusUpdateRef.current = onStatusUpdate;
  onTerminalStatusRef.current = onTerminalStatus;

  useEffect(() => {
    if (!shouldPoll || !analysisId) {
      setPollingError(null);
      return;
    }

    let cancelled = false;
    let timerId: number | null = null;
    const abortController = new AbortController();

    const pollOnce = async (): Promise<void> => {
      try {
        const statusResponse = await fetchAnalysisStatus(analysisId, abortController.signal);
        if (cancelled) {
          return;
        }
        setPollingError(null);
        onStatusUpdateRef.current(statusResponse);

        if (!isActiveAnalysisStatus(statusResponse.status)) {
          // Osiągnięto stan końcowy (`COMPLETED` lub `FAILED`) — zatrzymujemy polling.
          onTerminalStatusRef.current(statusResponse);
          return;
        }
      } catch (error: unknown) {
        if (cancelled || (error instanceof DOMException && error.name === "AbortError")) {
          return;
        }
        const message =
          error instanceof ApiError
            ? error.message
            : "Wystąpił przejściowy błąd podczas sprawdzania statusu analizy.";
        setPollingError(message);
      }

      if (!cancelled) {
        timerId = window.setTimeout(() => {
          void pollOnce();
        }, POLL_INTERVAL_MS);
      }
    };

    // Pierwsze sprawdzenie planujemy po interwale pollingu, aby uniknąć duplikacji zaraz po POST/GET.
    timerId = window.setTimeout(() => {
      void pollOnce();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      abortController.abort();
      if (timerId !== null) {
        window.clearTimeout(timerId);
      }
    };
  }, [analysisId, shouldPoll]);

  return {
    isPolling: shouldPoll,
    pollingError,
  };
}
