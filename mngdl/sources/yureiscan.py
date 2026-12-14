"""YureiScan (yurei-scan.fr) French manga source."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError
from .parsing import parse_fr_chapter_label

YUREI_BASE = "https://yurei-scan.fr"


class YureiScanSource(BaseMangaSource):
    """French manga catalog on yurei-scan.fr."""

    source_id = "yureiscan"
    display_name = "YureiScan (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        if cleaned:
            payload = self._get_json(f"{YUREI_BASE}/search.php", params={"q": cleaned})
            results: list[MangaInfo] = []
            if isinstance(payload, list):
                for entry in payload:
                    if not isinstance(entry, dict):
                        continue
                    mid = entry.get("id")
                    title = str(entry.get("title") or "").strip()
                    if mid is None or not title:
                        continue
                    series_url = f"{YUREI_BASE}/manga?id={mid}"
                    cover_url = self._normalize_https_url(YUREI_BASE, entry.get("cover_image"))
                    results.append(
                        MangaInfo(
                            id=series_url,
                            title=title,
                            source_id=self.source_id,
                            source_url=series_url,
                            status=str(entry.get("status") or "").strip(),
                            direct_cover_url=cover_url,
                            available_languages=["fr"],
                        )
                    )
                    if len(results) >= limit:
                        break
            return results

        html = self._get_text(f"{YUREI_BASE}/manga_list.php")
        soup = BeautifulSoup(html, "html.parser")
        results = []
        seen: set[str] = set()
        for a in soup.select("a[href*='/manga?id='], a[href*='manga?id=']"):
            href = urljoin(YUREI_BASE, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)
            h_el = a.select_one("h2, h3, h4, .title")
            title = (h_el.get_text(" ", strip=True) if h_el else a.get_text(" ", strip=True)).strip()
            if not title:
                continue
            img = a.select_one("img")
            cov = self._normalize_https_url(YUREI_BASE, img.get("data-src") or img.get("src")) if img else None
            results.append(
                MangaInfo(
                    id=href,
                    title=title,
                    source_id=self.source_id,
                    source_url=href,
                    direct_cover_url=cov,
                    available_languages=["fr"],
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
        html = self._get_text(series_url, referer=f"{YUREI_BASE}/manga_list.php")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        for p in soup.select("p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 40:
                manga.descriptions["fr"] = txt
                break

        cov_img = soup.select_one("img[src*='/images/mangas/'], img[data-src*='/images/mangas/']")
        if cov_img:
            cov = self._normalize_https_url(YUREI_BASE, cov_img.get("data-src") or cov_img.get("src"))
            if cov:
                manga.direct_cover_url = cov

        chapters: list[ChapterInfo] = []
        seen_urls: set[str] = set()
        for a in soup.select("a[href*='/chapter?'], a[href*='chapter?']"):
            href = urljoin(YUREI_BASE, (a.get("href") or "").strip())
            label = a.get_text(" ", strip=True)
            if not href or href in seen_urls or label.lower() in ("premier chapitre", "dernier chapitre"):
                continue
            seen_urls.add(href)
            vol_num, ch_num, is_bundle = parse_fr_chapter_label(label, href)
            if not ch_num and not is_bundle:
                m_ch = re.search(r"chapitre\s*(\d+(?:\.\d+)?)", label, re.IGNORECASE)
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
                    scanlation_group="YureiScan",
                    referer=series_url,
                    is_volume_bundle=is_bundle,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{YUREI_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        raw_imgs = [
            img.get("data-src") or img.get("src") or ""
            for img in soup.select("img[src*='/images/manga/'], img[data-src*='/images/manga/']")
        ]
        if not raw_imgs:
            raw_imgs = [
                img.get("data-src") or img.get("src") or ""
                for img in soup.select(".reader img, .chapter-images img, main img")
                if "logo" not in (img.get("src") or "").lower()
            ]
        urls = self._normalize_https_urls(YUREI_BASE, raw_imgs)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur YureiScan pour {chapter.title or chapter.id}.")
        return urls
