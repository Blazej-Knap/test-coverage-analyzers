/**
 * Pasek sterowania paginacją po stronie backendu współdzielony przez listy historii,
 * plików oraz statystyk funkcji.
 *
 * Prezentuje numer bieżącej strony (`page` z `total_pages`), łączną liczbę elementów
 * (`total`) oraz przyciski nawigacyjne „Poprzednia” / „Następna”.
 */

interface PaginationControlsProps {
  /** Aktualny numer strony zwrócony przez backend (liczony od 1). */
  readonly page: number;
  /** Łączna liczba stron zwrócona przez backend (`total_pages`). */
  readonly totalPages: number;
  /** Łączna liczba wszystkich rekordów w backendzie (`total`). */
  readonly total: number;
  /** Czy trwa pobieranie kolejnej strony z API (blokuje przyciski). */
  readonly isLoading?: boolean;
  /** Etykieta dostępnościowa nawigacji (np. "Paginacja historii analiz"). */
  readonly ariaLabel: string;
  /** Wywoływane po kliknięciu Poprzednia / Następna z docelowym numerem strony. */
  readonly onPageChange: (nextPage: number) => void;
}

export function PaginationControls({
  page,
  totalPages,
  total,
  isLoading = false,
  ariaLabel,
  onPageChange,
}: PaginationControlsProps) {
  if (total === 0) {
    return null;
  }

  const safeTotalPages = Math.max(1, totalPages);
  const canGoPrev = page > 1 && !isLoading;
  const canGoNext = page < safeTotalPages && !isLoading;

  return (
    <nav
      aria-label={ariaLabel}
      className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 bg-slate-50/70 px-4 py-2.5 text-xs transition-colors duration-200 dark:border-slate-800 dark:bg-slate-950/50"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-slate-600 dark:text-slate-400">
        <span>
          Strona{" "}
          <strong className="font-mono font-semibold text-slate-900 dark:text-slate-100">
            {page}
          </strong>{" "}
          z{" "}
          <strong className="font-mono font-semibold text-slate-900 dark:text-slate-100">
            {safeTotalPages}
          </strong>
        </span>
        <span className="text-slate-300 dark:text-slate-700" aria-hidden="true">
          |
        </span>
        <span>
          Łącznie:{" "}
          <strong className="font-mono font-semibold text-slate-900 dark:text-slate-100">
            {total}
          </strong>
        </span>
      </div>

      <div className="inline-flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => onPageChange(page - 1)}
          disabled={!canGoPrev}
          className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors duration-150 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-45 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          Poprzednia
        </button>
        <button
          type="button"
          onClick={() => onPageChange(page + 1)}
          disabled={!canGoNext}
          className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors duration-150 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-45 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          Następna
        </button>
      </div>
    </nav>
  );
}
