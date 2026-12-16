"""Library tab: Local CBZ collection explorer with owned & missing volume detection."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable, Optional

import customtkinter as ctk

from ..anilist_client import AniListClient
from ..library import (
    LocalMangaSeries,
    LocalVolumeFile,
    compute_missing_volumes,
    extract_cbz_cover_image,
    scan_library_folder,
)
from ..mangadex_client import MangaDexClient, MangaDexError
from ..utils import natural_number_key
from .widgets import clear_label_image, reset_scrollable_frame

_BG_SURFACE = ("#ffffff", "#111827")
_BG_CARD = ("#f9fafb", "#0d1322")
_BG_SELECTED = ("#eff6ff", "#172554")
_BORDER_SUBTLE = ("#e5e7eb", "#1f2937")
_BORDER_SELECTED = ("#3b82f6", "#60a5fa")
_TEXT_MUTED = ("#6b7280", "#9ca3af")
_ACCENT = ("#2563eb", "#3b82f6")
_ACCENT_HOVER = ("#1d4ed8", "#2563eb")


class _LocalCoverLoader:
    """Small background cover extractor & cache for local CBZ files."""

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=2)
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, tuple[int, int]], ctk.CTkImage] = {}
        self._widget_generations: weakref.WeakKeyDictionary[Any, int] = weakref.WeakKeyDictionary()

    def _bump_generation_locked(self, widget: Any) -> int:
        gen = self._widget_generations.get(widget, 0) + 1
        self._widget_generations[widget] = gen
        return gen

    def cancel_widget(self, widget: ctk.CTkBaseClass) -> None:
        with self._lock:
            self._bump_generation_locked(widget)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def load_async(
        self,
        cbz_path: Optional[Path],
        size: tuple[int, int],
        widget: ctk.CTkBaseClass,
        callback: Callable[[ctk.CTkImage], None],
    ) -> None:
        with self._lock:
            gen = self._bump_generation_locked(widget)
            if not cbz_path:
                return
            key = (str(cbz_path), size)
            cached = self._cache.get(key)
        if cached is not None:
            callback(cached)
            return

        def _worker() -> None:
            pil_img = extract_cbz_cover_image(cbz_path)
            if pil_img is None:
                return

            def _apply() -> None:
                if not widget.winfo_exists():
                    return
                with self._lock:
                    if self._widget_generations.get(widget) != gen:
                        return
                    img = self._cache.get(key)
                    if img is None:
                        img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=size)
                        if len(self._cache) >= 200:
                            self._cache.pop(next(iter(self._cache)))
                        self._cache[key] = img
                callback(img)

            try:
                widget.after(0, _apply)
            except (RuntimeError, AttributeError, tkinter.TclError):
                pass

        self._executor.submit(_worker)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


class LocalSeriesCard(ctk.CTkFrame):
    """Selectable card representing a local manga folder on disk."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        series: LocalMangaSeries,
        cover_loader: _LocalCoverLoader,
        on_select: Callable[[LocalMangaSeries], None],
        selected: bool = False,
    ) -> None:
        super().__init__(
            master,
            corner_radius=10,
            border_width=2 if selected else 1,
            border_color=_BORDER_SELECTED if selected else _BORDER_SUBTLE,
            fg_color=_BG_SELECTED if selected else _BG_CARD,
        )
        self.series = series
        self.on_select = on_select
        self.grid_columnconfigure(1, weight=1)

        self.cover_label = ctk.CTkLabel(
            self,
            text="CBZ",
            width=54,
            height=78,
            corner_radius=6,
            fg_color=("#e5e7eb", "#1f2937"),
            font=ctk.CTkFont(size=10),
        )
        self.cover_label.grid(row=0, column=0, rowspan=3, padx=(8, 10), pady=8, sticky="n")

        self.title_label = ctk.CTkLabel(
            self,
            text=series.title,
            anchor="w",
            justify="left",
            wraplength=220,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.title_label.grid(row=0, column=1, padx=(0, 8), pady=(8, 2), sticky="ew")

        stats = f"{series.file_count} file{'s' if series.file_count != 1 else ''}  •  {series.total_size_mb:.1f} MB"
        self.stats_label = ctk.CTkLabel(
            self,
            text=stats,
            anchor="w",
            justify="left",
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.stats_label.grid(row=1, column=1, padx=(0, 8), pady=0, sticky="ew")

        badge_text, badge_color = self._format_badge(series)
        self.badge_label = ctk.CTkLabel(
            self,
            text=badge_text,
            anchor="w",
            justify="left",
            text_color=badge_color,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.badge_label.grid(row=2, column=1, padx=(0, 8), pady=(2, 8), sticky="ew")

        for w in (self, self.cover_label, self.title_label, self.stats_label, self.badge_label):
            w.bind("<Button-1>", self._on_click)
            w.configure(cursor="hand2")

        if series.cover_source_cbz:
            cover_loader.load_async(
                series.cover_source_cbz,
                (54, 78),
                self.cover_label,
                lambda img: self.cover_label.configure(image=img, text=""),
            )

    @staticmethod
    def _format_badge(series: LocalMangaSeries) -> tuple[str, tuple[str, str]]:
        missing_n = len(series.missing_volume_numbers)
        owned_n = len(series.owned_volume_numbers)
        if missing_n > 0:
            return f"⚠ {missing_n} missing", ("#b45309", "#fbbf24")
        if series.official_total_volumes and owned_n >= series.official_total_volumes:
            return f"✓ Complete ({owned_n}/{series.official_total_volumes})", ("#15803d", "#4ade80")
        if owned_n > 0:
            return f"✓ {owned_n} volume{'s' if owned_n != 1 else ''}", ("#2563eb", "#60a5fa")
        return f"{series.file_count} archive{'s' if series.file_count != 1 else ''}", _TEXT_MUTED

    def refresh_badge(self) -> None:
        text, color = self._format_badge(self.series)
        self.badge_label.configure(text=text, text_color=color)

    def _on_click(self, _event: object) -> None:
        self.on_select(self.series)

    def set_selected(self, selected: bool) -> None:
        self.configure(
            border_width=2 if selected else 1,
            border_color=_BORDER_SELECTED if selected else _BORDER_SUBTLE,
            fg_color=_BG_SELECTED if selected else _BG_CARD,
        )


class LibraryTab(ctk.CTkFrame):
    """Local CBZ library explorer showing owned volumes, missing volumes, and disk metadata."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        initial_dir: str,
        anilist_client: AniListClient,
        mangadex_client: MangaDexClient,
        on_dir_changed: Callable[[str], None],
        on_search_in_downloader: Callable[[str], None],
    ) -> None:
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.anilist_client = anilist_client
        self.mangadex_client = mangadex_client
        self.on_dir_changed = on_dir_changed
        self.on_search_in_downloader = on_search_in_downloader

        self._cover_loader = _LocalCoverLoader()
        self._all_series: list[LocalMangaSeries] = []
        self._series_cards: list[LocalSeriesCard] = []
        self._selected_series: Optional[LocalMangaSeries] = None
        self._last_filter_text: Optional[str] = None
        self._scan_token = 0
        self._scanned_once = False

        self.grid_columnconfigure(0, weight=0, minsize=345)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_ui(initial_dir)

    def _build_ui(self, initial_dir: str) -> None:
        top = ctk.CTkFrame(
            self,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        top.grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 8), sticky="ew")
        top.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            top,
            text="Library Folder",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=_TEXT_MUTED,
        ).grid(row=0, column=0, padx=(14, 8), pady=10, sticky="w")

        self.folder_entry = ctk.CTkEntry(
            top,
            height=34,
            corner_radius=8,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            font=ctk.CTkFont(size=12),
        )
        self.folder_entry.insert(0, initial_dir)
        self.folder_entry.bind("<Return>", lambda _e: self.scan_library())
        self.folder_entry.grid(row=0, column=1, padx=(0, 8), pady=10, sticky="ew")

        ghost_btn = {
            "fg_color": "transparent",
            "border_width": 1,
            "border_color": _BORDER_SUBTLE,
            "text_color": ("#1f2937", "#e5e7eb"),
            "hover_color": ("#f3f4f6", "#1f2937"),
            "corner_radius": 8,
            "height": 34,
            "font": ctk.CTkFont(size=12),
        }

        ctk.CTkButton(top, text="Browse", width=78, command=self._choose_folder, **ghost_btn).grid(
            row=0, column=2, padx=3, pady=10
        )
        self.scan_btn = ctk.CTkButton(
            top,
            text="Scan",
            width=78,
            height=34,
            corner_radius=8,
            fg_color=_ACCENT,
            hover_color=_ACCENT_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.scan_library,
        )
        self.scan_btn.grid(row=0, column=3, padx=3, pady=10)
        ctk.CTkButton(top, text="Open Folder", width=94, command=self._open_library_folder, **ghost_btn).grid(
            row=0, column=4, padx=(3, 12), pady=10
        )

        self.filter_entry = ctk.CTkEntry(
            top,
            placeholder_text="Filter local series...",
            width=200,
            height=34,
            corner_radius=8,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            font=ctk.CTkFont(size=12),
        )
        self.filter_entry.bind("<KeyRelease>", lambda _e: self._render_series_list(force=False))
        self.filter_entry.grid(row=0, column=5, padx=(0, 14), pady=10)

        # Left Panel: Series List
        left = ctk.CTkFrame(
            self,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        left.grid(row=1, column=0, padx=(14, 8), pady=(0, 12), sticky="nsew")
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        self.list_header_label = ctk.CTkLabel(
            left,
            text="Your Manga",
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.list_header_label.grid(row=0, column=0, padx=14, pady=(12, 6), sticky="w")

        self.series_scroll = ctk.CTkScrollableFrame(left, corner_radius=8, fg_color="transparent")
        self.series_scroll.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self.series_scroll.grid_columnconfigure(0, weight=1)

        # Right Panel: Selected Series Breakdown
        right = ctk.CTkFrame(
            self,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        right.grid(row=1, column=1, padx=(0, 14), pady=(0, 12), sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(2, weight=1)

        self.detail_card = ctk.CTkFrame(
            right,
            corner_radius=10,
            fg_color=_BG_CARD,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        self.detail_card.grid(row=0, column=0, padx=12, pady=(12, 8), sticky="ew")
        self.detail_card.grid_columnconfigure(1, weight=1)

        self.detail_cover_label = ctk.CTkLabel(
            self.detail_card,
            text="CBZ",
            width=96,
            height=136,
            corner_radius=8,
            fg_color=("#e5e7eb", "#1f2937"),
            font=ctk.CTkFont(size=11),
        )
        self.detail_cover_label.grid(row=0, column=0, rowspan=4, padx=12, pady=12, sticky="n")

        self.detail_title_label = ctk.CTkLabel(
            self.detail_card,
            text="Select a series from your library",
            anchor="w",
            justify="left",
            font=ctk.CTkFont(size=17, weight="bold"),
        )
        self.detail_title_label.grid(row=0, column=1, padx=(0, 12), pady=(12, 2), sticky="ew")

        self.detail_meta_label = ctk.CTkLabel(
            self.detail_card,
            text="Enter your manga folder above and click Scan to inspect downloaded & missing volumes.",
            anchor="w",
            justify="left",
            wraplength=640,
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.detail_meta_label.grid(row=1, column=1, padx=(0, 12), pady=2, sticky="ew")

        self.detail_desc_label = ctk.CTkLabel(
            self.detail_card,
            text="",
            anchor="w",
            justify="left",
            wraplength=640,
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        )
        self.detail_desc_label.grid(row=2, column=1, padx=(0, 12), pady=2, sticky="ew")

        btn_row = ctk.CTkFrame(self.detail_card, fg_color="transparent")
        btn_row.grid(row=3, column=1, padx=(0, 12), pady=(6, 12), sticky="w")

        self.check_official_btn = ctk.CTkButton(
            btn_row,
            text="Check Official Total (Online)",
            width=185,
            height=30,
            corner_radius=7,
            fg_color="transparent",
            border_width=1,
            border_color=_BORDER_SUBTLE,
            text_color=("#1f2937", "#e5e7eb"),
            hover_color=("#f3f4f6", "#1f2937"),
            font=ctk.CTkFont(size=12),
            state="disabled",
            command=self._check_official_total,
        )
        self.check_official_btn.pack(side="left", padx=(0, 8))

        self.find_missing_btn = ctk.CTkButton(
            btn_row,
            text="Search in Downloader →",
            width=170,
            height=30,
            corner_radius=7,
            fg_color=_ACCENT,
            hover_color=_ACCENT_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            state="disabled",
            command=self._open_in_downloader,
        )
        self.find_missing_btn.pack(side="left")

        # Missing Volumes Summary Card
        self.missing_frame = ctk.CTkFrame(
            right,
            corner_radius=10,
            fg_color=_BG_CARD,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        self.missing_frame.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
        self.missing_frame.grid_columnconfigure(0, weight=1)

        self.missing_title_label = ctk.CTkLabel(
            self.missing_frame,
            text="Missing Volumes",
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.missing_title_label.grid(row=0, column=0, padx=12, pady=(8, 2), sticky="w")

        self.missing_body_label = ctk.CTkLabel(
            self.missing_frame,
            text="Select a series to check owned and missing volumes.",
            anchor="w",
            justify="left",
            wraplength=680,
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.missing_body_label.grid(row=1, column=0, padx=12, pady=(0, 10), sticky="ew")

        # Owned Volumes Scrollable List
        self.volumes_scroll = ctk.CTkScrollableFrame(right, corner_radius=8, fg_color="transparent")
        self.volumes_scroll.grid(row=2, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self.volumes_scroll.grid_columnconfigure(0, weight=1)

    def ensure_scanned(self) -> None:
        if not self._scanned_once:
            self._scanned_once = True
            self.scan_library()

    def set_folder_if_empty(self, path_str: str) -> None:
        if not self.folder_entry.get().strip():
            self.folder_entry.delete(0, "end")
            self.folder_entry.insert(0, path_str)

    def _choose_folder(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.folder_entry.get().strip() or str(Path.home()))
        if chosen:
            self.folder_entry.delete(0, "end")
            self.folder_entry.insert(0, chosen)
            self.scan_library()

    def _open_library_folder(self) -> None:
        raw = self.folder_entry.get().strip()
        if not raw:
            return
        path = Path(raw)
        if not path.exists():
            messagebox.showwarning("Folder not found", f"This folder does not exist yet:\n{path}")
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("Error", f"Unable to open folder: {exc}")

    def scan_library(self) -> None:
        folder_str = self.folder_entry.get().strip()
        if not folder_str:
            return
        self.on_dir_changed(folder_str)

        self._scan_token += 1
        token = self._scan_token
        self._cover_loader.clear()
        self.list_header_label.configure(text="Scanning local library...")
        self.scan_btn.configure(state="disabled")

        def _worker() -> None:
            series_list = scan_library_folder(Path(folder_str), read_metadata=True)
            try:
                self.after(0, lambda: self._on_scan_complete(token, series_list))
            except (RuntimeError, AttributeError, tkinter.TclError):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_scan_complete(self, token: int, series_list: list[LocalMangaSeries]) -> None:
        if token != self._scan_token:
            return
        self.scan_btn.configure(state="normal")
        self._all_series = series_list
        self._render_series_list(force=True)

        # Re-select matching series or first series
        if self._selected_series:
            match = next(
                (s for s in series_list if s.folder_path == self._selected_series.folder_path and s.title == self._selected_series.title),
                None,
            )
            if match:
                self._select_series(match)
                return
        if series_list:
            self._select_series(series_list[0])
        else:
            self._clear_details()

    def _render_series_list(self, force: bool = True) -> None:
        filt = self.filter_entry.get().strip().lower()
        if not force and filt == self._last_filter_text:
            return
        self._last_filter_text = filt

        for child in self.series_scroll.winfo_children():
            child.destroy()
        self._series_cards.clear()

        visible = [s for s in self._all_series if not filt or filt in s.title.lower()]

        total_files = sum(s.file_count for s in visible)
        self.list_header_label.configure(
            text=f"Your Manga ({len(visible)} series • {total_files} CBZ)"
        )

        if not visible:
            msg = (
                "No .cbz manga found in this folder.\nChoose your download folder above and click Scan."
                if not self._all_series
                else "No local series match your filter."
            )
            ctk.CTkLabel(
                self.series_scroll,
                text=msg,
                wraplength=280,
                text_color=_TEXT_MUTED,
            ).grid(row=0, column=0, padx=12, pady=24)
            reset_scrollable_frame(self.series_scroll, to_top=True)
            return

        selected_key = (self._selected_series.folder_path, self._selected_series.title) if self._selected_series else None
        for idx, ser in enumerate(visible):
            card = LocalSeriesCard(
                self.series_scroll,
                series=ser,
                cover_loader=self._cover_loader,
                on_select=self._select_series,
                selected=((ser.folder_path, ser.title) == selected_key),
            )
            card.grid(row=idx, column=0, padx=4, pady=4, sticky="ew")
            self._series_cards.append(card)

        reset_scrollable_frame(self.series_scroll, to_top=True)

    def _clear_details(self) -> None:
        self._selected_series = None
        self._cover_loader.cancel_widget(self.detail_cover_label)
        clear_label_image(self.detail_cover_label, text="CBZ")
        self.detail_title_label.configure(text="No series selected")
        self.detail_meta_label.configure(text="Download manga or select a folder containing .cbz files.")
        self.detail_desc_label.configure(text="")
        self.check_official_btn.configure(state="disabled", text="Check Official Total (Online)")
        self.find_missing_btn.configure(state="disabled")
        self.missing_title_label.configure(
            text="Missing Volumes",
            text_color=ctk.ThemeManager.theme["CTkLabel"]["text_color"],
        )
        self.missing_body_label.configure(text="No series selected.", text_color=_TEXT_MUTED)
        for child in self.volumes_scroll.winfo_children():
            child.destroy()
        reset_scrollable_frame(self.volumes_scroll, to_top=True)

    def _select_series(self, series: LocalMangaSeries, *, reset_scroll: bool = True, reset_official_btn: bool = True) -> None:
        self._selected_series = series
        for card in self._series_cards:
            card.set_selected(card.series.folder_path == series.folder_path and card.series.title == series.title)

        self.detail_title_label.configure(text=series.title)
        meta_parts: list[str] = [
            f"{series.file_count} CBZ file{'s' if series.file_count != 1 else ''}",
            f"{series.total_size_mb:.1f} MB",
        ]
        if series.writers:
            meta_parts.append(f"Author: {series.writers}")
        if series.language:
            meta_parts.append(f"Lang: {series.language.upper()}")
        if series.official_total_volumes:
            meta_parts.append(f"Official total: {series.official_total_volumes} vols")
        self.detail_meta_label.configure(text="  •  ".join(meta_parts))

        desc = series.summary.strip()
        if len(desc) > 220:
            desc = desc[:217].rstrip() + "..."
        self.detail_desc_label.configure(text=desc or series.genres or "")

        self._cover_loader.cancel_widget(self.detail_cover_label)
        clear_label_image(self.detail_cover_label, text="CBZ")
        if series.cover_source_cbz:
            self._cover_loader.load_async(
                series.cover_source_cbz,
                (96, 136),
                self.detail_cover_label,
                lambda img: self.detail_cover_label.configure(image=img, text=""),
            )

        if reset_official_btn:
            self.check_official_btn.configure(state="normal", text="Check Official Total (Online)")
        self.find_missing_btn.configure(state="normal")
        self._render_missing_and_owned(series, reset_scroll=reset_scroll)

    def _render_missing_and_owned(self, series: LocalMangaSeries, *, reset_scroll: bool = True) -> None:
        owned_str = (
            ", ".join(f"Vol. {n}" for n in series.owned_volume_numbers)
            if series.owned_volume_numbers
            else "None"
        )

        if series.missing_volume_numbers:
            missing_str = ", ".join(f"Vol. {n}" for n in series.missing_volume_numbers[:40])
            if len(series.missing_volume_numbers) > 40:
                missing_str += f" (+{len(series.missing_volume_numbers) - 40} more)"
            self.missing_title_label.configure(
                text=f"Missing Volumes ({len(series.missing_volume_numbers)})",
                text_color=("#b45309", "#fbbf24"),
            )
            self.missing_body_label.configure(
                text=f"Missing: {missing_str}\nOwned: {owned_str}",
                text_color=("#92400e", "#fde68a"),
            )
        else:
            if series.official_total_volumes:
                self.missing_title_label.configure(
                    text=f"Complete Collection ({len(series.owned_volume_numbers)}/{series.official_total_volumes} volumes)",
                    text_color=("#15803d", "#4ade80"),
                )
                self.missing_body_label.configure(
                    text=f"All official volumes present: {owned_str}",
                    text_color=_TEXT_MUTED,
                )
            else:
                self.missing_title_label.configure(
                    text="No Local Gaps Detected",
                    text_color=("#2563eb", "#60a5fa"),
                )
                self.missing_body_label.configure(
                    text=f"Owned: {owned_str}\nTip: Click 'Check Official Total (Online)' to verify newer published volumes.",
                    text_color=_TEXT_MUTED,
                )

        for child in self.volumes_scroll.winfo_children():
            child.destroy()

        for idx, vf in enumerate(series.volumes):
            self._build_volume_row(idx, vf)

        reset_scrollable_frame(self.volumes_scroll, to_top=reset_scroll)

    def _build_volume_row(self, row_idx: int, vf: LocalVolumeFile) -> None:
        row = ctk.CTkFrame(
            self.volumes_scroll,
            corner_radius=8,
            fg_color=_BG_CARD,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        row.grid(row=row_idx, column=0, padx=4, pady=3, sticky="ew")
        row.grid_columnconfigure(1, weight=1)

        badge_color = ("#15803d", "#4ade80") if vf.volume_number is not None else _TEXT_MUTED
        ctk.CTkLabel(
            row,
            text=vf.volume_label,
            width=115,
            anchor="w",
            text_color=badge_color,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(row=0, column=0, padx=(12, 8), pady=8, sticky="w")

        size_mb = vf.size_bytes / (1024 * 1024)
        details = f"{vf.filename}  •  {size_mb:.1f} MB"
        if vf.page_count:
            details += f"  •  {vf.page_count} pages"
        ctk.CTkLabel(
            row,
            text=details,
            anchor="w",
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        ).grid(row=0, column=1, padx=(0, 8), pady=8, sticky="ew")

        ctk.CTkButton(
            row,
            text="Open",
            width=64,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            border_width=1,
            border_color=_BORDER_SUBTLE,
            text_color=("#1f2937", "#e5e7eb"),
            hover_color=("#f3f4f6", "#1f2937"),
            font=ctk.CTkFont(size=11),
            command=lambda p=vf.path: self._open_cbz_file(p),
        ).grid(row=0, column=2, padx=(0, 10), pady=6)

    def _open_cbz_file(self, path: Path) -> None:
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("Error", f"Unable to open file: {exc}")

    def _check_official_total(self) -> None:
        series = self._selected_series
        if not series:
            return
        self.check_official_btn.configure(state="disabled", text="Checking...")

        def _worker() -> None:
            total: Optional[int] = None
            al = self.anilist_client.fetch_metadata(title=series.title)
            if al and al.total_volumes:
                total = al.total_volumes
            if total is None:
                try:
                    cands = self.mangadex_client.search_manga(
                        query=series.title, language="all", allow_suggestive=True, limit=3
                    )
                    for cand in cands:
                        if cand.last_volume:
                            m_key = natural_number_key(cand.last_volume)
                            if m_key[0] == 0 and m_key[1] != float("inf"):
                                total = int(m_key[1])
                                break
                except MangaDexError:
                    pass
            try:
                self.after(0, lambda: self._on_official_total_checked(series, total))
            except (RuntimeError, AttributeError, tkinter.TclError):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_official_total_checked(self, series: LocalMangaSeries, total: Optional[int]) -> None:
        if total and total > 0:
            series.official_total_volumes = total
            series.missing_volume_numbers = compute_missing_volumes(series.owned_volume_numbers, total)
        for card in self._series_cards:
            if card.series is series:
                card.refresh_badge()
        if self._selected_series is series:
            self.check_official_btn.configure(
                state="normal",
                text=f"Official Total: {total}" if total else "Total Unknown",
            )
            self._select_series(series, reset_scroll=False, reset_official_btn=False)

    def _open_in_downloader(self) -> None:
        if self._selected_series:
            self.on_search_in_downloader(self._selected_series.title)

    def shutdown(self) -> None:
        self._cover_loader.shutdown()
