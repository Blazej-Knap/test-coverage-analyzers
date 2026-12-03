"""Pakiet autorskiego silnika analizy pokrycia kodu."""

from engine.ast_analyzer import AstAnalysisResult, AstAnalyzer, FunctionInfo
from engine.base import (
    AnalysisTimeoutError,
    AnalyzerRegistry,
    CoverageAnalysisError,
    CoverageAnalyzer,
    NoSourceFilesError,
    NoTestsFoundError,
)
from engine.github_loader import (
    ClonedRepository,
    GitHubLoader,
    GitHubLoaderError,
    InvalidGitHubUrlError,
    RepositoryCloneError,
)
from engine.models import (
    AnalysisReport,
    AnalysisStatus,
    CoverageSummary,
    FileCoverage,
    FunctionCoverage,
    LineCoverage,
    LineStatus,
)
from engine.python_analyzer import PythonCoverageAnalyzer

# Uwaga: celowo NIE importujemy `engine.cli` w `__init__.py`, aby wywołanie
# `python -m engine.cli` nie powodowało ostrzeżenia `RuntimeWarning`.
__all__ = [
    "AnalysisReport",
    "AnalysisStatus",
    "AnalysisTimeoutError",
    "AnalyzerRegistry",
    "AstAnalysisResult",
    "AstAnalyzer",
    "ClonedRepository",
    "CoverageAnalysisError",
    "CoverageAnalyzer",
    "CoverageSummary",
    "FileCoverage",
    "FunctionCoverage",
    "FunctionInfo",
    "GitHubLoader",
    "GitHubLoaderError",
    "InvalidGitHubUrlError",
    "LineCoverage",
    "LineStatus",
    "NoSourceFilesError",
    "NoTestsFoundError",
    "PythonCoverageAnalyzer",
    "RepositoryCloneError",
]
