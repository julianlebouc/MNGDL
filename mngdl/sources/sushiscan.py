"""SushiScan (sushiscan.net) French manga source supporting native Volumes and Chapters."""

from __future__ import annotations

from .mangastream import MangaStreamSource

SUSHISCAN_BASE = "https://sushiscan.net"


class SushiScanSource(MangaStreamSource):
    """French manga source hosting full Volumes and Chapters via standard HTML + ts_reader."""

    source_id = "sushiscan"
    display_name = "SushiScan (FR)"
    base_url = SUSHISCAN_BASE
    catalog_path = "/catalogue/"
    series_url_substring = "/catalogue/"
    group_name = "SushiScan"
