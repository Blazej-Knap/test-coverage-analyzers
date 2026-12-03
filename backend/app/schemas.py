"""Schematy Pydantic warstwy REST API definiujące kontrakt wejścia i wyjścia JSON.

Moduł współdzieli enumeracje `AnalysisStatus`, `LineStatus` oraz walidator
`GitHubLoader.validate_url()` z pakietu `engine/`, dzięki czemu walidacja
adresów GitHub i wartości statusów jest identyczna w silniku oraz API.
Lekkie schematy dla pollingu i listy historii są oddzielone od pełnego raportu
`AnalysisDetailResponse`, aby nie przesyłać zbędnych danych o liniach kodu.
"""

from typing import Generic, TypeVar

from pydantic import BaseModel, Field, field_validator

from engine.github_loader import GitHubLoader, InvalidGitHubUrlError
from engine.models import AnalysisStatus, LineStatus

T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    """Generyczny schemat odpowiedzi stronicowanej po stronie backendu."""

    items: list[T]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total_pages: int = Field(ge=0)


class AnalysisCreateRequest(BaseModel):
    """Żądanie utworzenia nowej analizy repozytorium GitHub (`POST /api/analyses`)."""

    repo_url: str = Field(
        ...,
        description="Publiczny adres HTTPS repozytorium GitHub (https://github.com/<owner>/<repo>).",
        examples=["https://github.com/example-user/sample-python-project"],
    )

    @field_validator("repo_url")
    @classmethod
    def validate_github_url(cls, value: str) -> str:
        """Waliduje i kanonizuje adres URL poprzez pojedyncze źródło prawdy w GitHubLoader."""
        try:
            return GitHubLoader.validate_url(value)
        except InvalidGitHubUrlError as error:
            raise ValueError(str(error)) from error


class AnalysisCreatedResponse(BaseModel):
    """Odpowiedź HTTP 202 Accepted zwracana natychmiast po zleceniu nowej analizy."""

    analysis_id: str
    status: AnalysisStatus


class AnalysisStatusResponse(BaseModel):
    """Lekki schemat odpowiedzi dla endpointu pollingu (`GET /api/analyses/{id}/status`)."""

    analysis_id: str
    status: AnalysisStatus
    error_message: str | None


class AnalysisListItemResponse(BaseModel):
    """Lekki wiersz historii analiz zwracany przez `GET /api/analyses`."""

    analysis_id: str
    repo_url: str
    commit_hash: str | None
    status: AnalysisStatus
    coverage_percent: float | None
    created_at: str


class LineCoverageSchema(BaseModel):
    """Pokrycie pojedynczej linii pliku źródłowego (1:1 z kontraktem JSON)."""

    line_number: int
    content: str
    status: LineStatus


class FunctionCoverageSchema(BaseModel):
    """Metryki pokrycia pojedynczej funkcji lub metody (1:1 z kontraktem JSON)."""

    name: str
    start_line: int
    end_line: int
    executable_lines: int
    covered_lines: int
    coverage_percent: float


class FileCoverageSchema(BaseModel):
    """Szczegółowy raport pokrycia pojedynczego pliku źródłowego."""

    path: str
    total_lines: int
    executable_lines: int
    covered_lines: int
    uncovered_lines: int
    coverage_percent: float
    functions: list[FunctionCoverageSchema]
    lines: list[LineCoverageSchema]


class CoverageSummarySchema(BaseModel):
    """Zagregowane metryki pokrycia oraz podsumowanie uruchomionych testów."""

    total_files: int
    total_executable_lines: int
    covered_lines: int
    uncovered_lines: int
    coverage_percent: float
    tests_executed: int
    tests_passed: int
    tests_failed: int


class AnalysisDetailResponse(BaseModel):
    """Pełny raport analizy zwracany przez `GET /api/analyses/{analysis_id}`."""

    analysis_id: str
    repo_url: str
    commit_hash: str | None
    language: str
    status: AnalysisStatus
    created_at: str
    execution_time_ms: int | None
    error_message: str | None
    summary: CoverageSummarySchema | None = None
    files: list[FileCoverageSchema] = Field(default_factory=list)
