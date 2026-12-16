"""Main CustomTkinter desktop GUI for MNGDL (Multi-Source Manga Volume Downloader)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional

import customtkinter as ctk

from ..cbz_builder import DownloadCancelled, build_volume_cbz
from ..models import AniListMetadata, AppSettings, ChapterInfo, MangaInfo, VolumeCover, VolumeGroup
from ..settings import load_settings, save_settings
from ..sources import SOURCE_CHOICES, SOURCE_LABELS, LoadedSeriesData, SourceError, SourceManager
from ..utils import (
    LANGUAGE_LABELS,
    SUPPORTED_LANGUAGES,
    format_volume_filename,
    group_chapters_by_volume,
    normalize_title_key,
    sanitize_filename,
)
from .home_tab import HomeTab
from .image_cache import ImageCache
from .library_tab import LibraryTab
from .widgets import MangaResultCard, VolumeCard, clear_label_image, reset_scrollable_frame

_CHUNK_CHOICES: list[tuple[int, str]] = [
    (0, "Unassigned: Group all"),
    (10, "Unassigned: 10 ch./pack"),
    (15, "Unassigned: 15 ch./pack"),
    (20, "Unassigned: 20 ch./pack"),
]

_TAB_DEFINITIONS: list[tuple[str, str]] = [
    ("home", "Home"),
    ("library", "Library"),
    ("downloader", "Downloader"),
]

# Modern neutral palette (Light, Dark)
_BG_CANVAS = ("#f3f4f6", "#090d16")
_BG_SURFACE = ("#ffffff", "#111827")
_BG_HEADER = ("#ffffff", "#0b1120")
_BORDER_SUBTLE = ("#e5e7eb", "#1f2937")
_TEXT_MUTED = ("#6b7280", "#9ca3af")
_ACCENT = ("#2563eb", "#3b82f6")
_ACCENT_HOVER = ("#1d4ed8", "#2563eb")


class MangaDownloaderApp(ctk.CTk):
    """Desktop application for searching manga across multiple sources and downloading volumes as CBZ."""

    def __init__(self) -> None:
        super().__init__()

        self.settings: AppSettings = load_settings()
        ctk.set_appearance_mode(self.settings.appearance_mode or "Dark")
        ctk.set_default_color_theme("blue")

        self.title("MNGDL — Multi-Source Manga Volume Downloader (.cbz)")
        self.geometry("1340x860")
        self.minsize(1100, 700)
        self.configure(fg_color=_BG_CANVAS)

        self.source_manager = SourceManager()
        self.image_cache = ImageCache(self.source_manager)

        # Navigation & lazy-load state
        self._active_tab: str = "home"
        self._tab_buttons: dict[str, ctk.CTkButton] = {}
        self._tab_frames: dict[str, ctk.CTkFrame] = {}
        self._logs_visible: bool = False

        # Current selection state
        self._search_results: list[MangaInfo] = []
        self._result_cards: list[MangaResultCard] = []
        self._selected_manga: Optional[MangaInfo] = None
        self._selected_anilist: Optional[AniListMetadata] = None
        self._raw_chapters: list[ChapterInfo] = []
        self._covers_by_volume: dict[str, list[VolumeCover]] = {}
        self._chapter_to_volume: dict[str, str] = {}
        self._volume_groups: list[VolumeGroup] = []
        self._volume_cards: list[VolumeCard] = []
        self._volume_source_overrides: dict[str, str] = {}

        # Async & deduplication state
        self._search_token = 0
        self._load_token = 0
        self._last_search_key: Optional[tuple[str, str, str, bool]] = None
        self._loaded_series_key: Optional[tuple[str, str, str, bool, bool]] = None
        self._download_thread: Optional[threading.Thread] = None
        self._cancel_event: Optional[threading.Event] = None

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_closing)
        self._switch_tab("home")

    # ------------------------------------------------------------------
    # UI Construction — App Shell & 3 Tabs
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)

        self._build_top_nav()

        self.content_host = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.content_host.grid(row=1, column=0, sticky="nsew")
        self.content_host.grid_columnconfigure(0, weight=1)
        self.content_host.grid_rowconfigure(0, weight=1)

        # Tab 1: Home (Popular Manga Discovery)
        self.home_tab = HomeTab(
            self.content_host,
            mangadex_client=self.source_manager.mangadex_client,
            image_cache=self.image_cache,
            initial_language=self.settings.language,
            initial_allow_suggestive=self.settings.allow_suggestive,
            on_open_manga=self._open_popular_in_downloader,
            on_language_sync=self._sync_lang_from_home,
            on_safe_sync=self._sync_safe_from_home,
        )
        self.home_tab.grid(row=0, column=0, sticky="nsew")
        self._tab_frames["home"] = self.home_tab

        # Tab 2: Library (Local CBZ Explorer)
        self.library_tab = LibraryTab(
            self.content_host,
            initial_dir=self.settings.library_dir or self.settings.output_dir,
            anilist_client=self.source_manager.anilist_client,
            mangadex_client=self.source_manager.mangadex_client,
            on_dir_changed=self._on_library_dir_changed,
            on_search_in_downloader=self._search_from_library,
        )
        self.library_tab.grid(row=0, column=0, sticky="nsew")
        self._tab_frames["library"] = self.library_tab

        # Tab 3: Downloader (Search & Volume Download)
        dl_frame = ctk.CTkFrame(self.content_host, fg_color="transparent", corner_radius=0)
        dl_frame.grid(row=0, column=0, sticky="nsew")
        self._tab_frames["downloader"] = dl_frame
        self._build_downloader_tab(dl_frame)

    def _build_top_nav(self) -> None:
        nav = ctk.CTkFrame(
            self,
            height=54,
            corner_radius=0,
            fg_color=_BG_HEADER,
            border_width=0,
        )
        nav.grid(row=0, column=0, sticky="ew")
        nav.grid_columnconfigure(1, weight=1)

        brand = ctk.CTkFrame(nav, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(18, 12), pady=10, sticky="w")
        ctk.CTkLabel(
            brand,
            text="MNGDL",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=("#1d4ed8", "#60a5fa"),
        ).pack(side="left")
        ctk.CTkLabel(
            brand,
            text="  CBZ Studio",
            font=ctk.CTkFont(size=12),
            text_color=_TEXT_MUTED,
        ).pack(side="left", pady=(2, 0))

        # Segmented pill bar for the 3 tabs
        pill_bar = ctk.CTkFrame(
            nav,
            corner_radius=10,
            fg_color=("#f3f4f6", "#172033"),
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        pill_bar.grid(row=0, column=1, pady=8)

        for idx, (tab_id, label) in enumerate(_TAB_DEFINITIONS):
            btn = ctk.CTkButton(
                pill_bar,
                text=label,
                width=120,
                height=32,
                corner_radius=8,
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda tid=tab_id: self._switch_tab(tid),
            )
            btn.grid(row=0, column=idx, padx=3, pady=3)
            self._tab_buttons[tab_id] = btn

        right_actions = ctk.CTkFrame(nav, fg_color="transparent")
        right_actions.grid(row=0, column=2, padx=(12, 18), pady=10, sticky="e")

        self.theme_btn = ctk.CTkButton(
            right_actions,
            text="☀ / ☾",
            width=54,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            border_width=1,
            border_color=_BORDER_SUBTLE,
            text_color=("#1f2937", "#e5e7eb"),
            hover_color=("#f3f4f6", "#1f2937"),
            command=self._toggle_theme,
        )
        self.theme_btn.pack(side="right")

        ctk.CTkFrame(nav, height=1, corner_radius=0, fg_color=_BORDER_SUBTLE).grid(
            row=1, column=0, columnspan=3, sticky="ew"
        )

    def _switch_tab(self, tab_id: str) -> None:
        if tab_id not in self._tab_frames:
            return
        self._active_tab = tab_id
        self._tab_frames[tab_id].tkraise()

        for tid, btn in self._tab_buttons.items():
            if tid == tab_id:
                btn.configure(
                    fg_color=_ACCENT,
                    hover_color=_ACCENT_HOVER,
                    text_color="#ffffff",
                )
            else:
                btn.configure(
                    fg_color="transparent",
                    hover_color=("#e5e7eb", "#1f2937"),
                    text_color=("#4b5563", "#9ca3af"),
                )

        if tab_id == "home":
            self.after(40, self.home_tab.ensure_loaded)
        elif tab_id == "library":
            self.after(40, self.library_tab.ensure_scanned)

    # ------------------------------------------------------------------
    # Tab 3: Downloader Workspace
    # ------------------------------------------------------------------
    def _build_downloader_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=0, minsize=350)
        parent.grid_columnconfigure(1, weight=1)
        parent.grid_rowconfigure(0, weight=0)
        parent.grid_rowconfigure(1, weight=1)
        parent.grid_rowconfigure(2, weight=0)

        self._build_filter_bar(parent)
        self._build_search_panel(parent)
        self._build_manga_panel(parent)
        self._build_download_bar(parent)

    def _build_filter_bar(self, parent: ctk.CTkFrame) -> None:
        bar = ctk.CTkFrame(
            parent,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        bar.grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 8), sticky="ew")
        bar.grid_columnconfigure(0, weight=1)

        search_box = ctk.CTkFrame(bar, fg_color="transparent")
        search_box.grid(row=0, column=0, padx=(12, 8), pady=10, sticky="ew")
        search_box.grid_columnconfigure(0, weight=1)

        self.search_entry = ctk.CTkEntry(
            search_box,
            placeholder_text="Search manga (e.g., One Piece, Berserk, Chainsaw Man, Kingdom...)",
            height=36,
            corner_radius=8,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            font=ctk.CTkFont(size=13),
        )
        self.search_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self.search_entry.bind("<Return>", lambda _e: self._run_search())

        self.search_btn = ctk.CTkButton(
            search_box,
            text="Search",
            width=92,
            height=36,
            corner_radius=8,
            fg_color=_ACCENT,
            hover_color=_ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._run_search,
        )
        self.search_btn.grid(row=0, column=1)

        controls = ctk.CTkFrame(bar, fg_color="transparent")
        controls.grid(row=0, column=1, padx=(4, 12), pady=10, sticky="e")

        ctk.CTkLabel(controls, text="Source", font=ctk.CTkFont(size=12), text_color=_TEXT_MUTED).pack(
            side="left", padx=(0, 5)
        )
        src_values = [lbl for _, lbl in SOURCE_CHOICES]
        current_src_lbl = SOURCE_LABELS.get(self.settings.source_id, SOURCE_CHOICES[0][1])
        self.source_var = ctk.StringVar(value=current_src_lbl)
        self.source_menu = ctk.CTkOptionMenu(
            controls,
            values=src_values,
            variable=self.source_var,
            width=175,
            height=32,
            corner_radius=8,
            command=self._on_source_changed,
        )
        self.source_menu.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(controls, text="Manga Lang", font=ctk.CTkFont(size=12), text_color=_TEXT_MUTED).pack(
            side="left", padx=(0, 5)
        )
        lang_values = [label for _, label in SUPPORTED_LANGUAGES]
        current_label = LANGUAGE_LABELS.get(self.settings.language, SUPPORTED_LANGUAGES[0][1])
        self.lang_var = ctk.StringVar(value=current_label)
        self.lang_menu = ctk.CTkOptionMenu(
            controls,
            values=lang_values,
            variable=self.lang_var,
            width=142,
            height=32,
            corner_radius=8,
            command=self._on_language_changed,
        )
        self.lang_menu.pack(side="left", padx=(0, 10))

        q_label = "Data Saver" if self.settings.quality == "data-saver" else "Original"
        self.quality_var = ctk.StringVar(value=q_label)
        self.quality_menu = ctk.CTkOptionMenu(
            controls,
            values=["Original", "Data Saver"],
            variable=self.quality_var,
            width=108,
            height=32,
            corner_radius=8,
            command=self._on_quality_changed,
        )
        self.quality_menu.pack(side="left", padx=(0, 10))

        self.safe_var = ctk.BooleanVar(value=not self.settings.allow_suggestive)
        self.safe_switch = ctk.CTkCheckBox(
            controls,
            text="Safe Mode",
            variable=self.safe_var,
            width=88,
            checkbox_width=18,
            checkbox_height=18,
            font=ctk.CTkFont(size=12),
            command=self._on_safe_changed,
        )
        self.safe_switch.pack(side="left")

    def _build_search_panel(self, parent: ctk.CTkFrame) -> None:
        left = ctk.CTkFrame(
            parent,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        left.grid(row=1, column=0, padx=(14, 8), pady=0, sticky="nsew")
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        top_bar = ctk.CTkFrame(left, fg_color="transparent")
        top_bar.grid(row=0, column=0, padx=14, pady=(12, 6), sticky="ew")
        top_bar.grid_columnconfigure(0, weight=1)

        self.search_status_label = ctk.CTkLabel(
            top_bar,
            text="Search Manga",
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.search_status_label.grid(row=0, column=0, sticky="w")

        self.results_scroll = ctk.CTkScrollableFrame(left, corner_radius=8, fg_color="transparent")
        self.results_scroll.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self.results_scroll.grid_columnconfigure(0, weight=1)

        self._show_empty_search_prompt()

    def _build_manga_panel(self, parent: ctk.CTkFrame) -> None:
        right = ctk.CTkFrame(
            parent,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        right.grid(row=1, column=1, padx=(0, 14), pady=0, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(2, weight=1)

        self.detail_card = ctk.CTkFrame(
            right,
            corner_radius=10,
            fg_color=("#f9fafb", "#0d1322"),
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        self.detail_card.grid(row=0, column=0, padx=12, pady=(12, 8), sticky="ew")
        self.detail_card.grid_columnconfigure(1, weight=1)

        self.detail_cover_label = ctk.CTkLabel(
            self.detail_card,
            text="Manga",
            width=96,
            height=136,
            corner_radius=8,
            fg_color=("#e5e7eb", "#1f2937"),
            font=ctk.CTkFont(size=11),
        )
        self.detail_cover_label.grid(row=0, column=0, rowspan=4, padx=12, pady=12, sticky="n")

        self.detail_title_label = ctk.CTkLabel(
            self.detail_card,
            text="Select a manga from the list",
            anchor="w",
            justify="left",
            font=ctk.CTkFont(size=17, weight="bold"),
        )
        self.detail_title_label.grid(row=0, column=1, padx=(0, 12), pady=(12, 2), sticky="ew")

        self.detail_meta_label = ctk.CTkLabel(
            self.detail_card,
            text=f"{len(self.source_manager.sources)} sources ready — select your manga language and search.",
            anchor="w",
            justify="left",
            wraplength=680,
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.detail_meta_label.grid(row=1, column=1, padx=(0, 12), pady=2, sticky="ew")

        self.detail_tags_label = ctk.CTkLabel(
            self.detail_card,
            text="",
            anchor="w",
            justify="left",
            wraplength=680,
            text_color=("#2563eb", "#60a5fa"),
            font=ctk.CTkFont(size=11),
        )
        self.detail_tags_label.grid(row=2, column=1, padx=(0, 12), pady=2, sticky="ew")

        self.detail_desc_box = ctk.CTkTextbox(
            self.detail_card,
            height=58,
            wrap="word",
            fg_color="transparent",
            font=ctk.CTkFont(size=12),
        )
        self.detail_desc_box.grid(row=3, column=1, padx=(0, 12), pady=(2, 10), sticky="ew")
        self.detail_desc_box.configure(state="disabled")

        # Sleek Volume Toolbar with ghost secondary buttons
        toolbar = ctk.CTkFrame(right, fg_color="transparent")
        toolbar.grid(row=1, column=0, padx=12, pady=(2, 6), sticky="ew")
        toolbar.grid_columnconfigure(5, weight=1)

        self.volumes_header_label = ctk.CTkLabel(
            toolbar,
            text="Volumes",
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.volumes_header_label.grid(row=0, column=0, padx=(2, 10), sticky="w")

        ghost_kwargs = {
            "fg_color": "transparent",
            "border_width": 1,
            "border_color": _BORDER_SUBTLE,
            "text_color": ("#1f2937", "#e5e7eb"),
            "hover_color": ("#f3f4f6", "#1f2937"),
            "corner_radius": 7,
            "height": 28,
            "font": ctk.CTkFont(size=12),
        }

        ctk.CTkButton(
            toolbar, text="Select All", width=86, command=self._select_all_volumes, **ghost_kwargs
        ).grid(row=0, column=1, padx=3)
        ctk.CTkButton(
            toolbar, text="Deselect All", width=94, command=self._deselect_all_volumes, **ghost_kwargs
        ).grid(row=0, column=2, padx=3)

        chunk_values = [lbl for _, lbl in _CHUNK_CHOICES]
        curr_chunk_lbl = dict(_CHUNK_CHOICES).get(self.settings.chunk_uncategorized, _CHUNK_CHOICES[0][1])
        self.chunk_var = ctk.StringVar(value=curr_chunk_lbl)
        self.chunk_menu = ctk.CTkOptionMenu(
            toolbar,
            values=chunk_values,
            variable=self.chunk_var,
            width=175,
            height=28,
            corner_radius=7,
            command=self._on_chunk_changed,
        )
        self.chunk_menu.grid(row=0, column=3, padx=(8, 4))

        self.group_entry = ctk.CTkEntry(
            toolbar,
            placeholder_text="Preferred group (optional)",
            width=170,
            height=28,
            corner_radius=7,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            font=ctk.CTkFont(size=12),
        )
        self.group_entry.insert(0, self.settings.preferred_group)
        self.group_entry.bind("<Return>", lambda _e: self._regroup_volumes())
        self.group_entry.grid(row=0, column=4, padx=(6, 4))

        ctk.CTkButton(
            toolbar, text="Apply", width=68, command=self._regroup_volumes, **ghost_kwargs
        ).grid(row=0, column=5, padx=2, sticky="w")

        self.volumes_scroll = ctk.CTkScrollableFrame(right, corner_radius=8, fg_color="transparent")
        self.volumes_scroll.grid(row=2, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self.volumes_scroll.grid_columnconfigure(0, weight=1)

    def _build_download_bar(self, parent: ctk.CTkFrame) -> None:
        bottom = ctk.CTkFrame(
            parent,
            corner_radius=12,
            fg_color=_BG_SURFACE,
            border_width=1,
            border_color=_BORDER_SUBTLE,
        )
        bottom.grid(row=2, column=0, columnspan=2, padx=14, pady=(8, 12), sticky="ew")
        bottom.grid_columnconfigure(0, weight=1)

        folder_row = ctk.CTkFrame(bottom, fg_color="transparent")
        folder_row.grid(row=0, column=0, padx=14, pady=(10, 6), sticky="ew")
        folder_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            folder_row, text="Output", font=ctk.CTkFont(size=12, weight="bold"), text_color=_TEXT_MUTED
        ).grid(row=0, column=0, padx=(0, 8))

        self.output_entry = ctk.CTkEntry(
            folder_row,
            height=30,
            corner_radius=7,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            font=ctk.CTkFont(size=12),
        )
        self.output_entry.insert(0, self.settings.output_dir)
        self.output_entry.grid(row=0, column=1, padx=(0, 6), sticky="ew")

        ghost_btn = {
            "fg_color": "transparent",
            "border_width": 1,
            "border_color": _BORDER_SUBTLE,
            "text_color": ("#1f2937", "#e5e7eb"),
            "hover_color": ("#f3f4f6", "#1f2937"),
            "corner_radius": 7,
            "height": 30,
            "font": ctk.CTkFont(size=12),
        }

        ctk.CTkButton(folder_row, text="Browse", width=78, command=self._choose_folder, **ghost_btn).grid(
            row=0, column=2, padx=3
        )
        ctk.CTkButton(folder_row, text="Open", width=66, command=self._open_output_folder, **ghost_btn).grid(
            row=0, column=3, padx=(3, 12)
        )

        self.cover_var = ctk.BooleanVar(value=self.settings.include_cover)
        ctk.CTkCheckBox(
            folder_row,
            text="Volume Cover",
            variable=self.cover_var,
            checkbox_width=18,
            checkbox_height=18,
            font=ctk.CTkFont(size=12),
            command=self._save_option_prefs,
        ).grid(row=0, column=4, padx=(0, 12))

        self.anilist_var = ctk.BooleanVar(value=self.settings.use_anilist)
        ctk.CTkCheckBox(
            folder_row,
            text="AniList Metadata",
            variable=self.anilist_var,
            checkbox_width=18,
            checkbox_height=18,
            font=ctk.CTkFont(size=12),
            command=self._save_option_prefs,
        ).grid(row=0, column=5)

        action_row = ctk.CTkFrame(bottom, fg_color="transparent")
        action_row.grid(row=1, column=0, padx=14, pady=(2, 10), sticky="ew")
        action_row.grid_columnconfigure(1, weight=1)

        btn_box = ctk.CTkFrame(action_row, fg_color="transparent")
        btn_box.grid(row=0, column=0, padx=(0, 14), sticky="w")

        self.download_btn = ctk.CTkButton(
            btn_box,
            text="Download (0 volumes)",
            width=205,
            height=36,
            corner_radius=8,
            fg_color=_ACCENT,
            hover_color=_ACCENT_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            state="disabled",
            command=self._start_download,
        )
        self.download_btn.pack(side="left", padx=(0, 8))

        self.cancel_btn = ctk.CTkButton(
            btn_box,
            text="Cancel",
            width=82,
            height=36,
            corner_radius=8,
            fg_color=("#dc2626", "#b91c1c"),
            hover_color=("#b91c1c", "#991b1b"),
            state="disabled",
            command=self._cancel_download,
        )
        self.cancel_btn.pack(side="left")

        prog_box = ctk.CTkFrame(action_row, fg_color="transparent")
        prog_box.grid(row=0, column=1, sticky="ew")
        prog_box.grid_columnconfigure(0, weight=1)

        self.progress_label = ctk.CTkLabel(
            prog_box,
            text="Ready. Search for a manga and select volumes to download.",
            anchor="w",
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.progress_label.grid(row=0, column=0, sticky="ew")

        self.progress_bar = ctk.CTkProgressBar(prog_box, height=8, corner_radius=4)
        self.progress_bar.grid(row=1, column=0, pady=(5, 0), sticky="ew")
        self.progress_bar.set(0)

        self.logs_toggle_btn = ctk.CTkButton(
            action_row,
            text="Logs ▾",
            width=74,
            command=self._toggle_logs,
            **ghost_btn,
        )
        self.logs_toggle_btn.grid(row=0, column=2, padx=(12, 0), sticky="e")

        # Collapsible activity log drawer (hidden by default for an uncluttered UI)
        self.log_box = ctk.CTkTextbox(
            bottom,
            height=78,
            corner_radius=8,
            border_width=1,
            border_color=_BORDER_SUBTLE,
            font=ctk.CTkFont(size=11),
        )
        self.log_box.configure(state="disabled")

    def _toggle_logs(self) -> None:
        self._logs_visible = not self._logs_visible
        if self._logs_visible:
            self.log_box.grid(row=2, column=0, padx=14, pady=(0, 10), sticky="ew")
            self.logs_toggle_btn.configure(text="Logs ▴")
        else:
            self.log_box.grid_forget()
            self.logs_toggle_btn.configure(text="Logs ▾")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _current_lang_code(self) -> str:
        label = self.lang_var.get()
        for code, lbl in SUPPORTED_LANGUAGES:
            if lbl == label:
                return code
        return "en"

    def _current_source_id(self) -> str:
        label = self.source_var.get()
        for sid, lbl in SOURCE_CHOICES:
            if lbl == label:
                return sid
        return "auto"

    def _current_chunk_size(self) -> int:
        label = self.chunk_var.get()
        for val, lbl in _CHUNK_CHOICES:
            if lbl == label:
                return val
        return 0

    def _safe_after(self, callback: Callable[[], None]) -> None:
        try:
            self.after(0, callback)
        except (RuntimeError, AttributeError, tkinter.TclError):
            pass

    def _log(self, message: str) -> None:
        def _append() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", message + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self._safe_after(_append)

    def _save_option_prefs(self) -> None:
        self.settings.include_cover = bool(self.cover_var.get())
        self.settings.use_anilist = bool(self.anilist_var.get())
        self.settings.output_dir = self.output_entry.get().strip() or self.settings.output_dir
        self.settings.preferred_group = self.group_entry.get().strip()
        self.settings.chunk_uncategorized = self._current_chunk_size()
        save_settings(self.settings)

    def _on_source_changed(self, _label: str) -> None:
        self.settings.source_id = self._current_source_id()
        save_settings(self.settings)
        self._clear_manga_selection()
        if self.search_entry.get().strip():
            self._run_search()

    def _on_language_changed(self, _label: str) -> None:
        lang = self._current_lang_code()
        self.settings.language = lang
        save_settings(self.settings)
        self.home_tab.set_filters(lang, self.settings.allow_suggestive)
        self._refresh_for_language_change(lang)

    def _on_quality_changed(self, label: str) -> None:
        self.settings.quality = "data-saver" if "saver" in label.lower() else "data"
        save_settings(self.settings)

    def _on_safe_changed(self) -> None:
        allow = not bool(self.safe_var.get())
        self.settings.allow_suggestive = allow
        save_settings(self.settings)
        self.home_tab.set_filters(self.settings.language, allow)
        self._refresh_for_safe_change(allow)

    def _sync_lang_from_home(self, lang_code: str) -> None:
        self.settings.language = lang_code
        save_settings(self.settings)
        self.lang_var.set(LANGUAGE_LABELS.get(lang_code, SUPPORTED_LANGUAGES[0][1]))
        self._refresh_for_language_change(lang_code)

    def _sync_safe_from_home(self, allow_suggestive: bool) -> None:
        self.settings.allow_suggestive = allow_suggestive
        save_settings(self.settings)
        self.safe_var.set(not allow_suggestive)
        self._refresh_for_safe_change(allow_suggestive)

    def _refresh_for_language_change(self, lang: str) -> None:
        prev_manga = self._selected_manga
        if self.search_entry.get().strip():
            self._run_search(clear_selection=False)
        if prev_manga is not None:
            if prev_manga.source_id in ("mangadex", "combined") or self.source_manager.get_source(
                prev_manga.source_id
            ).supports_language(lang):
                self._select_manga(prev_manga, force=True)
            else:
                self._clear_manga_selection()

    def _refresh_for_safe_change(self, allow_suggestive: bool) -> None:
        prev_manga = self._selected_manga
        if self.search_entry.get().strip():
            self._run_search(clear_selection=False)
        if prev_manga is not None:
            if not allow_suggestive and prev_manga.content_rating != "safe":
                self._clear_manga_selection()
            else:
                self._select_manga(prev_manga, force=True)

    def _on_library_dir_changed(self, path_str: str) -> None:
        self.settings.library_dir = path_str
        save_settings(self.settings)

    def _open_popular_in_downloader(self, manga: MangaInfo) -> None:
        lang = self._current_lang_code()
        title = manga.preferred_title(lang)
        self._switch_tab("downloader")

        self._search_token += 1
        self._last_search_key = None
        self.search_btn.configure(state="normal")

        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, title)

        # Wrap in combined MangaInfo when in auto mode so all compatible sources are aggregated
        target = manga
        if self._current_source_id() == "auto" and manga.source_id != "combined":
            key = normalize_title_key(title) or manga.id
            target = MangaInfo(
                id=f"combined:{key}",
                title=title,
                source_id="combined",
                source_url=manga.source_url,
                alt_titles=dict(manga.alt_titles),
                descriptions=dict(manga.descriptions),
                authors=list(manga.authors),
                artists=list(manga.artists),
                tags=list(manga.tags),
                status=manga.status,
                year=manga.year,
                content_rating=manga.content_rating,
                cover_filename=manga.cover_filename,
                direct_cover_url=manga.direct_cover_url,
                cover_source_id="mangadex",
                cover_manga_id=manga.cover_manga_id or manga.id,
                cover_referer=manga.cover_referer,
                available_languages=list(manga.available_languages),
                anilist_id=manga.anilist_id,
                last_volume=manga.last_volume,
                merged_sources=[manga],
            )

        self._on_search_complete(self._search_token, title, lang, [target], [], None)
        self._select_manga(target, force=True)

    def _search_from_library(self, title: str) -> None:
        self._switch_tab("downloader")
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, title)
        self._clear_manga_selection()
        self._run_search(force=True)

    def _on_chunk_changed(self, _label: str) -> None:
        self.settings.chunk_uncategorized = self._current_chunk_size()
        save_settings(self.settings)
        self._regroup_volumes()

    def _toggle_theme(self) -> None:
        new_mode = "Light" if ctk.get_appearance_mode() == "Dark" else "Dark"
        ctk.set_appearance_mode(new_mode)
        self.settings.appearance_mode = new_mode
        save_settings(self.settings)

    def _choose_folder(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.output_entry.get() or str(Path.home()))
        if chosen:
            self.output_entry.delete(0, "end")
            self.output_entry.insert(0, chosen)
            self._save_option_prefs()
            self._render_volume_cards(reset_scroll=False)

    def _open_output_folder(self) -> None:
        path = Path(self.output_entry.get().strip() or self.settings.output_dir)
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("Error", f"Unable to open folder: {exc}")

    # ------------------------------------------------------------------
    # Search (Downloader Tab — strictly on-demand, no auto Popular flood)
    # ------------------------------------------------------------------
    def _show_empty_search_prompt(self) -> None:
        for child in self.results_scroll.winfo_children():
            child.destroy()
        self._result_cards.clear()
        self._search_results = []
        self._last_search_key = None
        self.search_status_label.configure(text="Search Manga")
        ctk.CTkLabel(
            self.results_scroll,
            text="Type a manga title above to search across sources.\n\nBrowse popular titles on the Home tab.",
            wraplength=280,
            text_color=_TEXT_MUTED,
        ).grid(row=0, column=0, padx=12, pady=28)
        reset_scrollable_frame(self.results_scroll, to_top=True)

    def _clear_manga_selection(self) -> None:
        self._load_token += 1
        self.image_cache.cancel_widget(self.detail_cover_label)
        self._selected_manga = None
        self._selected_anilist = None
        self._loaded_series_key = None
        self._raw_chapters = []
        self._covers_by_volume = {}
        self._chapter_to_volume = {}
        self._volume_groups = []
        self._volume_source_overrides = {}

        for card in self._result_cards:
            card.set_selected(False)

        clear_label_image(self.detail_cover_label, text="Manga")
        self.detail_title_label.configure(text="Select a manga from the list")
        self.detail_meta_label.configure(
            text=f"{len(self.source_manager.sources)} sources ready — select your manga language and search."
        )
        self.detail_tags_label.configure(text="")
        self.detail_desc_box.configure(state="normal")
        self.detail_desc_box.delete("1.0", "end")
        self.detail_desc_box.yview_moveto(0.0)
        self.detail_desc_box.configure(state="disabled")

        for child in self.volumes_scroll.winfo_children():
            child.destroy()
        self._volume_cards.clear()
        self.volumes_header_label.configure(text="Volumes")
        reset_scrollable_frame(self.volumes_scroll, to_top=True)
        self._update_download_button()

    def _run_search(self, force: bool = False, clear_selection: bool = True) -> None:
        query = self.search_entry.get().strip()
        if not query:
            self._search_token += 1
            self.search_btn.configure(state="normal")
            if clear_selection:
                self._clear_manga_selection()
            self._show_empty_search_prompt()
            return

        lang = self._current_lang_code()
        source_id = self._current_source_id()
        allow_suggestive = not bool(self.safe_var.get())

        search_key = (query.lower(), lang, source_id, allow_suggestive)
        if not force and search_key == self._last_search_key and self._search_results:
            return

        query_or_source_changed = (
            self._last_search_key is None
            or self._last_search_key[0] != query.lower()
            or self._last_search_key[2] != source_id
        )
        if clear_selection and (force or query_or_source_changed):
            self._clear_manga_selection()

        self._last_search_key = search_key

        self._search_token += 1
        token = self._search_token

        for child in self.results_scroll.winfo_children():
            child.destroy()
        self._result_cards.clear()
        self._search_results = []
        ctk.CTkLabel(
            self.results_scroll,
            text="Searching across sources...",
            text_color=_TEXT_MUTED,
        ).grid(row=0, column=0, padx=12, pady=28)
        reset_scrollable_frame(self.results_scroll, to_top=True)

        self.search_status_label.configure(text="Searching across sources...")
        self.search_btn.configure(state="disabled")

        def _worker() -> None:
            try:
                results, warnings = self.source_manager.search(
                    query=query,
                    language=lang,
                    source_id=source_id,
                    allow_suggestive=allow_suggestive,
                    limit_per_source=15,
                )
                self._safe_after(lambda: self._on_search_complete(token, query, lang, results, warnings, None))
            except SourceError as exc:
                self._safe_after(lambda: self._on_search_complete(token, query, lang, [], [], str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_search_complete(
        self,
        token: int,
        query: str,
        lang: str,
        results: list[MangaInfo],
        warnings: list[str],
        error: Optional[str],
    ) -> None:
        if token != self._search_token:
            return
        self.search_btn.configure(state="normal")

        for child in self.results_scroll.winfo_children():
            child.destroy()
        self._result_cards.clear()

        for w in warnings:
            self._log(f"⚠ {w}")

        if error:
            self._search_results = []
            self._last_search_key = None
            self.search_status_label.configure(text="Search Error")
            ctk.CTkLabel(
                self.results_scroll,
                text=f"Error: {error}",
                wraplength=290,
                text_color=("#dc2626", "#f87171"),
            ).grid(row=0, column=0, padx=10, pady=20)
            reset_scrollable_frame(self.results_scroll, to_top=True)
            return

        self._search_results = results
        self.search_status_label.configure(text=f"Results ({len(results)})")

        if not results:
            ctk.CTkLabel(
                self.results_scroll,
                text="No manga found.\nTry another source, switch manga language, or search a different title.",
                wraplength=290,
                text_color=_TEXT_MUTED,
            ).grid(row=0, column=0, padx=10, pady=24)
            reset_scrollable_frame(self.results_scroll, to_top=True)
            return

        selected_key = (self._selected_manga.source_id, self._selected_manga.id) if self._selected_manga else None
        for idx, manga in enumerate(results):
            card = MangaResultCard(
                self.results_scroll,
                manga=manga,
                language=lang,
                image_cache=self.image_cache,
                on_select=self._select_manga,
                selected=((manga.source_id, manga.id) == selected_key),
            )
            card.grid(row=idx, column=0, padx=4, pady=4, sticky="ew")
            self._result_cards.append(card)

        reset_scrollable_frame(self.results_scroll, to_top=True)

    # ------------------------------------------------------------------
    # Manga Selection & Volume Loading
    # ------------------------------------------------------------------
    def _load_detail_cover(self, manga: MangaInfo) -> None:
        self.image_cache.cancel_widget(self.detail_cover_label)
        if manga.cover_url:
            clear_label_image(self.detail_cover_label, text="...")
            self.image_cache.load_async(
                manga.cover_url,
                (96, 136),
                self.detail_cover_label,
                lambda img: self.detail_cover_label.configure(image=img, text=""),
                source_id=manga.cover_source_id or (manga.source_id if manga.source_id != "combined" else "mangadex"),
                referer=manga.cover_referer or manga.source_url or None,
                on_error=lambda: clear_label_image(self.detail_cover_label, text="N/A"),
            )
        else:
            clear_label_image(self.detail_cover_label, text="N/A")

    def _select_manga(self, manga: MangaInfo, force: bool = False) -> None:
        lang = self._current_lang_code()
        allow_suggestive = not bool(self.safe_var.get())
        use_anilist = bool(self.anilist_var.get())
        series_key = (manga.source_id, manga.id, lang, allow_suggestive, use_anilist)

        if not force and series_key == self._loaded_series_key and self._raw_chapters:
            return

        if self._selected_manga is None or (self._selected_manga.source_id, self._selected_manga.id) != (
            manga.source_id,
            manga.id,
        ):
            self._volume_source_overrides = {}
        self._selected_manga = manga
        self._selected_anilist = None
        self._loaded_series_key = series_key
        self._raw_chapters = []
        self._covers_by_volume = {}
        self._chapter_to_volume = {}
        self._volume_groups = []
        self._volume_source_overrides = {}

        for card in self._result_cards:
            card.set_selected(card.manga.source_id == manga.source_id and card.manga.id == manga.id)

        self._load_token += 1
        token = self._load_token
        initial_cover_url = manga.cover_url

        title = manga.preferred_title(lang)
        if manga.source_id == "combined" and manga.merged_sources:
            src_count = len({s.source_id for s in manga.merged_sources})
            src_name = f"Combined ({src_count} sources)"
        else:
            src_name = SOURCE_LABELS.get(manga.source_id, manga.source_id)
        self.detail_title_label.configure(text=f"{title}  [{src_name}]")
        self.detail_meta_label.configure(text="Loading sources, volume mapping, and metadata...")
        self.detail_tags_label.configure(text="")
        self._set_description("Loading metadata...")
        self._load_detail_cover(manga)

        for child in self.volumes_scroll.winfo_children():
            child.destroy()
        self._volume_cards.clear()
        self.volumes_header_label.configure(text="Volumes (loading...)")
        ctk.CTkLabel(
            self.volumes_scroll,
            text="Loading chapters & volumes...",
            text_color=_TEXT_MUTED,
            font=ctk.CTkFont(size=13),
        ).grid(row=0, column=0, padx=16, pady=32)
        reset_scrollable_frame(self.volumes_scroll, to_top=True)
        self._update_download_button()

        def _worker() -> None:
            try:
                loaded = self.source_manager.load_series_enriched(
                    manga=manga,
                    language=lang,
                    allow_suggestive=allow_suggestive,
                    use_anilist=use_anilist,
                )
                self._safe_after(lambda: self._on_manga_loaded(token, lang, initial_cover_url, loaded, None))
            except SourceError as exc:
                self._safe_after(lambda: self._on_manga_loaded(token, lang, initial_cover_url, None, str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

    def _set_description(self, text: str) -> None:
        self.detail_desc_box.configure(state="normal")
        self.detail_desc_box.delete("1.0", "end")
        self.detail_desc_box.insert("1.0", text or "No description available.")
        self.detail_desc_box.yview_moveto(0.0)
        self.detail_desc_box.configure(state="disabled")

    def _on_manga_loaded(
        self,
        token: int,
        lang: str,
        initial_cover_url: Optional[str],
        loaded: Optional[LoadedSeriesData],
        error: Optional[str],
    ) -> None:
        if token != self._load_token:
            return

        if error or loaded is None:
            self._loaded_series_key = None
            self.detail_meta_label.configure(text=f"Error: {error}")
            self._set_description(f"Failed to load series: {error}")
            self.volumes_header_label.configure(text="Volumes (error)")
            for child in self.volumes_scroll.winfo_children():
                child.destroy()
            self._volume_cards.clear()
            ctk.CTkLabel(
                self.volumes_scroll,
                text=f"Failed to load volumes: {error}",
                text_color=("#dc2626", "#f87171"),
                wraplength=560,
            ).grid(row=0, column=0, padx=16, pady=32)
            reset_scrollable_frame(self.volumes_scroll, to_top=True)
            return

        for w in loaded.warnings:
            self._log(f"⚠ {w}")

        manga = loaded.manga
        al_meta = loaded.anilist
        if self._selected_manga is None or (self._selected_manga.source_id, self._selected_manga.id) != (
            manga.source_id,
            manga.id,
        ):
            self._volume_source_overrides = {}
        self._selected_manga = manga
        self._selected_anilist = al_meta
        self._raw_chapters = loaded.chapters
        self._covers_by_volume = loaded.covers_by_volume
        self._chapter_to_volume = loaded.chapter_to_volume

        if manga.cover_url and manga.cover_url != initial_cover_url:
            self._load_detail_cover(manga)

        active_sids = loaded.active_source_ids or [manga.source_id]
        src_names = [SOURCE_LABELS.get(sid, sid) for sid in active_sids]
        title = manga.preferred_title(lang)
        if len(src_names) > 1:
            self.detail_title_label.configure(text=f"{title}  [{len(src_names)} combined sources]")
            meta_bits = [f"Sources ({len(src_names)}): {', '.join(src_names)}"]
        else:
            self.detail_title_label.configure(text=f"{title}  [{src_names[0]}]")
            meta_bits = [f"Source: {src_names[0]}"]
        authors = manga.authors or (al_meta.writers if al_meta else [])
        if authors:
            author_lbl = "Authors" if len(authors[:3]) > 1 else "Author"
            meta_bits.append(f"{author_lbl}: " + ", ".join(authors[:3]))
        if manga.year or (al_meta and al_meta.year):
            meta_bits.append(f"Year: {manga.year or al_meta.year}")
        if manga.status:
            meta_bits.append(f"Status: {manga.status.capitalize()}")
        if loaded.chapter_to_volume:
            meta_bits.append("Volumes mapped via MangaDex ✓")
        if al_meta:
            al_parts = ["AniList ✓"]
            if al_meta.total_volumes:
                al_parts.append(f"{al_meta.total_volumes} official volumes")
            if al_meta.average_score:
                al_parts.append(f"Score {al_meta.average_score}/100")
            meta_bits.append(" • ".join(al_parts))
        self.detail_meta_label.configure(text="  |  ".join(meta_bits))

        genres_tags = (al_meta.genres if al_meta else []) + [
            t for t in manga.tags if not al_meta or t not in al_meta.genres
        ]
        self.detail_tags_label.configure(text="Genres / Tags: " + ", ".join(genres_tags[:10]) if genres_tags else "")

        desc = manga.descriptions.get(lang) or (al_meta.description if al_meta else "") or manga.preferred_description(lang)
        self._set_description(desc)

        self._regroup_volumes()

    def _regroup_volumes(self) -> None:
        if not self._selected_manga:
            return
        lang = self._current_lang_code()
        pref_group = self.group_entry.get().strip()
        chunk_size = self._current_chunk_size()
        self.settings.preferred_group = pref_group
        self.settings.chunk_uncategorized = chunk_size
        save_settings(self.settings)

        self._volume_groups = group_chapters_by_volume(
            chapters=self._raw_chapters,
            covers_by_volume=self._covers_by_volume,
            preferred_lang=lang,
            preferred_group=pref_group,
            chapter_to_volume=self._chapter_to_volume,
            chunk_uncategorized=chunk_size,
            volume_sources=self._volume_source_overrides,
        )
        self._render_volume_cards()

    def _on_volume_source_changed(self, volume_key: str, source_id: str) -> None:
        if source_id == "auto":
            self._volume_source_overrides.pop(volume_key, None)
        else:
            self._volume_source_overrides[volume_key] = source_id

    def _render_volume_cards(self, reset_scroll: bool = True) -> None:
        for child in self.volumes_scroll.winfo_children():
            child.destroy()
        self._volume_cards.clear()

        if not self._selected_manga:
            reset_scrollable_frame(self.volumes_scroll, to_top=True)
            return

        lang = self._current_lang_code()
        series_title = self._selected_manga.preferred_title(lang)
        out_root = Path(self.output_entry.get().strip() or self.settings.output_dir)
        series_dir = out_root / sanitize_filename(series_title)

        downloadable_vols = sum(1 for v in self._volume_groups if v.downloadable_count > 0)
        self.volumes_header_label.configure(
            text=f"Volumes ({len(self._volume_groups)} found, {downloadable_vols} downloadable)"
        )

        if not self._volume_groups:
            ctk.CTkLabel(
                self.volumes_scroll,
                text="No chapters or volumes found on this source.",
                text_color=_TEXT_MUTED,
                font=ctk.CTkFont(size=13),
            ).grid(row=0, column=0, padx=16, pady=32)
            reset_scrollable_frame(self.volumes_scroll, to_top=True)
            self._update_download_button()
            return

        for idx, vol in enumerate(self._volume_groups):
            target_file = series_dir / format_volume_filename(series_title, vol.volume_key)
            card = VolumeCard(
                self.volumes_scroll,
                volume=vol,
                already_exists=target_file.exists(),
                image_cache=self.image_cache,
                on_toggle=self._update_download_button,
                on_source_change=self._on_volume_source_changed,
            )
            card.grid(row=idx, column=0, padx=4, pady=4, sticky="ew")
            self._volume_cards.append(card)

        reset_scrollable_frame(self.volumes_scroll, to_top=reset_scroll)
        self._update_download_button()

    def _select_all_volumes(self) -> None:
        for card in self._volume_cards:
            card.set_checked(True)
        self._update_download_button()

    def _deselect_all_volumes(self) -> None:
        for card in self._volume_cards:
            card.set_checked(False)
        self._update_download_button()

    def _selected_volumes(self) -> list[VolumeGroup]:
        return [card.volume for card in self._volume_cards if card.is_checked()]

    def _update_download_button(self) -> None:
        if self._download_thread and self._download_thread.is_alive():
            return
        count = len(self._selected_volumes())
        suffix = "volume" if count == 1 else "volumes"
        self.download_btn.configure(
            text=f"Download ({count} {suffix})",
            state="normal" if count > 0 else "disabled",
        )

    # ------------------------------------------------------------------
    # Download Pipeline
    # ------------------------------------------------------------------
    def _start_download(self) -> None:
        if self._selected_manga is None:
            return
        volumes = self._selected_volumes()
        if not volumes:
            return

        self._save_option_prefs()
        output_dir = Path(self.output_entry.get().strip() or self.settings.output_dir)
        manga = self._selected_manga
        anilist = self._selected_anilist if self.anilist_var.get() else None
        lang = self._current_lang_code()
        quality = self.settings.quality
        include_cover = bool(self.cover_var.get())

        self._cancel_event = threading.Event()
        self.download_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.progress_bar.set(0)

        vol_word = "volume" if len(volumes) == 1 else "volumes"
        self._log(f"Starting [{manga.source_id}]: {manga.preferred_title(lang)} ({len(volumes)} {vol_word})")

        def _worker() -> None:
            total_vols = len(volumes)
            completed = 0
            for idx, vol in enumerate(volumes, start=1):
                if self._cancel_event and self._cancel_event.is_set():
                    self._log("Download cancelled.")
                    break

                def _on_prog(done: int, total: int, msg: str, v_idx: int = idx) -> None:
                    frac = ((v_idx - 1) + (done / max(total, 1))) / total_vols
                    self._safe_after(
                        lambda f=frac, m=msg, vi=v_idx: (
                            self.progress_bar.set(min(max(f, 0.0), 1.0)),
                            self.progress_label.configure(text=f"[{vi}/{total_vols}] {m}"),
                        ),
                    )

                try:
                    out_path = build_volume_cbz(
                        manga=manga,
                        volume=vol,
                        output_dir=output_dir,
                        language=lang,
                        client=self.source_manager,
                        quality=quality,
                        include_cover=include_cover,
                        anilist=anilist,
                        cancel_event=self._cancel_event,
                        progress_cb=_on_prog,
                    )
                    completed += 1
                    self._log(f"✓ Saved: {out_path.name}")
                except DownloadCancelled:
                    self._log(f"✖ Cancelled during {vol.display_name}")
                    break
                except Exception as exc:  # noqa: BLE001
                    self._log(f"✖ Error on {vol.display_name}: {exc}")

            self._safe_after(lambda: self._on_download_finished(completed, total_vols))

        self._download_thread = threading.Thread(target=_worker, daemon=True)
        self._download_thread.start()

    def _cancel_download(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.progress_label.configure(text="Cancelling...")

    def _on_download_finished(self, completed: int, total: int) -> None:
        self.cancel_btn.configure(state="disabled")
        self.progress_bar.set(1.0 if completed == total and total > 0 else 0.0)
        vol_word = "volume" if total == 1 else "volumes"
        if self._cancel_event and self._cancel_event.is_set():
            self.progress_label.configure(text=f"Cancelled ({completed}/{total} {vol_word} completed).")
        else:
            self.progress_label.configure(text=f"Done: {completed}/{total} {vol_word} saved as .cbz!")
        self._render_volume_cards(reset_scroll=False)
        self._update_download_button()
        if completed > 0:
            self.library_tab._scanned_once = False  # Mark library for refresh next time user visits Library tab

    def _on_closing(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._save_option_prefs()
        self.library_tab.shutdown()
        self.image_cache.shutdown()
        self.destroy()
