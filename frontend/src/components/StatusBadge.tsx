/**
 * Etykieta statusu analizy oparta na wspólnej mapie metadanych `ANALYSIS_STATUS_META`.
 */

import type { AnalysisStatus } from "../types/analysis";
import { ANALYSIS_STATUS_META } from "../utils/formatting";

interface StatusBadgeProps {
  readonly status: AnalysisStatus;
}

export function StatusBadge({ status }: StatusBadgeProps) {
  const meta = ANALYSIS_STATUS_META[status];

  return (
    <span
      className={`inline-flex items-center gap-1.5 text-xs font-medium transition-colors duration-200 ${meta.textClass}`}
    >
      <span
        className={`h-2 w-2 rounded-sm ${meta.dotClass} ${meta.isActive ? "animate-pulse" : ""}`}
        aria-hidden="true"
      />
      {meta.label}
    </span>
  );
}
