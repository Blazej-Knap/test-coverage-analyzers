# Test Coverage Analyzer

Aplikacja webowa oraz narzędzie CLI do automatycznej analizy pokrycia kodu testami jednostkowymi dla publicznych repozytoriów GitHub w języku Python. System wykorzystuje w pełni autorski silnik pomiaru pokrycia (bez zewnętrznych bibliotek typu `coverage.py` czy `pytest-cov`) oraz wielokontenerową architekturę z izolacją wykonywanego kodu.

## 1. Opis projektu i główne funkcjonalności

- **Autorski silnik analizy (`ast` + `sys.settrace`):** Statyczna analiza drzewa składniowego (`ast`) wyznacza zbiór linii wykonywalnych (pomijając komentarze, puste linie i docstringi) oraz zakresy funkcji, a dynamiczny hook `sys.settrace` rejestruje faktycznie wykonane linie podczas uruchamiania testów (`unittest` / `pytest`). Silnik implementuje wzorzec projektowy **Strategia** (`CoverageAnalyzer` ABC → `PythonCoverageAnalyzer`, rejestr `AnalyzerRegistry`) oraz zapewnia automatyczne wykrywanie ścieżek źródłowych (`sys.path`), izolację `sys.modules` na czas testów i odporną kolekcję `pytest` (`--continue-on-collection-errors`).
- **Izolacja wykonania (`coverage-sandbox`):** Przed uruchomieniem testów kontener `worker` instaluje zależności badanego repozytorium (`requirements.txt` lub `pyproject.toml`) do izolowanego katalogu `.deps/` (`SANDBOX_DEPS_TIMEOUT_SECONDS=120`). Następnie testy uruchamiane są w jednorazowym, efemerycznym kontenerze Docker działającym jako użytkownik nieuprzywilejowany (`sandbox`), całkowicie odciętym od sieci (`--network none`), z kodem źródłowym zamontowanym wyłącznie do odczytu (`:ro`) oraz limitami zasobów (`512 MB` RAM, `1.0` CPU, `64` PIDs, twardy timeout `60 s`).
- **Kolejka zadań w tle (Redis + RQ):** Asynchroniczne przetwarzanie (limit zadania RQ `240 s`) oddziela serwer REST API od operacji klonowania repozytoriów (`git clone --depth 1`), instalacji zależności do `.deps/` i uruchamiania sandboxa.
- **Deduplikacja analiz po `(repo_url, commit_hash)`:** Przed utworzeniem nowego zadania API odpytuje zdalny `HEAD` poleceniem `git ls-remote`. Jeśli dla pary `(repo_url, commit_hash)` istnieje już analiza w statusie `COMPLETED`, `RUNNING` lub `PENDING`, zwracane jest istniejące `analysis_id` bez duplikowania rekordów w SQLite i zadań w kolejce.
- **Thin Client (React + TypeScript + Tailwind CSS):** Interfejs użytkownika nie wykonuje żadnych obliczeń pokrycia — konsumuje wyłącznie sztywny kontrakt JSON z API. Zapewnia polling statusu, paginację serwerową (historia analiz, lista plików, statystyki funkcji), kolorowany podgląd kodu linia po linii (`covered`, `uncovered`, `non_executable`), eksport raportu do pliku JSON oraz przełącznik motywu jasnego i ciemnego.
- **Tryb CLI:** Niezależny punkt wejścia `python -m engine.cli` pozwala uruchomić analizę na lokalnym katalogu lub zdalnym repozytorium GitHub i zapisać czysty raport JSON ze strumienia `stdout`.

---

## 2. Architektura systemu i usługi Docker Compose

```mermaid
flowchart LR
    User["Użytkownik (Przeglądarka)"] -->|HTTP :3000| Frontend["frontend (Nginx + React)"]
    Frontend -->|REST API :8000| Backend["backend (FastAPI)"]
    Backend <--> SQLite[("SQLite (sqlite_data)")]
    Backend -->|Zlecenie zadania| Redis[("redis (RQ Broker)")]
    Redis -->|Pobranie zadania| Worker["worker (RQ + Docker SDK)"]
    Worker <--> SQLite
    Worker -->|"git clone --depth 1"| GitHub["GitHub (Public Repo)"]
    Worker -->|"Kod + zależności .deps/ (rw)"| SharedVol[("coverage_shared_repos")]
    Worker -->|"Docker API (docker.sock)"| Sandbox["coverage-sandbox (--network none)"]
    SharedVol -->|Montowanie :ro| Sandbox
    Sandbox -->|Raport JSON stdout| Worker
```

### Opis 5 usług z `docker-compose.yml`

| Usługa | Obraz / Dockerfile | Porty | Rola w systemie |
| :--- | :--- | :--- | :--- |
| **`frontend`** | `coverage-frontend:latest` (`frontend/Dockerfile`) | `3000:80` | Aplikacja kliencka Thin Client (React + TypeScript + Tailwind) budowana przez Vite z `VITE_API_URL=http://localhost:8000` i serwowana przez Nginx. |
| **`backend`** | `coverage-backend:latest` (`backend/Dockerfile`) | `8000:8000` | Serwer REST API (FastAPI + Uvicorn), walidacja linków GitHub, deduplikacja po `git ls-remote`, zapis raportów w SQLite (`sqlite_data`) i kolejkowanie zadań w Redisie. |
| **`worker`** | `coverage-backend:latest` (`python -m backend.worker`) | — | Proces RQ Worker (limit zadania `240 s`): pobiera zadania z Redisa, klonuje repozytorium do wolumenu `coverage_shared_repos`, instaluje jego zależności (`requirements.txt` lub `pyproject.toml`) do `.deps/` (`SANDBOX_DEPS_TIMEOUT_SECONDS=120`), powołuje efemeryczny kontener `coverage-sandbox` przez `/var/run/docker.sock` i zapisuje raport JSON w SQLite. |
| **`redis`** | `redis:7-alpine` | — (sieć wewnętrzna) | Broker kolejki zadań RQ z healthcheckiem `redis-cli ping`. |
| **`coverage-sandbox`** | `coverage-sandbox:latest` (`sandbox/Dockerfile.sandbox`) | — (brak sieci przy uruchomieniu) | Buduje utwardzony obraz wykonawczy z `engine/` i `pytest` (użytkownik `sandbox`, `ENTRYPOINT ["python", "-m", "engine.cli"]`), uruchamiany efemerycznie przez `worker` z flagą `--network none`, wolumenem `:ro` oraz limitami `512m` RAM, `1.0` CPU, `64` PIDs i timeoutem `60s`. |

---

## 3. Stos technologiczny

| Warstwa | Technologie |
| :--- | :--- |
| **Silnik analizy (`engine/`)** | Python 3.11+, moduł `ast`, `sys.settrace`, `dataclasses`, `unittest`, `pytest` |
| **Backend API (`backend/`)** | Python 3.11, FastAPI, Uvicorn, SQLAlchemy 2, Pydantic v2, SQLite |
| **Kolejka i izolacja** | Redis 7 (Alpine), RQ (Redis Queue), Docker SDK for Python (`docker`), Docker Compose |
| **Sandbox (`sandbox/`)** | Docker (`python:3.11-slim`), użytkownik non-root (`sandbox`), `pytest` |
| **Frontend (`frontend/`)** | React 18, TypeScript 5.7, Vite 6, Tailwind CSS 3, Nginx (Alpine) |
| **Testy automatyczne** | `pytest`, `httpx` (`TestClient`), `fakeredis`, `tsc --noEmit` |

---

## 4. Szybki start (Docker Compose)

Wymagany jest zainstalowany **Docker** z wtyczką **Docker Compose** (na Windows: Docker Desktop).

1. Zbuduj obrazy i uruchom wszystkie usługi w tle:

```bash
docker compose up -d --build
```

2. Otwórz aplikację w przeglądarce:
   - **Interfejs webowy (Frontend):** [http://localhost:3000](http://localhost:3000)
   - **Dokumentacja REST API (Swagger UI):** [http://localhost:8000/docs](http://localhost:8000/docs)

3. Zatrzymaj i usuń kontenery po zakończeniu pracy:

```bash
docker compose down
```

> Aby dodatkowo usunąć trwałe wolumeny (`sqlite_data` oraz `coverage_shared_repos`), użyj `docker compose down -v`.

---

## 5. Tryb CLI i testy automatyczne

### Uruchomienie silnika w trybie CLI (`python -m engine.cli`)

Obsługiwane flagi: `--language` (domyślnie `python`), `--timeout` (domyślnie `60` s), `--test-runner` (`auto` | `unittest` | `pytest`, domyślnie `auto`). Raport JSON trafia wyłącznie na `stdout`, a ewentualne błędy na `stderr`.

**Windows (PowerShell):**

```powershell
# Analiza lokalnego przykładowego repozytorium
.venv\Scripts\python.exe -m engine.cli sample_repos/mini_calc

# Analiza publicznego repozytorium GitHub z jawnym runnerem i limitem czasu
.venv\Scripts\python.exe -m engine.cli https://github.com/owner/repo --test-runner pytest --timeout 60
```

**Linux / macOS (Bash):**

```bash
# Analiza lokalnego przykładowego repozytorium
python -m engine.cli sample_repos/mini_calc

# Analiza publicznego repozytorium GitHub
python -m engine.cli https://github.com/owner/repo --test-runner auto --timeout 60
```

### Uruchomienie testów automatycznych i walidacji typów

Zestaw obejmuje **98 testów automatycznych** (47 w `engine/tests` + 51 w `backend/tests`) oraz walidację typów TypeScript.

**Windows (PowerShell):**

```powershell
.venv\Scripts\python.exe -m pytest engine/tests backend/tests -v
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

**Linux / macOS (Bash):**

```bash
pytest engine/tests backend/tests -v
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

---

## 6. Endpointy REST API

Bazowy adres API w środowisku Docker Compose: `http://localhost:8000`.

| Metoda | Ścieżka | Parametry / Ciało żądania | Opis i odpowiedź |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/analyses` | Body JSON: `{"repo_url": "https://github.com/<owner>/<repo>"}` | Waliduje URL, deduplikuje po `(repo_url, commit_hash)` przez `git ls-remote HEAD` i zleca zadanie do RQ. Zwraca `202 Accepted` (`analysis_id`, `status`). |
| `GET` | `/api/analyses` | Query: `page` (domyślnie `1`), `page_size` (domyślnie `3`, zakres `1–50`) | Zwraca stronicowaną, lekką historię analiz posortowaną od najnowszej (`items`, `total`, `page`, `page_size`, `total_pages`). |
| `GET` | `/api/analyses/{id}` | Path: `id` (`analysis_id`) | Zwraca pełny raport analizy zgodny ze sztywnym kontraktem JSON (`summary`, `files`, `functions`, `lines`). |
| `GET` | `/api/analyses/{id}/status` | Path: `id` (`analysis_id`) | Lekki endpoint do pollingu statusu zadania (`analysis_id`, `status`: `PENDING` \| `RUNNING` \| `COMPLETED` \| `FAILED`, `error_message`). |
| `GET` | `/api/analyses/{id}/files` | Path: `id`; Query: `page` (domyślnie `1`), `page_size` (domyślnie `5`, zakres `1–50`) | Zwraca stronicowaną listę przeanalizowanych plików źródłowych wybranego raportu. |
| `GET` | `/api/analyses/{id}/functions` | Path: `id`; Query: `file_path` (wymagany), `page` (domyślnie `1`), `page_size` (domyślnie `10`, zakres `1–50`) | Zwraca stronicowaną listę statystyk pokrycia funkcji dla wskazanego pliku źródłowego. |

---

## 7. Struktura katalogów

```text
test-coverage-analyzer/
├── docker-compose.yml              # Orkiestracja 5 usług (frontend, backend, worker, redis, coverage-sandbox)
├── README.md                       # Dokumentacja techniczna projektu
├── engine/                         # Autorski silnik analizy pokrycia (ast + sys.settrace)
│   ├── base.py                     # Abstrakcyjna strategia CoverageAnalyzer (ABC) i AnalyzerRegistry
│   ├── models.py                   # Modele danych raportu i serializacja JSON
│   ├── ast_analyzer.py             # Statyczna analiza AST (linie wykonywalne i zakresy funkcji)
│   ├── python_analyzer.py          # Konkretna strategia PythonCoverageAnalyzer (sys.settrace)
│   ├── github_loader.py            # Walidacja URL, git ls-remote HEAD oraz płytkie klonowanie repozytorium
│   ├── cli.py                      # Punkt wejścia CLI (python -m engine.cli)
│   └── tests/                      # Testy jednostkowe silnika
├── backend/                        # Serwer FastAPI, baza SQLite oraz worker RQ
│   ├── Dockerfile                  # Obraz dla usług backend i worker
│   ├── requirements.txt            # Zależności Pythona dla API, kolejki i Docker SDK
│   ├── worker.py                   # Punkt wejścia procesu RQ Worker
│   ├── app/
│   │   ├── main.py                 # Aplikacja FastAPI, konfiguracja CORS i cykl życia
│   │   ├── database.py             # Konfiguracja SQLAlchemy + SQLite
│   │   ├── models.py               # Model ORM Analysis
│   │   ├── schemas.py              # Schematy Pydantic (kontrakt JSON i paginacja)
│   │   ├── routes.py               # Endpointy REST API (/api/analyses/...)
│   │   ├── queue.py                # Integracja z kolejką Redis + RQ
│   │   ├── sandbox.py              # Uruchamianie izolowanego kontenera coverage-sandbox (Docker SDK)
│   │   └── tasks.py                # Zadanie tła run_coverage_analysis
│   └── tests/                      # Testy integracyjne API, kolejki i sandboxa
├── frontend/                       # Aplikacja kliencka Thin Client (React + TS + Tailwind)
│   ├── Dockerfile                  # Wieloetapowy build Vite + serwer Nginx
│   ├── nginx.conf                  # Konfiguracja routingu SPA w Nginx
│   ├── package.json                # Zależności i skrypty (dev, typecheck, build)
│   └── src/
│       ├── api/analysesApi.ts      # Klient HTTP do REST API
│       ├── types/analysis.ts       # Interfejsy TypeScript (1:1 z kontraktem JSON)
│       ├── hooks/                  # Hooki: useAnalysisPolling, useTheme
│       ├── utils/                  # Eksport JSON, formatowanie, walidacja URL GitHub
│       └── components/             # Formularz, historia, wykres, lista plików, tabela funkcji, podgląd kodu
├── sandbox/                        # Środowisko wykonawcze dla niezaufanego kodu
│   └── Dockerfile.sandbox          # Utwardzony obraz non-root z engine/ i czystym pytest
└── sample_repos/                   # Lokalne przykładowe repozytorium Python do testów silnika
```
