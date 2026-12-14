"""BlossomScans (blossom-scans.fr) French manga & manhwa source."""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Optional

import requests

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

BLOSSOM_BASE = "https://blossom-scans.fr"


class BlossomScansSource(BaseMangaSource):
    """French manga/manhwa catalog on blossom-scans.fr powered by REST JSON API."""

    source_id = "blossomscans"
    display_name = "BlossomScans (VF)"
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        super().__init__(session=session, timeout=timeout)
        self._lock = threading.Lock()
        self._pages_cache: dict[str, list[str]] = {}

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        params: dict[str, str] = {"limit": str(min(max(limit, 20), 50))}
        cleaned = (query or "").strip()
        if cleaned:
            params["search"] = cleaned

        payload = self._get_json(f"{BLOSSOM_BASE}/api/series", params=params)
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []

        results: list[MangaInfo] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            if entry.get("visible") is False:
                continue
            if not allow_suggestive and entry.get("adultContent"):
                continue

            slug = str(entry.get("slug") or "").strip()
            title = str(entry.get("title") or "").strip()
            if not slug or not title:
                continue

            alt_titles: dict[str, str] = {}
            for idx, raw_alt in enumerate([entry.get("altTitle"), entry.get("originalName")]):
                if raw_alt:
                    for sub_idx, part in enumerate(re.split(r"[,;/|]", str(raw_alt))):
                        cleaned_alt = part.strip()
                        if cleaned_alt and cleaned_alt.lower() != title.lower():
                            alt_titles[f"alt_{idx}_{sub_idx}"] = cleaned_alt

            synopsis = str(entry.get("synopsis") or "").strip()
            authors = [str(entry["author"]).strip()] if entry.get("author") else []
            artists = [str(entry["artist"]).strip()] if entry.get("artist") else []
            genres = [
                str(g.get("name") if isinstance(g, dict) else g).strip()
                for g in (entry.get("genres") or [])
                if (g.get("name") if isinstance(g, dict) else g)
            ]
            year: Optional[int] = None
            if entry.get("releaseYear"):
                m_y = re.search(r"(\d{4})", str(entry["releaseYear"]))
                if m_y:
                    year = int(m_y.group(1))

            cover_url = self._normalize_https_url(BLOSSOM_BASE, entry.get("cover"))

            results.append(
                MangaInfo(
                    id=slug,
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{BLOSSOM_BASE}/serie/{slug}",
                    alt_titles=alt_titles,
                    descriptions={"fr": synopsis} if synopsis else {},
                    authors=authors,
                    artists=artists,
                    tags=genres,
                    status=str(entry.get("status") or "").strip(),
                    year=year,
                    direct_cover_url=cover_url,
                    available_languages=["fr"],
                )
            )
            if len(results) >= limit:
                break

        return results

    def _parse_pages(self, raw_pages: Any) -> list[str]:
        if isinstance(raw_pages, str):
            try:
                raw_pages = json.loads(raw_pages)
            except ValueError:
                return []
        if not isinstance(raw_pages, list):
            return []
        raw_strs = [
            str(item.get("url") or item.get("src") or "") if isinstance(item, dict) else str(item)
            for item in raw_pages
        ]
        return self._normalize_https_urls(BLOSSOM_BASE, raw_strs)

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        slug = manga.id if "/" not in manga.id else manga.id.rstrip("/").split("/")[-1]
        payload = self._get_json(f"{BLOSSOM_BASE}/api/series/{slug}", referer=f"{BLOSSOM_BASE}/")
        if not isinstance(payload, dict):
            raise SourceError(f"Réponse inattendue de BlossomScans pour {slug}.")

        if payload.get("synopsis"):
            manga.descriptions["fr"] = str(payload["synopsis"]).strip()
        if payload.get("cover"):
            cov = self._normalize_https_url(BLOSSOM_BASE, str(payload["cover"]))
            if cov:
                manga.direct_cover_url = cov

        chapters: list[ChapterInfo] = []
        for ch in payload.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            if ch.get("visible") is False or ch.get("isPremium"):
                continue
            raw_num = ch.get("number") if ch.get("number") is not None else ch.get("chapterId")
            ch_num = normalize_chapter_number(str(raw_num)) if raw_num is not None else ""
            ch_uid = str(ch.get("id") or ch_num).strip()
            if not ch_uid:
                continue

            urls = self._parse_pages(ch.get("pages"))
            if not urls:
                continue

            ch_key = f"{slug}||{ch_uid}"
            with self._lock:
                self._pages_cache[ch_key] = urls

            ch_title = str(ch.get("title") or "").strip()
            label = f"Chapitre {ch_num}" + (f" — {ch_title}" if ch_title else "")
            chapters.append(
                ChapterInfo(
                    id=ch_key,
                    volume="",
                    chapter=ch_num,
                    title=label if ch_num else (ch_title or ch_uid),
                    language="fr",
                    pages=len(urls),
                    source_id=self.source_id,
                    scanlation_group="BlossomScans",
                    publish_at=str(ch.get("publishedAt") or ""),
                    referer=f"{BLOSSOM_BASE}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        with self._lock:
            cached = self._pages_cache.get(chapter.id)
        if cached:
            return list(cached)

        if "||" not in chapter.id:
            raise SourceError(f"Identifiant de chapitre BlossomScans invalide: {chapter.id}")
        slug, _ = chapter.id.split("||", 1)
        self.load_series(MangaInfo(id=slug, title=slug, source_id=self.source_id), "fr")
        with self._lock:
            cached = self._pages_cache.get(chapter.id)
        if not cached:
            raise SourceError(f"Aucune image disponible sur BlossomScans pour {chapter.title or chapter.id}.")
        return list(cached)
