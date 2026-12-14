"""MangaDex source adapter."""

from __future__ import annotations

from typing import Optional

from ..mangadex_client import MangaDexClient, MangaDexError
from ..models import ChapterInfo, MangaInfo, VolumeCover
from .base import BaseMangaSource, SourceError


class MangaDexSource(BaseMangaSource):
    """Official MangaDex API v5 source supporting all languages."""

    source_id = "mangadex"
    display_name = "MangaDex"
    supported_languages = ()  # All languages

    def __init__(self, client: Optional[MangaDexClient] = None) -> None:
        self.client = client or MangaDexClient()
        super().__init__(session=self.client.session, timeout=self.client.timeout)

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        try:
            results = self.client.search_manga(
                query=query,
                language=language,
                allow_suggestive=allow_suggestive,
                limit=limit,
            )
            for m in results:
                m.source_id = self.source_id
                m.source_url = f"https://mangadex.org/title/{m.id}"
            return results
        except MangaDexError as exc:
            raise SourceError(str(exc)) from exc

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        try:
            chapters = self.client.get_manga_feed(
                manga_id=manga.id,
                language=language,
                allow_suggestive=allow_suggestive,
            )
            for ch in chapters:
                ch.source_id = self.source_id
            covers = self.client.get_manga_covers(manga.id)
            return manga, chapters, covers
        except MangaDexError as exc:
            raise SourceError(str(exc)) from exc

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        try:
            return self.client.get_chapter_image_urls(chapter.id, quality=quality)
        except MangaDexError as exc:
            raise SourceError(str(exc)) from exc

    def download_bytes(
        self,
        url: str,
        referer: Optional[str] = None,
        max_bytes: int = 40 * 1024 * 1024,
    ) -> bytes:
        try:
            return self.client.download_bytes(url, max_bytes=max_bytes)
        except MangaDexError as exc:
            raise SourceError(str(exc)) from exc
