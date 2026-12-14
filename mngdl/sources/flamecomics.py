"""FlameComics (flamecomics.xyz) English manga/manhwa source via Next.js __NEXT_DATA__."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any
from urllib.parse import quote

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

FLAME_BASE = "https://flamecomics.xyz"
FLAME_CDN = "https://cdn.flamecomics.xyz/uploads/images/series"


class FlameComicsSource(BaseMangaSource):
    """English manga/manhwa source reading structured Next.js __NEXT_DATA__ JSON."""

    source_id = "flamecomics"
    display_name = "FlameComics (EN)"
    supported_languages = ("en",)

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._lock = threading.Lock()
        self._catalog_cache: list[dict[str, Any]] = []
        self._catalog_ts: float = 0.0

    @staticmethod
    def _extract_page_props(html: str) -> dict[str, Any]:
        match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, flags=re.DOTALL)
        if not match:
            raise SourceError("Données Next.js introuvables sur FlameComics.")
        try:
            data = json.loads(match.group(1))
            return (data.get("props") or {}).get("pageProps") or {}
        except ValueError as exc:
            raise SourceError(f"JSON Next.js invalide sur FlameComics: {exc}") from exc

    def _get_catalog(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        html = self._get_text(f"{FLAME_BASE}/browse")
        pp = self._extract_page_props(html)
        series = pp.get("series") or []
        if not isinstance(series, list):
            series = []

        with self._lock:
            self._catalog_cache = series
            self._catalog_ts = time.monotonic()
        return list(series)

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
            sid = item.get("series_id")
            title = (item.get("title") or "").strip()
            if not sid or not title:
                continue
            alt = item.get("altTitles") or []
            alt_str = " ".join(alt) if isinstance(alt, list) else str(alt)
            if q and q not in title.lower() and q not in alt_str.lower():
                continue

            cover_file = (item.get("cover") or "").strip()
            cover_url = f"{FLAME_CDN}/{sid}/{quote(cover_file)}" if cover_file else None
            authors = [item["author"].strip()] if isinstance(item.get("author"), str) and item["author"].strip() else []
            genres = [g for g in (item.get("tags") or []) if isinstance(g, str)]

            results.append(
                MangaInfo(
                    id=str(sid),
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{FLAME_BASE}/series/{sid}",
                    authors=authors,
                    tags=genres,
                    status=str(item.get("status") or ""),
                    direct_cover_url=cover_url,
                    available_languages=["en"],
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
        html = self._get_text(f"{FLAME_BASE}/series/{manga.id}", referer=f"{FLAME_BASE}/browse")
        pp = self._extract_page_props(html)
        series = pp.get("series") or {}

        if series.get("description"):
            manga.descriptions["en"] = str(series["description"]).strip()
        if isinstance(series.get("author"), str) and series["author"].strip():
            manga.authors = [series["author"].strip()]
        if isinstance(series.get("artist"), str) and series["artist"].strip():
            manga.artists = [series["artist"].strip()]
        if isinstance(series.get("tags"), list):
            manga.tags = [str(t) for t in series["tags"] if t]

        chapters: list[ChapterInfo] = []
        for ch in pp.get("chapters") or []:
            token = (ch.get("token") or "").strip()
            if not token:
                continue
            ch_num = normalize_chapter_number(str(ch.get("chapter") or ""))
            ch_url = f"{FLAME_BASE}/series/{manga.id}/{token}"
            chapters.append(
                ChapterInfo(
                    id=ch_url,
                    volume="",
                    chapter=ch_num,
                    title=(ch.get("title") or "").strip(),
                    language="en",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="FlameComics",
                    referer=f"{FLAME_BASE}/series/{manga.id}",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{FLAME_BASE}/")
        pp = self._extract_page_props(html)
        ch_obj = pp.get("chapter") or {}
        series_id = ch_obj.get("series_id")
        token = ch_obj.get("token")
        images = ch_obj.get("images") or {}

        if not series_id or not token or not isinstance(images, dict):
            raise SourceError(f"Aucune image trouvée sur FlameComics pour {chapter.id}.")

        def _sort_key(k: str) -> tuple[int, str]:
            return (int(k), "") if k.isdigit() else (999999, k)

        urls: list[str] = []
        for key in sorted(images.keys(), key=_sort_key):
            entry = images[key]
            fname = entry.get("name") if isinstance(entry, dict) else None
            if fname:
                urls.append(f"{FLAME_CDN}/{series_id}/{token}/{quote(str(fname))}")

        if not urls:
            raise SourceError(f"Liste d'images vide sur FlameComics pour {chapter.id}.")
        return urls
