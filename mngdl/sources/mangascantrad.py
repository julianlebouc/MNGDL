"""Manga-Scantrad (manga-scantrad.com) French manga source."""

from __future__ import annotations

from .madara import MadaraSource

MANGASCANTRAD_BASE = "https://manga-scantrad.com"


class MangaScantradSource(MadaraSource):
    """Large French Madara manga/manhwa catalog on manga-scantrad.com."""

    source_id = "mangascantrad"
    display_name = "Manga-Scantrad (FR)"
    base_url = MANGASCANTRAD_BASE
    group_name = "Manga-Scantrad"
