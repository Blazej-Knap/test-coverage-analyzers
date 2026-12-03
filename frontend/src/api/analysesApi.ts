/**
 * Klient komunikacji z REST API backendu (`backend/app/routes.py`).
 *
 * Odpowiada za budowanie zapytań HTTP, przekazywanie `AbortSignal` oraz normalizację
 * błędów sieciowych i odpowiedzi FastAPI do jednego typu `ApiError`. Adres bazowy
 * pobierany jest ze zmiennej środowiskowej `VITE_API_URL` (domyślnie `http://localhost:8000`).
 */

import type {
  AnalysisCreatedResponse,
  AnalysisCreateRequest,
  AnalysisDetailResponse,
  AnalysisListItemResponse,
  AnalysisStatusResponse,
  FileCoverage,
  FunctionCoverage,
  PaginatedResponse,
} from "../types/analysis";

const DEFAULT_API_BASE_URL = "http://localhost:8000";

/** Zwraca znormalizowany bazowy adres backendu (bez końcowego ukośnika). */
export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_URL?.trim();
  const base = configured && configured.length > 0 ? configured : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, "");
}

/** Typowany błąd warstwy HTTP/API zawierający kod statusu i treść szczegółową. */
export class ApiError extends Error {
  public readonly status: number | null;
  public readonly detail: string;

  constructor(message: string, status: number | null, detail?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail ?? message;
  }
}

/** Sprawdza, czy nieznana wartość jest niepustym rekordem obiektowym. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** Usuwa domyślny prefiks Pydantic ("Value error, ") z komunikatów HTTP 422. */
function cleanValidationMessage(rawMessage: string): string {
  return rawMessage.replace(/^Value error,\s*/i, "").trim();
}

/** Wydobywa czytelny opis błędu z odpowiedzi JSON zwracanej przez FastAPI. */
function extractFastApiErrorDetail(payload: unknown): string | null {
  if (!isRecord(payload)) {
    return null;
  }
  const detail = payload.detail;
  if (typeof detail === "string" && detail.trim().length > 0) {
    return detail.trim();
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .filter((entry): entry is Record<string, unknown> => isRecord(entry))
      .map((entry) => (typeof entry.msg === "string" ? cleanValidationMessage(entry.msg) : ""))
      .filter((msg) => msg.length > 0);
    if (messages.length > 0) {
      return messages.join(" ");
    }
  }
  return null;
}

/** Buduje przyjazny dla użytkownika komunikat błędu dla kodów HTTP (w tym 422 i 503). */
function buildHttpErrorMessage(status: number, detail: string | null): string {
  if (status === 422) {
    return detail ?? "Przekazany adres repozytorium GitHub nie przeszedł walidacji API (HTTP 422).";
  }
  if (status === 503) {
    return detail
      ? `Kolejka analiz jest obecnie niedostępna (HTTP 503): ${detail}`
      : "Kolejka analiz (Redis/Worker) jest obecnie niedostępna (HTTP 503). Sprawdź uruchomienie usług backendu.";
  }
  if (status === 404) {
    return detail ?? "Nie znaleziono wskazanej analizy w bazie danych (HTTP 404).";
  }
  return detail ?? `Serwer API zwrócił nieoczekiwany błąd (HTTP ${status}).`;
}

/** Bezpiecznie parsuje treść odpowiedzi JSON lub zwraca null dla odpowiedzi bez JSON. */
async function readJsonSafely(response: Response): Promise<unknown> {
  const rawText = await response.text();
  if (!rawText.trim()) {
    return null;
  }
  try {
    return JSON.parse(rawText) as unknown;
  } catch {
    return null;
  }
}

/** Wspólna funkcja wykonująca żądanie HTTP do backendu i rzucająca `ApiError` przy błędzie. */
async function requestJson<TResponse>(path: string, init?: RequestInit): Promise<TResponse> {
  const url = `${getApiBaseUrl()}${path}`;
  let response: Response;

  try {
    response = await fetch(url, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });
  } catch (error: unknown) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiError(
      `Nie udało się połączyć z backendem API (${getApiBaseUrl()}). Upewnij się, że serwer FastAPI jest uruchomiony.`,
      null,
    );
  }

  const payload = await readJsonSafely(response);
  if (!response.ok) {
    const detail = extractFastApiErrorDetail(payload);
    throw new ApiError(buildHttpErrorMessage(response.status, detail), response.status, detail ?? undefined);
  }

  if (payload === null) {
    throw new ApiError("Backend zwrócił pustą odpowiedź zamiast danych JSON.", response.status);
  }
  return payload as TResponse;
}

/** Zleca nową asynchroniczną analizę repozytorium GitHub (`POST /api/analyses`). */
export function createAnalysis(
  repoUrl: string,
  signal?: AbortSignal,
): Promise<AnalysisCreatedResponse> {
  const body: AnalysisCreateRequest = { repo_url: repoUrl };
  return requestJson<AnalysisCreatedResponse>("/api/analyses", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}

/** Pobiera stronicowaną historię analiz posortowaną od najnowszej (`GET /api/analyses`). */
export function fetchAnalyses(
  page = 1,
  pageSize = 5,
  signal?: AbortSignal,
): Promise<PaginatedResponse<AnalysisListItemResponse>> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return requestJson<PaginatedResponse<AnalysisListItemResponse>>(
    `/api/analyses?${params.toString()}`,
    {
      method: "GET",
      signal,
    },
  );
}

/** Pobiera stronicowaną listę plików raportu (`GET /api/analyses/{id}/files`). */
export function fetchAnalysisFiles(
  analysisId: string,
  page = 1,
  pageSize = 5,
  signal?: AbortSignal,
): Promise<PaginatedResponse<FileCoverage>> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return requestJson<PaginatedResponse<FileCoverage>>(
    `/api/analyses/${encodeURIComponent(analysisId)}/files?${params.toString()}`,
    {
      method: "GET",
      signal,
    },
  );
}

/** Pobiera stronicowaną listę statystyk funkcji wybranego pliku (`GET /api/analyses/{id}/functions`). */
export function fetchAnalysisFunctions(
  analysisId: string,
  filePath: string,
  page = 1,
  pageSize = 10,
  signal?: AbortSignal,
): Promise<PaginatedResponse<FunctionCoverage>> {
  const params = new URLSearchParams({
    file_path: filePath,
    page: String(page),
    page_size: String(pageSize),
  });
  return requestJson<PaginatedResponse<FunctionCoverage>>(
    `/api/analyses/${encodeURIComponent(analysisId)}/functions?${params.toString()}`,
    {
      method: "GET",
      signal,
    },
  );
}

/** Pobiera lekki status analizy na potrzeby pollingu (`GET /api/analyses/{id}/status`). */
export function fetchAnalysisStatus(
  analysisId: string,
  signal?: AbortSignal,
): Promise<AnalysisStatusResponse> {
  return requestJson<AnalysisStatusResponse>(
    `/api/analyses/${encodeURIComponent(analysisId)}/status`,
    {
      method: "GET",
      signal,
    },
  );
}

/** Pobiera pełny raport analizy zgodny ze sztywnym kontraktem JSON (`GET /api/analyses/{id}`). */
export function fetchAnalysisDetail(
  analysisId: string,
  signal?: AbortSignal,
): Promise<AnalysisDetailResponse> {
  return requestJson<AnalysisDetailResponse>(
    `/api/analyses/${encodeURIComponent(analysisId)}`,
    {
      method: "GET",
      signal,
    },
  );
}
