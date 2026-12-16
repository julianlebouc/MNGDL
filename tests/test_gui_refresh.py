"""Unit and widget tests for GUI refresh, cover caching, scroll resets, and combined cover URLs."""

from __future__ import annotations

import io
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import customtkinter as ctk
from PIL import Image

from mngdl.gui.app import MangaDownloaderApp
from mngdl.gui.image_cache import ImageCache
from mngdl.gui.widgets import VolumeCard, clear_label_image, reset_scrollable_frame
from mngdl.models import AppSettings, ChapterInfo, MangaInfo
from mngdl.sources.manager import LoadedSeriesData, SourceManager
from mngdl.utils import group_chapters_by_volume


def _png_bytes(color: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 32), color).save(buf, format="PNG")
    return buf.getvalue()


def test_combined_manga_preserves_mangadex_cover_id() -> None:
    md_item = MangaInfo(
        id="11111111-2222-3333-4444-555555555555",
        title="One Piece",
        source_id="mangadex",
        source_url="https://mangadex.org/title/11111111-2222-3333-4444-555555555555",
        cover_filename="cover.jpg",
    )
    other_item = MangaInfo(
        id="one-piece-slug",
        title="One Piece",
        source_id="sushiscan",
        source_url="https://sushiscan.net/catalogue/one-piece/",
        direct_cover_url="https://sushiscan.net/cover.jpg",
    )

    merged = SourceManager._merge_manga_group([other_item, md_item], "en")  # noqa: SLF001
    assert merged.source_id == "combined"
    assert merged.id.startswith("combined:")
    assert merged.cover_url == (
        "https://uploads.mangadex.org/covers/11111111-2222-3333-4444-555555555555/cover.jpg.256.jpg"
    )
    assert merged.cover_full_url == (
        "https://uploads.mangadex.org/covers/11111111-2222-3333-4444-555555555555/cover.jpg"
    )


def test_clear_label_image_and_scroll_reset() -> None:
    root = ctk.CTk()
    root.withdraw()
    try:
        lbl = ctk.CTkLabel(root, text="init", width=60, height=80)
        img = ctk.CTkImage(Image.new("RGB", (20, 20), "blue"), size=(20, 20))
        lbl.configure(image=img, text="")
        assert lbl._label.cget("image") != ""  # noqa: SLF001

        clear_label_image(lbl, text="Manga")
        assert lbl._label.cget("image") == ""  # noqa: SLF001
        assert lbl.cget("text") == "Manga"

        sf = ctk.CTkScrollableFrame(root, width=280, height=180)
        sf.pack(fill="both", expand=True)
        for i in range(40):
            ctk.CTkLabel(sf, text=f"Item {i}").grid(row=i, column=0, pady=4)
        root.update()
        sf._parent_canvas.yview_moveto(0.8)  # noqa: SLF001
        root.update()
        assert sf._parent_canvas.yview()[0] > 0.0  # noqa: SLF001

        for c in sf.winfo_children():
            c.destroy()
        for i in range(2):
            ctk.CTkLabel(sf, text=f"Short {i}").grid(row=i, column=0, pady=4)
        reset_scrollable_frame(sf, to_top=True)
        root.update()
        assert sf._parent_canvas.yview() == (0.0, 1.0)  # noqa: SLF001

        for c in sf.winfo_children():
            c.destroy()
        reset_scrollable_frame(sf, to_top=True)
        root.update()
        assert sf._parent_canvas.yview() == (0.0, 1.0)  # noqa: SLF001
    finally:
        root.destroy()


def test_image_cache_ignores_stale_delivery_for_reused_widget() -> None:
    root = ctk.CTk()
    root.withdraw()
    cache: ImageCache | None = None
    try:
        client = MagicMock()

        def _fake_download(url: str, max_bytes: int = 10 * 1024 * 1024) -> bytes:
            if "slow" in url:
                time.sleep(0.15)
                return _png_bytes("red")
            if "fail" in url:
                raise RuntimeError("boom")
            return _png_bytes("green")

        client.download_bytes.side_effect = _fake_download
        cache = ImageCache(client, max_workers=2)

        lbl = ctk.CTkLabel(root, text="...", width=50, height=70)
        delivered: list[str] = []
        errors: list[str] = []

        # Request A (slow) then supersede with Request B (fast) on the SAME widget
        cache.load_async(
            "https://example.com/slow.png",
            (50, 70),
            lbl,
            lambda _img: delivered.append("slow"),
        )
        cache.load_async(
            "https://example.com/fast.png",
            (50, 70),
            lbl,
            lambda _img: delivered.append("fast"),
        )

        # Run mainloop briefly so widget.after() from worker threads is processed by Tk
        def _poll() -> None:
            if "fast" in delivered and time.monotonic() >= start + 0.25:
                root.quit()
                return
            if time.monotonic() >= deadline:
                root.quit()
                return
            root.after(20, _poll)

        start = time.monotonic()
        deadline = start + 2.5
        root.after(20, _poll)
        root.mainloop()
        assert delivered == ["fast"]

        # Cancel clears in-flight error/success callbacks too
        cache.load_async(
            "https://example.com/fail.png",
            (50, 70),
            lbl,
            lambda _img: delivered.append("fail_ok"),
            on_error=lambda: errors.append("fail_err"),
        )
        cache.cancel_widget(lbl)
        root.after(150, root.quit)
        root.mainloop()
        assert errors == []

        # Without cancel, on_error runs
        cache.load_async(
            "https://example.com/fail2.png",
            (50, 70),
            lbl,
            lambda _img: delivered.append("fail2_ok"),
            on_error=lambda: errors.append("fail2_err"),
        )

        def _poll_err() -> None:
            if errors or time.monotonic() >= deadline_err:
                root.quit()
                return
            root.after(20, _poll_err)

        deadline_err = time.monotonic() + 2.0
        root.after(20, _poll_err)
        root.mainloop()
        assert errors == ["fail2_err"]
    finally:
        if cache is not None:
            cache.shutdown()
        root.destroy()


def test_app_search_and_manga_switch_refreshes_image_volumes_and_scroll(tmp_path: Path) -> None:
    manga_a = MangaInfo(
        id="manga-a-uuid",
        title="Manga Alpha",
        source_id="mangadex",
        cover_filename="alpha.jpg",
    )
    manga_b = MangaInfo(
        id="manga-b-uuid",
        title="Manga Beta",
        source_id="mangadex",
        cover_filename=None,
    )
    chapters_a = [
        ChapterInfo(
            id=f"a-ch-{i}",
            volume=str(i),
            chapter=str(i),
            title=f"Ch {i}",
            language="en",
            pages=10,
            source_id="mangadex",
        )
        for i in range(1, 25)
    ]
    chapters_b = [
        ChapterInfo(
            id="b-ch-1",
            volume="1",
            chapter="1",
            title="Ch 1",
            language="en",
            pages=12,
            source_id="mangadex",
        )
    ]

    with patch("mngdl.gui.app.load_settings", return_value=AppSettings(output_dir=str(tmp_path))), patch(
        "mngdl.gui.app.save_settings"
    ), patch("mngdl.gui.home_tab.HomeTab.ensure_loaded"):
        app = MangaDownloaderApp()
        app.withdraw()
        try:
            # Seed image cache so cover for Manga A loads deterministically without network
            img_a = ctk.CTkImage(Image.new("RGB", (24, 32), "red"), size=(96, 136))
            app.image_cache._ctk_cache[(manga_a.cover_url, (96, 136))] = img_a  # noqa: SLF001
            app.image_cache._ctk_cache[(manga_a.cover_url, (58, 82))] = ctk.CTkImage(  # noqa: SLF001
                Image.new("RGB", (24, 32), "red"), size=(58, 82)
            )

            app.source_manager.search = MagicMock(  # type: ignore[method-assign]
                return_value=([manga_a] * 20, [])
            )
            app.source_manager.load_series_enriched = MagicMock(  # type: ignore[method-assign]
                return_value=LoadedSeriesData(
                    manga=manga_a,
                    chapters=chapters_a,
                    covers_by_volume={},
                    chapter_to_volume={},
                    anilist=None,
                    active_source_ids=["mangadex"],
                )
            )

            def _run_until(predicate: object, timeout: float = 2.5) -> None:
                end = time.monotonic() + timeout

                def _check() -> None:
                    if predicate() or time.monotonic() >= end:  # type: ignore[operator]
                        app.quit()
                        return
                    app.after(20, _check)

                app.after(20, _check)
                app.mainloop()

            app._switch_tab("downloader")
            app.search_entry.insert(0, "Manga Alpha")
            app._run_search()
            _run_until(lambda: len(app._result_cards) == 20)
            assert len(app._result_cards) == 20

            app._select_manga(manga_a)
            _run_until(lambda: len(app._volume_cards) == 24)
            assert len(app._volume_cards) == 24
            assert app.detail_cover_label._label.cget("image") != ""  # noqa: SLF001

            # Scroll down both result list and volume list
            app.update()
            app.results_scroll._parent_canvas.yview_moveto(0.7)  # noqa: SLF001
            app.volumes_scroll._parent_canvas.yview_moveto(0.7)  # noqa: SLF001
            app.update()
            assert app.results_scroll._parent_canvas.yview()[0] > 0.0  # noqa: SLF001
            assert app.volumes_scroll._parent_canvas.yview()[0] > 0.0  # noqa: SLF001

            # Now search a NEW manga ("Manga Beta") which has fewer results and NO cover
            app.source_manager.search = MagicMock(  # type: ignore[method-assign]
                return_value=([manga_b], [])
            )
            app.source_manager.load_series_enriched = MagicMock(  # type: ignore[method-assign]
                return_value=LoadedSeriesData(
                    manga=manga_b,
                    chapters=chapters_b,
                    covers_by_volume={},
                    chapter_to_volume={},
                    anilist=None,
                    active_source_ids=["mangadex"],
                )
            )

            app.search_entry.delete(0, "end")
            app.search_entry.insert(0, "Manga Beta")
            app._run_search()

            # Immediately after starting a new search, stale Manga Alpha cover & volumes must be cleared
            assert app._selected_manga is None
            assert app._volume_cards == []
            assert app.detail_cover_label._label.cget("image") == ""  # noqa: SLF001

            _run_until(lambda: len(app._result_cards) == 1)
            app.update()
            assert len(app._result_cards) == 1
            assert app.results_scroll._parent_canvas.yview()[0] == 0.0  # noqa: SLF001

            # Select Manga Beta (no cover, 1 volume)
            app._select_manga(manga_b)
            _run_until(lambda: len(app._volume_cards) == 1)
            app.update()
            assert len(app._volume_cards) == 1
            assert app.detail_cover_label._label.cget("image") == ""  # noqa: SLF001
            assert app.detail_cover_label.cget("text") == "N/A"
            assert app.volumes_scroll._parent_canvas.yview()[0] == 0.0  # noqa: SLF001
            scroll_h = int(str(app.volumes_scroll._parent_canvas.cget("scrollregion")).split()[3])  # noqa: SLF001
            assert scroll_h < 250

            # Opening a popular manga from Home sets cover_manga_id so cover_url is valid
            popular = MangaInfo(
                id="popular-uuid-1234",
                title="Popular Series",
                source_id="mangadex",
                cover_filename="pop.jpg",
            )
            app._open_popular_in_downloader(popular)
            assert app._selected_manga is not None
            assert app._selected_manga.cover_url == (
                "https://uploads.mangadex.org/covers/popular-uuid-1234/pop.jpg.256.jpg"
            )
            _run_until(lambda: app._raw_chapters == chapters_b)
        finally:
            app._on_closing()


def test_group_chapters_by_volume_per_source_options_and_bundle_vs_chapters() -> None:
    chapters = [
        # Vol 1: SushiScan native bundle + MangaDex individual chapters
        ChapterInfo(
            id="ss-vol1",
            volume="1",
            chapter="",
            title="Tome 1",
            language="fr",
            pages=-1,
            source_id="sushiscan",
            scanlation_group="SushiScan",
            is_volume_bundle=True,
        ),
        ChapterInfo(
            id="md-ch1",
            volume="1",
            chapter="1",
            title="Ch 1",
            language="fr",
            pages=20,
            source_id="mangadex",
            scanlation_group="Team A",
        ),
        ChapterInfo(
            id="md-ch2",
            volume="1",
            chapter="2",
            title="Ch 2",
            language="fr",
            pages=22,
            source_id="mangadex",
            scanlation_group="Team A",
        ),
        # Vol 2: MangasKai (2 ch) + MangaDex (1 ch)
        ChapterInfo(
            id="mk-ch3",
            volume="2",
            chapter="3",
            title="Ch 3",
            language="fr",
            pages=18,
            source_id="mangaskai",
            scanlation_group="MangasKai",
        ),
        ChapterInfo(
            id="mk-ch4",
            volume="2",
            chapter="4",
            title="Ch 4",
            language="fr",
            pages=19,
            source_id="mangaskai",
            scanlation_group="MangasKai",
        ),
        ChapterInfo(
            id="md-ch3",
            volume="2",
            chapter="3",
            title="Ch 3",
            language="fr",
            pages=24,
            source_id="mangadex",
            scanlation_group="Team B",
        ),
        # Vol 3: single source only
        ChapterInfo(
            id="md-ch5",
            volume="3",
            chapter="5",
            title="Ch 5",
            language="fr",
            pages=21,
            source_id="mangadex",
            scanlation_group="Team B",
        ),
    ]

    vols = group_chapters_by_volume(chapters, preferred_lang="fr")
    assert [v.volume_key for v in vols] == ["1", "2", "3"]

    v1, v2, v3 = vols
    assert v1.has_multiple_sources is True
    assert set(v1.available_sources) == {"sushiscan", "mangadex"}
    assert v1.selected_source == "auto"
    assert [c.id for c in v1.chapters] == ["ss-vol1"]

    v1.select_source("mangadex")
    assert v1.selected_source == "mangadex"
    assert [c.id for c in v1.chapters] == ["md-ch1", "md-ch2"]

    v1.select_source("auto")
    assert [c.id for c in v1.chapters] == ["ss-vol1"]

    assert v2.has_multiple_sources is True
    assert set(v2.available_sources) == {"mangaskai", "mangadex"}
    v2.select_source("mangadex")
    assert [c.id for c in v2.chapters] == ["md-ch3"]

    assert v3.has_multiple_sources is False
    assert v3.available_sources == ["mangadex"]

    # Overrides passed into group_chapters_by_volume persist chosen sources
    vols_overridden = group_chapters_by_volume(
        chapters,
        preferred_lang="fr",
        volume_sources={"1": "mangadex", "2": "mangaskai"},
    )
    assert vols_overridden[0].selected_source == "mangadex"
    assert [c.id for c in vols_overridden[0].chapters] == ["md-ch1", "md-ch2"]
    assert vols_overridden[1].selected_source == "mangaskai"
    assert [c.id for c in vols_overridden[1].chapters] == ["mk-ch3", "mk-ch4"]


def test_volume_card_source_selector_updates_volume_and_details(tmp_path: Path) -> None:
    chapters = [
        ChapterInfo(
            id="ss-vol1",
            volume="1",
            chapter="",
            title="Tome 1",
            language="fr",
            pages=-1,
            source_id="sushiscan",
            scanlation_group="SushiScan",
            is_volume_bundle=True,
        ),
        ChapterInfo(
            id="md-ch1",
            volume="1",
            chapter="1",
            title="Ch 1",
            language="fr",
            pages=20,
            source_id="mangadex",
            scanlation_group="Team A",
        ),
        ChapterInfo(
            id="md-ch2",
            volume="1",
            chapter="2",
            title="Ch 2",
            language="fr",
            pages=22,
            source_id="mangadex",
            scanlation_group="Team A",
        ),
        ChapterInfo(
            id="md-ch3",
            volume="2",
            chapter="3",
            title="Ch 3",
            language="fr",
            pages=18,
            source_id="mangadex",
            scanlation_group="Team A",
        ),
    ]
    vols = group_chapters_by_volume(chapters, preferred_lang="fr")

    root = ctk.CTk()
    root.withdraw()
    cache = ImageCache(MagicMock())
    try:
        changes: list[tuple[str, str]] = []
        toggles: list[int] = []

        card1 = VolumeCard(
            root,
            volume=vols[0],
            already_exists=False,
            image_cache=cache,
            on_toggle=lambda: toggles.append(1),
            on_source_change=lambda vk, sid: changes.append((vk, sid)),
        )
        card2 = VolumeCard(
            root,
            volume=vols[1],
            already_exists=False,
            image_cache=cache,
            on_toggle=lambda: toggles.append(2),
            on_source_change=lambda vk, sid: changes.append((vk, sid)),
        )

        # Card 1 has multiple sources -> dropdown present; Card 2 has 1 source -> no dropdown
        assert card1.source_menu is not None
        assert card2.source_menu is None

        card1._toggle_details()  # expand chapter preview
        assert card1.details_box is not None
        assert "Tome 1" in card1.details_box.cget("text")

        md_label = card1._source_id_to_label["mangadex"]  # noqa: SLF001
        card1._on_source_selected(md_label)  # noqa: SLF001

        assert vols[0].selected_source == "mangadex"
        assert [c.id for c in vols[0].chapters] == ["md-ch1", "md-ch2"]
        assert changes == [("1", "mangadex")]
        assert "2 ch." in card1.info_label.cget("text")
        assert "Ch. 1" in card1.details_box.cget("text")
        assert len(toggles) == 1
    finally:
        cache.shutdown()
        root.destroy()
