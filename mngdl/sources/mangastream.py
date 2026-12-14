"""Shared WordPress MangaStream / ts_reader base connector for French scan sites."""

from __future__ import annotations

import json
import re
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

_VOL_RE = re.compile(r"\b(?:volume|tome|vol\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_CH_RE = re.compile(r"\b(?:chapitre|chapter|ch\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


class MangaStreamSource(BaseMangaSource):
    """Reusable base for WordPress MangaStream / ts_reader sites (SushiScan, Lelmanga, etc.)."""

    base_url: str = ""
    catalog_path: str = "/catalogue/"
    series_url_substring: Optional[str] = None
    group_name: str = ""
    supported_languages = ("fr",)
    title_cleanup_re: Optional[re.Pattern[str]] = None

    def _clean_title(self, raw: str) -> str:
        text = (raw or "").strip()
        if self.title_cleanup_re and text:
            text = self.title_cleanup_re.sub("", text).strip()
        return text

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        if cleaned:
            html = self._get_text(f"{self.base_url}/", params={"s": cleaned})
        else:
            html = self._get_text(f"{self.base_url}{self.catalog_path}", params={"order": "popular"})

        soup = BeautifulSoup(html, "html.parser")
        results: list[MangaInfo] = []
        seen: set[str] = set()

        for card in soup.select(".bsx"):
            a = card.select_one("a[href]")
            if not a:
                continue
            href = urljoin(self.base_url, (a.get("href") or "").strip())
            if not href or href in seen:
                continue
            if self.series_url_substring and self.series_url_substring not in href:
                continue
            seen.add(href)

            title = (a.get("title") or "").strip()
            if not title:
                tt = card.select_one(".tt")
                title = tt.get_text(" ", strip=True) if tt else a.get_text(" ", strip=True)
            title = self._clean_title(title)
            if not title:
                continue

            img = card.select_one("img")
            cover_url = None
            if img:
                raw_src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
                if raw_src:
                    cover_url = urljoin(self.base_url, raw_src.strip())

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
        html = self._get_text(manga.source_url or manga.id, referer=f"{self.base_url}/")
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.select_one("h1.entry-title")
        if h1 and h1.get_text(strip=True):
            cleaned_h1 = self._clean_title(h1.get_text(" ", strip=True))
            if cleaned_h1:
                manga.title = cleaned_h1

        alt_el = soup.select_one(".alternative, .wd-full .alternative")
        if alt_el:
            for idx, part in enumerate(re.split(r"[,;/|]", alt_el.get_text(" ", strip=True))):
                cleaned_part = part.strip()
                if cleaned_part and cleaned_part.lower() != manga.title.lower():
                    manga.alt_titles[f"alt_{idx}"] = cleaned_part

        desc_el = soup.select_one(".entry-content[itemprop='description'], .entry-content p")
        if desc_el:
            desc_text = desc_el.get_text(" ", strip=True)
            if desc_text:
                manga.descriptions["fr"] = desc_text

        img = soup.select_one(".thumb img")
        if img:
            raw_src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
            if raw_src:
                manga.direct_cover_url = urljoin(self.base_url, raw_src.strip())

        genres = [a.get_text(" ", strip=True) for a in soup.select(".mgen a") if a.get_text(strip=True)]
        if genres:
            manga.tags = genres

        for info_box in soup.select(".fmed, .tsinfo .imptdt"):
            txt = info_box.get_text(" ", strip=True)
            lower = txt.lower()
            if "auteur" in lower and not manga.authors:
                val = txt.split(":", 1)[-1].strip() if ":" in txt else txt.replace("Auteur", "").strip()
                if val and val != "-":
                    manga.authors = [val]
            elif "statut" in lower and not manga.status:
                val = txt.split(":", 1)[-1].strip() if ":" in txt else txt.replace("Statut", "").strip()
                if val:
                    manga.status = val

        chapters: list[ChapterInfo] = []
        seen_urls: set[str] = set()
        group_base = self.group_name or self.display_name

        for a in soup.select("#chapterlist a[href], .eplister a[href]"):
            href = (a.get("href") or "").strip()
            if not href or href in seen_urls or href.startswith("#"):
                continue
            href = urljoin(self.base_url, href)
            seen_urls.add(href)

            label_el = a.select_one(".chapternum")
            label = label_el.get_text(" ", strip=True) if label_el else a.get_text(" ", strip=True)

            vol_match = _VOL_RE.search(label)
            ch_match = _CH_RE.search(label)

            if vol_match and not ch_match:
                vol_num = normalize_chapter_number(vol_match.group(1))
                chapters.append(
                    ChapterInfo(
                        id=href,
                        volume=vol_num,
                        chapter="",
                        title=label,
                        language="fr",
                        pages=-1,
                        source_id=self.source_id,
                        scanlation_group=f"{group_base} (Tome)",
                        referer=f"{self.base_url}/",
                        is_volume_bundle=True,
                    )
                )
            else:
                ch_num = normalize_chapter_number(ch_match.group(1)) if ch_match else ""
                if not ch_num:
                    m_num = re.search(r"(\d+(?:\.\d+)?)", label)
                    ch_num = normalize_chapter_number(m_num.group(1)) if m_num else ""
                vol_num = normalize_chapter_number(vol_match.group(1)) if vol_match else ""
                chapters.append(
                    ChapterInfo(
                        id=href,
                        volume=vol_num,
                        chapter=ch_num,
                        title=label,
                        language="fr",
                        pages=-1,
                        source_id=self.source_id,
                        scanlation_group=group_base,
                        referer=f"{self.base_url}/",
                        is_volume_bundle=False,
                    )
                )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{self.base_url}/")
        match = re.search(r"ts_reader\.run\((\{.*?\})\);", html, flags=re.DOTALL)
        if match:
            try:
                payload = json.loads(match.group(1))
                sources = payload.get("sources") or []
                if sources and isinstance(sources, list):
                    raw_imgs = sources[0].get("images") or []
                    urls = self._normalize_image_urls(raw_imgs)
                    if urls:
                        return urls
            except ValueError:
                pass

        soup = BeautifulSoup(html, "html.parser")
        raw_imgs = [
            img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
            for img in soup.select("#readerarea img")
        ]
        urls = self._normalize_image_urls(raw_imgs)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur {self.display_name} pour {chapter.title or chapter.id}.")
        return urls

    def _normalize_image_urls(self, raw_urls: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in raw_urls:
            u = (raw or "").strip()
            if not u:
                continue
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = urljoin(self.base_url, u)
            if u.startswith("https://"):
                cleaned.append(u)
        return cleaned
