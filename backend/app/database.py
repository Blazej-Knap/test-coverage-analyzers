"""Konfiguracja bazy danych SQLite i zarządzanie sesjami SQLAlchemy.

Moduł odpowiada wyłącznie za utworzenie silnika SQLAlchemy, definicję klasy
bazowej modeli ORM, inicjalizację schematu tabel oraz dostarczanie sesji bazodanowej
poprzez mechanizm wstrzykiwania zależności FastAPI (`Depends(get_db)`).
"""

import os
from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DEFAULT_DATABASE_URL = "sqlite:///./coverage_analyzer.db"
DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


class Base(DeclarativeBase):
    """Klasa bazowa dla wszystkich modeli ORM aplikacji."""


def create_db_engine(database_url: str) -> Engine:
    """Tworzy silnik SQLAlchemy z bezpieczną konfiguracją wielowątkowości dla SQLite."""
    connect_args: dict[str, bool | int] = {}
    if database_url.startswith("sqlite"):
        # FastAPI obsługuje synchroniczne endpointy w puli wątków, a osobny proces
        # RQ Worker współdzieli plik SQLite — timeout zapobiega błędom blokady zapisu.
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 15
    return create_engine(database_url, connect_args=connect_args)


engine = create_db_engine(DATABASE_URL)
SessionLocal: sessionmaker[Session] = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
)


def init_db(bind_engine: Engine | None = None) -> None:
    """Tworzy brakujące tabele w bazie danych na podstawie zarejestrowanych modeli ORM."""
    # Jawny import rejestruje model Analysis w metadanych klasy Base przed create_all().
    import backend.app.models  # noqa: F401

    target_engine = bind_engine if bind_engine is not None else engine
    Base.metadata.create_all(bind=target_engine)


def get_db() -> Iterator[Session]:
    """Dostarcza sesję bazodanową dla pojedynczego żądania HTTP i zawsze ją zamyka."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
