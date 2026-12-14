"""AniList GraphQL API client for rich series metadata enrichment."""

from __future__ import annotations

import threading
from typing import Any, Optional

import requests

from .models import AniListMetadata

ANILIST_GRAPHQL_URL = "https://graphql.anilist.co"

_QUERY_BY_ID = """
query ($id: Int) {
  Media(id: $id, type: MANGA) {
    id
    siteUrl
    title { romaji english native }
    description(asHtml: false)
    volumes
    chapters
    startDate { year month day }
    genres
    tags { name rank isMediaSpoiler }
    averageScore
    coverImage { extraLarge large }
    staff(perPage: 15) {
      edges {
        role
        node { name { full } }
      }
    }
  }
}
"""

_QUERY_BY_SEARCH = """
query ($search: String) {
  Media(search: $search, type: MANGA) {
    id
    siteUrl
    title { romaji english native }
    description(asHtml: false)
    volumes
    chapters
    startDate { year month day }
    genres
    tags { name rank isMediaSpoiler }
    averageScore
    coverImage { extraLarge large }
    staff(perPage: 15) {
      edges {
        role
        node { name { full } }
      }
    }
  }
}
"""


class AniListClient:
    """Thread-safe AniList GraphQL client with in-memory cache."""

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 12) -> None:
        self.session = session or requests.Session()
        ua = self.session.headers.get("User-Agent", "")
        if not ua or str(ua).startswith("python-requests"):
            self.session.headers["User-Agent"] = "MangaVolDownloader/1.0"
        self.timeout = timeout
        self._lock = threading.Lock()
        self._cache: dict[tuple[Optional[int], str], Optional[AniListMetadata]] = {}

    @staticmethod
    def _parse_media(media: Optional[dict[str, Any]]) -> Optional[AniListMetadata]:
        if not media:
            return None
        title = media.get("title") or {}
        start = media.get("startDate") or {}
        cover = media.get("coverImage") or {}

        writers: list[str] = []
        artists: list[str] = []
        for edge in (media.get("staff") or {}).get("edges") or []:
            role = (edge.get("role") or "").lower()
            name = ((edge.get("node") or {}).get("name") or {}).get("full")
            if not name:
                continue
            if "story" in role or "original" in role or "author" in role:
                writers.append(name)
            if "art" in role or "illust" in role:
                artists.append(name)
            if not ("story" in role or "art" in role):
                writers.append(name)

        tags = [
            t["name"]
            for t in (media.get("tags") or [])
            if t.get("name") and not t.get("isMediaSpoiler") and int(t.get("rank") or 0) >= 60
        ]

        return AniListMetadata(
            id=int(media["id"]),
            site_url=media.get("siteUrl") or "",
            title_romaji=title.get("romaji") or "",
            title_english=title.get("english") or "",
            title_native=title.get("native") or "",
            description=(media.get("description") or "").strip(),
            genres=list(media.get("genres") or []),
            tags=tags,
            writers=list(dict.fromkeys(writers)),
            artists=list(dict.fromkeys(artists)),
            year=start.get("year"),
            month=start.get("month"),
            day=start.get("day"),
            total_volumes=media.get("volumes"),
            total_chapters=media.get("chapters"),
            average_score=media.get("averageScore"),
            cover_url=cover.get("extraLarge") or cover.get("large"),
        )

    def fetch_metadata(
        self,
        anilist_id: Optional[int] = None,
        title: str = "",
    ) -> Optional[AniListMetadata]:
        """Fetch metadata from AniList by ID (preferred) or title search, returning None on error."""
        cache_key = (anilist_id, title.strip().lower())
        with self._lock:
            if cache_key in self._cache:
                return self._cache[cache_key]

        meta: Optional[AniListMetadata] = None
        try:
            if anilist_id:
                resp = self.session.post(
                    ANILIST_GRAPHQL_URL,
                    json={"query": _QUERY_BY_ID, "variables": {"id": anilist_id}},
                    timeout=self.timeout,
                )
                if resp.status_code == 200:
                    meta = self._parse_media((resp.json().get("data") or {}).get("Media"))
            if meta is None and title.strip():
                resp = self.session.post(
                    ANILIST_GRAPHQL_URL,
                    json={"query": _QUERY_BY_SEARCH, "variables": {"search": title.strip()}},
                    timeout=self.timeout,
                )
                if resp.status_code == 200:
                    meta = self._parse_media((resp.json().get("data") or {}).get("Media"))
        except (requests.RequestException, ValueError, KeyError):
            meta = None

        with self._lock:
            self._cache[cache_key] = meta
        return meta
