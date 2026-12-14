"""Multi-source connectors package."""

from .base import BaseMangaSource, SourceError
from .manager import SOURCE_CHOICES, SOURCE_LABELS, LoadedSeriesData, SourceManager

__all__ = [
    "BaseMangaSource",
    "LoadedSeriesData",
    "SOURCE_CHOICES",
    "SOURCE_LABELS",
    "SourceError",
    "SourceManager",
]
