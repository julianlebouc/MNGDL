"""Async thumbnail loader and CTkImage cache."""

from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

import customtkinter as ctk
from PIL import Image

from ..mangadex_client import MangaDexError
from ..sources.base import SourceError
from ..sources.manager import SourceManager


class ImageCache:
    """Thread-safe remote cover thumbnail cache producing CTkImage objects."""

    def __init__(self, client: Any, max_workers: int = 4) -> None:
        self.client = client
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._lock = threading.Lock()
        self._pil_cache: dict[str, Image.Image] = {}
        self._ctk_cache: dict[tuple[str, tuple[int, int]], ctk.CTkImage] = {}

    def load_async(
        self,
        url: Optional[str],
        size: tuple[int, int],
        widget: ctk.CTkBaseClass,
        callback: Callable[[ctk.CTkImage], None],
        source_id: str = "mangadex",
        referer: Optional[str] = None,
    ) -> None:
        """Fetch an image in background and invoke callback on Tkinter main thread."""
        if not url:
            return

        cache_key = (url, size)
        with self._lock:
            cached = self._ctk_cache.get(cache_key)
        if cached is not None:
            callback(cached)
            return

        is_source_manager = isinstance(self.client, SourceManager)

        def _worker() -> None:
            try:
                with self._lock:
                    pil_img = self._pil_cache.get(url)
                if pil_img is None:
                    if is_source_manager:
                        raw = self.client.download_bytes(
                            url,
                            source_id=source_id,
                            referer=referer,
                            max_bytes=10 * 1024 * 1024,
                        )
                    else:
                        raw = self.client.download_bytes(url, max_bytes=10 * 1024 * 1024)
                    pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
                    with self._lock:
                        self._pil_cache[url] = pil_img

                ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=size)
                with self._lock:
                    self._ctk_cache[cache_key] = ctk_img

                def _apply() -> None:
                    if widget.winfo_exists():
                        callback(ctk_img)

                widget.after(0, _apply)
            except (MangaDexError, SourceError, OSError, ValueError, RuntimeError):
                pass

        self._executor.submit(_worker)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
