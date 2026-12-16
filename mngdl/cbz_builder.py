"""Safe CBZ archive builder with image validation and ComicInfo.xml injection."""

from __future__ import annotations

import os
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional

from .mangadex_client import MangaDexError
from .models import AniListMetadata, ChapterInfo, MangaInfo, VolumeGroup
from .sources.base import SourceError
from .sources.manager import SourceManager
from .utils import (
    build_comic_info_xml,
    detect_image_extension,
    format_volume_filename,
    sanitize_filename,
)


class DownloadCancelled(Exception):
    """Raised when the user cancels an active download."""


ProgressCallback = Callable[[int, int, str], None]


def build_volume_cbz(
    manga: MangaInfo,
    volume: VolumeGroup,
    output_dir: Path,
    language: str,
    client: Any,
    quality: str = "data",
    include_cover: bool = True,
    anilist: Optional[AniListMetadata] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[ProgressCallback] = None,
    max_page_workers: int = 3,
) -> Path:
    """Download all chapters (or native volume bundle) of a VolumeGroup and write a validated CBZ."""
    if not volume.chapters:
        raise SourceError(f"{volume.display_name} has no downloadable chapters.")

    series_title = manga.preferred_title(language)
    series_dir = output_dir / sanitize_filename(series_title)
    series_dir.mkdir(parents=True, exist_ok=True)

    final_path = series_dir / format_volume_filename(series_title, volume.volume_key)
    part_path = final_path.with_suffix(".cbz.part")

    is_source_manager = isinstance(client, SourceManager)

    def _get_chapter_urls(ch: ChapterInfo) -> list[str]:
        if is_source_manager:
            return client.get_chapter_image_urls(ch, quality=quality)
        return client.get_chapter_image_urls(ch.id, quality=quality)

    def _download_bytes(url: str, source_id: str, referer: Optional[str]) -> bytes:
        if is_source_manager:
            return client.download_bytes(url, source_id=source_id, referer=referer)
        return client.download_bytes(url)

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Download cancelled by user.")

    estimated_pages = max(volume.total_pages, len(volume.chapters))
    processed_pages = 0

    def _notify(msg: str) -> None:
        if progress_cb is not None:
            progress_cb(processed_pages, max(estimated_pages, processed_pages, 1), msg)

    try:
        with zipfile.ZipFile(part_path, "w", compression=zipfile.ZIP_STORED) as zf:
            total_written = 0
            chapter_page_num = 0

            # Optional official volume cover as first page (00000_cover.<ext>)
            if include_cover:
                _check_cancel()
                cover_url = volume.cover.url if volume.cover else manga.cover_full_url
                if cover_url:
                    _notify(f"{volume.display_name} — Downloading cover...")
                    try:
                        cov_source = (
                            "mangadex"
                            if (volume.cover and not volume.cover.direct_url)
                            else (manga.cover_source_id or (manga.source_id if manga.source_id != "combined" else "mangadex"))
                        )
                        cov_ref_src = manga.cover_referer or manga.source_url
                        cov_referer = cov_ref_src if cov_source != "mangadex" and cov_ref_src else None
                        cov_bytes = _download_bytes(cover_url, cov_source, cov_referer)
                        cov_ext = detect_image_extension(cov_bytes)
                        if cov_ext:
                            zf.writestr(f"00000_cover{cov_ext}", cov_bytes)
                            total_written += 1
                    except (MangaDexError, SourceError):
                        pass

            total_chapters = len(volume.chapters)
            for ch_idx, chapter in enumerate(volume.chapters, start=1):
                _check_cancel()
                if chapter.is_volume_bundle:
                    ch_label = f"Volume {chapter.volume}"
                else:
                    ch_label = f"Ch. {chapter.chapter or 'One-shot'}"

                _notify(f"{volume.display_name} — {ch_label} ({ch_idx}/{total_chapters})...")

                image_urls = _get_chapter_urls(chapter)
                known_pages = max(chapter.pages, 0)
                if len(image_urls) > known_pages:
                    estimated_pages += len(image_urls) - known_pages

                page_results: dict[int, tuple[bytes, str]] = {}
                with ThreadPoolExecutor(max_workers=max(1, max_page_workers)) as pool:
                    future_to_idx = {
                        pool.submit(_download_bytes, url, chapter.source_id, chapter.referer): idx
                        for idx, url in enumerate(image_urls)
                    }
                    for fut in as_completed(future_to_idx):
                        _check_cancel()
                        idx = future_to_idx[fut]
                        img_bytes = fut.result()
                        ext = detect_image_extension(img_bytes)
                        if not ext:
                            raise SourceError(
                                f"Invalid or corrupted image detected ({ch_label}, page {idx + 1})."
                            )
                        page_results[idx] = (img_bytes, ext)
                        processed_pages += 1
                        _notify(
                            f"{volume.display_name} — {ch_label} ({ch_idx}/{total_chapters}) • Page {idx + 1}/{len(image_urls)}"
                        )

                for idx in range(len(image_urls)):
                    chapter_page_num += 1
                    total_written += 1
                    img_bytes, ext = page_results[idx]
                    zf.writestr(f"{chapter_page_num:05d}{ext}", img_bytes)

            _check_cancel()
            xml_bytes = build_comic_info_xml(
                manga=manga,
                volume=volume,
                language=language,
                page_count=total_written,
                anilist=anilist,
            )
            zf.writestr("ComicInfo.xml", xml_bytes, compress_type=zipfile.ZIP_DEFLATED)

        os.replace(part_path, final_path)
        _notify(f"{volume.display_name} completed ({final_path.name})")
        return final_path

    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise
