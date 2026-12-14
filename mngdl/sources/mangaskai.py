"""MangasKai (mangaskai.com, ex-Mangas Origines) French manga & manhwa source."""

from __future__ import annotations

import json
import re
from typing import Any, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from .base import BaseMangaSource, SourceError
from .parsing import decode_nuxt3_payload, parse_fr_chapter_label

MANGASKAI_BASE = "https://mangaskai.com"


class MangasKaiSource(BaseMangaSource):
    """French manga/manhwa catalog on mangaskai.com powered by Nuxt 3 payloads."""

    source_id = "mangaskai"
    display_name = "MangasKai (VF)"
    supported_languages = ("fr",)

    def _extract_nuxt_data(self, html: str) -> dict[str, Any]:
        soup = BeautifulSoup(html, "html.parser")
        script = soup.select_one("#__NUXT_DATA__")
        if not script or not script.get_text(strip=True):
            return {}
        try:
            raw = json.loads(script.get_text())
        except ValueError:
            return {}
        if not isinstance(raw, list) or not raw:
            return {}
        decoded = decode_nuxt3_payload(raw, 0)
        if not isinstance(decoded, dict):
            return {}
        data = decoded.get("data")
        return data if isinstance(data, dict) else {}

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params = {"q": cleaned} if cleaned else None
        html = self._get_text(f"{MANGASKAI_BASE}/catalogue/", params=params)
        data = self._extract_nuxt_data(html)

        items: list[dict[str, Any]] = []
        for key, val in data.items():
            if key.startswith("catalogue") and isinstance(val, dict):
                premiers = val.get("premiers")
                if isinstance(premiers, list):
                    items = [x for x in premiers if isinstance(x, dict)]
                    break

        results: list[MangaInfo] = []
        for entry in items:
            slug = str(entry.get("slug") or "").strip()
            title = str(entry.get("t") or "").strip()
            if not slug or not title:
                continue
            series_url = f"{MANGASKAI_BASE}/manga/{slug}/"
            cover_raw = entry.get("c") or entry.get("v")
            cover_url = self._normalize_https_url(MANGASKAI_BASE, cover_raw)
            results.append(
                MangaInfo(
                    id=slug,
                    title=title,
                    source_id=self.source_id,
                    source_url=series_url,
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
        series_url = manga.source_url or f"{MANGASKAI_BASE}/manga/{slug}/"
        html = self._get_text(series_url, referer=f"{MANGASKAI_BASE}/catalogue/")
        data = self._extract_nuxt_data(html)

        series_obj: Optional[dict[str, Any]] = None
        for key, val in data.items():
            if key.startswith("fiche-") and isinstance(val, dict) and isinstance(val.get("s"), dict):
                series_obj = val["s"]
                break

        if not series_obj:
            raise SourceError(f"Impossible de charger la fiche MangasKai pour {manga.title or slug}.")

        if series_obj.get("t"):
            manga.title = str(series_obj["t"]).strip()
        if series_obj.get("couv"):
            cov = self._normalize_https_url(MANGASKAI_BASE, str(series_obj["couv"]))
            if cov:
                manga.direct_cover_url = cov
        if series_obj.get("synopsis"):
            manga.descriptions["fr"] = str(series_obj["synopsis"]).strip()
        if series_obj.get("statut") and not manga.status:
            manga.status = str(series_obj["statut"]).strip()

        raw_year = series_obj.get("annee")
        if raw_year and not manga.year:
            m_y = re.search(r"(\d{4})", str(raw_year))
            if m_y:
                manga.year = int(m_y.group(1))

        authors = series_obj.get("auteurs")
        if isinstance(authors, list) and authors and not manga.authors:
            manga.authors = [str(a).strip() for a in authors if str(a).strip()]
        artists = series_obj.get("artistes")
        if isinstance(artists, list) and artists and not manga.artists:
            manga.artists = [str(a).strip() for a in artists if str(a).strip()]

        genres = series_obj.get("genres")
        if isinstance(genres, list) and genres:
            manga.tags = [
                str(g.get("nom") if isinstance(g, dict) else g).strip()
                for g in genres
                if (g.get("nom") if isinstance(g, dict) else g)
            ]

        alt_raw = series_obj.get("autres")
        if alt_raw:
            parts = alt_raw if isinstance(alt_raw, list) else re.split(r"[,;/|]", str(alt_raw))
            for idx, part in enumerate(parts):
                cleaned = str(part).strip()
                if cleaned and cleaned.lower() != manga.title.lower():
                    manga.alt_titles[f"alt_{idx}"] = cleaned

        chapters: list[ChapterInfo] = []
        seen_slugs: set[str] = set()
        for ch in series_obj.get("chapitres") or []:
            if not isinstance(ch, dict):
                continue
            ch_slug = str(ch.get("slug") or "").strip()
            if not ch_slug or ch_slug in seen_slugs:
                continue
            seen_slugs.add(ch_slug)

            nom = str(ch.get("nom") or "").strip()
            ext = str(ch.get("ext") or "").strip()
            full_label = f"{nom} — {ext}" if (nom and ext) else (nom or ch_slug)
            ch_url = urljoin(series_url.rstrip("/") + "/", f"{ch_slug}/")

            vol_num, ch_num, is_bundle = parse_fr_chapter_label(nom or ch_slug, ch_url)
            chapters.append(
                ChapterInfo(
                    id=ch_url,
                    volume=vol_num,
                    chapter=ch_num,
                    title=full_label,
                    language="fr",
                    pages=-1,
                    source_id=self.source_id,
                    scanlation_group="MangasKai (Tome)" if is_bundle else "MangasKai",
                    referer=series_url,
                    is_volume_bundle=is_bundle,
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        html = self._get_text(chapter.id, referer=f"{MANGASKAI_BASE}/")
        data = self._extract_nuxt_data(html)

        raw_urls: list[str] = []
        for key, val in data.items():
            if key.startswith("chapitre-") and isinstance(val, dict):
                pages = val.get("pages")
                if isinstance(pages, list):
                    for p in pages:
                        if isinstance(p, dict) and p.get("u"):
                            raw_urls.append(str(p["u"]))
                        elif isinstance(p, str):
                            raw_urls.append(p)
                    break

        urls = self._normalize_https_urls(MANGASKAI_BASE, raw_urls)
        if not urls:
            raise SourceError(f"Aucune image trouvée sur MangasKai pour {chapter.title or chapter.id}.")
        return urls
