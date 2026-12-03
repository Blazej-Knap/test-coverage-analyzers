/**
 * Formularz zlecenia nowej analizy dla publicznego adresu URL repozytorium GitHub.
 *
 * Wykonuje wstępną walidację adresu po stronie klienta przed wysłaniem żądania
 * oraz prezentuje komunikaty błędów zwrócone przez REST API (w tym HTTP 422 i 503).
 */

import { useState, type FormEvent } from "react";
import { validateGitHubUrl } from "../utils/githubUrl";

interface AnalysisFormProps {
  readonly isSubmitting: boolean;
  readonly apiError: string | null;
  readonly apiErrorStatus: number | null;
  readonly onClearApiError: () => void;
  readonly onSubmit: (repoUrl: string) => Promise<boolean>;
}

export function AnalysisForm({
  isSubmitting,
  apiError,
  apiErrorStatus,
  onClearApiError,
  onSubmit,
}: AnalysisFormProps) {
  const [repoUrl, setRepoUrl] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const localError = validateGitHubUrl(repoUrl);
    if (localError !== null) {
      setValidationError(localError);
      return;
    }

    setValidationError(null);
    const succeeded = await onSubmit(repoUrl.trim());
    if (succeeded) {
      setRepoUrl("");
    }
  };

  const activeError = validationError ?? apiError;
  const errorBadgeLabel =
    validationError !== null
      ? "Walidacja"
      : apiErrorStatus !== null
        ? `HTTP ${apiErrorStatus}`
        : "Błąd połączenia";

  return (
    <section
      aria-labelledby="new-analysis-heading"
      className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm transition-colors duration-200 dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="mb-3">
        <h2
          id="new-analysis-heading"
          className="text-base font-semibold text-slate-900 dark:text-slate-100"
        >
          Nowa analiza repozytorium GitHub
        </h2>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Wklej adres publicznego repozytorium Python, aby uruchomić analizę pokrycia testami
          automatycznymi.
        </p>
      </div>

      <form
        onSubmit={(event) => void handleSubmit(event)}
        noValidate
        className="flex flex-col gap-3 sm:flex-row"
      >
        <div className="flex-1">
          <label htmlFor="github-repo-url" className="sr-only">
            Adres URL repozytorium GitHub
          </label>
          <input
            id="github-repo-url"
            name="repo_url"
            type="url"
            value={repoUrl}
            onChange={(event) => {
              setRepoUrl(event.target.value);
              if (validationError !== null) {
                setValidationError(null);
              }
              if (apiError !== null) {
                onClearApiError();
              }
            }}
            placeholder="https://github.com/uzytkownik/projekt-python"
            disabled={isSubmitting}
            aria-invalid={activeError !== null}
            aria-describedby={activeError !== null ? "repo-url-error" : undefined}
            className={`w-full rounded-lg border px-3.5 py-2.5 text-sm text-slate-900 transition-colors duration-200 placeholder:text-slate-400 focus:outline-none focus:ring-2 disabled:cursor-not-allowed disabled:bg-slate-100 dark:text-slate-100 dark:placeholder:text-slate-500 dark:disabled:bg-slate-800/70 ${
              activeError !== null
                ? "border-rose-300 bg-rose-50/40 focus:border-rose-500 focus:ring-rose-200 dark:border-rose-700 dark:bg-rose-950/30 dark:focus:border-rose-500 dark:focus:ring-rose-900"
                : "border-slate-300 bg-white focus:border-indigo-500 focus:ring-indigo-200 dark:border-slate-700 dark:bg-slate-950 dark:focus:border-indigo-400 dark:focus:ring-indigo-900"
            }`}
          />
        </div>

        <button
          type="submit"
          disabled={isSubmitting}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors duration-200 hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 disabled:cursor-not-allowed disabled:bg-indigo-400 dark:bg-indigo-500 dark:hover:bg-indigo-600 dark:focus:ring-offset-slate-900 dark:disabled:bg-indigo-500/50"
        >
          {isSubmitting ? (
            <>
              <span
                className="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white"
                aria-hidden="true"
              />
              Zlecanie...
            </>
          ) : (
            "Analizuj"
          )}
        </button>
      </form>

      {activeError !== null && (
        <div
          id="repo-url-error"
          role="alert"
          className="mt-3 flex items-start gap-2.5 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800 transition-colors duration-200 dark:border-rose-900 dark:bg-rose-950/60 dark:text-rose-200"
        >
          <span className="mt-0.5 shrink-0 rounded bg-rose-100 px-1.5 py-0.5 font-mono text-xs font-semibold text-rose-700 dark:bg-rose-900/70 dark:text-rose-300">
            {errorBadgeLabel}
          </span>
          <span>{activeError}</span>
        </div>
      )}
    </section>
  );
}
