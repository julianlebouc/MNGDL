"""WeebCentral (weebcentral.com) English manga source."""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

WEEBCENTRAL_BASE = "https://weebcentral.com"

_CH_RE = re.compile(r"(?:chapter|episode|ch\.?|ep\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_VOL_RE = re.compile(r"(?:volume|vol\.?|tome)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


class WeebCentralSource(BaseMangaSource):
    """Large English manga source using WeebCentral HTMX endpoints."""

    source_id = "weebcentral"
    display_name = "WeebCentral (EN)"
    supported_languages = ("en",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params = {
            "text": cleaned,
            "display_mode": "Full Display",
            "sort": "Best Match" if cleaned else "Popularity",
        }
        html = self._get_text(f"{WEEBCENTRAL_BASE}/search/data", params=params)
        soup = BeautifulSoup(html, "html.parser")

        results: list[MangaInfo] = []
        seen: set[str] = set()

        for article in soup.select("article"):
            link = article.select_one("a[href*='/series/']")
            if not link:
                continue
            href = urljoin(WEEBCENTRAL_BASE, (link.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            # Extract clean title (prefer dedicated title element or link text without "Official")
            title_el = article.select_one("div.text-ellipsis, h2, h3") or link
            title = title_el.get_text(" ", strip=True)
            title = re.sub(r"^Official\s+", "", title).strip()
            if not title:
                continue

            img = article.select_one("img")
            cover_url = urljoin(WEEBCENTRAL_BASE, img.get("src").strip()) if img and img.get("src") else None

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
        detail_html = self._get_text(series_url, referer=f"{WEEBCENTRAL_BASE}/")
        detail_soup = BeautifulSoup(detail_html, "html.parser")

        h1 = detail_soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        for p in detail_soup.select("section p, main p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 40:
                manga.descriptions["en"] = txt
                break

        author_links = [a.get_text(" ", strip=True) for a in detail_soup.select("a[href*='author=']") if a.get_text(strip=True)]
        if author_links:
            manga.authors = list(dict.fromkeys(author_links))

        tag_links = [a.get_text(" ", strip=True) for a in detail_soup.select("a[href*='included_tag=']") if a.get_text(strip=True)]
        if tag_links:
            manga.tags = list(dict.fromkeys(tag_links))

        # Series base URL before trailing slug: https://weebcentral.com/series/{id}/full-chapter-list
        series_base = series_url.rstrip("/")
        m_id = re.search(r"(https://[^/]+/series/[^/]+)", series_base)
        ch_list_url = (m_id.group(1) if m_id else series_base) + "/full-chapter-list"
        ch_html = self._get_text(ch_list_url, referer=series_url)
        ch_soup = BeautifulSoup(ch_html, "html.parser")

        chapters: list[ChapterInfo] = []
        seen: set[str] = set()
        for a in ch_soup.select("a[href*='/chapters/']"):
            href = urljoin(WEEBCENTRAL_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            raw_text = a.get_text(" ", strip=True)
            label = raw_text.split("Last Read")[0].strip()

            vol_m = _VOL_RE.search(label)
            ch_m = _CH_RE.search(label)
            vol_str = normalize_chapter_number(vol_m.group(1)) if vol_m else ""
            if ch_m:
                ch_str = normalize_chapter_number(ch_m.group(1))
            else:
                num_m = re.search(r"(\d+(?:\.\d+)?)", label)
                ch_str = normalize_chapter_number(num_m.group(1)) if num_m else ""

            chapters.append(
                ChapterInfo(
                    id=href,
                    volume=vol_str,
                    chapter=ch_str,
                    title=label,
                    language="en",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="WeebCentral",
                    referer=f"{WEEBCENTRAL_BASE}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        img_endpoint = chapter.id.rstrip("/") + "/images?is_prev=False&current_page=1&reading_style=long_strip"
        html = self._get_text(img_endpoint, referer=chapter.id)
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        for img in soup.select("img"):
            src = (img.get("src") or "").strip()
            if src.startswith("https://"):
                urls.append(src)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur WeebCentral pour {chapter.title or chapter.id}.")
        return urls
