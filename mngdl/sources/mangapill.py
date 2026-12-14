"""MangaPill (mangapill.com) English manga source."""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

MANGAPILL_BASE = "https://mangapill.com"

_CH_RE = re.compile(r"(?:chapter|ch\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


class MangaPillSource(BaseMangaSource):
    """English manga source scraping clean MangaPill HTML."""

    source_id = "mangapill"
    display_name = "MangaPill (EN)"
    supported_languages = ("en",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        if cleaned:
            html = self._get_text(f"{MANGAPILL_BASE}/search", params={"q": cleaned})
        else:
            html = self._get_text(f"{MANGAPILL_BASE}/mangas/new")

        soup = BeautifulSoup(html, "html.parser")
        results: list[MangaInfo] = []
        seen: set[str] = set()

        for a in soup.select("a[href^='/manga/']"):
            href = urljoin(MANGAPILL_BASE, (a.get("href") or "").strip())
            title = a.get_text(" ", strip=True)
            if not title or href in seen:
                continue
            seen.add(href)

            parent = a.parent
            img = parent.select_one("img") if parent else None
            if not img and parent and parent.parent:
                img = parent.parent.select_one("img")
            cover_url = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                if raw_src:
                    cover_url = urljoin(MANGAPILL_BASE, raw_src.strip())

            results.append(
                MangaInfo(
                    id=href,
                    title=title,
                    source_id=self.source_id,
                    source_url=href,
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
        series_url = manga.source_url or manga.id
        html = self._get_text(series_url, referer=f"{MANGAPILL_BASE}/")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        for p in soup.select("p.text-sm, p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 40 and "discontinue supporting" not in txt.lower():
                manga.descriptions["en"] = txt
                break

        genres = [a.get_text(" ", strip=True) for a in soup.select("a[href*='genre=']") if a.get_text(strip=True)]
        if genres:
            manga.tags = list(dict.fromkeys(genres))

        chapters: list[ChapterInfo] = []
        seen: set[str] = set()
        for a in soup.select("a[href^='/chapters/']"):
            href = urljoin(MANGAPILL_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            label = a.get_text(" ", strip=True)
            ch_m = _CH_RE.search(label)
            if ch_m:
                ch_str = normalize_chapter_number(ch_m.group(1))
            else:
                num_m = re.search(r"(\d+(?:\.\d+)?)", label)
                ch_str = normalize_chapter_number(num_m.group(1)) if num_m else ""

            chapters.append(
                ChapterInfo(
                    id=href,
                    volume="",
                    chapter=ch_str,
                    title=label,
                    language="en",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="MangaPill",
                    referer=f"{MANGAPILL_BASE}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{MANGAPILL_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        for img in soup.select("img.js-page"):
            src = (img.get("data-src") or img.get("src") or "").strip()
            if src.startswith("https://"):
                urls.append(src)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur MangaPill pour {chapter.title or chapter.id}.")
        return urls
