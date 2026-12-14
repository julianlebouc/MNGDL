"""Scan-VF (scan-vf.net) French manga source."""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number, normalize_title_key
from .base import BaseMangaSource, SourceError

SCANVF_BASE = "https://www.scan-vf.net"

_CH_URL_RE = re.compile(r"/chapitre-(\d+(?:\.\d+)?)", re.IGNORECASE)
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


class ScanVFSource(BaseMangaSource):
    """French manga catalog on scan-vf.net (myMangaReader CMS)."""

    source_id = "scanvf"
    display_name = "Scan-VF (VF)"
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

        html = self._get_text(f"{SCANVF_BASE}/manga-list")
        soup = BeautifulSoup(html, "html.parser")
        items: list[MangaInfo] = []
        seen: set[str] = set()

        for card in soup.select("div.media"):
            link = card.select_one("a.chart-title[href], .media-heading a[href], a[href]")
            if not link:
                continue
            href = urljoin(SCANVF_BASE, (link.get("href") or "").strip())
            title = link.get_text(" ", strip=True)
            if not href or not title or href in seen:
                continue
            seen.add(href)

            img = card.select_one("img")
            cover_url = urljoin(SCANVF_BASE, (img.get("data-src") or img.get("src") or "").strip()) if img else None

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

    def _search_json(self, query: str) -> list[MangaInfo]:
        url = f"{SCANVF_BASE}/search"
        self._ensure_https(url)
        try:
            resp = self.session.get(url, params={"query": query}, timeout=self.timeout)
            resp.raise_for_status()
            payload: Any = resp.json()
        except (requests.RequestException, ValueError):
            return []

        suggestions = payload.get("suggestions") if isinstance(payload, dict) else None
        if not isinstance(suggestions, list):
            return []

        results: list[MangaInfo] = []
        for entry in suggestions:
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("value") or "").strip()
            slug = str(entry.get("data") or "").strip().strip("/")
            if not title or not slug:
                continue
            href = f"{SCANVF_BASE}/{slug}"
            cover_url = f"{SCANVF_BASE}/uploads/manga/{slug}/cover/cover_250x350.jpg"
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
        return results

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        if not cleaned:
            return self._get_catalog()[:limit]

        results = self._search_json(cleaned)
        seen = {m.source_url for m in results}

        if not results:
            q_norm = normalize_title_key(cleaned)
            for item in self._get_catalog():
                if item.source_url in seen:
                    continue
                if q_norm and (q_norm in normalize_title_key(item.title) or q_norm in item.source_url.lower()):
                    results.append(item)
                    seen.add(item.source_url)
                    if len(results) >= limit:
                        break

        return results[:limit]

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = manga.source_url or manga.id
        html = self._get_text(series_url, referer=f"{SCANVF_BASE}/")
        soup = BeautifulSoup(html, "html.parser")

        cov_img = soup.select_one(".boxed img, img.img-responsive")
        if cov_img:
            raw_src = (cov_img.get("data-src") or cov_img.get("src") or "").strip()
            if raw_src:
                manga.direct_cover_url = urljoin(SCANVF_BASE, raw_src)
            alt_title = (cov_img.get("alt") or "").strip()
            if alt_title and not manga.title:
                manga.title = alt_title

        for dt, dd in zip(soup.select(".dl-horizontal dt"), soup.select(".dl-horizontal dd")):
            label = dt.get_text(" ", strip=True).lower()
            val = dd.get_text(" ", strip=True)
            if not val:
                continue
            if "statut" in label and not manga.status:
                manga.status = val
            elif "autres noms" in label:
                for idx, part in enumerate(re.split(r"[,;/]", val)):
                    cleaned = part.strip()
                    if cleaned and cleaned.lower() != manga.title.lower():
                        manga.alt_titles[f"alt_{idx}"] = cleaned
            elif "auteur" in label and not manga.authors:
                manga.authors = [val]
            elif "date" in label and not manga.year:
                m_y = re.search(r"(\d{4})", val)
                if m_y:
                    manga.year = int(m_y.group(1))
            elif "catégor" in label or "categor" in label:
                tags = [a.get_text(" ", strip=True) for a in dd.select("a") if a.get_text(strip=True)]
                if tags:
                    manga.tags = tags

        desc_el = soup.select_one(".well p")
        if desc_el and desc_el.get_text(strip=True):
            manga.descriptions["fr"] = desc_el.get_text(" ", strip=True)

        chapters: list[ChapterInfo] = []
        seen: set[str] = set()
        for a in soup.select(".chapters a[href]"):
            href = urljoin(SCANVF_BASE, (a.get("href") or "").strip())
            if not href or href in seen or "#" in href:
                continue
            seen.add(href)

            label = a.get_text(" ", strip=True)
            m_url = _CH_URL_RE.search(href)
            if m_url:
                ch_str = normalize_chapter_number(m_url.group(1))
            else:
                m_num = _NUM_RE.search(label)
                ch_str = normalize_chapter_number(m_num.group(1)) if m_num else ""

            chapters.append(
                ChapterInfo(
                    id=href,
                    volume="",
                    chapter=ch_str,
                    title=label or f"Chapitre {ch_str}",
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="Scan-VF",
                    referer=series_url,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{SCANVF_BASE}/")
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        for img in soup.select("#all img"):
            raw = (img.get("data-src") or img.get("src") or "").strip()
            if not raw:
                continue
            full = urljoin(SCANVF_BASE, raw)
            if full.startswith("https://"):
                urls.append(full)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur Scan-VF pour {chapter.title or chapter.id}.")
        return urls
