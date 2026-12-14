"""TCBScans (tcbonepiecechapters.com) English manga source."""

from __future__ import annotations

import re
import threading
import time
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

TCB_BASE = "https://tcbonepiecechapters.com"

_CH_RE = re.compile(r"(?:chapter|ch\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


class TCBScansSource(BaseMangaSource):
    """English manga source for major weekly shonen titles on tcbonepiecechapters.com."""

    source_id = "tcbscans"
    display_name = "TCBScans (EN)"
    supported_languages = ("en",)

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._lock = threading.Lock()
        self._catalog_cache: list[MangaInfo] = []
        self._catalog_ts: float = 0.0

    def _get_catalog(self) -> list[MangaInfo]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        html = self._get_text(f"{TCB_BASE}/projects")
        soup = BeautifulSoup(html, "html.parser")
        items: list[MangaInfo] = []
        seen: set[str] = set()

        for a in soup.select("a[href^='/mangas/']"):
            href = urljoin(TCB_BASE, (a.get("href") or "").strip())
            title = a.get_text(" ", strip=True)
            if not title or href in seen:
                continue
            seen.add(href)

            parent = a.parent.parent if a.parent else None
            img = parent.select_one("img") if parent else None
            cover_url = urljoin(TCB_BASE, img.get("src").strip()) if img and img.get("src") else None

            items.append(
                MangaInfo(
                    id=href,
                    title=title,
                    source_id=self.source_id,
                    source_url=href,
                    direct_cover_url=cover_url,
                    available_languages=["en"],
                )
            )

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
        if not q:
            return catalog[:limit]
        return [m for m in catalog if q in m.title.lower()][:limit]

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = manga.source_url or manga.id
        html = self._get_text(series_url, referer=f"{TCB_BASE}/projects")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        for p in soup.select("p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 40:
                manga.descriptions["en"] = txt
                break

        chapters: list[ChapterInfo] = []
        seen: set[str] = set()
        for a in soup.select("a[href*='/chapters/']"):
            href = urljoin(TCB_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            label = a.get_text(" ", strip=True)
            ch_m = _CH_RE.search(label)
            ch_str = normalize_chapter_number(ch_m.group(1)) if ch_m else ""
            if not ch_str:
                m_num = re.search(r"(\d+(?:\.\d+)?)", label)
                ch_str = normalize_chapter_number(m_num.group(1)) if m_num else ""

            chapters.append(
                ChapterInfo(
                    id=href,
                    volume="",
                    chapter=ch_str,
                    title=label,
                    language="en",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="TCBScans",
                    referer=series_url,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{TCB_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        for img in soup.select("picture img, img.fixed-ratio-content"):
            src = (img.get("src") or "").strip()
            if src.startswith("https://"):
                urls.append(src)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur TCBScans pour {chapter.title or chapter.id}.")
        return urls
