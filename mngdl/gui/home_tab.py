"""Home tab: Popular manga discovery with paginated API calls and dynamic scroll loading."""

from __future__ import annotations

import threading
import tkinter
from typing import Callable, Optional

import customtkinter as ctk

from ..mangadex_client import MangaDexClient, MangaDexError
from ..models import MangaInfo
from ..utils import LANGUAGE_LABELS, SUPPORTED_LANGUAGES
from .image_cache import ImageCache
from .widgets import clear_label_image, reset_scrollable_frame

_PAGE_SIZE = 18
_GRID_COLUMNS = 3

_BG_SURFACE = ("#ffffff", "#111827")
_BG_CARD = ("#f9fafb", "#0d1322")
_BORDER_SUBTLE = ("#e5e7eb", "#1f2937")
_BORDER_HOVER = ("#3b82f6", "#60a5fa")
_TEXT_MUTED = ("#6b7280", "#9ca3af")
_ACCENT = ("#2563eb", "#3b82f6")
_ACCENT_HOVER = ("#1d4ed8", "#2563eb")


class PopularMangaCard(ctk.CTkFrame):
    """Compact modern card for popular manga discovery on the Home tab."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        manga: MangaInfo,
        language: str,
        image_cache: ImageCache,
        on_open: Callable[[MangaInfo], None],
    ) -> None:
        super().__init__(
            master,
            corner_radius=12,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            fg_color=_BG_CARD,
        )
        self.manga = manga
        self.on_open = on_open
        self.grid_columnconfigure(1, weight=1)

        self.cover_label = ctk.CTkLabel(
            self,
            text="...",
            width=84,
            height=120,
            corner_radius=8,
            fg_color=("#e5e7eb", "#1f2937"),
            font=ctk.CTkFont(size=11),
        )
        self.cover_label.grid(row=0, column=0, rowspan=4, padx=(10, 12), pady=10, sticky="n")

        title = manga.preferred_title(language)
        self.title_label = ctk.CTkLabel(
            self,
            text=title,
            anchor="w",
            justify="left",
            wraplength=235,
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.title_label.grid(row=0, column=1, padx=(0, 10), pady=(10, 2), sticky="ew")

        meta_parts: list[str] = []
        if manga.authors:
            meta_parts.append(", ".join(manga.authors[:2]))
        if manga.year:
            meta_parts.append(str(manga.year))
        if manga.status:
            meta_parts.append(manga.status.capitalize())
        self.meta_label = ctk.CTkLabel(
            self,
            text=" • ".join(meta_parts) if meta_parts else "MangaDex Popular",
            anchor="w",
            justify="left",
            wraplength=235,
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.meta_label.grid(row=1, column=1, padx=(0, 10), pady=2, sticky="ew")

        tags_str = ", ".join(manga.tags[:3]) if manga.tags else ""
        self.tags_label = ctk.CTkLabel(
            self,
            text=tags_str,
            anchor="w",
            justify="left",
            wraplength=235,
            text_color=("#2563eb", "#60a5fa"),
            font=ctk.CTkFont(size=11),
        )
        self.tags_label.grid(row=2, column=1, padx=(0, 10), pady=2, sticky="ew")

        self.open_hint = ctk.CTkLabel(
            self,
            text="Open in Downloader →",
            anchor="w",
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.open_hint.grid(row=3, column=1, padx=(0, 10), pady=(4, 10), sticky="sw")

        for widget in (self, self.cover_label, self.title_label, self.meta_label, self.tags_label, self.open_hint):
            widget.bind("<Button-1>", self._handle_click)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.configure(cursor="hand2")

        if manga.cover_url:
            image_cache.load_async(
                manga.cover_url,
                (84, 120),
                self.cover_label,
                lambda img: self.cover_label.configure(image=img, text=""),
                source_id="mangadex",
                on_error=lambda: clear_label_image(self.cover_label, text="N/A"),
            )
        else:
            clear_label_image(self.cover_label, text="N/A")

    def _on_enter(self, _event: object) -> None:
        self.configure(border_color=_BORDER_HOVER)

    def _on_leave(self, _event: object) -> None:
        self.configure(border_color=_BORDER_SUBTLE)

    def _handle_click(self, _event: object) -> None:
        self.on_open(self.manga)


class HomeTab(ctk.CTkFrame):
    """Popular manga discovery tab with paginated fetching and infinite-scroll loading."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        mangadex_client: MangaDexClient,
        image_cache: ImageCache,
        initial_language: str,
        initial_allow_suggestive: bool,
        on_open_manga: Callable[[MangaInfo], None],
        on_language_sync: Callable[[str], None],
        on_safe_sync: Callable[[bool], None],
    ) -> None:
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.mangadex_client = mangadex_client
        self.image_cache = image_cache
        self.on_open_manga = on_open_manga
        self.on_language_sync = on_language_sync
        self.on_safe_sync = on_safe_sync

        self._language = initial_language
        self._allow_suggestive = initial_allow_suggestive
        self._items: list[MangaInfo] = []
        self._cards: list[PopularMangaCard] = []
        self._offset = 0
        self._has_more = True
        self._loading = False
        self._fetch_token = 0
        self._loaded_once = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_ui()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(
            self,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        header.grid(row=0, column=0, padx=14, pady=(12, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.grid(row=0, column=0, padx=14, pady=10, sticky="w")

        ctk.CTkLabel(
            title_col,
            text="Popular Manga",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(side="left")

        self.count_label = ctk.CTkLabel(
            title_col,
            text="",
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.count_label.pack(side="left", padx=(10, 0), pady=(2, 0))

        controls = ctk.CTkFrame(header, fg_color="transparent")
        controls.grid(row=0, column=1, padx=14, pady=10, sticky="e")

        ctk.CTkLabel(controls, text="Manga Lang", font=ctk.CTkFont(size=12), text_color=_TEXT_MUTED).pack(
            side="left", padx=(0, 6)
        )
        lang_values = [label for _, label in SUPPORTED_LANGUAGES]
        self.lang_var = ctk.StringVar(value=LANGUAGE_LABELS.get(self._language, SUPPORTED_LANGUAGES[0][1]))
        self.lang_menu = ctk.CTkOptionMenu(
            controls,
            values=lang_values,
            variable=self.lang_var,
            width=142,
            height=32,
            corner_radius=8,
            command=self._on_lang_selected,
        )
        self.lang_menu.pack(side="left", padx=(0, 10))

        self.safe_var = ctk.BooleanVar(value=not self._allow_suggestive)
        self.safe_check = ctk.CTkCheckBox(
            controls,
            text="Safe Mode",
            variable=self.safe_var,
            width=88,
            checkbox_width=18,
            checkbox_height=18,
            font=ctk.CTkFont(size=12),
            command=self._on_safe_toggled,
        )
        self.safe_check.pack(side="left", padx=(0, 10))

        self.refresh_btn = ctk.CTkButton(
            controls,
            text="Refresh",
            width=78,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            border_width=1,
            border_color=_BORDER_SUBTLE,
            text_color=("#1f2937", "#e5e7eb"),
            hover_color=("#f3f4f6", "#1f2937"),
            font=ctk.CTkFont(size=12),
            command=lambda: self.refresh(force=True),
        )
        self.refresh_btn.pack(side="left")

        body = ctk.CTkFrame(
            self,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        body.grid(row=1, column=0, padx=14, pady=(0, 12), sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        self.scroll = ctk.CTkScrollableFrame(body, corner_radius=10, fg_color="transparent")
        self.scroll.grid(row=0, column=0, padx=8, pady=8, sticky="nsew")
        for col in range(_GRID_COLUMNS):
            self.scroll.grid_columnconfigure(col, weight=1, uniform="popular_col")

        # Hook scrollbar updates to detect dynamic scroll-to-bottom cleanly
        orig_set = self.scroll._scrollbar.set

        def _on_yscroll(first: str, last: str) -> None:
            orig_set(first, last)
            try:
                if self._items and float(last) >= 0.88:
                    self._maybe_load_more()
            except (TypeError, ValueError):
                pass

        self.scroll._parent_canvas.configure(yscrollcommand=_on_yscroll)

        footer = ctk.CTkFrame(body, fg_color="transparent")
        footer.grid(row=1, column=0, padx=12, pady=(0, 10), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        self.load_more_btn = ctk.CTkButton(
            footer,
            text="Load More",
            width=150,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            border_width=1,
            border_color=_BORDER_SUBTLE,
            text_color=("#1f2937", "#e5e7eb"),
            hover_color=("#f3f4f6", "#1f2937"),
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._maybe_load_more,
        )
        self.load_more_btn.grid(row=0, column=0)

    def ensure_loaded(self) -> None:
        """Load initial page once when the Home tab is active."""
        if not self._loaded_once:
            self._loaded_once = True
            self.refresh(force=False)

    def set_filters(self, language: str, allow_suggestive: bool) -> None:
        """Sync filters from other tabs without firing duplicate requests if unchanged."""
        changed = (language != self._language) or (allow_suggestive != self._allow_suggestive)
        self._language = language
        self._allow_suggestive = allow_suggestive
        self.lang_var.set(LANGUAGE_LABELS.get(language, SUPPORTED_LANGUAGES[0][1]))
        self.safe_var.set(not allow_suggestive)
        if changed and self._loaded_once:
            self.refresh(force=False)

    def _on_lang_selected(self, label: str) -> None:
        code = next((c for c, lbl in SUPPORTED_LANGUAGES if lbl == label), "en")
        if code != self._language:
            self._language = code
            self.on_language_sync(code)
            self.refresh(force=False)

    def _on_safe_toggled(self) -> None:
        allow = not bool(self.safe_var.get())
        if allow != self._allow_suggestive:
            self._allow_suggestive = allow
            self.on_safe_sync(allow)
            self.refresh(force=False)

    def refresh(self, force: bool = False) -> None:
        if force:
            # Clear popular cache entries for current filter if user explicitly clicked Refresh
            with self.mangadex_client._cache_lock:  # noqa: SLF001
                keys_to_drop = [
                    k for k in self.mangadex_client._popular_cache if k[0] == self._language  # noqa: SLF001
                ]
                for k in keys_to_drop:
                    self.mangadex_client._popular_cache.pop(k, None)  # noqa: SLF001

        self._fetch_token += 1
        self._items.clear()
        self._offset = 0
        self._has_more = True
        self._loading = False

        for child in self.scroll.winfo_children():
            child.destroy()
        self._cards.clear()

        reset_scrollable_frame(self.scroll, to_top=True)

        self._load_next_page()

    def _maybe_load_more(self) -> None:
        if self._loading or not self._has_more:
            return
        self._load_next_page()

    def _load_next_page(self) -> None:
        if self._loading or not self._has_more:
            return
        self._loading = True
        token = self._fetch_token
        offset = self._offset
        lang = self._language
        allow_suggestive = self._allow_suggestive

        self.count_label.configure(
            text=f"Loading ({lang.upper()})..." if offset == 0 else f"{len(self._items)} titles • loading more..."
        )
        self.load_more_btn.configure(state="disabled", text="Loading...")

        def _worker() -> None:
            try:
                items, has_more = self.mangadex_client.get_popular_page(
                    language=lang,
                    allow_suggestive=allow_suggestive,
                    limit=_PAGE_SIZE,
                    offset=offset,
                )
                self.after(0, lambda: self._on_page_loaded(token, lang, offset, items, has_more, None))
            except MangaDexError as exc:
                self.after(0, lambda: self._on_page_loaded(token, lang, offset, [], False, str(exc)))
            except (RuntimeError, AttributeError, tkinter.TclError):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_page_loaded(
        self,
        token: int,
        lang: str,
        offset: int,
        items: list[MangaInfo],
        has_more: bool,
        error: Optional[str],
    ) -> None:
        if token != self._fetch_token:
            return
        self._loading = False

        if error:
            self.count_label.configure(text="Failed to load popular manga")
            self.load_more_btn.configure(state="normal", text="Retry")
            if offset == 0:
                for child in self.scroll.winfo_children():
                    child.destroy()
                ctk.CTkLabel(
                    self.scroll,
                    text=f"Unable to load popular titles: {error}",
                    text_color=("#dc2626", "#f87171"),
                ).grid(row=0, column=0, columnspan=_GRID_COLUMNS, padx=16, pady=28)
                reset_scrollable_frame(self.scroll, to_top=True)
            return

        if offset == 0:
            for child in self.scroll.winfo_children():
                child.destroy()
            self._cards.clear()

        # Deduplicate across pages by manga ID
        existing_ids = {m.id for m in self._items}
        new_items = [m for m in items if m.id not in existing_ids]
        start_idx = len(self._items)
        self._items.extend(new_items)
        self._offset = offset + len(items)
        self._has_more = has_more

        if not self._items:
            self.count_label.configure(text=f"0 titles in {lang.upper()}")
            self.load_more_btn.configure(state="disabled", text="No more results")
            ctk.CTkLabel(
                self.scroll,
                text=f"No popular manga found for {lang.upper()}.",
                text_color=_TEXT_MUTED,
            ).grid(row=0, column=0, columnspan=_GRID_COLUMNS, padx=16, pady=32)
            reset_scrollable_frame(self.scroll, to_top=True)
            return

        for rel_idx, manga in enumerate(new_items):
            abs_idx = start_idx + rel_idx
            r = abs_idx // _GRID_COLUMNS
            c = abs_idx % _GRID_COLUMNS
            card = PopularMangaCard(
                self.scroll,
                manga=manga,
                language=lang,
                image_cache=self.image_cache,
                on_open=self.on_open_manga,
            )
            card.grid(row=r, column=c, padx=6, pady=6, sticky="nsew")
            self._cards.append(card)

        reset_scrollable_frame(self.scroll, to_top=(offset == 0))

        self.count_label.configure(text=f"{len(self._items)} titles in {lang.upper()}")
        if self._has_more:
            self.load_more_btn.configure(state="normal", text="Load More")
        else:
            self.load_more_btn.configure(state="disabled", text="All results loaded")
