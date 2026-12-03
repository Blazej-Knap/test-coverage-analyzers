/**
 * Lekki wykres pierścieniowy (SVG Donut Chart) prezentujący ogólny procent pokrycia kodu.
 *
 * Komponent korzysta wyłącznie z gotowych metryk z obiektu `CoverageSummary`
 * bez przeliczania pokrycia po stronie klienta.
 */

import type { CoverageSummary } from "../types/analysis";
import { formatCoveragePercent, getCoverageTone } from "../utils/formatting";

interface CoverageDonutChartProps {
  readonly summary: CoverageSummary;
}

const SVG_SIZE = 168;
const STROKE_WIDTH = 16;
const RADIUS = (SVG_SIZE - STROKE_WIDTH) / 2;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

export function CoverageDonutChart({ summary }: CoverageDonutChartProps) {
  const clampedPercent = Math.max(0, Math.min(100, summary.coverage_percent));
  const strokeDashoffset = CIRCUMFERENCE * (1 - clampedPercent / 100);
  const tone = getCoverageTone(summary.coverage_percent);

  return (
    <div className="flex flex-col items-center justify-between gap-4 rounded-lg border border-slate-200 bg-white p-5 shadow-sm transition-colors duration-200 sm:flex-row lg:flex-col xl:flex-row dark:border-slate-800 dark:bg-slate-900">
      <div className="relative flex items-center justify-center">
        <svg
          width={SVG_SIZE}
          height={SVG_SIZE}
          viewBox={`0 0 ${SVG_SIZE} ${SVG_SIZE}`}
          className="-rotate-90"
          role="img"
          aria-label={`Wykres pokrycia kodu: ${formatCoveragePercent(summary.coverage_percent)}`}
        >
          {/* Tło pierścienia odpowiadające liniom niepokrytym */}
          <circle
            cx={SVG_SIZE / 2}
            cy={SVG_SIZE / 2}
            r={RADIUS}
            fill="none"
            strokeWidth={STROKE_WIDTH}
            className="stroke-rose-100 transition-colors duration-200 dark:stroke-rose-950/80"
          />
          {/* Łuk przedstawiający procent linii pokrytych */}
          <circle
            cx={SVG_SIZE / 2}
            cy={SVG_SIZE / 2}
            r={RADIUS}
            fill="none"
            strokeWidth={STROKE_WIDTH}
            strokeDasharray={CIRCUMFERENCE}
            strokeDashoffset={strokeDashoffset}
            strokeLinecap="round"
            className={`transition-all duration-500 ${tone.strokeClass}`}
          />
        </svg>

        <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
          <span className={`text-2xl font-bold tracking-tight ${tone.textClass}`}>
            {formatCoveragePercent(summary.coverage_percent)}
          </span>
          <span className="text-xs font-medium text-slate-500 dark:text-slate-400">pokrycia</span>
        </div>
      </div>

      <div className="flex flex-1 flex-col gap-2.5 text-sm">
        <h3 className={`text-sm font-semibold ${tone.textClass}`}>{tone.label}</h3>

        <dl className="space-y-2 text-xs text-slate-600 dark:text-slate-400">
          <div className="flex items-center justify-between gap-4">
            <dt className="flex items-center gap-2">
              <span
                className="h-2.5 w-2.5 rounded-sm bg-emerald-500 dark:bg-emerald-400"
                aria-hidden="true"
              />
              Linie pokryte
            </dt>
            <dd className="font-mono font-semibold text-slate-900 dark:text-slate-100">
              {summary.covered_lines}
            </dd>
          </div>

          <div className="flex items-center justify-between gap-4">
            <dt className="flex items-center gap-2">
              <span
                className="h-2.5 w-2.5 rounded-sm bg-rose-400 dark:bg-rose-500"
                aria-hidden="true"
              />
              Linie niepokryte
            </dt>
            <dd className="font-mono font-semibold text-slate-900 dark:text-slate-100">
              {summary.uncovered_lines}
            </dd>
          </div>

          <div className="flex items-center justify-between gap-4 border-t border-slate-100 pt-2 dark:border-slate-800">
            <dt className="font-medium text-slate-700 dark:text-slate-300">
              Wszystkie wykonywalne
            </dt>
            <dd className="font-mono font-semibold text-slate-900 dark:text-slate-100">
              {summary.total_executable_lines}
            </dd>
          </div>
        </dl>
      </div>
    </div>
  );
}
