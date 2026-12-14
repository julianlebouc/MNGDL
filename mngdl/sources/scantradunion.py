"""ScantradUnion (scantrad-union.com) French manga source."""

from __future__ import annotations

import re
import threading
import time
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

SU_BASE = "https://scantrad-union.com"

_CH_URL_RE = re.compile(r"/chapter-([^/]+)/", re.IGNORECASE)


class ScantradUnionSource(BaseMangaSource):
    """French manga source hosting 200+ scanlation projects on scantrad-union.com."""

    source_id = "scantradunion"
    display_name = "ScantradUnion (VF)"
    supported_languages = ("fr",)

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._lock = threading.Lock()
        self._catalog_cache: list[MangaInfo] = []
        self._catalog_ts: float = 0.0

    def _get_catalog(self) -> list[MangaInfo]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        html = self._get_text(f"{SU_BASE}/projets")
        soup = BeautifulSoup(html, "html.parser")
        items: list[MangaInfo] = []
        seen: set[str] = set()

        for a in soup.select("a[href*='/manga/']"):
            href = urljoin(SU_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            raw_text = a.get_text(" ", strip=True)
            status = ""
            for st in ("Terminé", "En cours", "En attente d'une suite VO", "Abandonné", "En pause"):
                if raw_text.endswith(st):
                    status = st
                    raw_text = raw_text[: -len(st)].strip()
                    break
            title = raw_text or href.rstrip("/").split("/")[-1].replace("-", " ").title()

            items.append(
                MangaInfo(
                    id=href,
                    title=title,
                    source_id=self.source_id,
                    source_url=href,
                    status=status,
                    available_languages=["fr"],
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

        matches = [m for m in catalog if q in m.title.lower() or q in m.id.lower()]
        return matches[:limit]

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = manga.source_url or manga.id
        html = self._get_text(series_url, referer=f"{SU_BASE}/projets")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        cov = soup.select_one(".manga-cover img, .thumb img, article img")
        if cov:
            src = cov.get("data-src") or cov.get("src")
            if src:
                manga.direct_cover_url = urljoin(SU_BASE, src.strip())

        for p in soup.select(".synopsis p, .description p, article p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 40 and "plus de résultats" not in txt.lower():
                manga.descriptions["fr"] = txt
                break

        chapters: list[ChapterInfo] = []
        seen: set[str] = set()
        for a in soup.select("a[href*='/read/']"):
            href = (a.get("href") or "").strip()
            if not href or "#" in href:
                continue
            full_url = urljoin(SU_BASE, href)
            if full_url in seen:
                continue
            seen.add(full_url)

            m_ch = _CH_URL_RE.search(full_url)
            ch_str = normalize_chapter_number(m_ch.group(1)) if m_ch else ""
            chapters.append(
                ChapterInfo(
                    id=full_url,
                    volume="",
                    chapter=ch_str,
                    title=f"Chapitre {ch_str}" if ch_str else a.get_text(" ", strip=True),
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="ScantradUnion",
                    referer=series_url,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{SU_BASE}/")
        urls = list(
            dict.fromkeys(
                u
                for u in re.findall(r"https://scantrad-union\.com/wp-manga/[^\"'\\\s<>]+", html)
                if u.startswith("https://")
            )
        )
        if not urls:
            soup = BeautifulSoup(html, "html.parser")
            for img in soup.select(".reader-area img, #readerarea img, .reading-content img"):
                src = (img.get("data-src") or img.get("src") or "").strip()
                if src.startswith("https://"):
                    urls.append(src)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur ScantradUnion pour {chapter.title or chapter.id}.")
        return urls
