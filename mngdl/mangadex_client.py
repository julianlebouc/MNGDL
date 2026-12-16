"""MangaDex REST API v5 client with rate limiting, retries, and safe URL validation."""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any, Optional
from urllib.parse import urlparse

import requests

from .models import ChapterInfo, MangaInfo, VolumeCover

MANGADEX_API_BASE = "https://api.mangadex.org"
USER_AGENT = "MangaVolDownloader/1.0 (+https://api.mangadex.org)"


class MangaDexError(RuntimeError):
    """Raised when a MangaDex API call fails."""


class MangaDexClient:
    """Thread-safe MangaDex API v5 client."""

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        min_request_interval: float = 0.22,
        timeout: int = 20,
    ) -> None:
        self.session = session or requests.Session()
        ua = self.session.headers.get("User-Agent", "")
        if not ua or str(ua).startswith("python-requests"):
            self.session.headers["User-Agent"] = USER_AGENT
        self.min_request_interval = min_request_interval
        self.timeout = timeout
        self._rate_lock = threading.Lock()
        self._last_api_call = 0.0
        self._cache_lock = threading.Lock()
        self._cache_ttl = 600.0
        self._covers_cache: dict[str, tuple[float, dict[str, list[VolumeCover]]]] = {}
        self._aggregate_cache: dict[str, tuple[float, dict[str, str]]] = {}
        self._mapping_lookup_cache: dict[
            str, tuple[float, tuple[dict[str, str], dict[str, list[VolumeCover]], Optional[MangaInfo]]]
        ] = {}
        self._popular_cache: dict[tuple[str, bool, int, int], tuple[float, tuple[list[MangaInfo], bool]]] = {}

    def _throttle(self) -> None:
        with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_api_call
            if elapsed < self.min_request_interval:
                time.sleep(self.min_request_interval - elapsed)
            self._last_api_call = time.monotonic()

    def _get_json(self, path: str, params: Optional[list[tuple[str, Any]] | dict[str, Any]] = None) -> dict[str, Any]:
        url = f"{MANGADEX_API_BASE}{path}"
        last_exc: Optional[Exception] = None
        for attempt in range(4):
            self._throttle()
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", "2"))
                    time.sleep(min(max(retry_after, 1.0), 15.0))
                    continue
                if resp.status_code >= 500:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict):
                    raise MangaDexError("Unexpected JSON response from MangaDex.")
                return payload
            except (requests.RequestException, ValueError) as exc:
                last_exc = exc
                if attempt < 3:
                    time.sleep(0.8 * (attempt + 1))
        raise MangaDexError(f"MangaDex network error ({path}): {last_exc}")

    @staticmethod
    def _extract_localized_title(attrs: dict[str, Any]) -> tuple[str, dict[str, str]]:
        title_map = attrs.get("title") or {}
        primary = (
            title_map.get("en")
            or title_map.get("fr")
            or title_map.get("ja-ro")
            or next(iter(title_map.values()), "")
            or "Untitled"
        )
        alt_titles: dict[str, str] = {}
        for lang, val in title_map.items():
            if val and lang not in alt_titles:
                alt_titles[lang] = val
        for entry in attrs.get("altTitles") or []:
            if isinstance(entry, dict):
                for lang, val in entry.items():
                    if val and lang not in alt_titles:
                        alt_titles[lang] = val
        return primary, alt_titles

    @staticmethod
    def _parse_manga(item: dict[str, Any]) -> MangaInfo:
        attrs = item.get("attributes") or {}
        primary_title, alt_titles = MangaDexClient._extract_localized_title(attrs)

        authors: list[str] = []
        artists: list[str] = []
        cover_filename: Optional[str] = None
        for rel in item.get("relationships") or []:
            rtype = rel.get("type")
            rattrs = rel.get("attributes") or {}
            if rtype == "author" and rattrs.get("name"):
                authors.append(rattrs["name"])
            elif rtype == "artist" and rattrs.get("name"):
                artists.append(rattrs["name"])
            elif rtype == "cover_art" and rattrs.get("fileName"):
                cover_filename = rattrs["fileName"]

        tags: list[str] = []
        for tag in attrs.get("tags") or []:
            tname = ((tag.get("attributes") or {}).get("name") or {}).get("en")
            if tname:
                tags.append(tname)

        links = attrs.get("links") or {}
        anilist_id: Optional[int] = None
        if isinstance(links, dict) and links.get("al"):
            try:
                anilist_id = int(str(links["al"]).strip())
            except ValueError:
                anilist_id = None

        descriptions = {
            k: v for k, v in (attrs.get("description") or {}).items() if isinstance(v, str) and v.strip()
        }

        return MangaInfo(
            id=item["id"],
            title=primary_title,
            alt_titles=alt_titles,
            descriptions=descriptions,
            authors=list(dict.fromkeys(authors)),
            artists=list(dict.fromkeys(artists)),
            tags=tags,
            status=attrs.get("status") or "",
            year=attrs.get("year"),
            content_rating=attrs.get("contentRating") or "safe",
            cover_filename=cover_filename,
            available_languages=list(attrs.get("availableTranslatedLanguages") or []),
            anilist_id=anilist_id,
            last_volume=attrs.get("lastVolume"),
        )

    def search_manga(
        self,
        query: str,
        language: str = "",
        allow_suggestive: bool = True,
        limit: int = 24,
        include_erotica: bool = False,
        offset: int = 0,
    ) -> list[MangaInfo]:
        """Search manga titles on MangaDex safely."""
        params: list[tuple[str, Any]] = [
            ("limit", max(1, min(limit, 50))),
            ("includes[]", "cover_art"),
            ("includes[]", "author"),
            ("includes[]", "artist"),
            ("contentRating[]", "safe"),
        ]
        if offset > 0:
            params.append(("offset", offset))
        if allow_suggestive:
            params.append(("contentRating[]", "suggestive"))
        if include_erotica:
            params.append(("contentRating[]", "erotica"))

        cleaned_query = (query or "").strip()
        if cleaned_query:
            params.append(("title", cleaned_query))
            params.append(("order[relevance]", "desc"))
        else:
            params.append(("order[followedCount]", "desc"))

        if language and language != "all":
            params.append(("availableTranslatedLanguage[]", language))

        payload = self._get_json("/manga", params=params)
        return [self._parse_manga(item) for item in payload.get("data") or []]

    def get_popular_page(
        self,
        language: str = "en",
        allow_suggestive: bool = True,
        limit: int = 18,
        offset: int = 0,
    ) -> tuple[list[MangaInfo], bool]:
        """Fetch a single paginated slice of popular manga from MangaDex, returning (items, has_more)."""
        safe_limit = max(1, min(limit, 50))
        safe_offset = max(0, offset)
        cache_key = (language, allow_suggestive, safe_limit, safe_offset)
        now = time.monotonic()
        with self._cache_lock:
            cached = self._popular_cache.get(cache_key)
            if cached and (now - cached[0]) < self._cache_ttl:
                items, has_more = cached[1]
                return list(items), has_more

        params: list[tuple[str, Any]] = [
            ("limit", safe_limit),
            ("offset", safe_offset),
            ("includes[]", "cover_art"),
            ("includes[]", "author"),
            ("includes[]", "artist"),
            ("contentRating[]", "safe"),
            ("order[followedCount]", "desc"),
        ]
        if allow_suggestive:
            params.append(("contentRating[]", "suggestive"))
        if language and language != "all":
            params.append(("availableTranslatedLanguage[]", language))

        payload = self._get_json("/manga", params=params)
        items = [self._parse_manga(item) for item in payload.get("data") or []]
        total = int(payload.get("total") or 0)
        has_more = (safe_offset + len(items)) < total and len(items) > 0
        with self._cache_lock:
            self._popular_cache[cache_key] = (time.monotonic(), (list(items), has_more))
        return items, has_more

    def get_manga_feed(
        self,
        manga_id: str,
        language: str,
        allow_suggestive: bool = True,
    ) -> list[ChapterInfo]:
        """Fetch all chapters for a manga in the given language (paginated)."""
        chapters: list[ChapterInfo] = []
        offset = 0
        limit = 500

        while True:
            params: list[tuple[str, Any]] = [
                ("limit", limit),
                ("offset", offset),
                ("translatedLanguage[]", language),
                ("order[volume]", "asc"),
                ("order[chapter]", "asc"),
                ("includes[]", "scanlation_group"),
                ("contentRating[]", "safe"),
            ]
            if allow_suggestive:
                params.append(("contentRating[]", "suggestive"))

            payload = self._get_json(f"/manga/{manga_id}/feed", params=params)
            batch = payload.get("data") or []
            for item in batch:
                attrs = item.get("attributes") or {}
                groups: list[str] = []
                for rel in item.get("relationships") or []:
                    if rel.get("type") == "scanlation_group":
                        gname = (rel.get("attributes") or {}).get("name")
                        if gname:
                            groups.append(gname)

                chapters.append(
                    ChapterInfo(
                        id=item["id"],
                        volume=(attrs.get("volume") or "").strip(),
                        chapter=(attrs.get("chapter") or "").strip(),
                        title=(attrs.get("title") or "").strip(),
                        language=attrs.get("translatedLanguage") or language,
                        pages=int(attrs.get("pages") or 0),
                        scanlation_group=", ".join(groups) if groups else "No group",
                        external_url=attrs.get("externalUrl"),
                        publish_at=attrs.get("publishAt") or "",
                    )
                )

            total = int(payload.get("total") or 0)
            offset += len(batch)
            if not batch or offset >= total:
                break

        return chapters

    def get_manga_covers(self, manga_id: str) -> dict[str, list[VolumeCover]]:
        """Fetch official volume covers grouped by volume key."""
        now = time.monotonic()
        with self._cache_lock:
            cached = self._covers_cache.get(manga_id)
            if cached and (now - cached[0]) < self._cache_ttl:
                return {k: list(v) for k, v in cached[1].items()}

        covers: dict[str, list[VolumeCover]] = defaultdict(list)
        offset = 0
        limit = 100

        while True:
            params: list[tuple[str, Any]] = [
                ("manga[]", manga_id),
                ("limit", limit),
                ("offset", offset),
                ("order[volume]", "asc"),
            ]
            payload = self._get_json("/cover", params=params)
            batch = payload.get("data") or []
            for item in batch:
                attrs = item.get("attributes") or {}
                filename = attrs.get("fileName")
                if not filename:
                    continue
                vol_key = (attrs.get("volume") or "").strip()
                locale = (attrs.get("locale") or "").strip()
                covers[vol_key].append(
                    VolumeCover(
                        volume=vol_key,
                        locale=locale,
                        filename=filename,
                        manga_id=manga_id,
                    )
                )
            total = int(payload.get("total") or 0)
            offset += len(batch)
            if not batch or offset >= total:
                break

        result = dict(covers)
        with self._cache_lock:
            self._covers_cache[manga_id] = (time.monotonic(), result)
        return {k: list(v) for k, v in result.items()}

    def get_aggregate_mapping(self, manga_id: str) -> dict[str, str]:
        """Fetch MangaDex aggregate volume->chapter table (across all languages) as chapter->volume."""
        now = time.monotonic()
        with self._cache_lock:
            cached = self._aggregate_cache.get(manga_id)
            if cached and (now - cached[0]) < self._cache_ttl:
                return dict(cached[1])

        payload = self._get_json(f"/manga/{manga_id}/aggregate")
        volumes = payload.get("volumes") or {}
        chapter_to_vol: dict[str, str] = {}
        if not isinstance(volumes, dict):
            return chapter_to_vol

        for vol_key, vol_obj in volumes.items():
            vol_str = str((vol_obj or {}).get("volume") or vol_key or "").strip()
            if not vol_str or vol_str.lower() == "none":
                continue
            chapters = (vol_obj or {}).get("chapters") or {}
            if not isinstance(chapters, dict):
                continue
            for ch_key, ch_obj in chapters.items():
                ch_str = str((ch_obj or {}).get("chapter") or ch_key or "").strip()
                if ch_str and ch_str.lower() != "none":
                    chapter_to_vol[ch_str] = vol_str
        with self._cache_lock:
            self._aggregate_cache[manga_id] = (time.monotonic(), chapter_to_vol)
        return dict(chapter_to_vol)

    def find_volume_mapping_and_covers(
        self, title: str
    ) -> tuple[dict[str, str], dict[str, list[VolumeCover]], Optional[MangaInfo]]:
        """Look up a title on MangaDex to borrow official volume->chapter mappings, covers, and metadata."""
        cleaned = (title or "").strip()
        if not cleaned:
            return {}, {}, None
        cache_key = cleaned.lower()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._mapping_lookup_cache.get(cache_key)
            if cached and (now - cached[0]) < self._cache_ttl:
                m_map, m_covs, m_info = cached[1]
                return dict(m_map), {k: list(v) for k, v in m_covs.items()}, m_info
        try:
            candidates = self.search_manga(
                query=cleaned,
                language="all",
                allow_suggestive=True,
                limit=10,
                include_erotica=True,
            )
        except MangaDexError:
            return {}, {}, None
        if not candidates:
            return {}, {}, None

        target_lower = cleaned.lower()
        best = candidates[0]
        for cand in candidates:
            all_names = [cand.title.lower(), *(v.lower() for v in cand.alt_titles.values())]
            if target_lower in all_names:
                best = cand
                break

        try:
            mapping = self.get_aggregate_mapping(best.id)
        except MangaDexError:
            mapping = {}
        try:
            covers = self.get_manga_covers(best.id)
        except MangaDexError:
            covers = {}
        result = (mapping, covers, best)
        with self._cache_lock:
            self._mapping_lookup_cache[cache_key] = (time.monotonic(), result)
        return mapping, covers, best

    def get_chapter_image_urls(self, chapter_id: str, quality: str = "data") -> list[str]:
        """Resolve MangaDex@Home image URLs for a chapter."""
        payload = self._get_json(f"/at-home/server/{chapter_id}")
        base_url = (payload.get("baseUrl") or "").rstrip("/")
        chapter_data = payload.get("chapter") or {}
        ch_hash = chapter_data.get("hash") or ""
        mode = "data-saver" if quality == "data-saver" else "data"
        files = chapter_data.get("dataSaver" if mode == "data-saver" else "data") or []
        if not base_url or not ch_hash or not files:
            raise MangaDexError(f"No images available on MangaDex@Home for chapter {chapter_id}.")

        parsed = urlparse(base_url)
        if parsed.scheme != "https":
            raise MangaDexError(f"Insecure CDN URL rejected: {base_url}")

        return [f"{base_url}/{mode}/{ch_hash}/{fname}" for fname in files]

    def download_bytes(self, url: str, max_bytes: int = 40 * 1024 * 1024) -> bytes:
        """Download binary asset safely over HTTPS with size limit and retries."""
        parsed = urlparse(url)
        if parsed.scheme != "https":
            raise MangaDexError(f"Only HTTPS URLs are allowed: {url}")

        last_exc: Optional[Exception] = None
        for attempt in range(3):
            try:
                with self.session.get(url, timeout=self.timeout, stream=True) as resp:
                    if resp.status_code == 429:
                        time.sleep(2.0)
                        continue
                    resp.raise_for_status()
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > max_bytes:
                            raise MangaDexError("Image file exceeds maximum allowed size.")
                        chunks.append(chunk)
                    return b"".join(chunks)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))
        raise MangaDexError(f"Download failed ({url}): {last_exc}")
