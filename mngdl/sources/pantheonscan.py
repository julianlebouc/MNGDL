"""Pantheon-Scan (pantheon-scan.com) French manga source."""

from __future__ import annotations

from .madara import MadaraSource

PANTHEONSCAN_BASE = "https://pantheon-scan.com"


class PantheonScanSource(MadaraSource):
    """French Madara manga/manhwa catalog on pantheon-scan.com."""

    source_id = "pantheonscan"
    display_name = "Pantheon-Scan (FR)"
    base_url = PANTHEONSCAN_BASE
    group_name = "Pantheon-Scan"
