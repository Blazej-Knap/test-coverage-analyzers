"""Punkt wejścia aplikacji FastAPI: konfiguracja CORS, cykl życia i rejestracja tras."""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.database import init_db
from backend.app.routes import router as analyses_router

_DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)


def _get_cors_origins() -> list[str]:
    """Odczytuje listę dozwolonych źródeł CORS ze zmiennej środowiskowej lub wartości domyślnych."""
    raw = os.getenv("CORS_ORIGINS", "").strip()
    if not raw:
        return list(_DEFAULT_CORS_ORIGINS)
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(db_initializer: Callable[[], None] = init_db) -> FastAPI:
    """Tworzy i konfiguruje instancję aplikacji FastAPI z middleware CORS i routerem API."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Inicjalizuje schemat bazy SQLite przy starcie serwera aplikacji."""
        db_initializer()
        yield

    application = FastAPI(
        title="Test Coverage Analyzer API",
        description=(
            "REST API do zlecania i przeglądania wyników analizy pokrycia kodu "
            "opartej na autorskim silniku AST + sys.settrace."
        ),
        version="0.5.0",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=_get_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(analyses_router)
    return application


app = create_app()
