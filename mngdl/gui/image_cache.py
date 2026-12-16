"""Async thumbnail loader, in-flight request coalescer, and CTkImage cache."""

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

_MAX_PIL_CACHE = 250
_MAX_CTK_CACHE = 400


class ImageCache:
    """Thread-safe remote cover thumbnail cache producing CTkImage objects with in-flight coalescing."""

    def __init__(self, client: Any, max_workers: int = 4) -> None:
        self.client = client
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._lock = threading.Lock()
        self._pil_cache: dict[str, Image.Image] = {}
        self._ctk_cache: dict[tuple[str, tuple[int, int]], ctk.CTkImage] = {}
        self._inflight: dict[
            str, list[tuple[tuple[int, int], ctk.CTkBaseClass, Callable[[ctk.CTkImage], None]]]
        ] = {}

    def _deliver(
        self,
        url: str,
        pil_img: Image.Image,
        size: tuple[int, int],
        widget: ctk.CTkBaseClass,
        callback: Callable[[ctk.CTkImage], None],
    ) -> None:
        def _apply() -> None:
            if not widget.winfo_exists():
                return
            cache_key = (url, size)
            with self._lock:
                ctk_img = self._ctk_cache.get(cache_key)
                if ctk_img is None:
                    ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=size)
                    if len(self._ctk_cache) >= _MAX_CTK_CACHE:
                        self._ctk_cache.pop(next(iter(self._ctk_cache)))
                    self._ctk_cache[cache_key] = ctk_img
            callback(ctk_img)

        widget.after(0, _apply)

    def load_async(
        self,
        url: Optional[str],
        size: tuple[int, int],
        widget: ctk.CTkBaseClass,
        callback: Callable[[ctk.CTkImage], None],
        source_id: str = "mangadex",
        referer: Optional[str] = None,
    ) -> None:
        """Fetch an image in background (coalescing duplicate URLs) and invoke callback on main thread."""
        if not url:
            return

        cache_key = (url, size)
        with self._lock:
            cached = self._ctk_cache.get(cache_key)
            if cached is not None:
                callback(cached)
                return

            pil_cached = self._pil_cache.get(url)
            if pil_cached is not None:
                ctk_img = ctk.CTkImage(light_image=pil_cached, dark_image=pil_cached, size=size)
                if len(self._ctk_cache) >= _MAX_CTK_CACHE:
                    self._ctk_cache.pop(next(iter(self._ctk_cache)))
                self._ctk_cache[cache_key] = ctk_img
                callback(ctk_img)
                return

            if url in self._inflight:
                self._inflight[url].append((size, widget, callback))
                return
            self._inflight[url] = [(size, widget, callback)]

        is_source_manager = isinstance(self.client, SourceManager)

        def _worker() -> None:
            pil_img: Optional[Image.Image] = None
            try:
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
                    if len(self._pil_cache) >= _MAX_PIL_CACHE:
                        self._pil_cache.pop(next(iter(self._pil_cache)))
                    self._pil_cache[url] = pil_img
            except (MangaDexError, SourceError, OSError, ValueError, RuntimeError):
                pil_img = None
            finally:
                with self._lock:
                    waiters = self._inflight.pop(url, [])

            if pil_img is not None:
                for w_size, w_widget, w_cb in waiters:
                    try:
                        self._deliver(url, pil_img, w_size, w_widget, w_cb)
                    except (RuntimeError, AttributeError):
                        pass

        self._executor.submit(_worker)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
