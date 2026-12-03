/**
 * Typy TypeScript odwzorowujące schematy JSON zwracane przez REST API (`backend/app/schemas.py`).
 *
 * Zawierają osobne interfejsy dla lekkich odpowiedzi (zlecenie, status pollingu,
 * element listy historii) oraz pełnego raportu szczegółowego (`AnalysisDetailResponse`).
 */

/** Dozwolone statusy cyklu życia zadania analizy pokrycia. */
export type AnalysisStatus = "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";

/** Dozwolone statusy pokrycia pojedynczej linii kodu źródłowego. */
export type LineStatus = "covered" | "uncovered" | "non_executable";

/** Generyczna odpowiedź stronicowana zwracana przez backend (`PaginatedResponse[T]`). */
export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

/** Żądanie zlecenia nowej analizy repozytorium GitHub (`POST /api/analyses`). */
export interface AnalysisCreateRequest {
  repo_url: string;
}

/** Odpowiedź HTTP 202 Accepted zwracana natychmiast po zleceniu nowej analizy. */
export interface AnalysisCreatedResponse {
  analysis_id: string;
  status: AnalysisStatus;
}

/** Lekka odpowiedź endpointu pollingu (`GET /api/analyses/{analysis_id}/status`). */
export interface AnalysisStatusResponse {
  analysis_id: string;
  status: AnalysisStatus;
  error_message: string | null;
}

/** Pojedynczy wiersz historii analiz zwracany przez `GET /api/analyses`. */
export interface AnalysisListItemResponse {
  analysis_id: string;
  repo_url: string;
  commit_hash: string | null;
  status: AnalysisStatus;
  coverage_percent: number | null;
  created_at: string;
}

/** Pokrycie pojedynczej linii kodu źródłowego. */
export interface LineCoverage {
  line_number: number;
  content: string;
  status: LineStatus;
}

/** Metryki pokrycia pojedynczej funkcji lub metody. */
export interface FunctionCoverage {
  name: string;
  start_line: number;
  end_line: number;
  executable_lines: number;
  covered_lines: number;
  coverage_percent: number;
}

/** Szczegółowy raport pokrycia pojedynczego pliku źródłowego. */
export interface FileCoverage {
  path: string;
  total_lines: number;
  executable_lines: number;
  covered_lines: number;
  uncovered_lines: number;
  coverage_percent: number;
  functions: FunctionCoverage[];
  lines: LineCoverage[];
}

/** Zagregowane metryki pokrycia oraz podsumowanie uruchomionych testów. */
export interface CoverageSummary {
  total_files: number;
  total_executable_lines: number;
  covered_lines: number;
  uncovered_lines: number;
  coverage_percent: number;
  tests_executed: number;
  tests_passed: number;
  tests_failed: number;
}

/** Pełny raport analizy zwracany przez `GET /api/analyses/{analysis_id}`. */
export interface AnalysisDetailResponse {
  analysis_id: string;
  repo_url: string;
  commit_hash: string | null;
  language: string;
  status: AnalysisStatus;
  created_at: string;
  execution_time_ms: number | null;
  error_message: string | null;
  summary: CoverageSummary | null;
  files: FileCoverage[];
}
