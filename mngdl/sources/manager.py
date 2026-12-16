"""Multi-source manager orchestrating parallel search, cross-source merging, volume mapping, and downloads."""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Optional

from ..anilist_client import AniListClient
from ..mangadex_client import MangaDexClient, MangaDexError
from ..models import AniListMetadata, ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_title_key
from .animesama import AnimeSamaSource
from .astralmanga import AstralMangaSource
from .base import BaseMangaSource, SourceError
from .bigsolo import BigSoloSource
from .blossomscans import BlossomScansSource
from .dassouscan import DassouScanSource
from .flamecomics import FlameComicsSource
from .fmteam import FMTeamSource
from .furyosociety import FuryoSocietySource
from .lanortrad import LanorTradSource
from .lelmanga import LelmangaSource
from .lelscanfr import LelscanFRSource
from .mangacorporation import MangaCorporationSource
from .mangadex import MangaDexSource
from .mangakatana import MangaKatanaSource
from .mangapill import MangaPillSource
from .mangascantrad import MangaScantradSource
from .mangaskai import MangasKaiSource
from .pantheonscan import PantheonScanSource
from .poseidonscans import PoseidonScansSource
from .punkrecordz import PunkRecordzSource
from .scantradunion import ScantradUnionSource
from .scanvf import ScanVFSource
from .solarisscans import SolarisScansSource
from .sushiscan import SushiScanSource
from .tcbscans import TCBScansSource
from .teamscanr import TeamScanRSource
from .weebcentral import WeebCentralSource
from .yureiscan import YureiScanSource

SOURCE_CHOICES: list[tuple[str, str]] = [
    ("auto", "All Combined (Auto)"),
    ("animesama", "Anime-Sama (FR)"),
    ("sushiscan", "SushiScan (FR)"),
    ("mangaskai", "MangasKai (FR)"),
    ("scanvf", "Scan-VF (FR)"),
    ("lelmanga", "Lelmanga (FR)"),
    ("lelscanfr", "LelscanFR (FR)"),
    ("mangascantrad", "Manga-Scantrad (FR)"),
    ("solarisscans", "SolarisScans (FR)"),
    ("blossomscans", "BlossomScans (FR)"),
    ("bigsolo", "BigSolo (FR)"),
    ("poseidonscans", "PoseidonScans (FR)"),
    ("pantheonscan", "Pantheon-Scan (FR)"),
    ("fmteam", "FMTeam (FR)"),
    ("mangacorporation", "Manga-Corporation (FR)"),
    ("furyosociety", "FuryoSociety (FR)"),
    ("scantradunion", "ScantradUnion (FR)"),
    ("astralmanga", "AstralManga (FR)"),
    ("punkrecordz", "PunkRecordz (FR)"),
    ("dassouscan", "DassouScan (FR)"),
    ("yureiscan", "YureiScan (FR)"),
    ("teamscanr", "TeamScanR (FR)"),
    ("lanortrad", "LanorTrad (FR)"),
    ("mangadex", "MangaDex (Multilingual)"),
    ("weebcentral", "WeebCentral (EN)"),
    ("mangakatana", "MangaKatana (EN)"),
    ("mangapill", "MangaPill (EN)"),
    ("flamecomics", "FlameComics (EN)"),
    ("tcbscans", "TCBScans (EN)"),
]

SOURCE_LABELS: dict[str, str] = dict(SOURCE_CHOICES)
SOURCE_LABELS["combined"] = "Combined Multi-Source"

_ARTICLE_PREFIX_RE = re.compile(r"^(?:l|le|la|les|the)\s+")
_RICH_METADATA_PRIORITY = {
    "mangadex": 0,
    "animesama": 1,
    "sushiscan": 2,
    "mangaskai": 3,
    "bigsolo": 4,
    "blossomscans": 5,
    "fmteam": 6,
    "mangacorporation": 7,
    "furyosociety": 8,
    "teamscanr": 9,
    "lelmanga": 10,
    "mangascantrad": 11,
    "scanvf": 12,
    "solarisscans": 13,
    "astralmanga": 14,
    "pantheonscan": 15,
    "poseidonscans": 16,
    "punkrecordz": 17,
    "lelscanfr": 18,
    "scantradunion": 19,
    "dassouscan": 20,
    "yureiscan": 21,
    "lanortrad": 22,
}


def _title_variants(title: str) -> set[str]:
    norm = normalize_title_key(title)
    if not norm:
        return set()
    variants = {norm}
    stripped = _ARTICLE_PREFIX_RE.sub("", norm).strip()
    if stripped and len(stripped) >= 2:
        variants.add(stripped)
    return variants


def _manga_all_title_keys(manga: MangaInfo) -> set[str]:
    keys = _title_variants(manga.title)
    for alt in manga.alt_titles.values():
        keys |= _title_variants(alt)
    return keys


@dataclass
class LoadedSeriesData:
    """Result returned when opening a manga from any source (or combined sources)."""

    manga: MangaInfo
    chapters: list[ChapterInfo]
    covers_by_volume: dict[str, list[VolumeCover]]
    chapter_to_volume: dict[str, str]
    anilist: Optional[AniListMetadata]
    warnings: list[str] = field(default_factory=list)
    active_source_ids: list[str] = field(default_factory=list)


class SourceManager:
    """Coordinates multiple manga sources, cross-source merging, and metadata enrichment."""

    def __init__(
        self,
        mangadex_client: Optional[MangaDexClient] = None,
        anilist_client: Optional[AniListClient] = None,
    ) -> None:
        self.mangadex_client = mangadex_client or MangaDexClient()
        self.anilist_client = anilist_client or AniListClient()
        self._cache_lock = threading.Lock()
        self._search_ttl = 180.0
        self._series_ttl = 300.0
        self._search_cache: dict[tuple[str, str, str, bool, int], tuple[float, tuple[list[MangaInfo], list[str]]]] = {}
        self._series_cache: dict[tuple[str, str, str, bool, bool], tuple[float, LoadedSeriesData]] = {}
        self._searched_all_queries: dict[tuple[str, bool], dict[str, float]] = {}

        self.sources: dict[str, BaseMangaSource] = {
            "animesama": AnimeSamaSource(),
            "sushiscan": SushiScanSource(),
            "mangaskai": MangasKaiSource(),
            "scanvf": ScanVFSource(),
            "lelmanga": LelmangaSource(),
            "lelscanfr": LelscanFRSource(),
            "mangascantrad": MangaScantradSource(),
            "solarisscans": SolarisScansSource(),
            "blossomscans": BlossomScansSource(),
            "bigsolo": BigSoloSource(),
            "poseidonscans": PoseidonScansSource(),
            "pantheonscan": PantheonScanSource(),
            "fmteam": FMTeamSource(),
            "mangacorporation": MangaCorporationSource(),
            "furyosociety": FuryoSocietySource(),
            "scantradunion": ScantradUnionSource(),
            "astralmanga": AstralMangaSource(),
            "punkrecordz": PunkRecordzSource(),
            "dassouscan": DassouScanSource(),
            "yureiscan": YureiScanSource(),
            "teamscanr": TeamScanRSource(),
            "lanortrad": LanorTradSource(),
            "mangadex": MangaDexSource(self.mangadex_client),
            "weebcentral": WeebCentralSource(),
            "mangakatana": MangaKatanaSource(),
            "mangapill": MangaPillSource(),
            "flamecomics": FlameComicsSource(),
            "tcbscans": TCBScansSource(),
        }

    def get_source(self, source_id: str) -> BaseMangaSource:
        if source_id in self.sources:
            return self.sources[source_id]
        return self.sources["mangadex"]

    def compatible_sources(self, language: str) -> list[BaseMangaSource]:
        return [src for src in self.sources.values() if src.supports_language(language)]

    def _run_parallel_search(
        self,
        targets: list[BaseMangaSource],
        query: str,
        language: str,
        allow_suggestive: bool,
        limit_per_source: int,
    ) -> tuple[dict[str, list[MangaInfo]], list[str]]:
        results_by_source: dict[str, list[MangaInfo]] = {}
        warnings: list[str] = []

        with ThreadPoolExecutor(max_workers=max(1, len(targets))) as pool:
            fut_map = {
                pool.submit(
                    src.search,
                    query,
                    language,
                    allow_suggestive,
                    limit_per_source,
                ): src
                for src in targets
            }
            for fut in as_completed(fut_map):
                src = fut_map[fut]
                try:
                    results_by_source[src.source_id] = fut.result()
                except SourceError as exc:
                    warnings.append(f"{src.display_name}: {exc}")
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"{src.display_name}: {exc}")

        return results_by_source, warnings

    @staticmethod
    def _pick_alt_queries(query: str, results_by_source: dict[str, list[MangaInfo]], language: str) -> list[str]:
        q_norm = normalize_title_key(query)
        candidates: list[str] = []
        seen: set[str] = {q_norm} if q_norm else set()

        # Prefer rich entries (MangaDex, Anime-Sama) matching query closely
        all_items = [
            m
            for sid in ("mangadex", "animesama", "mangaskai", "bigsolo", "blossomscans", "fmteam", "lelmanga", "scanvf")
            for m in results_by_source.get(sid, [])[:3]
        ]
        for m in all_items:
            keys = _manga_all_title_keys(m)
            if q_norm and not any(q_norm in k or k in q_norm for k in keys):
                continue
            for raw_title in [m.title, m.alt_titles.get(language, ""), m.alt_titles.get("en", ""), m.alt_titles.get("ja-ro", ""), *m.alt_titles.values()]:
                t = (raw_title or "").strip()
                t_norm = normalize_title_key(t)
                if t and t_norm and t_norm not in seen and t.isascii():
                    seen.add(t_norm)
                    candidates.append(t)
                    if len(candidates) >= 2:
                        return candidates
        return candidates

    @staticmethod
    def _merge_manga_group(group: list[MangaInfo], language: str) -> MangaInfo:
        # Order so richest metadata appears first, preserving cover/description quality
        ordered = sorted(group, key=lambda m: _RICH_METADATA_PRIORITY.get(m.source_id, 50))
        lead = ordered[0]

        merged_alts: dict[str, str] = {}
        merged_descs: dict[str, str] = {}
        authors: list[str] = []
        artists: list[str] = []
        tags: list[str] = []
        avail_langs: list[str] = []
        deduped_sources: list[MangaInfo] = []
        seen_src_keys: set[tuple[str, str]] = set()

        cover_filename: Optional[str] = None
        direct_cover_url: Optional[str] = None
        cover_source_id: Optional[str] = None
        cover_manga_id: Optional[str] = None
        cover_referer: Optional[str] = None
        anilist_id: Optional[int] = None
        year: Optional[int] = None
        status: str = ""
        last_volume: Optional[str] = None

        for idx, item in enumerate(ordered):
            if item.source_id == "combined" and item.merged_sources:
                for sub in item.merged_sources:
                    key = (sub.source_id, sub.id)
                    if key not in seen_src_keys:
                        seen_src_keys.add(key)
                        deduped_sources.append(sub)
            else:
                key = (item.source_id, item.id)
                if key not in seen_src_keys:
                    seen_src_keys.add(key)
                    deduped_sources.append(item)

            if item.title:
                merged_alts.setdefault(f"src_{idx}_{item.source_id}", item.title)
            for k, v in item.alt_titles.items():
                if v and k not in merged_alts:
                    merged_alts[k] = v
            for k, v in item.descriptions.items():
                if v and (k not in merged_descs or len(v) > len(merged_descs[k])):
                    merged_descs[k] = v
            for a in item.authors:
                if a and a not in authors:
                    authors.append(a)
            for a in item.artists:
                if a and a not in artists:
                    artists.append(a)
            for t in item.tags:
                if t and t not in tags:
                    tags.append(t)
            for l_code in item.available_languages:
                if l_code and l_code not in avail_langs:
                    avail_langs.append(l_code)

            if not anilist_id and item.anilist_id:
                anilist_id = item.anilist_id
            if not year and item.year:
                year = item.year
            if not status and item.status:
                status = item.status
            if not last_volume and item.last_volume:
                last_volume = item.last_volume

            if not cover_filename and not direct_cover_url:
                if item.cover_filename:
                    cover_filename = item.cover_filename
                    cover_manga_id = item.cover_manga_id or item.id
                    cover_source_id = item.cover_source_id or item.source_id
                elif item.direct_cover_url:
                    direct_cover_url = item.direct_cover_url
                    cover_source_id = item.cover_source_id or item.source_id
                    cover_referer = item.cover_referer or item.source_url or None

        display_title = lead.preferred_title(language)
        if not display_title:
            display_title = lead.title
        primary_key = normalize_title_key(display_title) or lead.id

        return MangaInfo(
            id=f"combined:{primary_key}",
            title=display_title,
            source_id="combined",
            source_url=lead.source_url,
            alt_titles=merged_alts,
            descriptions=merged_descs,
            authors=authors,
            artists=artists,
            tags=tags,
            status=status,
            year=year,
            content_rating=lead.content_rating,
            cover_filename=cover_filename,
            direct_cover_url=direct_cover_url,
            cover_source_id=cover_source_id or lead.source_id,
            cover_manga_id=cover_manga_id,
            cover_referer=cover_referer,
            available_languages=avail_langs or ([language] if language != "all" else []),
            anilist_id=anilist_id,
            last_volume=last_volume,
            merged_sources=deduped_sources,
        )

    def _merge_search_results(
        self,
        targets: list[BaseMangaSource],
        results_by_source: dict[str, list[MangaInfo]],
        query: str,
        language: str,
    ) -> list[MangaInfo]:
        # Interleave items across sources, prioritizing rich-metadata sources first so alt_titles anchor groups
        ordered_lists = [results_by_source.get(src.source_id, []) for src in targets]
        interleaved: list[MangaInfo] = []
        max_len = max((len(lst) for lst in ordered_lists), default=0)
        for idx in range(max_len):
            for lst in ordered_lists:
                if idx < len(lst):
                    interleaved.append(lst[idx])

        # Process rich metadata items first to populate canonical alt-title equivalence sets,
        # while tracking first-seen rank for final ordering.
        first_seen_order: dict[tuple[str, str], int] = {
            (m.source_id, m.id): i for i, m in enumerate(interleaved)
        }
        processing_order = sorted(
            interleaved,
            key=lambda m: (_RICH_METADATA_PRIORITY.get(m.source_id, 50), first_seen_order[(m.source_id, m.id)]),
        )

        groups: list[list[MangaInfo]] = []
        group_all_keys: list[set[str]] = []
        group_primary_keys: list[set[str]] = []

        for item in processing_order:
            p_keys = _title_variants(item.title)
            all_keys = _manga_all_title_keys(item)
            if not p_keys:
                continue

            matched_idx: Optional[int] = None
            for g_idx in range(len(groups)):
                # Match item's primary title against existing group's titles+alts,
                # or existing group's primary titles against item's titles+alts.
                # This merges translations ("Yofukashi no Uta" <-> "Call of the Night")
                # while keeping spin-offs ("Yofukashi no Uta - Rakuen-hen") distinct!
                if (p_keys & group_all_keys[g_idx]) or (group_primary_keys[g_idx] & all_keys):
                    matched_idx = g_idx
                    break

            if matched_idx is None:
                groups.append([item])
                group_all_keys.append(set(all_keys))
                group_primary_keys.append(set(p_keys))
            else:
                groups[matched_idx].append(item)
                group_all_keys[matched_idx] |= all_keys
                group_primary_keys[matched_idx] |= p_keys

        merged = [self._merge_manga_group(g, language) for g in groups]

        q_variants = _title_variants(query)
        q_tokens = [tok for tok in normalize_title_key(query).split() if tok]

        def _rank_key(m: MangaInfo) -> tuple[int, int, int, int]:
            src_count = len({s.source_id for s in m.merged_sources}) or 1
            if not q_variants:
                min_pos = min((first_seen_order.get((s.source_id, s.id), 999) for s in m.merged_sources), default=999)
                return (0, -src_count, min_pos, 0)

            all_k = _manga_all_title_keys(m)
            p_k = _title_variants(m.title)
            exact = 2 if (q_variants & p_k) else (1 if (q_variants & all_k) else 0)
            q_norm = normalize_title_key(query)
            starts = 1 if any(k.startswith(q_norm) for k in all_k) else 0
            token_hits = sum(1 for tok in q_tokens if any(tok in k for k in all_k))
            min_pos = min((first_seen_order.get((s.source_id, s.id), 999) for s in m.merged_sources), default=999)
            return (-exact, -starts, -token_hits, -src_count + (0 if min_pos < 100 else 1))

        merged.sort(key=_rank_key)
        return merged

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._search_cache.clear()
            self._series_cache.clear()
            self._searched_all_queries.clear()

    def _record_searched_query(self, language: str, allow_suggestive: bool, query: str) -> None:
        qn = normalize_title_key(query)
        if not qn:
            return
        with self._cache_lock:
            bucket = self._searched_all_queries.setdefault((language, allow_suggestive), {})
            bucket[qn] = time.monotonic()

    def _was_query_searched(self, language: str, allow_suggestive: bool, query: str) -> bool:
        qn = normalize_title_key(query)
        if not qn:
            return False
        now = time.monotonic()
        with self._cache_lock:
            ts = self._searched_all_queries.get((language, allow_suggestive), {}).get(qn)
            return ts is not None and (now - ts) < self._search_ttl

    def search(
        self,
        query: str,
        language: str,
        source_id: str = "auto",
        allow_suggestive: bool = True,
        limit_per_source: int = 15,
    ) -> tuple[list[MangaInfo], list[str]]:
        """Search across selected source or combine all language-compatible sources in parallel."""
        norm_q = (query or "").strip().lower()
        cache_key = (norm_q, language, source_id, allow_suggestive, limit_per_source)
        now = time.monotonic()
        with self._cache_lock:
            cached = self._search_cache.get(cache_key)
            if cached and (now - cached[0]) < self._search_ttl:
                res_list, warn_list = cached[1]
                return list(res_list), list(warn_list)

        if source_id != "auto" and source_id in self.sources:
            src = self.sources[source_id]
            results = src.search(
                query=query,
                language=language,
                allow_suggestive=allow_suggestive,
                limit=max(limit_per_source, 25),
            )
            with self._cache_lock:
                self._search_cache[cache_key] = (time.monotonic(), (list(results), []))
            return results, []

        targets = self.compatible_sources(language)
        if not targets:
            targets = [self.sources["mangadex"]]

        results_by_source, warnings = self._run_parallel_search(
            targets=targets,
            query=query,
            language=language,
            allow_suggestive=allow_suggestive,
            limit_per_source=limit_per_source,
        )
        self._record_searched_query(language, allow_suggestive, query)

        # If user searched with a localized/romaji title and some sources missed it, retry them with discovered alt titles
        if (query or "").strip():
            empty_targets = [src for src in targets if not results_by_source.get(src.source_id)]
            if empty_targets:
                alt_queries = self._pick_alt_queries(query, results_by_source, language)
                for alt_q in alt_queries:
                    still_empty = [src for src in empty_targets if not results_by_source.get(src.source_id)]
                    if not still_empty:
                        break
                    retry_res, _ = self._run_parallel_search(
                        targets=still_empty,
                        query=alt_q,
                        language=language,
                        allow_suggestive=allow_suggestive,
                        limit_per_source=limit_per_source,
                    )
                    self._record_searched_query(language, allow_suggestive, alt_q)
                    for sid, items in retry_res.items():
                        if items:
                            results_by_source[sid] = items

        merged = self._merge_search_results(targets, results_by_source, query, language)
        with self._cache_lock:
            self._search_cache[cache_key] = (time.monotonic(), (list(merged), list(warnings)))
        return merged, warnings

    def _discover_missing_sources(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool,
        existing_source_ids: set[str],
        allowed_keys: set[str],
    ) -> list[MangaInfo]:
        """Query compatible sources not yet attached to this unified manga using canonical title variants."""
        missing_sources = [
            src
            for src in self.compatible_sources(language)
            if src.source_id not in existing_source_ids
        ]
        if not missing_sources or not allowed_keys:
            return []

        search_queries: list[str] = []
        seen_q: set[str] = set()
        for raw_q in [
            manga.title,
            manga.alt_titles.get(language, ""),
            manga.alt_titles.get("en", ""),
            manga.alt_titles.get("ja-ro", ""),
        ]:
            q = (raw_q or "").strip()
            qn = normalize_title_key(q)
            if q and qn and qn not in seen_q:
                seen_q.add(qn)
                if self._was_query_searched(language, allow_suggestive, q):
                    continue
                search_queries.append(q)
                if len(search_queries) >= 1:
                    break

        if not search_queries:
            return []

        discovered: dict[str, MangaInfo] = {}
        for q in search_queries:
            remaining = [src for src in missing_sources if src.source_id not in discovered]
            if not remaining:
                break
            batch_res, _ = self._run_parallel_search(
                targets=remaining,
                query=q,
                language=language,
                allow_suggestive=allow_suggestive,
                limit_per_source=10,
            )
            for sid, candidates in batch_res.items():
                for cand in candidates:
                    cand_keys = _title_variants(cand.title)
                    if cand_keys & allowed_keys:
                        discovered[sid] = cand
                        break

        return list(discovered.values())

    def _load_combined_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool,
        use_anilist: bool,
    ) -> LoadedSeriesData:
        seed_entries = list(manga.merged_sources) if manga.merged_sources else []
        seed_by_src: dict[str, MangaInfo] = {m.source_id: m for m in seed_entries}
        md_entry = seed_by_src.get("mangadex")

        with ThreadPoolExecutor(max_workers=3) as pool:
            if md_entry is not None:
                def _md_direct() -> tuple[dict[str, str], dict[str, list[VolumeCover]], Optional[MangaInfo]]:
                    try:
                        mapping = self.mangadex_client.get_aggregate_mapping(md_entry.id)
                    except MangaDexError:
                        mapping = {}
                    try:
                        covers = self.mangadex_client.get_manga_covers(md_entry.id)
                    except MangaDexError:
                        covers = {}
                    return mapping, covers, md_entry

                md_future = pool.submit(_md_direct)
            else:
                md_future = pool.submit(self.mangadex_client.find_volume_mapping_and_covers, manga.title)

            al_future = (
                pool.submit(self.anilist_client.fetch_metadata, manga.anilist_id, manga.title)
                if use_anilist
                else None
            )

            chapter_to_volume, md_covers, md_info = md_future.result()
            al_meta: Optional[AniListMetadata] = al_future.result() if al_future is not None else None

        if al_meta is None and use_anilist and md_info and md_info.anilist_id:
            al_meta = self.anilist_client.fetch_metadata(
                anilist_id=md_info.anilist_id,
                title=md_info.title or manga.title,
            )

        # Build strict canonical title set to discover any missed sources without grabbing spin-offs
        allowed_keys = _manga_all_title_keys(manga)
        if md_info is not None:
            allowed_keys |= _manga_all_title_keys(md_info)
        if al_meta is not None:
            allowed_keys |= _title_variants(al_meta.title_romaji)
            allowed_keys |= _title_variants(al_meta.title_english)

        extra_entries = self._discover_missing_sources(
            manga=manga,
            language=language,
            allow_suggestive=allow_suggestive,
            existing_source_ids=set(seed_by_src.keys()),
            allowed_keys=allowed_keys,
        )
        all_entries = seed_entries + extra_entries
        # Keep only sources that support the requested language (e.g. if language changed)
        lang_entries = [
            entry
            for entry in all_entries
            if self.get_source(entry.source_id).supports_language(language)
        ]

        combined_chapters: list[ChapterInfo] = []
        combined_covers: dict[str, list[VolumeCover]] = dict(md_covers)
        loaded_mangas: list[MangaInfo] = []
        warnings: list[str] = []
        active_source_ids: list[str] = []

        if lang_entries:
            with ThreadPoolExecutor(max_workers=max(1, len(lang_entries))) as pool:
                fut_map = {
                    pool.submit(
                        self.get_source(entry.source_id).load_series,
                        entry,
                        language,
                        allow_suggestive,
                    ): entry
                    for entry in lang_entries
                }
                for fut in as_completed(fut_map):
                    entry = fut_map[fut]
                    src = self.get_source(entry.source_id)
                    try:
                        loaded_m, chs, src_covers = fut.result()
                        loaded_mangas.append(loaded_m)
                        combined_chapters.extend(chs)
                        active_source_ids.append(entry.source_id)
                        for v_key, cov_list in src_covers.items():
                            if v_key not in combined_covers and cov_list:
                                combined_covers[v_key] = cov_list
                    except SourceError as exc:
                        warnings.append(f"{src.display_name}: {exc}")
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"{src.display_name}: {exc}")

        if md_info is not None:
            loaded_mangas.append(md_info)

        merged_manga = (
            self._merge_manga_group(loaded_mangas, language)
            if loaded_mangas
            else manga
        )
        merged_manga.title = manga.preferred_title(language) or merged_manga.title
        if not merged_manga.cover_url and al_meta and al_meta.cover_url:
            merged_manga.direct_cover_url = al_meta.cover_url
            merged_manga.cover_source_id = "mangadex"

        # Preserve priority order for active_source_ids
        active_source_ids = sorted(
            dict.fromkeys(active_source_ids),
            key=lambda sid: _RICH_METADATA_PRIORITY.get(sid, 50),
        )

        return LoadedSeriesData(
            manga=merged_manga,
            chapters=combined_chapters,
            covers_by_volume=combined_covers,
            chapter_to_volume=chapter_to_volume,
            anilist=al_meta,
            warnings=warnings,
            active_source_ids=active_source_ids,
        )

    def load_series_enriched(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
        use_anilist: bool = True,
    ) -> LoadedSeriesData:
        """Load chapters from one or all combined sources and enrich volumes/covers/metadata via MangaDex & AniList."""
        series_key = (manga.source_id, manga.id, language, allow_suggestive, use_anilist)
        now = time.monotonic()
        with self._cache_lock:
            cached = self._series_cache.get(series_key)
            if cached and (now - cached[0]) < self._series_ttl:
                return cached[1]

        if manga.source_id == "combined" or manga.merged_sources:
            loaded = self._load_combined_series(
                manga=manga,
                language=language,
                allow_suggestive=allow_suggestive,
                use_anilist=use_anilist,
            )
            with self._cache_lock:
                self._series_cache[series_key] = (time.monotonic(), loaded)
            return loaded

        src = self.get_source(manga.source_id)

        with ThreadPoolExecutor(max_workers=3) as pool:
            src_future = pool.submit(src.load_series, manga, language, allow_suggestive)
            md_map_future = (
                pool.submit(self.mangadex_client.find_volume_mapping_and_covers, manga.title)
                if manga.source_id != "mangadex"
                else None
            )
            al_future = (
                pool.submit(self.anilist_client.fetch_metadata, manga.anilist_id, manga.title)
                if use_anilist
                else None
            )

            loaded_manga, chapters, covers = src_future.result()

            chapter_to_volume: dict[str, str] = {}
            if md_map_future is not None:
                md_map, md_covers, md_info = md_map_future.result()
                chapter_to_volume = md_map
                if md_covers and not covers:
                    covers = md_covers
                if md_info is not None:
                    if not loaded_manga.anilist_id and md_info.anilist_id:
                        loaded_manga.anilist_id = md_info.anilist_id
                    if not loaded_manga.authors and md_info.authors:
                        loaded_manga.authors = md_info.authors
                    if not loaded_manga.artists and md_info.artists:
                        loaded_manga.artists = md_info.artists
                    if not loaded_manga.year and md_info.year:
                        loaded_manga.year = md_info.year
                    if not loaded_manga.status and md_info.status:
                        loaded_manga.status = md_info.status
                    if not loaded_manga.tags and md_info.tags:
                        loaded_manga.tags = md_info.tags
                    for lang_k, desc_v in md_info.descriptions.items():
                        if lang_k not in loaded_manga.descriptions:
                            loaded_manga.descriptions[lang_k] = desc_v
                    if not loaded_manga.cover_filename and not loaded_manga.direct_cover_url:
                        if md_info.cover_filename:
                            loaded_manga.cover_filename = md_info.cover_filename
                            loaded_manga.cover_manga_id = md_info.id
                            loaded_manga.cover_source_id = "mangadex"
                        elif md_info.direct_cover_url:
                            loaded_manga.direct_cover_url = md_info.direct_cover_url
                            loaded_manga.cover_source_id = md_info.cover_source_id or "mangadex"

            al_meta: Optional[AniListMetadata] = None
            if al_future is not None:
                al_meta = al_future.result()
                if al_meta is None and loaded_manga.anilist_id:
                    al_meta = self.anilist_client.fetch_metadata(
                        anilist_id=loaded_manga.anilist_id,
                        title=loaded_manga.title,
                    )
                if al_meta and al_meta.cover_url and not loaded_manga.cover_url:
                    loaded_manga.direct_cover_url = al_meta.cover_url
                    loaded_manga.cover_source_id = "mangadex"

        loaded = LoadedSeriesData(
            manga=loaded_manga,
            chapters=chapters,
            covers_by_volume=covers,
            chapter_to_volume=chapter_to_volume,
            anilist=al_meta,
            active_source_ids=[loaded_manga.source_id],
        )
        with self._cache_lock:
            self._series_cache[series_key] = (time.monotonic(), loaded)
        return loaded

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        return self.get_source(chapter.source_id).get_chapter_image_urls(chapter, quality=quality)

    def download_bytes(
        self,
        url: str,
        source_id: str = "mangadex",
        referer: Optional[str] = None,
        max_bytes: int = 40 * 1024 * 1024,
    ) -> bytes:
        return self.get_source(source_id).download_bytes(url, referer=referer, max_bytes=max_bytes)
