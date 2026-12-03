/**
 * Pasek postępu pokrycia kodu współdzielony między listą plików a tabelą funkcji.
 */

import { getCoverageTone } from "../utils/formatting";

interface CoverageProgressBarProps {
  readonly percent: number;
  readonly label?: string;
}

export function CoverageProgressBar({ percent, label }: CoverageProgressBarProps) {
  const clamped = Math.max(0, Math.min(100, percent));
  const tone = getCoverageTone(percent);

  return (
    <div
      className="h-2 w-full overflow-hidden rounded bg-slate-200 transition-colors duration-200 dark:bg-slate-800"
      role="progressbar"
      aria-valuenow={Number(clamped.toFixed(1))}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label ?? `Pokrycie kodu: ${clamped.toFixed(1)}%`}
    >
      <div
        className={`h-full rounded transition-all duration-300 ${tone.barClass}`}
        style={{ width: `${clamped}%` }}
      />
    </div>
  );
}
