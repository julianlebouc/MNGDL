"""LanorTrad (lanortrad.com) French scanlation source."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import quote

import requests

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

LANORTRAD_BASE = "https://lanortrad.com"


def _quote_js_object_keys(text: str) -> str:
    """Convert JS object/array literals with unquoted keys and // comments into valid JSON."""
    cleaned = re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)
    out: list[str] = []
    in_str = False
    i = 0
    n = len(cleaned)
    while i < n:
        ch = cleaned[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(cleaned[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch.isalpha() or ch == "_":
            j = i
            while j < n and (cleaned[j].isalnum() or cleaned[j] == "_"):
                j += 1
            k = j
            while k < n and cleaned[k].isspace():
                k += 1
            if k < n and cleaned[k] == ":":
                out.append(f'"{cleaned[i:j]}":')
                i = k + 1
            else:
                out.append(cleaned[i:j])
                i = j
        else:
            out.append(ch)
            i += 1
    result = "".join(out)
    result = re.sub(r",(\s*[}\]])", r"\1", result)
    return result


class LanorTradSource(BaseMangaSource):
    """French scanlation source on lanortrad.com powered by static JS manifests."""

    source_id = "lanortrad"
    display_name = "LanorTrad (VF)"
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        super().__init__(session=session, timeout=timeout)
        self._lock = threading.Lock()
        self._series_cache: list[dict[str, Any]] = []
        self._chapters_index: dict[str, Any] = {}
        self._page_files: dict[str, str] = {}
        self._cache_ts: float = 0.0

    def _load_manifests(self) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, str]]:
        with self._lock:
            if self._series_cache and (time.monotonic() - self._cache_ts) < 300:
                return list(self._series_cache), dict(self._chapters_index), dict(self._page_files)

        series_js = self._get_text(f"{LANORTRAD_BASE}/js/data/series.js")
        m_series = re.search(r"window\.SERIES\s*=\s*(\[.*\])", series_js, flags=re.DOTALL)
        if not m_series:
            m_series = re.search(r"\[.*\]", series_js, flags=re.DOTALL)
        series_list: list[dict[str, Any]] = []
        if m_series:
            try:
                parsed = json.loads(_quote_js_object_keys(m_series.group(1 if m_series.lastindex else 0)))
                if isinstance(parsed, list):
                    series_list = [x for x in parsed if isinstance(x, dict)]
            except ValueError:
                series_list = []

        ch_js = self._get_text(f"{LANORTRAD_BASE}/js/data/chapters.js")
        ch_index: dict[str, Any] = {}
        page_files: dict[str, str] = {}

        m_idx = re.search(r"return\s+expand\(\s*(\{.*?\})\s*\)\s*;", ch_js, flags=re.DOTALL)
        if not m_idx:
            m_idx = re.search(r"window\.CHAPTER_INDEX\s*=\s*(\{.*?\});", ch_js, flags=re.DOTALL)
        if m_idx:
            try:
                parsed_idx = json.loads(_quote_js_object_keys(m_idx.group(1)))
                if isinstance(parsed_idx, dict):
                    ch_index = parsed_idx
            except ValueError:
                pass

        m_pages = re.search(r"window\.CHAPTER_PAGES\s*=\s*(\{.*?\});", ch_js, flags=re.DOTALL)
        if m_pages:
            try:
                parsed_pages = json.loads(_quote_js_object_keys(m_pages.group(1)))
                if isinstance(parsed_pages, dict):
                    page_files = {str(k): str(v) for k, v in parsed_pages.items()}
            except ValueError:
                pass

        with self._lock:
            self._series_cache = series_list
            self._chapters_index = ch_index
            self._page_files = page_files
            self._cache_ts = time.monotonic()

        return list(series_list), dict(ch_index), dict(page_files)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        series_list, _, _ = self._load_manifests()
        q = (query or "").strip().lower()
        results: list[MangaInfo] = []

        for item in series_list:
            title = str(item.get("title") or "").strip()
            sid = str(item.get("id") or title).strip()
            if not title:
                continue
            if q and q not in title.lower() and q not in sid.lower():
                continue

            desc = str(item.get("synopsis") or item.get("description") or "").strip()
            cover = self._normalize_https_url(LANORTRAD_BASE, item.get("cover"))
            tags = [str(t).strip() for t in (item.get("genres") or item.get("tags") or []) if str(t).strip()]

            results.append(
                MangaInfo(
                    id=sid,
                    title=title,
                    source_id=self.source_id,
                    source_url=self._normalize_https_url(LANORTRAD_BASE, item.get("url")) or f"{LANORTRAD_BASE}/",
                    descriptions={"fr": desc} if desc else {},
                    tags=tags,
                    status=str(item.get("status") or "").strip(),
                    direct_cover_url=cover,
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
        _, ch_index, _ = self._load_manifests()
        node = ch_index.get(manga.id) or ch_index.get(manga.title) or {}
        if not isinstance(node, dict):
            return manga, [], {}

        default_prefix = str(node.get("p") or "")
        entries = node.get("c") or []
        chapters: list[ChapterInfo] = []

        for entry in entries:
            if not isinstance(entry, list) or not entry:
                continue
            num_raw = str(entry[0]).strip()
            if not num_raw:
                continue
            pages = entry[1] if len(entry) > 1 and isinstance(entry[1], int) else -1
            opts = entry[2] if len(entry) > 2 and isinstance(entry[2], dict) else {}

            folder = str(opts.get("f") or (str(opts.get("p") or default_prefix) + num_raw))
            ch_num = normalize_chapter_number(num_raw)
            chapters.append(
                ChapterInfo(
                    id=f"{manga.id}||{num_raw}||{folder}",
                    volume="",
                    chapter=ch_num,
                    title=f"Chapitre {ch_num}",
                    language="fr",
                    pages=pages,
                    source_id=self.source_id,
                    scanlation_group="LanorTrad",
                    publish_at=str(opts.get("d") or ""),
                    referer=f"{LANORTRAD_BASE}/",
                )
            )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        parts = chapter.id.split("||")
        if len(parts) != 3:
            raise SourceError(f"Identifiant de chapitre LanorTrad invalide: {chapter.id}")
        series_id, num_raw, folder = parts

        _, _, page_files = self._load_manifests()
        pages_path = page_files.get(series_id)
        if not pages_path:
            raise SourceError(f"Manifeste de pages introuvable sur LanorTrad pour {series_id}.")

        pages_js = self._get_text(f"{LANORTRAD_BASE}/{pages_path.lstrip('/')}", referer=f"{LANORTRAD_BASE}/")
        m_obj = re.search(r"=\s*(\{.*\})\s*;?\s*$", pages_js, flags=re.DOTALL)
        if not m_obj:
            raise SourceError(f"Format de pages invalide sur LanorTrad pour {chapter.title or chapter.id}.")

        try:
            pages_map = json.loads(m_obj.group(1))
        except ValueError as exc:
            raise SourceError(f"JSON invalide sur LanorTrad: {exc}") from exc

        files = ((pages_map.get(num_raw) or {}).get("f")) or []
        if not isinstance(files, list) or not files:
            raise SourceError(f"Aucune image trouvée sur LanorTrad pour {chapter.title or chapter.id}.")

        encoded_series = quote(series_id, safe="")
        encoded_folder = "/".join(quote(seg, safe="") for seg in folder.split("/") if seg != "")
        return [
            f"{LANORTRAD_BASE}/Manga/{encoded_series}/{encoded_folder}/{quote(str(fname), safe='')}"
            for fname in files
        ]
