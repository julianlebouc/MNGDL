"""Main CustomTkinter desktop GUI for MNGDL (Multi-Source Manga Volume Downloader)."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Optional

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
    sanitize_filename,
)
from .image_cache import ImageCache
from .widgets import MangaResultCard, VolumeCard

_CHUNK_CHOICES: list[tuple[int, str]] = [
    (0, "Hors-tome : Tout grouper"),
    (10, "Hors-tome : 10 ch./tome"),
    (15, "Hors-tome : 15 ch./tome"),
    (20, "Hors-tome : 20 ch./tome"),
]


class MangaDownloaderApp(ctk.CTk):
    """Desktop application for searching manga across multiple sources and downloading volumes as CBZ."""

    def __init__(self) -> None:
        super().__init__()

        self.settings: AppSettings = load_settings()
        ctk.set_appearance_mode(self.settings.appearance_mode or "Dark")
        ctk.set_default_color_theme("blue")

        self.title("MNGDL — Téléchargeur Multi-Sources de Volumes Manga (.cbz)")
        self.geometry("1320x840")
        self.minsize(1080, 680)

        self.source_manager = SourceManager()
        self.image_cache = ImageCache(self.source_manager)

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

        # Async operation state
        self._search_token = 0
        self._load_token = 0
        self._download_thread: Optional[threading.Thread] = None
        self._cancel_event: Optional[threading.Event] = None

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_closing)

        # Initial discovery load
        self.after(250, self._run_search)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=0, minsize=360)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=0)

        self._build_header()
        self._build_search_panel()
        self._build_manga_panel()
        self._build_download_bar()

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, corner_radius=0, fg_color=("#f1f5f9", "#0b1120"))
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        header.grid_columnconfigure(1, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, padx=(16, 12), pady=10, sticky="w")
        ctk.CTkLabel(
            title_box,
            text="MNGDL",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=("#1d4ed8", "#60a5fa"),
        ).pack(side="left")
        ctk.CTkLabel(
            title_box,
            text="  Multi-Sources CBZ",
            font=ctk.CTkFont(size=13),
            text_color=("#475569", "#94a3b8"),
        ).pack(side="left")

        search_frame = ctk.CTkFrame(header, fg_color="transparent")
        search_frame.grid(row=0, column=1, padx=8, pady=10, sticky="ew")
        search_frame.grid_columnconfigure(0, weight=1)

        self.search_entry = ctk.CTkEntry(
            search_frame,
            placeholder_text="Rechercher un manga (ex: One Piece, Berserk, Chainsaw Man, Kingdom...)",
            height=36,
            font=ctk.CTkFont(size=13),
        )
        self.search_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self.search_entry.bind("<Return>", lambda _e: self._run_search())

        self.search_btn = ctk.CTkButton(
            search_frame,
            text="Rechercher",
            width=105,
            height=36,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._run_search,
        )
        self.search_btn.grid(row=0, column=1)

        controls = ctk.CTkFrame(header, fg_color="transparent")
        controls.grid(row=0, column=2, padx=(8, 16), pady=10, sticky="e")

        ctk.CTkLabel(controls, text="Source :", font=ctk.CTkFont(size=12)).pack(side="left", padx=(0, 4))
        src_values = [lbl for _, lbl in SOURCE_CHOICES]
        current_src_lbl = SOURCE_LABELS.get(self.settings.source_id, SOURCE_CHOICES[0][1])
        self.source_var = ctk.StringVar(value=current_src_lbl)
        self.source_menu = ctk.CTkOptionMenu(
            controls,
            values=src_values,
            variable=self.source_var,
            width=185,
            height=32,
            command=self._on_source_changed,
        )
        self.source_menu.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(controls, text="Langue :", font=ctk.CTkFont(size=12)).pack(side="left", padx=(0, 4))
        lang_values = [label for _, label in SUPPORTED_LANGUAGES]
        current_label = LANGUAGE_LABELS.get(self.settings.language, SUPPORTED_LANGUAGES[0][1])
        self.lang_var = ctk.StringVar(value=current_label)
        self.lang_menu = ctk.CTkOptionMenu(
            controls,
            values=lang_values,
            variable=self.lang_var,
            width=145,
            height=32,
            command=self._on_language_changed,
        )
        self.lang_menu.pack(side="left", padx=(0, 10))

        q_label = "Éco (saver)" if self.settings.quality == "data-saver" else "Originale"
        self.quality_var = ctk.StringVar(value=q_label)
        self.quality_menu = ctk.CTkOptionMenu(
            controls,
            values=["Originale", "Éco (saver)"],
            variable=self.quality_var,
            width=115,
            height=32,
            command=self._on_quality_changed,
        )
        self.quality_menu.pack(side="left", padx=(0, 8))

        self.safe_var = ctk.BooleanVar(value=not self.settings.allow_suggestive)
        self.safe_switch = ctk.CTkCheckBox(
            controls,
            text="Strict Safe",
            variable=self.safe_var,
            width=85,
            command=self._on_safe_changed,
        )
        self.safe_switch.pack(side="left", padx=(0, 8))

        self.theme_btn = ctk.CTkButton(
            controls,
            text="☀ / ☾",
            width=50,
            height=32,
            fg_color="transparent",
            border_width=1,
            border_color=("#cbd5e1", "#475569"),
            text_color=("#1f2937", "#e2e8f0"),
            command=self._toggle_theme,
        )
        self.theme_btn.pack(side="left")

    def _build_search_panel(self) -> None:
        left = ctk.CTkFrame(self, corner_radius=0, fg_color=("#f8fafc", "#111827"))
        left.grid(row=1, column=0, padx=(10, 6), pady=(10, 6), sticky="nsew")
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        top_bar = ctk.CTkFrame(left, fg_color="transparent")
        top_bar.grid(row=0, column=0, padx=10, pady=(10, 6), sticky="ew")
        top_bar.grid_columnconfigure(0, weight=1)

        self.search_status_label = ctk.CTkLabel(
            top_bar,
            text="Mangas populaires",
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.search_status_label.grid(row=0, column=0, sticky="w")

        self.results_scroll = ctk.CTkScrollableFrame(left, corner_radius=8)
        self.results_scroll.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self.results_scroll.grid_columnconfigure(0, weight=1)

    def _build_manga_panel(self) -> None:
        right = ctk.CTkFrame(self, corner_radius=8)
        right.grid(row=1, column=1, padx=(6, 10), pady=(10, 6), sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(2, weight=1)

        self.detail_card = ctk.CTkFrame(right, corner_radius=10, fg_color=("#f8fafc", "#0f172a"))
        self.detail_card.grid(row=0, column=0, padx=10, pady=(10, 6), sticky="ew")
        self.detail_card.grid_columnconfigure(1, weight=1)

        self.detail_cover_label = ctk.CTkLabel(
            self.detail_card,
            text="Manga",
            width=105,
            height=150,
            corner_radius=8,
            fg_color=("#e2e8f0", "#1e293b"),
        )
        self.detail_cover_label.grid(row=0, column=0, rowspan=4, padx=12, pady=12, sticky="n")

        self.detail_title_label = ctk.CTkLabel(
            self.detail_card,
            text="Sélectionnez un manga dans la liste à gauche",
            anchor="w",
            justify="left",
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        self.detail_title_label.grid(row=0, column=1, padx=(0, 12), pady=(12, 2), sticky="ew")

        active_names = ", ".join(
            SOURCE_LABELS.get(sid, sid).replace(" (VF)", "").replace(" (EN)", "").replace(" (Multilingue)", "")
            for sid in self.source_manager.sources
        )
        self.detail_meta_label = ctk.CTkLabel(
            self.detail_card,
            text=f"{len(self.source_manager.sources)} sources actives combinées par langue : {active_names}.",
            anchor="w",
            justify="left",
            wraplength=680,
            text_color=("#475569", "#94a3b8"),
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
            height=68,
            wrap="word",
            fg_color="transparent",
            font=ctk.CTkFont(size=12),
        )
        self.detail_desc_box.grid(row=3, column=1, padx=(0, 12), pady=(2, 10), sticky="ew")
        self.detail_desc_box.configure(state="disabled")

        # Volume toolbar
        toolbar = ctk.CTkFrame(right, fg_color="transparent")
        toolbar.grid(row=1, column=0, padx=10, pady=(2, 4), sticky="ew")
        toolbar.grid_columnconfigure(5, weight=1)

        self.volumes_header_label = ctk.CTkLabel(
            toolbar,
            text="Volumes",
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.volumes_header_label.grid(row=0, column=0, padx=(2, 10), sticky="w")

        ctk.CTkButton(
            toolbar, text="Tout cocher", width=105, height=28, command=self._select_all_volumes
        ).grid(row=0, column=1, padx=3)
        ctk.CTkButton(
            toolbar, text="Tout décocher", width=115, height=28, command=self._deselect_all_volumes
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
            command=self._on_chunk_changed,
        )
        self.chunk_menu.grid(row=0, column=3, padx=(8, 4))

        self.group_entry = ctk.CTkEntry(
            toolbar,
            placeholder_text="Team préférée (optionnel)",
            width=165,
            height=28,
            font=ctk.CTkFont(size=12),
        )
        self.group_entry.insert(0, self.settings.preferred_group)
        self.group_entry.grid(row=0, column=4, padx=(6, 4))

        ctk.CTkButton(
            toolbar,
            text="Appliquer",
            width=80,
            height=28,
            command=self._regroup_volumes,
        ).grid(row=0, column=5, padx=2, sticky="w")

        self.volumes_scroll = ctk.CTkScrollableFrame(right, corner_radius=8)
        self.volumes_scroll.grid(row=2, column=0, padx=10, pady=(2, 10), sticky="nsew")
        self.volumes_scroll.grid_columnconfigure(0, weight=1)

    def _build_download_bar(self) -> None:
        bottom = ctk.CTkFrame(self, corner_radius=8, fg_color=("#f1f5f9", "#0b1120"))
        bottom.grid(row=2, column=0, columnspan=2, padx=10, pady=(4, 10), sticky="ew")
        bottom.grid_columnconfigure(1, weight=1)

        folder_row = ctk.CTkFrame(bottom, fg_color="transparent")
        folder_row.grid(row=0, column=0, columnspan=3, padx=12, pady=(10, 6), sticky="ew")
        folder_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(folder_row, text="Dossier de sauvegarde :", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=0, column=0, padx=(0, 8)
        )
        self.output_entry = ctk.CTkEntry(folder_row, height=30, font=ctk.CTkFont(size=12))
        self.output_entry.insert(0, self.settings.output_dir)
        self.output_entry.grid(row=0, column=1, padx=(0, 6), sticky="ew")

        ctk.CTkButton(folder_row, text="Parcourir...", width=95, height=30, command=self._choose_folder).grid(
            row=0, column=2, padx=3
        )
        ctk.CTkButton(folder_row, text="Ouvrir", width=75, height=30, command=self._open_output_folder).grid(
            row=0, column=3, padx=(3, 12)
        )

        self.cover_var = ctk.BooleanVar(value=self.settings.include_cover)
        ctk.CTkCheckBox(
            folder_row,
            text="Couverture de tome",
            variable=self.cover_var,
            command=self._save_option_prefs,
        ).grid(row=0, column=4, padx=(0, 10))

        self.anilist_var = ctk.BooleanVar(value=self.settings.use_anilist)
        ctk.CTkCheckBox(
            folder_row,
            text="Métadonnées AniList",
            variable=self.anilist_var,
            command=self._save_option_prefs,
        ).grid(row=0, column=5)

        action_row = ctk.CTkFrame(bottom, fg_color="transparent")
        action_row.grid(row=1, column=0, columnspan=3, padx=12, pady=(2, 10), sticky="ew")
        action_row.grid_columnconfigure(1, weight=1)

        btn_box = ctk.CTkFrame(action_row, fg_color="transparent")
        btn_box.grid(row=0, column=0, padx=(0, 12), sticky="w")

        self.download_btn = ctk.CTkButton(
            btn_box,
            text="Télécharger (0 volume)",
            width=220,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            state="disabled",
            command=self._start_download,
        )
        self.download_btn.pack(side="left", padx=(0, 8))

        self.cancel_btn = ctk.CTkButton(
            btn_box,
            text="Annuler",
            width=90,
            height=38,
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
            text="Prêt. Recherchez un manga puis cochez les volumes à télécharger.",
            anchor="w",
            font=ctk.CTkFont(size=12),
        )
        self.progress_label.grid(row=0, column=0, sticky="ew")

        self.progress_bar = ctk.CTkProgressBar(prog_box, height=12)
        self.progress_bar.grid(row=1, column=0, pady=(4, 0), sticky="ew")
        self.progress_bar.set(0)

        self.log_box = ctk.CTkTextbox(action_row, width=360, height=58, font=ctk.CTkFont(size=11))
        self.log_box.grid(row=0, column=2, padx=(12, 0), sticky="e")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _current_lang_code(self) -> str:
        label = self.lang_var.get()
        for code, lbl in SUPPORTED_LANGUAGES:
            if lbl == label:
                return code
        return "fr"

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

    def _log(self, message: str) -> None:
        def _append() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", message + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.after(0, _append)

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
        self._run_search()

    def _on_language_changed(self, _label: str) -> None:
        self.settings.language = self._current_lang_code()
        save_settings(self.settings)
        self._run_search()
        if self._selected_manga is not None and self._selected_manga.source_id in ("mangadex", "combined"):
            self._select_manga(self._selected_manga)

    def _on_quality_changed(self, label: str) -> None:
        self.settings.quality = "data-saver" if "saver" in label.lower() or "éco" in label.lower() else "data"
        save_settings(self.settings)

    def _on_safe_changed(self) -> None:
        self.settings.allow_suggestive = not bool(self.safe_var.get())
        save_settings(self.settings)
        self._run_search()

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
            self._render_volume_cards()

    def _open_output_folder(self) -> None:
        path = Path(self.output_entry.get().strip() or self.settings.output_dir)
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Erreur", f"Impossible d'ouvrir le dossier : {exc}")

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    def _run_search(self) -> None:
        query = self.search_entry.get().strip()
        lang = self._current_lang_code()
        source_id = self._current_source_id()
        allow_suggestive = not bool(self.safe_var.get())

        self._search_token += 1
        token = self._search_token

        self.search_status_label.configure(text="Recherche multi-sources...")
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
                self.after(0, lambda: self._on_search_complete(token, query, lang, results, warnings, None))
            except SourceError as exc:
                self.after(0, lambda: self._on_search_complete(token, query, lang, [], [], str(exc)))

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
            self.search_status_label.configure(text="Erreur de recherche")
            ctk.CTkLabel(
                self.results_scroll,
                text=f"Erreur : {error}",
                wraplength=290,
                text_color=("#dc2626", "#f87171"),
            ).grid(row=0, column=0, padx=10, pady=20)
            return

        self._search_results = results
        label = f"Résultats ({len(results)})" if query else f"Populaires en {lang.upper()} ({len(results)})"
        self.search_status_label.configure(text=label)

        if not results:
            ctk.CTkLabel(
                self.results_scroll,
                text="Aucun manga trouvé.\nEssayez une autre source (ex: WeebCentral/MangaPill en EN) ou un autre titre.",
                wraplength=290,
                text_color=("#64748b", "#94a3b8"),
            ).grid(row=0, column=0, padx=10, pady=24)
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

    # ------------------------------------------------------------------
    # Manga Selection & Volume Loading
    # ------------------------------------------------------------------
    def _select_manga(self, manga: MangaInfo) -> None:
        self._selected_manga = manga
        self._selected_anilist = None
        lang = self._current_lang_code()

        for card in self._result_cards:
            card.set_selected(card.manga.source_id == manga.source_id and card.manga.id == manga.id)

        self._load_token += 1
        token = self._load_token

        title = manga.preferred_title(lang)
        if manga.source_id == "combined" and manga.merged_sources:
            src_count = len({s.source_id for s in manga.merged_sources})
            src_name = f"Combiné ({src_count} sources)"
        else:
            src_name = SOURCE_LABELS.get(manga.source_id, manga.source_id)
        self.detail_title_label.configure(text=f"{title}  [{src_name}]")
        self.detail_meta_label.configure(text="Chargement et combinaison de toutes les sources + MangaDex + AniList...")
        self.detail_tags_label.configure(text="")
        self._set_description("Chargement des métadonnées...")
        self.detail_cover_label.configure(image=None, text="...")
        if manga.cover_url:
            self.image_cache.load_async(
                manga.cover_url,
                (105, 150),
                self.detail_cover_label,
                lambda img: self.detail_cover_label.configure(image=img, text=""),
                source_id=manga.cover_source_id or (manga.source_id if manga.source_id != "combined" else "mangadex"),
                referer=manga.source_url or None,
            )

        for child in self.volumes_scroll.winfo_children():
            child.destroy()
        self._volume_cards.clear()
        self.volumes_header_label.configure(text="Volumes (chargement...)")
        self._update_download_button()

        allow_suggestive = not bool(self.safe_var.get())
        use_anilist = bool(self.anilist_var.get())

        def _worker() -> None:
            try:
                loaded = self.source_manager.load_series_enriched(
                    manga=manga,
                    language=lang,
                    allow_suggestive=allow_suggestive,
                    use_anilist=use_anilist,
                )
                self.after(0, lambda: self._on_manga_loaded(token, lang, loaded, None))
            except SourceError as exc:
                self.after(0, lambda: self._on_manga_loaded(token, lang, None, str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

    def _set_description(self, text: str) -> None:
        self.detail_desc_box.configure(state="normal")
        self.detail_desc_box.delete("1.0", "end")
        self.detail_desc_box.insert("1.0", text or "Aucune description disponible.")
        self.detail_desc_box.configure(state="disabled")

    def _on_manga_loaded(
        self,
        token: int,
        lang: str,
        loaded: Optional[LoadedSeriesData],
        error: Optional[str],
    ) -> None:
        if token != self._load_token:
            return

        if error or loaded is None:
            self.detail_meta_label.configure(text=f"Erreur : {error}")
            self.volumes_header_label.configure(text="Volumes (erreur)")
            return

        for w in loaded.warnings:
            self._log(f"⚠ {w}")

        manga = loaded.manga
        al_meta = loaded.anilist
        self._selected_manga = manga
        self._selected_anilist = al_meta
        self._raw_chapters = loaded.chapters
        self._covers_by_volume = loaded.covers_by_volume
        self._chapter_to_volume = loaded.chapter_to_volume

        active_sids = loaded.active_source_ids or [manga.source_id]
        src_names = [SOURCE_LABELS.get(sid, sid) for sid in active_sids]
        title = manga.preferred_title(lang)
        if len(src_names) > 1:
            self.detail_title_label.configure(text=f"{title}  [{len(src_names)} sources combinées]")
            meta_bits = [f"Sources ({len(src_names)}): {', '.join(src_names)}"]
        else:
            self.detail_title_label.configure(text=f"{title}  [{src_names[0]}]")
            meta_bits = [f"Source: {src_names[0]}"]
        authors = manga.authors or (al_meta.writers if al_meta else [])
        if authors:
            meta_bits.append("Auteur: " + ", ".join(authors[:3]))
        if manga.year or (al_meta and al_meta.year):
            meta_bits.append(f"Année: {manga.year or al_meta.year}")
        if manga.status:
            meta_bits.append(f"Statut: {manga.status}")
        if loaded.chapter_to_volume:
            meta_bits.append("Tomes mappés via MangaDex ✓")
        if al_meta:
            al_parts = ["AniList ✓"]
            if al_meta.total_volumes:
                al_parts.append(f"{al_meta.total_volumes} tomes officiels")
            if al_meta.average_score:
                al_parts.append(f"Note {al_meta.average_score}/100")
            meta_bits.append(" • ".join(al_parts))
        self.detail_meta_label.configure(text="  |  ".join(meta_bits))

        genres_tags = (al_meta.genres if al_meta else []) + [
            t for t in manga.tags if not al_meta or t not in al_meta.genres
        ]
        self.detail_tags_label.configure(text="Genres / Tags : " + ", ".join(genres_tags[:10]) if genres_tags else "")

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
        )
        self._render_volume_cards()

    def _render_volume_cards(self) -> None:
        for child in self.volumes_scroll.winfo_children():
            child.destroy()
        self._volume_cards.clear()

        if not self._selected_manga:
            return

        lang = self._current_lang_code()
        series_title = self._selected_manga.preferred_title(lang)
        out_root = Path(self.output_entry.get().strip() or self.settings.output_dir)
        series_dir = out_root / sanitize_filename(series_title)

        downloadable_vols = sum(1 for v in self._volume_groups if v.downloadable_count > 0)
        self.volumes_header_label.configure(
            text=f"Volumes ({len(self._volume_groups)} trouvé(s), {downloadable_vols} téléchargeable(s))"
        )

        if not self._volume_groups:
            ctk.CTkLabel(
                self.volumes_scroll,
                text="Aucun chapitre ou volume trouvé sur cette source.",
                text_color=("#64748b", "#94a3b8"),
                font=ctk.CTkFont(size=13),
            ).grid(row=0, column=0, padx=16, pady=32)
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
            )
            card.grid(row=idx, column=0, padx=4, pady=4, sticky="ew")
            self._volume_cards.append(card)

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
        suffix = "volume" if count <= 1 else "volumes"
        self.download_btn.configure(
            text=f"Télécharger ({count} {suffix})",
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

        self._log(f"Démarrage [{manga.source_id}] : {manga.preferred_title(lang)} ({len(volumes)} volume(s))")

        def _worker() -> None:
            total_vols = len(volumes)
            completed = 0
            for idx, vol in enumerate(volumes, start=1):
                if self._cancel_event and self._cancel_event.is_set():
                    self._log("Téléchargement annulé.")
                    break

                def _on_prog(done: int, total: int, msg: str, v_idx: int = idx) -> None:
                    frac = ((v_idx - 1) + (done / max(total, 1))) / total_vols
                    self.after(
                        0,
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
                    self._log(f"✓ Enregistré : {out_path.name}")
                except DownloadCancelled:
                    self._log(f"✖ Annulé pendant {vol.display_name}")
                    break
                except Exception as exc:  # noqa: BLE001
                    self._log(f"✖ Erreur {vol.display_name} : {exc}")

            self.after(0, lambda: self._on_download_finished(completed, total_vols))

        self._download_thread = threading.Thread(target=_worker, daemon=True)
        self._download_thread.start()

    def _cancel_download(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.progress_label.configure(text="Annulation en cours...")

    def _on_download_finished(self, completed: int, total: int) -> None:
        self.cancel_btn.configure(state="disabled")
        self.progress_bar.set(1.0 if completed == total and total > 0 else 0.0)
        if self._cancel_event and self._cancel_event.is_set():
            self.progress_label.configure(text=f"Annulé ({completed}/{total} volume(s) terminé(s)).")
        else:
            self.progress_label.configure(text=f"Terminé : {completed}/{total} volume(s) enregistré(s) en .cbz !")
        self._render_volume_cards()
        self._update_download_button()

    def _on_closing(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._save_option_prefs()
        self.image_cache.shutdown()
        self.destroy()
