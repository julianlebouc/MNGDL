"""Data models for multi-source manga search, volume grouping, and download tasks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class MangaInfo:
    """Represents a manga series from any supported source."""

    id: str
    title: str
    source_id: str = "mangadex"
    source_url: str = ""
    alt_titles: dict[str, str] = field(default_factory=dict)
    descriptions: dict[str, str] = field(default_factory=dict)
    authors: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    status: str = ""
    year: Optional[int] = None
    content_rating: str = "safe"
    cover_filename: Optional[str] = None
    direct_cover_url: Optional[str] = None
    cover_source_id: Optional[str] = None
    cover_manga_id: Optional[str] = None
    cover_referer: Optional[str] = None
    available_languages: list[str] = field(default_factory=list)
    anilist_id: Optional[int] = None
    last_volume: Optional[str] = None
    merged_sources: list[MangaInfo] = field(default_factory=list)

    @property
    def cover_url(self) -> Optional[str]:
        if self.direct_cover_url:
            return self.direct_cover_url
        if not self.cover_filename:
            return None
        target_id = self.cover_manga_id or self.id
        return f"https://uploads.mangadex.org/covers/{target_id}/{self.cover_filename}.256.jpg"

    @property
    def cover_full_url(self) -> Optional[str]:
        if self.direct_cover_url:
            return self.direct_cover_url
        if not self.cover_filename:
            return None
        target_id = self.cover_manga_id or self.id
        return f"https://uploads.mangadex.org/covers/{target_id}/{self.cover_filename}"

    def preferred_title(self, lang: str) -> str:
        if lang in self.alt_titles and self.alt_titles[lang]:
            return self.alt_titles[lang]
        return self.title

    def preferred_description(self, lang: str) -> str:
        if lang in self.descriptions and self.descriptions[lang]:
            return self.descriptions[lang]
        if "en" in self.descriptions and self.descriptions["en"]:
            return self.descriptions["en"]
        for desc in self.descriptions.values():
            if desc:
                return desc
        return ""


@dataclass
class AniListMetadata:
    """Enriched series metadata fetched from AniList GraphQL API."""

    id: int
    site_url: str = ""
    title_romaji: str = ""
    title_english: str = ""
    title_native: str = ""
    description: str = ""
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    writers: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    year: Optional[int] = None
    month: Optional[int] = None
    day: Optional[int] = None
    total_volumes: Optional[int] = None
    total_chapters: Optional[int] = None
    average_score: Optional[int] = None
    cover_url: Optional[str] = None


@dataclass
class ChapterInfo:
    """Represents a single translated chapter (or native volume bundle) from a source."""

    id: str
    volume: str  # Normalized volume label, or "" if uncategorized
    chapter: str  # Chapter number string, or "" if oneshot / volume bundle
    title: str
    language: str
    pages: int
    source_id: str = "mangadex"
    scanlation_group: str = "Unknown"
    external_url: Optional[str] = None
    publish_at: str = ""
    referer: Optional[str] = None
    is_volume_bundle: bool = False

    @property
    def is_downloadable(self) -> bool:
        return self.pages != 0 and not self.external_url


@dataclass
class VolumeCover:
    """Cover image entry for a specific volume."""

    volume: str
    locale: str
    filename: str
    manga_id: str
    direct_url: Optional[str] = None
    direct_thumb_url: Optional[str] = None

    @property
    def url(self) -> str:
        if self.direct_url:
            return self.direct_url
        return f"https://uploads.mangadex.org/covers/{self.manga_id}/{self.filename}"

    @property
    def thumb_url(self) -> str:
        if self.direct_thumb_url:
            return self.direct_thumb_url
        if self.direct_url:
            return self.direct_url
        return f"https://uploads.mangadex.org/covers/{self.manga_id}/{self.filename}.256.jpg"


@dataclass
class VolumeGroup:
    """A logical volume grouping chapters to be concatenated into one CBZ."""

    volume_key: str  # e.g. "1", "2", or "" for uncategorized chapters
    display_name: str  # e.g. "Volume 1" or "Uncategorized (No Volume)"
    chapters: list[ChapterInfo] = field(default_factory=list)
    external_chapters: list[ChapterInfo] = field(default_factory=list)
    duplicate_count: int = 0
    cover: Optional[VolumeCover] = None
    source_options: dict[str, list[ChapterInfo]] = field(default_factory=dict)
    source_duplicates: dict[str, int] = field(default_factory=dict)
    selected_source: str = "auto"

    @property
    def available_sources(self) -> list[str]:
        return [sid for sid in self.source_options if sid != "auto"]

    @property
    def has_multiple_sources(self) -> bool:
        return len(self.available_sources) > 1

    def select_source(self, source_id: str) -> None:
        if source_id not in self.source_options:
            return
        self.selected_source = source_id
        self.chapters = list(self.source_options[source_id])
        self.duplicate_count = self.source_duplicates.get(source_id, 0)

    @property
    def downloadable_count(self) -> int:
        return len(self.chapters)

    @property
    def total_pages(self) -> int:
        # Unknown page count (-1 on web sources before loading images) counts as 0 in sum
        return sum(max(ch.pages, 0) for ch in self.chapters)

    @property
    def has_estimated_pages(self) -> bool:
        return any(ch.pages > 0 for ch in self.chapters)

    @property
    def chapter_range_label(self) -> str:
        if not self.chapters:
            return "No downloadable chapters"
        if len(self.chapters) == 1 and self.chapters[0].is_volume_bundle:
            return "Full volume (source)"
        nums = [c.chapter or "One-shot" for c in self.chapters]
        if len(nums) == 1:
            return f"Ch. {nums[0]}"
        return f"Ch. {nums[0]} → {nums[-1]}"


@dataclass
class AppSettings:
    """Persistent user preferences."""

    output_dir: str = ""
    library_dir: str = ""
    language: str = "en"
    source_id: str = "auto"
    quality: str = "data"  # "data" or "data-saver"
    include_cover: bool = True
    allow_suggestive: bool = True
    use_anilist: bool = True
    preferred_group: str = ""
    chunk_uncategorized: int = 0  # 0 = single Uncategorized group, or N chapters per pack
    appearance_mode: str = "Dark"
