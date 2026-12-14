"""TeamScanR (teamscanr.fr) French scanlation source with native volume numbers."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

import requests

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import natural_number_key, normalize_chapter_number
from .base import BaseMangaSource, SourceError

SCANR_BASE = "https://teamscanr.fr"
SCANR_CDN = "https://cdn.teamscanr.fr"


class TeamScanRSource(BaseMangaSource):
    """French scanlation source on teamscanr.fr / cdn.teamscanr.fr."""

    source_id = "teamscanr"
    display_name = "TeamScanR (VF)"
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        super().__init__(session=session, timeout=timeout)
        self._lock = threading.Lock()
        self._catalog_cache: list[tuple[str, dict[str, Any]]] = []
        self._catalog_ts: float = 0.0

    def _fetch_series_file(self, slug: str, filename: str) -> tuple[str, dict[str, Any]]:
        data = self._get_json(f"{SCANR_CDN}/{filename}")
        return slug, data if isinstance(data, dict) else {}

    def _get_catalog(self) -> list[tuple[str, dict[str, Any]]]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        index_data = self._get_json(f"{SCANR_CDN}/index.json")
        if not isinstance(index_data, dict):
            return []

        items: list[tuple[str, dict[str, Any]]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [
                pool.submit(self._fetch_series_file, str(slug), str(filename))
                for slug, filename in index_data.items()
            ]
            for fut in as_completed(futs):
                try:
                    slug, sdata = fut.result()
                    if sdata and sdata.get("title"):
                        items.append((slug, sdata))
                except SourceError:
                    continue

        with self._lock:
            self._catalog_cache = items
            self._catalog_ts = time.monotonic()
        return list(items)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        catalog = self._get_catalog()
        q = (query or "").strip().lower()
        results: list[MangaInfo] = []

        for slug, data in catalog:
            if not allow_suggestive and data.get("konami"):
                continue
            title = str(data.get("title") or "").strip()
            if not title:
                continue
            if q and q not in title.lower() and q not in slug.lower():
                continue

            authors = [str(data["author"]).strip()] if data.get("author") else []
            artists = [str(data["artist"]).strip()] if data.get("artist") else []
            tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
            desc = str(data.get("description") or "").strip()
            cover = self._normalize_https_url(SCANR_CDN, data.get("cover"))

            results.append(
                MangaInfo(
                    id=slug,
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{SCANR_BASE}/{slug}",
                    descriptions={"fr": desc} if desc else {},
                    authors=authors,
                    artists=artists,
                    tags=tags,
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
        slug = manga.id if "/" not in manga.id else manga.id.rstrip("/").split("/")[-1]
        series_data: Optional[dict[str, Any]] = None
        for c_slug, c_data in self._get_catalog():
            if c_slug == slug:
                series_data = c_data
                break

        if not series_data:
            raise SourceError(f"Série introuvable sur TeamScanR: {slug}")

        raw_chapters = series_data.get("chapters") or {}
        if not isinstance(raw_chapters, dict):
            return manga, [], {}

        chapters: list[ChapterInfo] = []
        for ch_key in sorted(raw_chapters.keys(), key=natural_number_key):
            ch = raw_chapters.get(ch_key)
            if not isinstance(ch, dict):
                continue
            groups = ch.get("groups") or {}
            if not isinstance(groups, dict) or not groups:
                continue
            group_name = next(iter(groups.keys()))
            proxy_path = str(groups[group_name] or "").strip()
            if not proxy_path:
                continue

            ch_num = normalize_chapter_number(str(ch_key))
            vol_raw = ch.get("volume")
            vol_num = normalize_chapter_number(str(vol_raw)) if vol_raw not in (None, "") else ""
            ch_title = str(ch.get("title") or "").strip()

            chapters.append(
                ChapterInfo(
                    id=proxy_path,
                    volume=vol_num,
                    chapter=ch_num,
                    title=ch_title or f"Chapitre {ch_num}",
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group=str(group_name) or "ScanR",
                    referer=f"{SCANR_BASE}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        endpoint = chapter.id if chapter.id.startswith("https://") else f"{SCANR_BASE}/{chapter.id.lstrip('/')}"
        payload = self._get_json(endpoint, referer=f"{SCANR_BASE}/")
        if not isinstance(payload, list):
            raise SourceError(f"Réponse d'images inattendue de TeamScanR pour {chapter.title or chapter.id}.")
        urls = self._normalize_https_urls(SCANR_BASE, [str(u) for u in payload])
        if not urls:
            raise SourceError(f"Aucune image trouvée sur TeamScanR pour {chapter.title or chapter.id}.")
        return urls
