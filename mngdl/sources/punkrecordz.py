"""PunkRecordz (punkrecordz.com) French manga source."""

from __future__ import annotations

from typing import Any

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

PUNKRECORDZ_BASE = "https://punkrecordz.com"


class PunkRecordzSource(BaseMangaSource):
    """French manga catalog on punkrecordz.com powered by REST JSON API."""

    source_id = "punkrecordz"
    display_name = "PunkRecordz (VF)"
    supported_languages = ("fr",)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        per_page = str(min(max(limit, 20), 48))
        if cleaned:
            payload = self._get_json(
                f"{PUNKRECORDZ_BASE}/api/search",
                params={"q": cleaned, "page": "1", "perPage": per_page},
            )
        else:
            payload = self._get_json(
                f"{PUNKRECORDZ_BASE}/api/mangas",
                params={"sort": "popular", "page": "1", "perPage": per_page},
            )

        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []

        results: list[MangaInfo] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or "").strip()
            title = str(item.get("title") or "").strip()
            if not slug or not title:
                continue
            cover_url = self._normalize_https_url(PUNKRECORDZ_BASE, item.get("coverUrl"))
            results.append(
                MangaInfo(
                    id=slug,
                    title=title,
                    source_id=self.source_id,
                    source_url=f"{PUNKRECORDZ_BASE}/manga/{slug}",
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
        slug = manga.id if "/" not in manga.id else manga.id.rstrip("/").split("/")[-1]
        payload = self._get_json(f"{PUNKRECORDZ_BASE}/api/mangas/{slug}", referer=f"{PUNKRECORDZ_BASE}/")
        if not isinstance(payload, dict):
            raise SourceError(f"Réponse JSON inattendue de PunkRecordz pour {slug}.")

        info = payload.get("manga") or {}
        if isinstance(info, dict):
            if info.get("title"):
                manga.title = str(info["title"]).strip()
            if info.get("description") or info.get("synopsis"):
                manga.descriptions["fr"] = str(info.get("description") or info.get("synopsis")).strip()
            if info.get("coverUrl"):
                cov = self._normalize_https_url(PUNKRECORDZ_BASE, str(info["coverUrl"]))
                if cov:
                    manga.direct_cover_url = cov
            if info.get("status"):
                manga.status = str(info["status"]).strip()
            genres = info.get("genres")
            if isinstance(genres, list) and genres:
                manga.tags = [
                    str(g.get("name") if isinstance(g, dict) else g).strip()
                    for g in genres
                    if (g.get("name") if isinstance(g, dict) else g)
                ]

        chapters: list[ChapterInfo] = []
        for ch in payload.get("chapters") or []:
            if not isinstance(ch, dict):
                continue
            c_slug = str(ch.get("slug") or ch.get("number") or "").strip()
            if not c_slug:
                continue
            raw_num = ch.get("number")
            ch_num = normalize_chapter_number(str(raw_num)) if raw_num is not None else ""
            raw_pages = ch.get("pageCount")
            pages = int(raw_pages) if isinstance(raw_pages, int) and raw_pages > 0 else -1
            ch_title = str(ch.get("title") or "").strip()

            chapters.append(
                ChapterInfo(
                    id=f"{slug}||{c_slug}",
                    volume="",
                    chapter=ch_num,
                    title=ch_title or f"Chapitre {ch_num}",
                    language="fr",
                    pages=pages,
                    source_id=self.source_id,
                    scanlation_group="PunkRecordz",
                    publish_at=str(ch.get("publishedAt") or ""),
                    referer=f"{PUNKRECORDZ_BASE}/manga/{slug}",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        if "||" not in chapter.id:
            raise SourceError(f"Identifiant de chapitre PunkRecordz invalide: {chapter.id}")
        slug, c_slug = chapter.id.split("||", 1)
        payload: Any = self._get_json(
            f"{PUNKRECORDZ_BASE}/api/mangas/{slug}/chapters/{c_slug}/reader",
            referer=f"{PUNKRECORDZ_BASE}/manga/{slug}",
        )
        pages = payload.get("pages") if isinstance(payload, dict) else None
        if not isinstance(pages, list):
            raise SourceError(f"Aucune image disponible sur PunkRecordz pour {chapter.title or chapter.id}.")

        sortable: list[tuple[int, str]] = []
        for idx, p in enumerate(pages):
            if isinstance(p, dict) and p.get("url"):
                p_idx = p.get("pageIndex")
                order = int(p_idx) if isinstance(p_idx, (int, float)) else idx
                sortable.append((order, str(p["url"])))
            elif isinstance(p, str):
                sortable.append((idx, p))

        sortable.sort(key=lambda pair: pair[0])
        urls = self._normalize_https_urls(PUNKRECORDZ_BASE, [u for _, u in sortable])
        if not urls:
            raise SourceError(f"Aucune image trouvée sur PunkRecordz pour {chapter.title or chapter.id}.")
        return urls
