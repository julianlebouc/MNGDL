"""SolarisScans (solaris-scans.fr) French manga & manhwa source."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from .base import BaseMangaSource, SourceError
from .parsing import parse_fr_chapter_label

SOLARIS_BASE = "https://solaris-scans.fr"
_SERIES_URL_RE = re.compile(r"^https://solaris-scans\.fr/manga/([^/]+)/?$", re.IGNORECASE)


class SolarisScansSource(BaseMangaSource):
    """Large French manga/manhwa catalog on solaris-scans.fr with paginated chapter grids."""

    source_id = "solarisscans"
    display_name = "SolarisScans (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params = {"q": cleaned} if cleaned else None
        html = self._get_text(f"{SOLARIS_BASE}/manga/", params=params)
        soup = BeautifulSoup(html, "html.parser")

        results: list[MangaInfo] = []
        seen: set[str] = set()

        cards = soup.select("article, .manga-card, .sd-card, .c-tabs-item__content")
        if not cards:
            cards = soup.select("a[href*='/manga/']")

        for node in cards:
            a = node if node.name == "a" else node.select_one("a[href*='/manga/']")
            if not a:
                continue
            href = urljoin(SOLARIS_BASE, (a.get("href") or "").strip())
            if not _SERIES_URL_RE.match(href) or href in seen:
                continue
            seen.add(href)

            title_el = node.select_one("h2, h3, h4, .title") if node.name != "a" else None
            title = (
                title_el.get_text(" ", strip=True)
                if title_el
                else (a.get("title") or a.get_text(" ", strip=True))
            ).strip()
            if not title:
                slug = href.rstrip("/").split("/")[-1]
                title = slug.replace("-", " ").title()

            img = node.select_one("img") if node.name != "a" else a.select_one("img")
            cover_url: Optional[str] = None
            if img:
                raw_src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
                cover_url = self._normalize_https_url(SOLARIS_BASE, raw_src)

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
    def _extract_chapters(soup: BeautifulSoup, source_id: str, series_url: str, seen: set[str]) -> list[ChapterInfo]:
        extracted: list[ChapterInfo] = []
        series_prefix = series_url.rstrip("/") + "/"
        grid = soup.select_one("#swChapterGrid") or soup
        for a in grid.select("a[href*='/manga/']"):
            href = urljoin(SOLARIS_BASE, (a.get("href") or "").strip())
            if not href or href in seen or _SERIES_URL_RE.match(href) or not href.startswith(series_prefix):
                continue
            seen.add(href)

            label = a.get_text(" ", strip=True)
            vol_num, ch_num, is_bundle = parse_fr_chapter_label(label, href)
            extracted.append(
                ChapterInfo(
                    id=href,
                    volume=vol_num,
                    chapter=ch_num,
                    title=label or (f"Volume {vol_num}" if is_bundle else f"Chapitre {ch_num}"),
                    language="fr",
                    pages=-1,
                    source_id=source_id,
                    scanlation_group="SolarisScans (Tome)" if is_bundle else "SolarisScans",
                    referer=series_url,
                    is_volume_bundle=is_bundle,
                )
            )
        return extracted

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = (manga.source_url or manga.id).rstrip("/") + "/"
        html = self._get_text(series_url, referer=f"{SOLARIS_BASE}/manga/")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        desc_el = soup.select_one(".sw-about p, .summary__content p, .description p")
        if desc_el and desc_el.get_text(strip=True):
            manga.descriptions["fr"] = desc_el.get_text(" ", strip=True)

        cov_img = soup.select_one(".sw-hero img, .summary_image img")
        if cov_img:
            raw_src = cov_img.get("data-src") or cov_img.get("src")
            cov = self._normalize_https_url(SOLARIS_BASE, raw_src)
            if cov:
                manga.direct_cover_url = cov

        seen: set[str] = set()
        chapters = self._extract_chapters(soup, self.source_id, series_url, seen)

        next_btn = soup.select_one("[data-next-chapters]")
        page_num = 2
        while next_btn and page_num <= 25:
            next_val = str(next_btn.get("data-next-chapters") or "").strip()
            if not next_val.isdigit():
                break
            page_html = self._get_text(
                series_url,
                params={"chapters_page": next_val},
                referer=series_url,
            )
            page_soup = BeautifulSoup(page_html, "html.parser")
            new_chs = self._extract_chapters(page_soup, self.source_id, series_url, seen)
            if not new_chs:
                break
            chapters.extend(new_chs)
            next_btn = page_soup.select_one("[data-next-chapters]")
            page_num += 1

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{SOLARIS_BASE}/")
        soup = BeautifulSoup(html, "html.parser")

        secure_imgs = [
            img.get("data-src") or img.get("src") or ""
            for img in soup.select("img[src*='solaris_secure_chapter_page'], img[data-src*='solaris_secure_chapter_page']")
        ]
        if not secure_imgs:
            secure_imgs = [
                img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
                for img in soup.select(".reading-content img, .sw-reader img, #readerarea img")
            ]

        urls = self._normalize_https_urls(SOLARIS_BASE, secure_imgs)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur SolarisScans pour {chapter.title or chapter.id}.")
        return urls
