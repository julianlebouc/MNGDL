"""PoseidonScans (poseidon-scans.net) French manga & manhwa source."""

from __future__ import annotations

from typing import Optional
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError
from .parsing import extract_json_array_after

POSEIDON_BASE = "https://poseidon-scans.net"
_RSC_HEADERS = {"RSC": "1"}


class PoseidonScansSource(BaseMangaSource):
    """French manga/manhwa catalog on poseidon-scans.net powered by Next.js RSC."""

    source_id = "poseidonscans"
    display_name = "PoseidonScans (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params = {"search": cleaned} if cleaned else None
        html = self._get_text(f"{POSEIDON_BASE}/series", params=params)
        soup = BeautifulSoup(html, "html.parser")

        results: list[MangaInfo] = []
        seen: set[str] = set()
        cards = soup.select("div.grid a.block.group[href*='/serie/'], a[href*='/serie/']")
        for a in cards:
            href = urljoin(POSEIDON_BASE, (a.get("href") or "").strip())
            if not href or "/chapter/" in href or href in seen:
                continue
            seen.add(href)

            h2 = a.select_one("h2, h3")
            title = h2.get_text(" ", strip=True) if h2 else a.get_text(" ", strip=True)
            if not title:
                continue

            slug = urlparse(href).path.rstrip("/").split("/")[-1]
            cover_url: Optional[str] = f"{POSEIDON_BASE}/api/covers/{slug}.webp" if slug else None
            img = a.select_one("img")
            if img:
                srcset = (img.get("srcset") or "").split(" ")[0]
                if "url=" in srcset:
                    qs = parse_qs(urlparse(srcset).query)
                    raw_u = unquote((qs.get("url") or [""])[0])
                    if raw_u:
                        cover_url = self._normalize_https_url(POSEIDON_BASE, raw_u) or cover_url

            results.append(
                MangaInfo(
                    id=slug or href,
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
        slug = manga.id if "/" not in manga.id else urlparse(manga.id).path.rstrip("/").split("/")[-1]
        series_url = manga.source_url or f"{POSEIDON_BASE}/serie/{slug}"
        rsc_body = self._get_text(series_url, referer=f"{POSEIDON_BASE}/series", headers=_RSC_HEADERS)

        raw_chapters = extract_json_array_after(rsc_body, "chapters") or []
        chapters: list[ChapterInfo] = []
        seen_ids: set[str] = set()

        for ch in raw_chapters:
            if not isinstance(ch, dict) or ch.get("isPremium"):
                continue
            raw_num = ch.get("number")
            if raw_num is None:
                continue
            num_str = normalize_chapter_number(str(raw_num))
            is_vol = bool(ch.get("isVolume"))
            ch_url = f"{POSEIDON_BASE}/serie/{slug}/chapter/{raw_num}"
            if ch_url in seen_ids:
                continue
            seen_ids.add(ch_url)

            ch_title = str(ch.get("title") or "").strip()
            label = ch_title or (f"Volume {num_str}" if is_vol else f"Chapitre {num_str}")
            chapters.append(
                ChapterInfo(
                    id=ch_url,
                    volume=num_str if is_vol else "",
                    chapter="" if is_vol else num_str,
                    title=label,
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="PoseidonScans (Tome)" if is_vol else "PoseidonScans",
                    publish_at=str(ch.get("createdAt") or "").lstrip("$D"),
                    referer=series_url,
                    is_volume_bundle=is_vol,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        rsc_body = self._get_text(chapter.id, referer=f"{POSEIDON_BASE}/", headers=_RSC_HEADERS)
        raw_images = extract_json_array_after(rsc_body, "images") or []

        sortable: list[tuple[int, str]] = []
        for idx, img in enumerate(raw_images):
            if not isinstance(img, dict):
                continue
            raw_url = img.get("originalUrl") or img.get("url") or ""
            if not raw_url:
                continue
            order = img.get("order")
            order_idx = int(order) if isinstance(order, (int, float)) else idx
            sortable.append((order_idx, str(raw_url)))

        sortable.sort(key=lambda pair: pair[0])
        urls = self._normalize_https_urls(POSEIDON_BASE, [u for _, u in sortable])
        if not urls:
            raise SourceError(f"Aucune image trouvée sur PoseidonScans pour {chapter.title or chapter.id}.")
        return urls
