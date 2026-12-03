/**
 * Walidacja i formatowanie publicznych adresów URL repozytoriów GitHub po stronie klienta.
 *
 * Reguły odwzorowują walidację z `GitHubLoader.validate_url()` w `engine/github_loader.py`,
 * aby odrzucać błędne adresy natychmiast w formularzu przed wysłaniem żądania HTTP.
 */

const GITHUB_HOST = "github.com";
const OWNER_PATTERN = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$/;
const REPO_PATTERN = /^[A-Za-z0-9._-]{1,100}$/;

/** Waliduje URL repozytorium GitHub. Zwraca komunikat błędu po polsku lub `null`, gdy adres jest poprawny. */
export function validateGitHubUrl(rawUrl: string): string | null {
  const candidate = rawUrl.trim();
  if (!candidate) {
    return "Podaj publiczny adres URL repozytorium GitHub (np. https://github.com/owner/repo).";
  }

  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return "Niepoprawny format adresu URL. Oczekiwano https://github.com/<owner>/<repo>.";
  }

  if (parsed.protocol !== "https:") {
    return "Dozwolony jest wyłącznie publiczny adres GitHub z protokołem https://.";
  }
  if (parsed.username !== "" || parsed.password !== "") {
    return "Adres URL repozytorium GitHub nie może zawierać danych uwierzytelniających.";
  }
  if (parsed.host.toLowerCase() !== GITHUB_HOST) {
    return "Adres URL musi wskazywać bezpośrednio domenę https://github.com.";
  }
  if (parsed.search !== "" || parsed.hash !== "") {
    return "Adres URL repozytorium GitHub nie może zawierać parametrów zapytania ani kotwic.";
  }

  const segments = parsed.pathname.split("/").filter((part) => part.length > 0);
  if (segments.length !== 2) {
    return "Oczekiwano adresu w formacie https://github.com/<owner>/<repo>.";
  }

  const owner = segments[0] ?? "";
  const rawRepo = segments[1] ?? "";
  if (!OWNER_PATTERN.test(owner) || owner.includes("--")) {
    return `Niepoprawna nazwa właściciela repozytorium GitHub: '${owner}'.`;
  }

  const repo = rawRepo.endsWith(".git") ? rawRepo.slice(0, -4) : rawRepo;
  if (!repo || repo === "." || repo === ".." || !REPO_PATTERN.test(repo)) {
    return `Niepoprawna nazwa repozytorium GitHub: '${rawRepo}'.`;
  }

  return null;
}

/** Skraca pełny URL GitHuba do zwięzłej etykiety `owner/repo` do wyświetlania w tabeli i nagłówkach. */
export function extractRepoDisplayName(repoUrl: string): string {
  try {
    const parsed = new URL(repoUrl);
    const segments = parsed.pathname.split("/").filter((part) => part.length > 0);
    if (segments.length >= 2) {
      const owner = segments[0] ?? "";
      const rawRepo = segments[1] ?? "";
      const repo = rawRepo.endsWith(".git") ? rawRepo.slice(0, -4) : rawRepo;
      return `${owner}/${repo}`;
    }
  } catch {
    // Fallback na oryginalny ciąg tekstowy, gdy URL ma nietypowy format (np. lokalny test).
  }
  return repoUrl;
}
