"""LelscanFR (lelscanfr.com) French manga source."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

LELSCANFR_BASE = "https://www.lelscanfr.com"

_TAG_CLEAN_RE = re.compile(r"\s*\[(?:Manga|Webtoon|Manhwa|Manhua)\]\s*$", re.IGNORECASE)
_CH_URL_RE = re.compile(r"/manga/[^/]+/(\d+(?:\.\d+)?)/?$", re.IGNORECASE)


class LelscanFRSource(BaseMangaSource):
    """French manga catalog on lelscanfr.com with paginated chapter lists."""

    source_id = "lelscanfr"
    display_name = "LelscanFR (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params = {"title": cleaned} if cleaned else None
        html = self._get_text(f"{LELSCANFR_BASE}/manga", params=params)
        soup = BeautifulSoup(html, "html.parser")

        results: list[MangaInfo] = []
        seen: set[str] = set()

        anchors = soup.select("#card-real a[href*='/manga/']")
        if not anchors:
            anchors = soup.select("a[href*='/manga/']")

        for a in anchors:
            href = urljoin(LELSCANFR_BASE, (a.get("href") or "").strip())
            if not href or "/random" in href or href in seen:
                continue
            # Ignore direct chapter links if any appear
            if _CH_URL_RE.search(urlparse(href).path):
                continue
            seen.add(href)

            h3 = a.select_one("h3, h2")
            title = h3.get_text(" ", strip=True) if h3 else a.get_text(" ", strip=True)
            title = _TAG_CLEAN_RE.sub("", title).strip()
            if not title:
                continue

            img = a.select_one("img")
            cover_url = None
            if img:
                raw_src = (img.get("data-src") or img.get("src") or "").strip()
                if raw_src:
                    cover_url = urljoin(LELSCANFR_BASE, raw_src)

            results.append(
                MangaInfo(
                    id=href,
                    title=title,
                    source_id=self.source_id,
                    source_url=href,
                    direct_cover_url=cover_url,
                    available_languages=["fr"],
                )
            )
            if len(results) >= limit:
                break

        return results

    @staticmethod
    def _extract_chapters_from_soup(
        soup: BeautifulSoup,
        source_id: str,
        series_url: str,
        seen: set[str],
    ) -> list[ChapterInfo]:
        extracted: list[ChapterInfo] = []
        for a in soup.select("a[href*='/manga/']"):
            href = urljoin(LELSCANFR_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            m_ch = _CH_URL_RE.search(urlparse(href).path)
            if not m_ch:
                continue
            label = a.get_text(" ", strip=True)
            # Skip navigation buttons ("Commencer la lecture", "Dernier chapitre") when already covered or use them safely
            seen.add(href)
            ch_str = normalize_chapter_number(m_ch.group(1))
            extracted.append(
                ChapterInfo(
                    id=href,
                    volume="",
                    chapter=ch_str,
                    title=f"Chapitre {ch_str}" if ch_str else label,
                    language="fr",
                    pages=-1,
                    source_id=source_id,
                    scanlation_group="LelscanFR",
                    referer=series_url,
                )
            )
        return extracted

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = (manga.source_url or manga.id).rstrip("/")
        html = self._get_text(series_url, referer=f"{LELSCANFR_BASE}/manga")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            cleaned_h1 = _TAG_CLEAN_RE.sub("", h1.get_text(" ", strip=True)).strip()
            if cleaned_h1:
                manga.title = cleaned_h1

        cov = soup.select_one("img[src*='/storage/covers/'], img[data-src*='/storage/covers/']")
        if cov:
            raw_src = (cov.get("data-src") or cov.get("src") or "").strip()
            if raw_src:
                manga.direct_cover_url = urljoin(LELSCANFR_BASE, raw_src)

        for p in soup.select("p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 35 and "chapitres à lire en ligne" not in txt.lower():
                manga.descriptions["fr"] = txt
                break

        seen: set[str] = set()
        chapters = self._extract_chapters_from_soup(soup, self.source_id, series_url, seen)

        max_page = 1
        for a in soup.select("a[href*='page=']"):
            qs = parse_qs(urlparse(a.get("href") or "").query)
            for val in qs.get("page", []):
                if val.isdigit():
                    max_page = max(max_page, int(val))

        for page_num in range(2, min(max_page, 25) + 1):
            page_html = self._get_text(series_url, params={"page": str(page_num)}, referer=series_url)
            page_soup = BeautifulSoup(page_html, "html.parser")
            new_chs = self._extract_chapters_from_soup(page_soup, self.source_id, series_url, seen)
            if not new_chs:
                break
            chapters.extend(new_chs)

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{LELSCANFR_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        for img in soup.select("#chapter-container img"):
            raw = (img.get("data-src") or img.get("src") or "").strip()
            if not raw:
                continue
            full = urljoin(LELSCANFR_BASE, raw)
            if full.startswith("https://"):
                urls.append(full)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur LelscanFR pour {chapter.title or chapter.id}.")
        return urls
