"""Lelmanga (lelmanga.com) French manga and manhwa source."""

from __future__ import annotations

import re

from .mangastream import MangaStreamSource

LELMANGA_BASE = "https://www.lelmanga.com"


class LelmangaSource(MangaStreamSource):
    """Large French catalog of manga and manhwa hosted on lelmanga.com."""

    source_id = "lelmanga"
    display_name = "Lelmanga (FR)"
    base_url = LELMANGA_BASE
    catalog_path = "/manga"
    series_url_substring = None
    group_name = "Lelmanga"
    title_cleanup_re = re.compile(r"\s*Scan\s*VF$", re.IGNORECASE)
