"""Shared PizzaReader JSON API base connector for French scanlation sites."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

import requests

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError


class PizzaReaderSource(BaseMangaSource):
    """Reusable base for sites powered by PizzaReader's `/api/comics` JSON API."""

    base_url: str = ""
    group_name: str = ""
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 15) -> None:
        super().__init__(session=session, timeout=timeout)
        self._lock = threading.Lock()
        self._catalog_cache: list[dict[str, Any]] = []
        self._catalog_ts: float = 0.0

    def _get_api_json(self, path: str) -> dict[str, Any]:
        data = self._get_json(f"{self.base_url}{path}")
        if not isinstance(data, dict):
            raise SourceError(f"Réponse JSON inattendue de {self.display_name}.")
        return data

    def _get_catalog(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        data = self._get_api_json("/api/comics")
        comics = data.get("comics") or []
        if not isinstance(comics, list):
            comics = []

        with self._lock:
            self._catalog_cache = comics
            self._catalog_ts = time.monotonic()
        return list(comics)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        comics = self._get_catalog()
        q = (query or "").strip().lower()

        results: list[MangaInfo] = []
        for item in comics:
            if not isinstance(item, dict):
                continue
            title = (item.get("title") or "").strip()
            alt = (item.get("alternative") or "").strip()
            slug = (item.get("slug") or "").strip()
            if not slug or not title:
                continue
            if q and q not in title.lower() and q not in alt.lower() and q not in slug.lower():
                continue

            authors = [item["author"].strip()] if item.get("author") else []
            artists = [item["artist"].strip()] if item.get("artist") else []
            genres = [
                g.get("name", "").strip()
                for g in (item.get("genres") or [])
                if isinstance(g, dict) and g.get("name")
            ]
            desc = (item.get("description") or "").strip()
            cover = self._normalize_https_url(self.base_url, item.get("thumbnail"))

            results.append(
                MangaInfo(
                    id=slug,
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{self.base_url}/comics/{slug}",
                    alt_titles={"alt_0": alt} if alt and alt.lower() != title.lower() else {},
                    descriptions={"fr": desc} if desc else {},
                    authors=authors,
                    artists=artists,
                    tags=genres,
                    status=(item.get("status") or "").strip(),
                    direct_cover_url=cover,
                    available_languages=["fr"],
                )
            )
            if len(results) >= limit:
                break

        return results

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        payload = self._get_api_json(f"/api/comics/{manga.id}")
        comic = payload.get("comic") or {}

        if comic.get("description"):
            manga.descriptions["fr"] = str(comic["description"]).strip()
        if comic.get("thumbnail"):
            manga.direct_cover_url = self._normalize_https_url(self.base_url, comic["thumbnail"])

        default_group = self.group_name or self.display_name
        chapters: list[ChapterInfo] = []
        for ch in comic.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            ch_url = (ch.get("url") or "").strip()
            if not ch_url:
                continue
            vol = ch.get("volume")
            vol_str = normalize_chapter_number(str(vol)) if vol is not None else ""
            ch_num = ch.get("chapter")
            ch_str = normalize_chapter_number(str(ch_num)) if ch_num is not None else ""
            sub_num = ch.get("subchapter")
            if sub_num not in (None, "", 0, "0"):
                ch_str = f"{ch_str}.{sub_num}" if ch_str else str(sub_num)

            teams = [
                t.get("name", "").strip()
                for t in (ch.get("teams") or [])
                if isinstance(t, dict) and t.get("name")
            ]

            chapters.append(
                ChapterInfo(
                    id=ch_url,
                    volume=vol_str,
                    chapter=ch_str,
                    title=(ch.get("title") or "").strip(),
                    language=ch.get("language") or "fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group=", ".join(teams) if teams else default_group,
                    publish_at=ch.get("published_on") or "",
                    referer=f"{self.base_url}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        api_path = chapter.id if chapter.id.startswith("/api/") else f"/api{chapter.id}"
        payload = self._get_api_json(api_path)
        pages = (payload.get("chapter") or {}).get("pages") or []
        urls = self._normalize_https_urls(self.base_url, [u for u in pages if isinstance(u, str)])
        if not urls:
            raise SourceError(f"Aucune image disponible sur {self.display_name} pour {chapter.id}.")
        return urls
