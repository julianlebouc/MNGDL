"""Manga-Corporation (manga-corporation.com) French manga source powered by PizzaReader JSON API."""

from __future__ import annotations

from .pizzareader import PizzaReaderSource

MANGACORP_BASE = "https://manga-corporation.com"


class MangaCorporationSource(PizzaReaderSource):
    """French PizzaReader JSON API source (manga-corporation.com)."""

    source_id = "mangacorporation"
    display_name = "Manga-Corporation (FR)"
    base_url = MANGACORP_BASE
    group_name = "Manga-Corporation"
