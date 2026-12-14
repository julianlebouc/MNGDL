"""BigSolo (bigsolo.org) French manga source with native volume numbers."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

import requests

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number, natural_number_key
from .base import BaseMangaSource, SourceError

BIGSOLO_BASE = "https://bigsolo.org"


class BigSoloSource(BaseMangaSource):
    """French manga catalog (200+ series) powered by bigsolo.org JSON endpoints."""

    source_id = "bigsolo"
    display_name = "BigSolo (VF)"
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        super().__init__(session=session, timeout=timeout)
        self._lock = threading.Lock()
        self._catalog_cache: list[dict[str, Any]] = []
        self._catalog_ts: float = 0.0

    def _get_catalog(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        payload = self._get_json(f"{BIGSOLO_BASE}/data/series")
        series = payload.get("series") if isinstance(payload, dict) else None
        if not isinstance(series, list):
            series = []

        with self._lock:
            self._catalog_cache = series
            self._catalog_ts = time.monotonic()
        return list(series)

    @staticmethod
    def _extract_cover(entry: dict[str, Any]) -> Optional[str]:
        cov = entry.get("cover")
        if isinstance(cov, dict):
            raw = cov.get("url_hq") or cov.get("url_lq") or cov.get("url")
            return str(raw).strip() if raw else None
        if isinstance(cov, str) and cov.strip():
            return cov.strip()
        return None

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

        for item in catalog:
            if not isinstance(item, dict):
                continue
            if not allow_suggestive and item.get("age_restriction"):
                continue

            slug = str(item.get("slug") or "").strip()
            title = str(item.get("title") or "").strip()
            if not slug or not title:
                continue

            alts = [str(a).strip() for a in (item.get("alternative_titles") or []) if str(a).strip()]
            ja_title = str(item.get("ja_title") or "").strip()
            searchable = [title.lower(), slug.lower(), ja_title.lower(), *(a.lower() for a in alts)]
            if q and not any(q in s for s in searchable):
                continue

            alt_map: dict[str, str] = {}
            if ja_title:
                alt_map["ja"] = ja_title
            for idx, alt in enumerate(alts):
                if alt.lower() != title.lower():
                    alt_map[f"alt_{idx}"] = alt

            authors = [str(item["author"]).strip()] if item.get("author") else []
            artists = [str(item["artist"]).strip()] if item.get("artist") else []
            desc = str(item.get("description") or "").strip()
            tags = [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()]
            cover_url = self._normalize_https_url(BIGSOLO_BASE, self._extract_cover(item))

            results.append(
                MangaInfo(
                    id=slug,
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{BIGSOLO_BASE}/manga/{slug}",
                    alt_titles=alt_map,
                    descriptions={"fr": desc} if desc else {},
                    authors=authors,
                    artists=artists,
                    tags=tags,
                    status=str(item.get("release_status") or "").strip(),
                    direct_cover_url=cover_url,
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
        payload = self._get_json(f"{BIGSOLO_BASE}/data/series/{slug}", referer=f"{BIGSOLO_BASE}/")
        if not isinstance(payload, dict):
            raise SourceError(f"Réponse JSON inattendue de BigSolo pour {slug}.")

        if payload.get("description"):
            manga.descriptions["fr"] = str(payload["description"]).strip()
        cov = self._normalize_https_url(BIGSOLO_BASE, self._extract_cover(payload))
        if cov:
            manga.direct_cover_url = cov

        raw_chapters = payload.get("chapters") or {}
        if not isinstance(raw_chapters, dict):
            return manga, [], {}

        chapters: list[ChapterInfo] = []
        sorted_keys = sorted(raw_chapters.keys(), key=natural_number_key)
        for ch_key in sorted_keys:
            ch = raw_chapters.get(ch_key)
            if not isinstance(ch, dict):
                continue
            if ch.get("licensed") or not ch.get("source"):
                continue

            ch_num = normalize_chapter_number(str(ch_key))
            vol_raw = ch.get("volume")
            vol_num = normalize_chapter_number(str(vol_raw)) if vol_raw not in (None, "") else ""
            ch_title = str(ch.get("title") or "").strip()
            teams = [str(t).strip() for t in (ch.get("teams") or []) if str(t).strip()]

            chapters.append(
                ChapterInfo(
                    id=f"{slug}||{ch_key}",
                    volume=vol_num,
                    chapter=ch_num,
                    title=ch_title or f"Chapitre {ch_num}",
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group=", ".join(teams) if teams else "BigSolo",
                    referer=f"{BIGSOLO_BASE}/manga/{slug}",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        if "||" not in chapter.id:
            raise SourceError(f"Identifiant de chapitre BigSolo invalide: {chapter.id}")
        slug, ch_key = chapter.id.split("||", 1)
        payload = self._get_json(
            f"{BIGSOLO_BASE}/data/series/{slug}/{ch_key}",
            referer=f"{BIGSOLO_BASE}/manga/{slug}",
        )
        raw_pages = (payload.get("images") or payload.get("pages")) if isinstance(payload, dict) else None
        if not isinstance(raw_pages, list):
            raise SourceError(f"Aucune image disponible sur BigSolo pour {chapter.title or chapter.id}.")

        raw_urls = [
            str(p.get("url") or p.get("src") or "") if isinstance(p, dict) else str(p)
            for p in raw_pages
        ]
        urls = self._normalize_https_urls(BIGSOLO_BASE, raw_urls)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur BigSolo pour {chapter.title or chapter.id}.")
        return urls
