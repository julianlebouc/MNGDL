"""MangaKatana (mangakatana.com) English manga source."""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

MK_BASE = "https://mangakatana.com"

_CH_RE = re.compile(r"(?:chapter|ch\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


class MangaKatanaSource(BaseMangaSource):
    """Large English manga catalog powered by mangakatana.com."""

    source_id = "mangakatana"
    display_name = "MangaKatana (EN)"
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
            html = self._get_text(f"{MK_BASE}/", params={"search": cleaned, "search_by": "book_name"})
        else:
            html = self._get_text(f"{MK_BASE}/manga")

        soup = BeautifulSoup(html, "html.parser")

        # Handle case where exact search redirects straight to a single series page
        if soup.select_one("#single_book"):
            title_el = soup.select_one("h1.heading")
            title = title_el.get_text(" ", strip=True) if title_el else cleaned
            cov_el = soup.select_one("#single_book .cover img")
            cov_url = urljoin(MK_BASE, cov_el.get("src")) if cov_el and cov_el.get("src") else None
            canon = soup.select_one("link[rel='canonical']")
            series_url = canon.get("href") if canon and canon.get("href") else f"{MK_BASE}/"
            return [
                MangaInfo(
                    id=series_url,
                    title=title,
                    source_id=self.source_id,
                    source_url=series_url,
                    direct_cover_url=cov_url,
                    available_languages=["en"],
                )
            ]

        results: list[MangaInfo] = []
        seen: set[str] = set()

        for item in soup.select("#book_list .item"):
            link = item.select_one("h3.title a[href*='/manga/']")
            if not link:
                continue
            href = urljoin(MK_BASE, (link.get("href") or "").strip())
            title = link.get_text(" ", strip=True)
            if not href or not title or href in seen:
                continue
            seen.add(href)

            img = item.select_one(".wrap_img img")
            cover_url = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                if raw_src:
                    cover_url = urljoin(MK_BASE, raw_src.strip())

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
        html = self._get_text(series_url, referer=f"{MK_BASE}/")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1.heading")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        desc_el = soup.select_one(".summary p")
        if desc_el and desc_el.get_text(strip=True):
            manga.descriptions["en"] = desc_el.get_text(" ", strip=True)

        authors = [a.get_text(" ", strip=True) for a in soup.select(".authors a") if a.get_text(strip=True)]
        if authors:
            manga.authors = list(dict.fromkeys(authors))

        genres = [a.get_text(" ", strip=True) for a in soup.select(".genres a") if a.get_text(strip=True)]
        if genres:
            manga.tags = list(dict.fromkeys(genres))

        cov = soup.select_one("#single_book .cover img")
        if cov and cov.get("src"):
            manga.direct_cover_url = urljoin(MK_BASE, cov.get("src").strip())

        chapters: list[ChapterInfo] = []
        seen: set[str] = set()
        for a in soup.select(".chapters a[href]"):
            href = urljoin(MK_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            label = a.get_text(" ", strip=True)
            ch_m = _CH_RE.search(label)
            if ch_m:
                ch_str = normalize_chapter_number(ch_m.group(1))
            else:
                url_m = re.search(r"/c(\d+(?:\.\d+)?)$", href)
                ch_str = normalize_chapter_number(url_m.group(1)) if url_m else ""

            chapters.append(
                ChapterInfo(
                    id=href,
                    volume="",
                    chapter=ch_str,
                    title=label,
                    language="en",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="MangaKatana",
                    referer=f"{MK_BASE}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{MK_BASE}/")
        match = re.search(r"var\s+thzq\s*=\s*\[(.*?)\];", html, flags=re.DOTALL)
        if not match:
            raise SourceError(f"Aucune image trouvée sur MangaKatana pour {chapter.title or chapter.id}.")

        raw_urls = re.findall(r"['\"](https://[^'\"]+)['\"]", match.group(1))
        if not raw_urls:
            raise SourceError(f"Liste d'images vide sur MangaKatana pour {chapter.title or chapter.id}.")
        return raw_urls
