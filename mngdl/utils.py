"""Utility helpers: filename sanitization, volume grouping, image validation, ComicInfo.xml."""

from __future__ import annotations

from bisect import bisect_left
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Optional

from .models import AniListMetadata, ChapterInfo, MangaInfo, VolumeCover, VolumeGroup

SUPPORTED_LANGUAGES: list[tuple[str, str]] = [
    ("en", "English (en)"),
    ("fr", "Français (fr)"),
    ("es", "Español (es)"),
    ("es-la", "Español LATAM (es-la)"),
    ("de", "Deutsch (de)"),
    ("it", "Italiano (it)"),
    ("pt-br", "Português BR (pt-br)"),
    ("ja", "日本語 (ja)"),
    ("ko", "한국어 (ko)"),
    ("zh", "中文 (zh)"),
    ("pl", "Polski (pl)"),
    ("ru", "Русский (ru)"),
]

LANGUAGE_LABELS: dict[str, str] = dict(SUPPORTED_LANGUAGES)

_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(name: str, max_len: int = 120, fallback: str = "Manga") -> str:
    """Sanitize a string so it is safe as a Windows/POSIX file or directory name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(". ")
    if not cleaned:
        cleaned = fallback
    if cleaned.upper() in _WINDOWS_RESERVED:
        cleaned = f"_{cleaned}"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(". ")
    return cleaned or fallback


def normalize_title_key(title: str) -> str:
    """Normalize a manga title for cross-source deduplication while preserving subtitle distinctions."""
    s = unicodedata.normalize("NFKD", title or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    # Strip trailing/inline format tags like [Scantrad], (VF), [Manga], [FR] without stripping subtitles
    s = re.sub(r"\[(?:scantrad|vf|fr|en|manga|webtoon|manhwa|manhua|scan)\]", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\((?:vf|fr|vostfr|scan)\)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_chapter_number(raw: Optional[str]) -> str:
    """Normalize chapter numbers like '001' -> '1' or '010.50' -> '10.5'."""
    s = (raw or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        if "." in s:
            whole, frac = s.split(".", 1)
            whole_norm = str(int(whole))
            frac_norm = frac.rstrip("0")
            return f"{whole_norm}.{frac_norm}" if frac_norm else whole_norm
        return str(int(s))
    return s


def natural_number_key(val: Optional[str]) -> tuple[int, float, str]:
    """Return a sort key placing numeric volumes/chapters in numerical order and empty last."""
    s = (val or "").strip()
    if not s:
        return (2, float("inf"), "")
    if s.lower().startswith("pack "):
        m_pack = re.search(r"(\d+)", s)
        return (1, float(m_pack.group(1)) if m_pack else float("inf"), s)
    match = re.match(r"^(\d+(?:\.\d+)?)", s)
    if match:
        return (0, float(match.group(1)), s)
    return (0, float("inf") - 1, s)


def format_volume_display(volume_key: str) -> str:
    """Format a volume key into a human-friendly label."""
    key = (volume_key or "").strip()
    if not key:
        return "Uncategorized (No Volume)"
    if key.lower().startswith("pack "):
        return f"Uncategorized — {key}"
    return f"Volume {key}"


def format_volume_filename(manga_title: str, volume_key: str) -> str:
    """Build a safe .cbz filename for a volume."""
    safe_title = sanitize_filename(manga_title)
    key = (volume_key or "").strip()
    if not key:
        return f"{safe_title} - Uncategorized.cbz"
    if key.lower().startswith("pack "):
        safe_pack = sanitize_filename(key, max_len=30, fallback="Pack")
        return f"{safe_title} - {safe_pack}.cbz"
    if re.fullmatch(r"\d+", key):
        padded = key.zfill(2)
        return f"{safe_title} - Volume {padded}.cbz"
    safe_vol = sanitize_filename(key, max_len=30, fallback="X")
    return f"{safe_title} - Volume {safe_vol}.cbz"


def pick_best_cover(covers: list[VolumeCover], preferred_lang: str) -> Optional[VolumeCover]:
    """Select the best cover for a volume based on language priority."""
    if not covers:
        return None
    priority = [preferred_lang, "ja", "en", ""]
    for loc in priority:
        for cov in covers:
            if (cov.locale or "") == loc:
                return cov
    return covers[0]


def group_chapters_by_volume(
    chapters: list[ChapterInfo],
    covers_by_volume: Optional[dict[str, list[VolumeCover]]] = None,
    preferred_lang: str = "en",
    preferred_group: str = "",
    chapter_to_volume: Optional[dict[str, str]] = None,
    chunk_uncategorized: int = 0,
) -> list[VolumeGroup]:
    """Group chapters by volume, map uncategorized chapters when known, deduplicate teams, and attach covers."""
    covers_by_volume = covers_by_volume or {}
    chapter_to_volume = chapter_to_volume or {}

    downloadable = [ch for ch in chapters if ch.is_downloadable]
    external = [ch for ch in chapters if not ch.is_downloadable]

    # Pre-compute native bundle volumes & sorted numeric chapter->volume table for gap interpolation
    native_bundle_vols = {
        normalize_chapter_number(ch.volume)
        for ch in downloadable
        if ch.is_volume_bundle and (ch.volume or "").strip()
    }
    numeric_map_pairs: list[tuple[float, str]] = []
    for raw_ch, raw_vol in chapter_to_volume.items():
        n_ch = normalize_chapter_number(raw_ch)
        n_vol = normalize_chapter_number(raw_vol)
        if re.fullmatch(r"\d+(?:\.\d+)?", n_ch) and re.fullmatch(r"\d+", n_vol):
            numeric_map_pairs.append((float(n_ch), n_vol))
    numeric_map_pairs.sort(key=lambda pair: pair[0])
    mapped_ch_nums = [pair[0] for pair in numeric_map_pairs]

    def _effective_volume(ch: ChapterInfo) -> str:
        vol = (ch.volume or "").strip()
        if vol:
            return normalize_chapter_number(vol)
        norm_ch = normalize_chapter_number(ch.chapter)
        if norm_ch and norm_ch in chapter_to_volume:
            return normalize_chapter_number(chapter_to_volume[norm_ch])
        if norm_ch and numeric_map_pairs and re.fullmatch(r"\d+(?:\.\d+)?", norm_ch):
            c_val = float(norm_ch)
            pos = bisect_left(mapped_ch_nums, c_val)
            if 0 < pos < len(numeric_map_pairs):
                v_low = numeric_map_pairs[pos - 1][1]
                v_high = numeric_map_pairs[pos][1]
                if v_low == v_high:
                    return v_low
                lo_i, hi_i = int(v_low), int(v_high)
                if lo_i <= hi_i and all(str(v) in native_bundle_vols for v in range(lo_i, hi_i + 1)):
                    return v_low
        return ""

    group_freq = Counter(ch.scanlation_group for ch in downloadable if ch.scanlation_group)
    pref_lower = preferred_group.strip().lower()

    bundles_by_vol: dict[str, list[ChapterInfo]] = defaultdict(list)
    by_vol_and_ch: dict[str, dict[str, list[ChapterInfo]]] = defaultdict(lambda: defaultdict(list))

    for ch in downloadable:
        vol_key = _effective_volume(ch)
        if ch.is_volume_bundle and vol_key:
            bundles_by_vol[vol_key].append(ch)
            continue
        ch_key = normalize_chapter_number(ch.chapter) or f"__id_{ch.id}"
        by_vol_and_ch[vol_key][ch_key].append(ch)

    ext_by_vol: dict[str, list[ChapterInfo]] = defaultdict(list)
    for ch in external:
        ext_by_vol[_effective_volume(ch)].append(ch)

    all_vol_keys = set(bundles_by_vol.keys()) | set(by_vol_and_ch.keys()) | set(ext_by_vol.keys())
    sorted_vol_keys = sorted(all_vol_keys, key=natural_number_key)

    result: list[VolumeGroup] = []
    for vol_key in sorted_vol_keys:
        # Prefer native full-volume bundle if the source already provides one for this volume
        if vol_key in bundles_by_vol:
            chosen_bundles = bundles_by_vol[vol_key]
            cover = pick_best_cover(covers_by_volume.get(vol_key, []), preferred_lang)
            result.append(
                VolumeGroup(
                    volume_key=vol_key,
                    display_name=format_volume_display(vol_key),
                    chapters=[chosen_bundles[0]],
                    external_chapters=sorted(ext_by_vol.get(vol_key, []), key=lambda c: natural_number_key(c.chapter)),
                    duplicate_count=max(0, len(chosen_bundles) - 1),
                    cover=cover,
                )
            )
            continue

        chosen_chapters: list[ChapterInfo] = []
        dup_count = 0

        ch_map = by_vol_and_ch.get(vol_key, {})
        for ch_key in sorted(ch_map.keys(), key=natural_number_key):
            candidates = ch_map[ch_key]
            if len(candidates) > 1:
                dup_count += len(candidates) - 1

            def _score(c: ChapterInfo) -> tuple[int, int, int, str]:
                pref_match = 1 if (pref_lower and pref_lower in c.scanlation_group.lower()) else 0
                freq = group_freq.get(c.scanlation_group, 0)
                return (pref_match, freq, c.pages, c.publish_at)

            best = max(candidates, key=_score)
            chosen_chapters.append(best)

        ext_list = sorted(ext_by_vol.get(vol_key, []), key=lambda c: natural_number_key(c.chapter))
        cover = pick_best_cover(covers_by_volume.get(vol_key, []), preferred_lang)

        # Optional chunking of uncategorized chapters (when chunk_uncategorized > 0)
        if vol_key == "" and chunk_uncategorized > 0 and len(chosen_chapters) > chunk_uncategorized:
            for pack_idx in range(0, len(chosen_chapters), chunk_uncategorized):
                pack_num = (pack_idx // chunk_uncategorized) + 1
                pack_chapters = chosen_chapters[pack_idx : pack_idx + chunk_uncategorized]
                pack_key = f"Pack {pack_num:02d}"
                result.append(
                    VolumeGroup(
                        volume_key=pack_key,
                        display_name=format_volume_display(pack_key),
                        chapters=pack_chapters,
                        external_chapters=ext_list if pack_num == 1 else [],
                        duplicate_count=dup_count if pack_num == 1 else 0,
                        cover=None,
                    )
                )
            continue

        result.append(
            VolumeGroup(
                volume_key=vol_key,
                display_name=format_volume_display(vol_key),
                chapters=chosen_chapters,
                external_chapters=ext_list,
                duplicate_count=dup_count,
                cover=cover,
            )
        )

    return result


def detect_image_extension(data: bytes) -> Optional[str]:
    """Validate image magic bytes and return safe file extension or None if invalid."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return None


def _strip_markdown_and_html(text: str) -> str:
    """Clean basic HTML tags and MangaDex markdown links from summaries."""
    if not text:
        return ""
    cleaned = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    return cleaned.strip()


def build_comic_info_xml(
    manga: MangaInfo,
    volume: VolumeGroup,
    language: str,
    page_count: int,
    anilist: Optional[AniListMetadata] = None,
) -> bytes:
    """Build ComicInfo.xml v2.1 bytes compatible with Kavita, Komga, Mihon, and CDisplayEx."""
    root = ET.Element(
        "ComicInfo",
        {
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "xmlns:xsd": "http://www.w3.org/2001/XMLSchema",
        },
    )

    def add(tag: str, value: Optional[object]) -> None:
        if value is None:
            return
        text = str(value).strip()
        if not text:
            return
        el = ET.SubElement(root, tag)
        el.text = text

    series_title = manga.preferred_title(language)
    vol_title = f"{series_title} - {volume.display_name}"

    add("Title", vol_title)
    add("Series", series_title)

    if volume.volume_key and re.fullmatch(r"\d+", volume.volume_key):
        add("Volume", volume.volume_key)
        add("Number", volume.volume_key)
    elif volume.volume_key:
        add("Number", volume.volume_key)

    if anilist and anilist.total_volumes:
        add("Count", anilist.total_volumes)

    summary = manga.descriptions.get(language, "").strip()
    if not summary and anilist and anilist.description:
        summary = anilist.description
    if not summary:
        summary = manga.preferred_description(language)
    add("Summary", _strip_markdown_and_html(summary))

    writers = manga.authors or (anilist.writers if anilist else [])
    artists = manga.artists or (anilist.artists if anilist else [])
    if writers:
        add("Writer", ", ".join(dict.fromkeys(writers)))
    if artists:
        add("Penciller", ", ".join(dict.fromkeys(artists)))

    genres: list[str] = []
    tags: list[str] = list(manga.tags)
    if anilist:
        genres = list(anilist.genres)
        for t in anilist.tags:
            if t not in tags and t not in genres:
                tags.append(t)
    if genres:
        add("Genre", ", ".join(genres))
    if tags:
        add("Tags", ", ".join(tags[:20]))

    year = manga.year or (anilist.year if anilist else None)
    add("Year", year)
    if anilist:
        add("Month", anilist.month)
        add("Day", anilist.day)
        if anilist.average_score is not None:
            add("CommunityRating", f"{anilist.average_score / 20:.1f}")

    iso_lang = language.split("-")[0] if language else "en"
    add("LanguageISO", iso_lang)
    add("PageCount", page_count)
    add("Manga", "YesAndRightToLeft")
    web_url = manga.source_url or f"https://mangadex.org/title/{manga.id}"
    add("Web", web_url)

    chapter_summary = ", ".join(
        (f"Vol.{c.volume}" if c.is_volume_bundle else f"Ch.{c.chapter or 'One-shot'}")
        + f" ({c.scanlation_group})"
        for c in volume.chapters
    )
    used_sources = list(dict.fromkeys(c.source_id for c in volume.chapters if c.source_id))
    source_label = ", ".join(used_sources) if (manga.source_id == "combined" and used_sources) else manga.source_id
    notes = f"Source: {source_label} ({language}). Contents: {chapter_summary}"
    if anilist and anilist.site_url:
        notes += f" | AniList: {anilist.site_url}"
    add("Notes", notes)

    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
