"""FMTeam (fmteam.fr) French manga source powered by PizzaReader JSON API."""

from __future__ import annotations

from .pizzareader import PizzaReaderSource

FMTEAM_BASE = "https://fmteam.fr"


class FMTeamSource(PizzaReaderSource):
    """French PizzaReader JSON API source (fmteam.fr)."""

    source_id = "fmteam"
    display_name = "FMTeam (VF)"
    base_url = FMTEAM_BASE
    group_name = "FMTeam"
