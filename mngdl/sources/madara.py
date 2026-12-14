"""Shared WordPress Madara base connector for French manga scan sites."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from .base import BaseMangaSource, SourceError
from .parsing import parse_fr_chapter_label


class MadaraSource(BaseMangaSource):
    """Reusable base for WordPress Madara sites (Manga-Scantrad, Pantheon-Scan, etc.)."""

    base_url: str = ""
    group_name: str = ""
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
            html = self._get_text(f"{self.base_url}/", params={"s": cleaned, "post_type": "wp-manga"})
        else:
            html = self._get_text(f"{self.base_url}/manga/")

        soup = BeautifulSoup(html, "html.parser")
        results: list[MangaInfo] = []
        seen: set[str] = set()

        for card in soup.select(".c-tabs-item__content, .page-item-detail"):
            link = card.select_one(".post-title a[href], h3 a[href], h4 a[href], .item-thumb a[href]")
            if not link:
                continue
            href = urljoin(self.base_url, (link.get("href") or "").strip())
            if not href or href in seen:
                continue
            seen.add(href)

            title = link.get_text(" ", strip=True) or (link.get("title") or "").strip()
            if not title:
                continue

            img = card.select_one(".tab-thumb img, .item-thumb img, img")
            cover_url: Optional[str] = None
            if img:
                raw_src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
                cover_url = self._normalize_https_url(self.base_url, raw_src)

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

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = (manga.source_url or manga.id).rstrip("/") + "/"
        html = self._get_text(series_url, referer=f"{self.base_url}/")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one(".post-title h1, h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        cov_img = soup.select_one(".summary_image img")
        if cov_img:
            raw_src = cov_img.get("data-src") or cov_img.get("data-lazy-src") or cov_img.get("src")
            norm_cov = self._normalize_https_url(self.base_url, raw_src)
            if norm_cov:
                manga.direct_cover_url = norm_cov

        desc_el = soup.select_one(".summary__content p, .description-summary p, .summary__content")
        if desc_el and desc_el.get_text(strip=True):
            manga.descriptions["fr"] = desc_el.get_text(" ", strip=True)

        genres = [a.get_text(" ", strip=True) for a in soup.select(".genres-content a") if a.get_text(strip=True)]
        if genres:
            manga.tags = list(dict.fromkeys(genres))

        for item in soup.select(".post-content_item"):
            heading_el = item.select_one(".summary-heading")
            content_el = item.select_one(".summary-content")
            if not heading_el or not content_el:
                continue
            label = heading_el.get_text(" ", strip=True).lower()
            val = content_el.get_text(" ", strip=True)
            if not val or val.lower() in ("updating", "n/a", "-"):
                continue
            if "auteur" in label or "author" in label:
                if not manga.authors:
                    manga.authors = [a.strip() for a in re.split(r"[,;]", val) if a.strip()]
            elif "statut" in label or "status" in label:
                if not manga.status:
                    manga.status = val
            elif "autre" in label or "alternative" in label:
                for idx, part in enumerate(re.split(r"[,;/|]", val)):
                    cleaned = part.strip()
                    if cleaned and cleaned.lower() != manga.title.lower():
                        manga.alt_titles[f"alt_{idx}"] = cleaned

        chapter_links = soup.select("li.wp-manga-chapter a[href]")
        if not chapter_links:
            try:
                ajax_html = self._post_text(f"{series_url}ajax/chapters/", referer=series_url)
                chapter_links = BeautifulSoup(ajax_html, "html.parser").select("li.wp-manga-chapter a[href]")
            except SourceError:
                chapter_links = []

        group_label = self.group_name or self.display_name
        chapters: list[ChapterInfo] = []
        seen_urls: set[str] = set()
        for a in chapter_links:
            href = urljoin(self.base_url, (a.get("href") or "").strip())
            if not href or href in seen_urls or href.endswith("#"):
                continue
            seen_urls.add(href)
            label = a.get_text(" ", strip=True)
            vol_num, ch_num, is_bundle = parse_fr_chapter_label(label, href)
            chapters.append(
                ChapterInfo(
                    id=href,
                    volume=vol_num,
                    chapter=ch_num,
                    title=label or (f"Volume {vol_num}" if is_bundle else f"Chapitre {ch_num}"),
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group=f"{group_label} (Tome)" if is_bundle else group_label,
                    referer=series_url,
                    is_volume_bundle=is_bundle,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{self.base_url}/")
        soup = BeautifulSoup(html, "html.parser")
        raw_imgs = [
            img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
            for img in soup.select(".reading-content img, .page-break img")
        ]
        urls = self._normalize_https_urls(self.base_url, raw_imgs)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur {self.display_name} pour {chapter.title or chapter.id}.")
        return urls
