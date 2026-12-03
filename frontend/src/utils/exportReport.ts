/**
 * Eksport pełnego raportu analizy do pliku JSON po stronie przeglądarki.
 *
 * Zapisuje niezmodyfikowany obiekt `AnalysisDetailResponse` otrzymany z REST API
 * bez dodatkowych przekształceń po stronie klienta.
 */

import type { AnalysisDetailResponse } from "../types/analysis";

/** Buduje bezpieczną nazwę pliku raportu na podstawie identyfikatora analizy. */
export function buildReportFilename(analysisId: string): string {
  const safeId = analysisId.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 64) || "report";
  return `coverage-report-${safeId}.json`;
}

/** Inicjuje pobranie kompletnego raportu analizy jako sformatowanego pliku `.json`. */
export function downloadReportAsJson(report: AnalysisDetailResponse): void {
  const serialized = JSON.stringify(report, null, 2);
  const blob = new Blob([serialized], { type: "application/json;charset=utf-8" });
  const objectUrl = URL.createObjectURL(blob);

  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = buildReportFilename(report.analysis_id);
  link.style.display = "none";

  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);

  // Zwolnienie adresu tymczasowego po zainicjowaniu pobierania przez przeglądarkę.
  window.setTimeout(() => {
    URL.revokeObjectURL(objectUrl);
  }, 0);
}
