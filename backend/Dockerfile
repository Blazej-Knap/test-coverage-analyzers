# Obraz dla usług `backend` (FastAPI) oraz `worker` (RQ + Docker SDK)
# Kontekst budowania: katalog główny projektu (`.`), ponieważ obie usługi
# wykorzystują zarówno `backend/`, jak i współdzielony pakiet `engine/`.

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

# Instalacja minimalnych zależności systemowych:
# - `git` jest wymagany przez `worker` (`GitHubLoader` wykonuje `git clone --depth 1`),
# - `ca-certificates` umożliwia zweryfikowane połączenia HTTPS z GitHubem.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Najpierw instalujemy zależności Pythona (w tym Docker SDK), aby wykorzystać cache warstw.
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# Kopiujemy kod autorskiego silnika analizy oraz warstwy serwerowej.
COPY engine /app/engine
COPY backend /app/backend

# Katalog trwałej bazy SQLite (`/app/data`) oraz punkt montowania wolumenu repozytoriów.
RUN mkdir -p /app/data /shared_repos \
    && chmod 0755 /app/data /shared_repos

EXPOSE 8000

# Domyślne polecenie uruchamia serwer REST API; usługa `worker` nadpisuje je w docker-compose.yml.
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
