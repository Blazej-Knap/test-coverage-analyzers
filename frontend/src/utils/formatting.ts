/**
 * Wspólne funkcje formatujące i mapowania stylów dla warstwy prezentacji.
 *
 * Moduł nie wykonuje żadnych obliczeń pokrycia kodu — wyłącznie formatuje gotowe
 * wartości zwrócone przez REST API oraz definiuje spójne mapowania statusów analizy,
 * progów procentu pokrycia i statusów linii kodu.
 */

import type { AnalysisStatus, LineStatus } from "../types/analysis";

/** Metadane prezentacyjne dla każdego statusu cyklu życia analizy. */
export interface StatusMeta {
  readonly label: string;
  readonly textClass: string;
  readonly dotClass: string;
  readonly isActive: boolean;
}

/** Pojedyncze źródło prawdy mapujące `AnalysisStatus` na polską etykietę i kolory (light/dark). */
export const ANALYSIS_STATUS_META: Record<AnalysisStatus, StatusMeta> = {
  PENDING: {
    label: "Oczekuje",
    textClass: "text-amber-700 dark:text-amber-400",
    dotClass: "bg-amber-500 dark:bg-amber-400",
    isActive: true,
  },
  RUNNING: {
    label: "W trakcie",
    textClass: "text-sky-700 dark:text-sky-400",
    dotClass: "bg-sky-500 dark:bg-sky-400",
    isActive: true,
  },
  COMPLETED: {
    label: "Zakończona",
    textClass: "text-emerald-700 dark:text-emerald-400",
    dotClass: "bg-emerald-500 dark:bg-emerald-400",
    isActive: false,
  },
  FAILED: {
    label: "Błąd",
    textClass: "text-rose-700 dark:text-rose-400",
    dotClass: "bg-rose-500 dark:bg-rose-400",
    isActive: false,
  },
};

/** Informuje, czy zadanie nadal wymaga cyklicznego pollingu statusu. */
export function isActiveAnalysisStatus(status: AnalysisStatus): boolean {
  return ANALYSIS_STATUS_META[status].isActive;
}

/** Metadane prezentacyjne dla statusu pojedynczej linii kodu w podglądzie źródła. */
export interface LineStatusMeta {
  readonly label: string;
  readonly description: string;
  readonly shortBadge: string;
  readonly rowClass: string;
  readonly gutterClass: string;
  readonly badgeClass: string;
  readonly codeClass: string;
  readonly legendSwatchClass: string;
}

/** Mapowanie `LineStatus` na klasy wiersza, znacznik boczny i opisy w legendzie podglądu kodu. */
export const LINE_STATUS_META: Record<LineStatus, LineStatusMeta> = {
  covered: {
    label: "Pokryta",
    description: "Linia wykonywalna uruchomiona podczas testów",
    shortBadge: "+",
    rowClass:
      "bg-emerald-50/80 hover:bg-emerald-100/70 dark:bg-emerald-950/45 dark:hover:bg-emerald-950/75",
    gutterClass:
      "border-l-4 border-l-emerald-500 bg-emerald-100/60 text-emerald-700 dark:border-l-emerald-400 dark:bg-emerald-950/75 dark:text-emerald-300",
    badgeClass: "font-bold text-emerald-700 dark:text-emerald-400",
    codeClass: "text-slate-900 dark:text-slate-100",
    legendSwatchClass:
      "border-emerald-400 bg-emerald-100 text-emerald-800 dark:border-emerald-700 dark:bg-emerald-950/80 dark:text-emerald-300",
  },
  uncovered: {
    label: "Niepokryta",
    description: "Linia wykonywalna nieuruchomiona przez testy",
    shortBadge: "!",
    rowClass: "bg-rose-50/90 hover:bg-rose-100/80 dark:bg-rose-950/45 dark:hover:bg-rose-950/75",
    gutterClass:
      "border-l-4 border-l-rose-500 bg-rose-100/70 text-rose-700 dark:border-l-rose-400 dark:bg-rose-950/75 dark:text-rose-300",
    badgeClass: "font-bold text-rose-700 dark:text-rose-400",
    codeClass: "text-slate-900 dark:text-slate-100",
    legendSwatchClass:
      "border-rose-400 bg-rose-100 text-rose-800 dark:border-rose-700 dark:bg-rose-950/80 dark:text-rose-300",
  },
  non_executable: {
    label: "Niewykonywalna",
    description: "Komentarz, pusta linia, docstring lub deklaracja niewykonywalna",
    shortBadge: "·",
    rowClass: "bg-white hover:bg-slate-50/80 dark:bg-slate-900 dark:hover:bg-slate-800/60",
    gutterClass:
      "border-l-4 border-l-transparent bg-slate-50/70 text-slate-400 dark:bg-slate-950/60 dark:text-slate-500",
    badgeClass: "text-slate-300 dark:text-slate-600",
    codeClass: "text-slate-500 dark:text-slate-400",
    legendSwatchClass:
      "border-slate-300 bg-slate-100 text-slate-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-400",
  },
};

/** Zestaw klas kolorystycznych dla progów procentu pokrycia kodu. */
export interface CoverageTone {
  readonly textClass: string;
  readonly barClass: string;
  readonly strokeClass: string;
  readonly label: string;
}

/** Zwraca spójną paletę kolorów dla podanego procentu pokrycia (>= 80%, >= 50%, < 50%). */
export function getCoverageTone(percent: number): CoverageTone {
  if (percent >= 80) {
    return {
      textClass: "text-emerald-700 dark:text-emerald-400",
      barClass: "bg-emerald-500 dark:bg-emerald-400",
      strokeClass: "stroke-emerald-500 dark:stroke-emerald-400",
      label: "Wysokie pokrycie",
    };
  }
  if (percent >= 50) {
    return {
      textClass: "text-amber-700 dark:text-amber-400",
      barClass: "bg-amber-500 dark:bg-amber-400",
      strokeClass: "stroke-amber-500 dark:stroke-amber-400",
      label: "Średnie pokrycie",
    };
  }
  return {
    textClass: "text-rose-700 dark:text-rose-400",
    barClass: "bg-rose-500 dark:bg-rose-400",
    strokeClass: "stroke-rose-500 dark:stroke-rose-400",
    label: "Niskie pokrycie",
  };
}

/** Formatuje wartość procentową z dokładnością do jednego miejsca po przecinku. */
export function formatCoveragePercent(value: number | null): string {
  if (value === null) {
    return "—";
  }
  return `${value.toFixed(1)}%`;
}

/** Formatuje czas wykonania analizy z milisekund do czytelnej postaci (ms lub s). */
export function formatExecutionTime(ms: number | null): string {
  if (ms === null) {
    return "—";
  }
  if (ms < 1000) {
    return `${ms} ms`;
  }
  return `${(ms / 1000).toFixed(2).replace(".", ",")} s`;
}

/** Formatuje znacznik czasu ISO-8601 do lokalnego formatu daty i godziny (`pl-PL`). */
export function formatTimestamp(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  return new Intl.DateTimeFormat("pl-PL", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

/** Skraca 40-znakowy hash commita SHA-1 do standardowych 7 znaków. */
export function formatShortCommit(commitHash: string | null): string {
  if (!commitHash) {
    return "—";
  }
  return commitHash.slice(0, 7);
}
