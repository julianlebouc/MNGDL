"""DassouScan (dassouscan.com) French manga & manhwa source."""

from __future__ import annotations

from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from .base import BaseMangaSource, SourceError
from .parsing import parse_fr_chapter_label

DASSOU_BASE = "https://dassouscan.com"


class DassouScanSource(BaseMangaSource):
    """French manga/manhwa source on dassouscan.com."""

    source_id = "dassouscan"
    display_name = "DassouScan (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params = {"q": cleaned} if cleaned else {"tri": "popular"}
        html = self._get_text(f"{DASSOU_BASE}/catalogue", params=params)
        soup = BeautifulSoup(html, "html.parser")

        results: list[MangaInfo] = []
        seen: set[str] = set()

        for card in soup.select("article.ap-rel"):
            link = card.select_one("a.ap-rel__title[href]") or card.select_one("a[href*='/manga/']")
            if not link:
                continue
            href = urljoin(DASSOU_BASE, (link.get("href") or "").strip())
            title_el = card.select_one(".ap-rel__title, h2, h3")
            img = card.select_one("img.dsc-cover-img, img")
            title = (
                (title_el.get_text(" ", strip=True) if title_el else "")
                or link.get_text(" ", strip=True)
                or (img.get("alt") or "" if img else "")
            ).strip()
            if not href or not title or href in seen:
                continue
            seen.add(href)

            cover_url: Optional[str] = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                cover_url = self._normalize_https_url(DASSOU_BASE, raw_src)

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
        series_url = (manga.source_url or manga.id).rstrip("/")
        html = self._get_text(series_url, referer=f"{DASSOU_BASE}/catalogue")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1")
        if h1 and h1.get_text(strip=True):
            manga.title = h1.get_text(" ", strip=True)

        desc_el = soup.select_one(".dsc-mf__synopsis-text")
        if desc_el and desc_el.get_text(strip=True):
            manga.descriptions["fr"] = desc_el.get_text(" ", strip=True)

        genres = [a.get_text(" ", strip=True) for a in soup.select(".dsc-mf__tags a.dsc-mf__tag") if a.get_text(strip=True)]
        if genres:
            manga.tags = list(dict.fromkeys(genres))

        cov_img = soup.select_one(".dsc-mf__cover img")
        if cov_img:
            cov = self._normalize_https_url(DASSOU_BASE, cov_img.get("src") or cov_img.get("data-src"))
            if cov:
                manga.direct_cover_url = cov

        chapters: list[ChapterInfo] = []
        seen_urls: set[str] = set()
        blocks = soup.select("div.dsc-manga-chapter-block")
        for block in blocks:
            classes = block.get("class") or []
            if "chapter--locked" in classes or block.select_one(".dsc-ch-hl__access--premium, a.is-locked, a[href*='/inscription/']"):
                continue
            link = block.select_one("a.dsc-manga-chapter-block__title-link[href], a[href*='/chapitre']")
            if not link:
                continue
            href = urljoin(DASSOU_BASE, (link.get("href") or "").strip())
            if not href or href in seen_urls:
                continue
            seen_urls.add(href)

            title_span = block.select_one(".chapter-title")
            label = (title_span.get_text(" ", strip=True) if title_span else link.get_text(" ", strip=True)).strip()
            vol_num, ch_num, is_bundle = parse_fr_chapter_label(label, href)
            chapters.append(
                ChapterInfo(
                    id=href,
                    volume=vol_num,
                    chapter=ch_num,
                    title=label or f"Chapitre {ch_num}",
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="DassouScan (Tome)" if is_bundle else "DassouScan",
                    referer=series_url,
                    is_volume_bundle=is_bundle,
                )
            )

        if not chapters:
            # Fallback if layout lacks .dsc-manga-chapter-block wrapper
            for a in soup.select("a[href*='/chapitre']"):
                href = urljoin(DASSOU_BASE, (a.get("href") or "").strip())
                if not href or href in seen_urls:
                    continue
                seen_urls.add(href)
                label = a.get_text(" ", strip=True)
                vol_num, ch_num, is_bundle = parse_fr_chapter_label(label, href)
                chapters.append(
                    ChapterInfo(
                        id=href,
                        volume=vol_num,
                        chapter=ch_num,
                        title=label or f"Chapitre {ch_num}",
                        language="fr",
                        pages=-1,
                        source_id=self.source_id,
                        scanlation_group="DassouScan",
                        referer=series_url,
                        is_volume_bundle=is_bundle,
                    )
                )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{DASSOU_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        raw_imgs = [
            img.get("data-src") or img.get("src") or ""
            for img in soup.select("#dsc-chapter-reader-content .dsc-chapter-strip-img, #dsc-chapter-reader-content img")
        ]
        if not raw_imgs:
            raw_imgs = [
                img.get("data-src") or img.get("src") or ""
                for img in soup.select("img[src*='/storage/mangas/'], img[data-src*='/storage/mangas/']")
            ]
        urls = self._normalize_https_urls(DASSOU_BASE, raw_imgs)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur DassouScan pour {chapter.title or chapter.id}.")
        return urls
