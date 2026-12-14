"""AstralManga (astral-manga.fr) French manga & manhwa source."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import quote

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError
from .parsing import extract_json_array_after

ASTRAL_BASE = "https://astral-manga.fr"
ASTRAL_CDN = "https://cdn.astral-manga.fr"


def _resolve_astral_asset(raw: Optional[str]) -> Optional[str]:
    val = (raw or "").strip()
    if not val:
        return None
    if val.startswith("s3:"):
        key = val[3:].lstrip("/")
        return f"{ASTRAL_CDN}/{quote(key, safe='/')}"
    if val.startswith("https://"):
        return val
    if val.startswith("/"):
        return f"{ASTRAL_BASE}{val}"
    return None


class AstralMangaSource(BaseMangaSource):
    """French manga/manhwa source on astral-manga.fr powered by JSON API + Next.js RSC."""

    source_id = "astralmanga"
    display_name = "AstralManga (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        params: dict[str, str] = {"page": "1", "pageSize": str(min(max(limit, 12), 48))}
        cleaned = (query or "").strip()
        if cleaned:
            params["query"] = cleaned

        payload = self._get_json(f"{ASTRAL_BASE}/api/mangas", params=params)
        mangas = payload.get("mangas") if isinstance(payload, dict) else None
        if not isinstance(mangas, list):
            return []

        results: list[MangaInfo] = []
        for item in mangas:
            if not isinstance(item, dict):
                continue
            if item.get("isPrivate"):
                continue
            if not allow_suggestive and item.get("isAdult"):
                continue

            url_id = str(item.get("urlId") or item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            if not url_id or not title:
                continue

            cover_link = ((item.get("cover") or {}).get("image") or {}).get("link")
            cover_url = _resolve_astral_asset(cover_link)
            desc = str(item.get("description") or "").strip()
            genres = [
                str(g.get("name") if isinstance(g, dict) else g).strip()
                for g in (item.get("genres") or [])
                if (g.get("name") if isinstance(g, dict) else g)
            ]

            results.append(
                MangaInfo(
                    id=url_id,
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{ASTRAL_BASE}/manga/{url_id}",
                    descriptions={"fr": desc} if desc else {},
                    tags=genres,
                    status=str(item.get("status") or "").strip(),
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
        series_url = manga.source_url or f"{ASTRAL_BASE}/manga/{manga.id}"
        rsc_body = self._get_text(series_url, referer=f"{ASTRAL_BASE}/catalog", headers={"RSC": "1"})

        raw_chapters = extract_json_array_after(rsc_body, "chapters") or []
        chapters: list[ChapterInfo] = []
        seen_ids: set[str] = set()

        for ch in raw_chapters:
            if not isinstance(ch, dict):
                continue
            ch_id = str(ch.get("id") or "").strip()
            if not ch_id or ch_id in seen_ids:
                continue
            seen_ids.add(ch_id)

            order_id = ch.get("orderId")
            ch_num = normalize_chapter_number(str(order_id)) if order_id is not None else ""
            ch_name = str(ch.get("name") or "").strip()
            label = f"Chapitre {ch_num}" + (f" — {ch_name}" if ch_name else "")

            chapters.append(
                ChapterInfo(
                    id=f"{series_url.rstrip('/')}/chapter/{ch_id}",
                    volume="",
                    chapter=ch_num,
                    title=label if ch_num else (ch_name or ch_id),
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="AstralManga",
                    publish_at=str(ch.get("publishDate") or "").lstrip("$D"),
                    referer=series_url,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{ASTRAL_BASE}/")
        raw_images = extract_json_array_after(html, "images")
        raw_links: list[str] = []

        if raw_images:
            sortable: list[tuple[int, str]] = []
            for idx, item in enumerate(raw_images):
                if isinstance(item, dict) and item.get("link"):
                    order = item.get("orderId")
                    order_idx = int(order) if isinstance(order, (int, float)) else idx
                    sortable.append((order_idx, str(item["link"])))
            sortable.sort(key=lambda pair: pair[0])
            raw_links = [lnk for _, lnk in sortable]
        else:
            raw_links = re.findall(r'\\?"link\\?":\\?"([^"\\]+)\\?"', html)

        urls: list[str] = []
        seen: set[str] = set()
        for lnk in raw_links:
            resolved = _resolve_astral_asset(lnk)
            if resolved and resolved not in seen:
                seen.add(resolved)
                urls.append(resolved)

        if not urls:
            raise SourceError(f"Aucune image trouvée sur AstralManga pour {chapter.title or chapter.id}.")
        return urls
