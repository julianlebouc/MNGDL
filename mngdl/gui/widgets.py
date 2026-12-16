"""Reusable CustomTkinter cards for manga search results and volume selection."""

from __future__ import annotations

import tkinter
from typing import Callable, Optional

import customtkinter as ctk

from ..models import MangaInfo, VolumeGroup
from ..sources.manager import SOURCE_LABELS
from .image_cache import ImageCache


def clear_label_image(label: ctk.CTkLabel, text: str = "") -> None:
    """Clear any displayed CTkImage on a CTkLabel (image=None leaves the stale Tk PhotoImage)."""
    label.configure(image="", text=text)


def reset_scrollable_frame(scroll_frame: ctk.CTkScrollableFrame, *, to_top: bool = True) -> None:
    """Recalculate CTkScrollableFrame scrollregion after content changes and optionally scroll to top."""
    try:
        if not scroll_frame.winfo_children():
            tkinter.Frame.configure(scroll_frame, height=1)
        scroll_frame.update_idletasks()
        canvas = scroll_frame._parent_canvas  # noqa: SLF001
        bbox = canvas.bbox("all")
        canvas.configure(scrollregion=bbox if bbox else (0, 0, 0, 0))
        if to_top:
            canvas.yview_moveto(0.0)
    except (RuntimeError, AttributeError, tkinter.TclError):
        pass

_SOURCE_BADGE_COLORS: dict[str, tuple[str, str]] = {
    "combined": ("#0284c7", "#38bdf8"),
    "animesama": ("#9333ea", "#c084fc"),
    "sushiscan": ("#7c3aed", "#a78bfa"),
    "mangaskai": ("#e11d48", "#fb7185"),
    "scanvf": ("#059669", "#34d399"),
    "lelmanga": ("#be123c", "#fb7185"),
    "lelscanfr": ("#0369a1", "#38bdf8"),
    "mangascantrad": ("#047857", "#10b981"),
    "solarisscans": ("#b45309", "#f59e0b"),
    "blossomscans": ("#db2777", "#f472b6"),
    "bigsolo": ("#1d4ed8", "#60a5fa"),
    "poseidonscans": ("#0e7490", "#22d3ee"),
    "pantheonscan": ("#7e22ce", "#c084fc"),
    "mangadex": ("#ea580c", "#fb923c"),
    "fmteam": ("#0d9488", "#2dd4bf"),
    "mangacorporation": ("#0f766e", "#5eead4"),
    "furyosociety": ("#b91c1c", "#f87171"),
    "scantradunion": ("#16a34a", "#4ade80"),
    "astralmanga": ("#4338ca", "#818cf8"),
    "punkrecordz": ("#be185d", "#f472b6"),
    "dassouscan": ("#6d28d9", "#a78bfa"),
    "yureiscan": ("#374151", "#9ca3af"),
    "teamscanr": ("#0284c7", "#7dd3fc"),
    "lanortrad": ("#15803d", "#86efac"),
    "weebcentral": ("#2563eb", "#60a5fa"),
    "mangakatana": ("#4f46e5", "#818cf8"),
    "mangapill": ("#db2777", "#f472b6"),
    "flamecomics": ("#dc2626", "#f87171"),
    "tcbscans": ("#d97706", "#fbbf24"),
}


def _compact_source_name(source_id: str) -> str:
    label = SOURCE_LABELS.get(source_id, source_id)
    for suffix in (" (FR)", " (EN)", " (Multilingual)"):
        if label.endswith(suffix):
            return label[: -len(suffix)]
    return label


class MangaResultCard(ctk.CTkFrame):
    """Clickable search result card displaying cover, source badge, title, author, and languages."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        manga: MangaInfo,
        language: str,
        image_cache: ImageCache,
        on_select: Callable[[MangaInfo], None],
        selected: bool = False,
    ) -> None:
        super().__init__(
            master,
            corner_radius=10,
            border_width=2 if selected else 1,
            border_color=("#3b82f6", "#60a5fa") if selected else ("#e5e7eb", "#1f2937"),
            fg_color=("#eff6ff", "#172554") if selected else ("#ffffff", "#111827"),
        )
        self.manga = manga
        self.on_select = on_select

        self.grid_columnconfigure(1, weight=1)

        self.cover_label = ctk.CTkLabel(
            self,
            text="...",
            width=58,
            height=82,
            corner_radius=6,
            fg_color=("#e5e7eb", "#1e293b"),
            font=ctk.CTkFont(size=11),
        )
        self.cover_label.grid(row=0, column=0, rowspan=3, padx=(8, 10), pady=8, sticky="n")

        title = manga.preferred_title(language)
        self.title_label = ctk.CTkLabel(
            self,
            text=title,
            anchor="w",
            justify="left",
            wraplength=215,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.title_label.grid(row=0, column=1, padx=(0, 8), pady=(8, 2), sticky="ew")

        authors_str = (
            ", ".join(manga.authors[:2])
            if manga.authors
            else (
                f"{len({s.source_id for s in manga.merged_sources})} sources"
                if manga.source_id == "combined" and manga.merged_sources
                else SOURCE_LABELS.get(manga.source_id, manga.source_id)
            )
        )
        meta_parts = [authors_str]
        if manga.year:
            meta_parts.append(str(manga.year))
        if manga.status:
            meta_parts.append(manga.status.capitalize())
        self.meta_label = ctk.CTkLabel(
            self,
            text=" • ".join(meta_parts),
            anchor="w",
            justify="left",
            wraplength=215,
            text_color=("#4b5563", "#94a3b8"),
            font=ctk.CTkFont(size=11),
        )
        self.meta_label.grid(row=1, column=1, padx=(0, 8), pady=0, sticky="ew")

        if manga.source_id == "combined" and manga.merged_sources:
            unique_sids = list(dict.fromkeys(s.source_id for s in manga.merged_sources))
            names = [_compact_source_name(sid) for sid in unique_sids[:3]]
            src_name = f"{len(unique_sids)} sources: " + ", ".join(names)
            if len(unique_sids) > 3:
                src_name += f" +{len(unique_sids) - 3}"
        else:
            src_name = SOURCE_LABELS.get(manga.source_id, manga.source_id)
        langs = ", ".join(manga.available_languages[:4])
        if len(manga.available_languages) > 4:
            langs += f" +{len(manga.available_languages) - 4}"
        badge_text = f"{src_name}" + (f"  •  {langs}" if langs else "")
        badge_color = _SOURCE_BADGE_COLORS.get(manga.source_id, ("#2563eb", "#60a5fa"))

        self.lang_label = ctk.CTkLabel(
            self,
            text=badge_text,
            anchor="w",
            justify="left",
            wraplength=215,
            text_color=badge_color,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.lang_label.grid(row=2, column=1, padx=(0, 8), pady=(2, 8), sticky="ew")

        for widget in (self, self.cover_label, self.title_label, self.meta_label, self.lang_label):
            widget.bind("<Button-1>", self._handle_click)
            widget.configure(cursor="hand2")

        if manga.cover_url:
            image_cache.load_async(
                manga.cover_url,
                (58, 82),
                self.cover_label,
                self._set_cover,
                source_id=manga.cover_source_id or (manga.source_id if manga.source_id != "combined" else "mangadex"),
                referer=manga.cover_referer or manga.source_url or None,
                on_error=self._on_cover_error,
            )
        else:
            clear_label_image(self.cover_label, text="N/A")

    def _set_cover(self, img: ctk.CTkImage) -> None:
        self.cover_label.configure(image=img, text="")

    def _on_cover_error(self) -> None:
        clear_label_image(self.cover_label, text="N/A")

    def _handle_click(self, _event: object) -> None:
        self.on_select(self.manga)

    def set_selected(self, selected: bool) -> None:
        self.configure(
            border_width=2 if selected else 1,
            border_color=("#3b82f6", "#60a5fa") if selected else ("#e5e7eb", "#1f2937"),
            fg_color=("#eff6ff", "#172554") if selected else ("#ffffff", "#111827"),
        )


class VolumeCard(ctk.CTkFrame):
    """Selectable volume row with cover thumbnail, chapter stats, and expandable chapter list."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        volume: VolumeGroup,
        already_exists: bool,
        image_cache: ImageCache,
        on_toggle: Callable[[], None],
        on_source_change: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        super().__init__(
            master,
            corner_radius=10,
            border_width=1,
            border_color=("#e5e7eb", "#1f2937"),
            fg_color=("#ffffff", "#111827"),
        )
        self.volume = volume
        self.on_toggle = on_toggle
        self.on_source_change = on_source_change
        self._expanded = False

        can_download = volume.downloadable_count > 0
        self.var = ctk.BooleanVar(value=False)

        self.grid_columnconfigure(2, weight=1)

        self.checkbox = ctk.CTkCheckBox(
            self,
            text="",
            variable=self.var,
            width=24,
            state="normal" if can_download else "disabled",
            command=self._on_checkbox,
        )
        self.checkbox.grid(row=0, column=0, rowspan=2, padx=(10, 6), pady=10, sticky="n")

        self.cover_label = ctk.CTkLabel(
            self,
            text="Vol",
            width=44,
            height=62,
            corner_radius=5,
            fg_color=("#e5e7eb", "#1e293b"),
            font=ctk.CTkFont(size=10),
        )
        self.cover_label.grid(row=0, column=1, rowspan=2, padx=(0, 10), pady=8, sticky="n")

        title_row = ctk.CTkFrame(self, fg_color="transparent")
        title_row.grid(row=0, column=2, padx=(0, 8), pady=(8, 2), sticky="ew")
        title_row.grid_columnconfigure(0, weight=1)

        self.title_label = ctk.CTkLabel(
            title_row,
            text=volume.display_name,
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.title_label.grid(row=0, column=0, sticky="w")

        badges: list[str] = []
        if already_exists:
            badges.append("✓ On disk")
        if volume.external_chapters:
            badges.append(f"⚠ {len(volume.external_chapters)} external")
        if badges:
            badge_color = (
                ("#15803d", "#4ade80")
                if already_exists and not volume.external_chapters
                else ("#b45309", "#fbbf24")
            )
            ctk.CTkLabel(
                title_row,
                text="  •  ".join(badges),
                text_color=badge_color,
                font=ctk.CTkFont(size=11, weight="bold"),
            ).grid(row=0, column=1, padx=(8, 0), sticky="e")

        has_multi_sources = volume.has_multiple_sources
        self.info_label = ctk.CTkLabel(
            self,
            text=self._build_info_text(),
            anchor="w",
            justify="left",
            wraplength=420 if has_multi_sources else 520,
            text_color=("#4b5563", "#94a3b8"),
            font=ctk.CTkFont(size=11),
        )
        self.info_label.grid(row=1, column=2, padx=(0, 8), pady=(0, 8), sticky="ew")

        actions_frame = ctk.CTkFrame(self, fg_color="transparent")
        actions_frame.grid(row=0, column=3, rowspan=2, padx=(4, 10), pady=8, sticky="e")

        self._source_label_to_id: dict[str, str] = {}
        self._source_id_to_label: dict[str, str] = {}
        self.source_var: Optional[ctk.StringVar] = None
        self.source_menu: Optional[ctk.CTkOptionMenu] = None

        if has_multi_sources:
            avail = volume.available_sources
            auto_label = f"Auto ({len(avail)} sources)"
            self._source_label_to_id[auto_label] = "auto"
            self._source_id_to_label["auto"] = auto_label
            option_labels = [auto_label]

            for sid in avail:
                chs = volume.source_options[sid]
                if len(chs) == 1 and chs[0].is_volume_bundle:
                    count_str = "vol."
                else:
                    count_str = f"{len(chs)} ch."
                base_lbl = f"{_compact_source_name(sid)} ({count_str})"
                lbl = base_lbl
                if lbl in self._source_label_to_id:
                    lbl = f"{base_lbl} [{sid}]"
                self._source_label_to_id[lbl] = sid
                self._source_id_to_label[sid] = lbl
                option_labels.append(lbl)

            initial_lbl = self._source_id_to_label.get(volume.selected_source, auto_label)
            self.source_var = ctk.StringVar(value=initial_lbl)
            self.source_menu = ctk.CTkOptionMenu(
                actions_frame,
                values=option_labels,
                variable=self.source_var,
                width=162,
                height=26,
                corner_radius=6,
                font=ctk.CTkFont(size=11),
                command=self._on_source_selected,
            )
            self.source_menu.pack(side="left", padx=(0, 6))

        self.detail_btn = ctk.CTkButton(
            actions_frame,
            text="Chapters ▾",
            width=92,
            height=26,
            fg_color="transparent",
            border_width=1,
            border_color=("#cbd5e1", "#475569"),
            text_color=("#1f2937", "#e2e8f0"),
            font=ctk.CTkFont(size=11),
            command=self._toggle_details,
        )
        self.detail_btn.pack(side="left")

        self.details_box: ctk.CTkLabel | None = None

        if volume.cover:
            cov_source = "mangadex" if not volume.cover.direct_url else volume.chapters[0].source_id if volume.chapters else "mangadex"
            image_cache.load_async(
                volume.cover.thumb_url,
                (44, 62),
                self.cover_label,
                self._set_cover,
                source_id=cov_source,
                on_error=self._on_cover_error,
            )
        else:
            clear_label_image(self.cover_label, text="CBZ")

    def _build_info_text(self) -> str:
        volume = self.volume
        if volume.downloadable_count <= 0:
            return "External chapters only (MangaPlus / publisher), not hosted directly."

        teams = sorted({ch.scanlation_group for ch in volume.chapters})
        teams_str = ", ".join(teams[:2]) + (f" +{len(teams) - 2}" if len(teams) > 2 else "")
        if volume.selected_source != "auto":
            src_name = _compact_source_name(volume.selected_source)
            if src_name.lower() not in teams_str.lower():
                teams_str = f"{src_name} ({teams_str})"

        if len(volume.chapters) == 1 and volume.chapters[0].is_volume_bundle:
            info_parts = [volume.chapter_range_label, f"Source: {teams_str}"]
        else:
            info_parts = [volume.chapter_range_label, f"{volume.downloadable_count} ch."]
            if volume.has_estimated_pages:
                info_parts.append(f"~{volume.total_pages} pages")
            info_parts.append(f"Source: {teams_str}")
        info_text = "  •  ".join(info_parts)
        if volume.duplicate_count:
            dup_word = "duplicate" if volume.duplicate_count == 1 else "duplicates"
            info_text += f"  ({volume.duplicate_count} {dup_word} filtered)"
        return info_text

    def _on_source_selected(self, label: str) -> None:
        chosen_sid = self._source_label_to_id.get(label, "auto")
        if chosen_sid == self.volume.selected_source:
            return
        self.volume.select_source(chosen_sid)
        self.info_label.configure(text=self._build_info_text())
        self.checkbox.configure(state="normal" if self.volume.downloadable_count > 0 else "disabled")
        if self._expanded and self.details_box is not None:
            self.details_box.configure(text=self._build_details_preview())
        if self.on_source_change is not None:
            self.on_source_change(self.volume.volume_key, chosen_sid)
        self.on_toggle()

    def _set_cover(self, img: ctk.CTkImage) -> None:
        self.cover_label.configure(image=img, text="")

    def _on_cover_error(self) -> None:
        clear_label_image(self.cover_label, text="CBZ")

    def _on_checkbox(self) -> None:
        self.on_toggle()

    def set_checked(self, value: bool) -> None:
        if self.volume.downloadable_count > 0:
            self.var.set(value)

    def is_checked(self) -> bool:
        return bool(self.var.get()) and self.volume.downloadable_count > 0

    def _build_details_preview(self) -> str:
        lines: list[str] = []
        for ch in self.volume.chapters:
            pages_str = f"{ch.pages} p., " if ch.pages > 0 else ""
            src_compact = _compact_source_name(ch.source_id)
            grp = ch.scanlation_group
            if src_compact.lower() not in grp.lower():
                grp = f"{grp} • {src_compact}"
            if ch.is_volume_bundle:
                lines.append(f"• {ch.title or f'Volume {ch.volume}'} ({grp})")
            else:
                t = f" — {ch.title}" if ch.title and ch.title.lower() != f"chapter {ch.chapter}" else ""
                lines.append(f"• Ch. {ch.chapter or 'One-shot'}{t} ({pages_str}{grp})")
        for ch in self.volume.external_chapters:
            lines.append(f"• [External] Ch. {ch.chapter or 'One-shot'} ({ch.scanlation_group}) → {ch.external_url}")

        preview = "\n".join(lines[:35])
        if len(lines) > 35:
            extra = len(lines) - 35
            ch_word = "chapter" if extra == 1 else "chapters"
            preview += f"\n... and {extra} more {ch_word}"
        return preview or "No chapters."

    def _toggle_details(self) -> None:
        if self._expanded:
            if self.details_box is not None:
                self.details_box.destroy()
                self.details_box = None
            self._expanded = False
            self.detail_btn.configure(text="Chapters ▾")
            return

        self.details_box = ctk.CTkLabel(
            self,
            text=self._build_details_preview(),
            anchor="w",
            justify="left",
            wraplength=600,
            text_color=("#374151", "#cbd5e1"),
            font=ctk.CTkFont(size=11),
        )
        self.details_box.grid(row=2, column=1, columnspan=3, padx=(0, 10), pady=(0, 10), sticky="ew")
        self._expanded = True
        self.detail_btn.configure(text="Chapters ▴")
