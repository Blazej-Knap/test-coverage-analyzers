"""Modele ORM SQLAlchemy dla trwałego zapisu analiz pokrycia kodu w SQLite."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.database import Base
from engine.models import AnalysisStatus


def utc_now() -> datetime:
    """Zwraca bieżący znacznik czasu ze strefą czasową UTC."""
    return datetime.now(timezone.utc)


def format_utc_iso(value: datetime) -> str:
    """Formatuje obiekt datetime jako znacznik ISO-8601 UTC zakończony literą Z.

    SQLite przy odczycie zwraca często naiwny obiekt datetime bez strefy czasowej,
    dlatego funkcja jawnie normalizuje wartość do UTC.
    """
    normalized = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return normalized.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Analysis(Base):
    """Tabela `analyses` przechowująca status, metadane oraz wynikowy raport analizy."""

    __tablename__ = "analyses"
    __table_args__ = (
        # Indeks złożony przyspiesza wykrywanie duplikatów dla pary (repo_url, commit_hash).
        Index("ix_analyses_repo_commit_status", "repo_url", "commit_hash", "status"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    repo_url: Mapped[str] = mapped_column(String(500), nullable=False)
    commit_hash: Mapped[str | None] = mapped_column(String(40), nullable=True, default=None)
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="python")
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        index=True,
        default=AnalysisStatus.PENDING.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        default=utc_now,
    )
    execution_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    # Zdenormalizowany procent pokrycia przyspiesza listowanie historii bez parsowania JSON.
    coverage_percent: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    # Pełny zserializowany raport analizy (pola `summary` oraz `files`) w formacie JSON.
    report_json: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
