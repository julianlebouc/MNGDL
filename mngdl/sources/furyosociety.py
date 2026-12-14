"""FuryoSociety (furyosociety.com) French seinen/furyo scanlation source."""

from __future__ import annotations

import re
import threading
import time
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

FURYO_BASE = "https://www.furyosociety.com"
_READ_URL_RE = re.compile(r"/read/[^/]+/[^/]+/(\d+)/(\d+(?:\.\d+)?)/?", re.IGNORECASE)


class FuryoSocietySource(BaseMangaSource):
    """French FoolSlide scanlation source (furyosociety.com) with volume numbers in URLs."""

    source_id = "furyosociety"
    display_name = "FuryoSociety (VF)"
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        super().__init__(session=session, timeout=timeout)
        self._lock = threading.Lock()
        self._catalog_cache: list[MangaInfo] = []
        self._catalog_ts: float = 0.0

    def _get_catalog(self) -> list[MangaInfo]:
        with self._lock:
            if self._catalog_cache and (time.monotonic() - self._catalog_ts) < 300:
                return list(self._catalog_cache)

        html = self._get_text(f"{FURYO_BASE}/mangas")
        soup = BeautifulSoup(html, "html.parser")
        items: list[MangaInfo] = []
        seen: set[str] = set()

        cards = soup.select("div#fs-tous div.fs-card-body")
        if not cards:
            cards = soup.select("div.fs-card-body")

        for card in cards:
            title_el = card.select_one("span.fs-comic-title a[href]") or card.select_one("a[href*='/series/']")
            link_el = card.select_one("div.fs-card-img-container a[href]") or title_el
            if not title_el or not link_el:
                continue
            href = urljoin(FURYO_BASE, (link_el.get("href") or "").strip())
            title = (title_el.get_text(" ", strip=True) or title_el.get("title") or "").strip()
            if not href or not title or href in seen:
                continue
            seen.add(href)

            img = card.select_one("div.fs-card-img-container img, img")
            cover_url = self._normalize_https_url(FURYO_BASE, img.get("src") if img else None)

            items.append(
                MangaInfo(
                    id=href,
                    title=title,
                    source_id=self.source_id,
                    source_url=href,
                    direct_cover_url=cover_url,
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
        return [m for m in catalog if q in m.title.lower() or q in m.id.lower()][:limit]

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = (manga.source_url or manga.id).rstrip("/") + "/"
        html = self._get_text(series_url, referer=f"{FURYO_BASE}/mangas")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1.fs-comic-title, h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        info = soup.select_one("div.comic-info")
        if info:
            for lbl in info.select("p.fs-comic-label"):
                key = lbl.get_text(" ", strip=True).lower()
                nxt = lbl.find_next_sibling()
                if not nxt:
                    continue
                val = nxt.get_text(" ", strip=True)
                if not val:
                    continue
                if "scénario" in key or "scenario" in key:
                    manga.authors = [val]
                elif "dessin" in key:
                    manga.artists = [val]
                elif "genre" in key:
                    manga.tags = [g.strip() for g in val.split(",") if g.strip()]

            desc_el = info.select_one("div.fs-comic-description")
            if desc_el and desc_el.get_text(strip=True):
                manga.descriptions["fr"] = desc_el.get_text(" ", strip=True)

            cov_img = info.select_one("img.comic-cover")
            if cov_img:
                cov = self._normalize_https_url(FURYO_BASE, cov_img.get("src"))
                if cov:
                    manga.direct_cover_url = cov

        chapters: list[ChapterInfo] = []
        seen_urls: set[str] = set()
        for el in soup.select("div.fs-chapter-list div.element"):
            a = el.select_one("div.title a[href]")
            if not a:
                continue
            href = urljoin(FURYO_BASE, (a.get("href") or "").strip())
            if not href or href in seen_urls:
                continue
            seen_urls.add(href)

            label = (a.get("title") or a.get_text(" ", strip=True)).strip()
            m_read = _READ_URL_RE.search(href)
            if m_read:
                vol_num = normalize_chapter_number(m_read.group(1))
                ch_num = normalize_chapter_number(m_read.group(2))
            else:
                vol_num = ""
                m_ch = re.search(r"(\d+(?:\.\d+)?)", label)
                ch_num = normalize_chapter_number(m_ch.group(1)) if m_ch else ""

            chapters.append(
                ChapterInfo(
                    id=href,
                    volume=vol_num,
                    chapter=ch_num,
                    title=label or f"Chapitre {ch_num}",
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="FuryoSociety",
                    referer=series_url,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{FURYO_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        raw_imgs = [
            img.get("data-src") or img.get("src") or ""
            for img in soup.select("div.fs-read img[id]")
        ]
        if not raw_imgs:
            raw_imgs = [
                img.get("data-src") or img.get("src") or ""
                for img in soup.select("img[src*='/content/comics/']")
            ]
        urls = self._normalize_https_urls(FURYO_BASE, raw_imgs)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur FuryoSociety pour {chapter.title or chapter.id}.")
        return urls
