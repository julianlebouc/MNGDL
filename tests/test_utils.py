"""Tests for mngdl.utils (sanitization, volume grouping, image detection, ComicInfo.xml)."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from mngdl.models import AniListMetadata, AppSettings, ChapterInfo, MangaInfo, VolumeCover
from mngdl.utils import (
    LANGUAGE_LABELS,
    build_comic_info_xml,
    detect_image_extension,
    format_volume_display,
    format_volume_filename,
    group_chapters_by_volume,
    natural_number_key,
    normalize_title_key,
    pick_best_cover,
    sanitize_filename,
)


def test_sanitize_filename_windows_rules() -> None:
    assert sanitize_filename('Chainsaw Man: Part 1 / <Test>?*') == "Chainsaw Man_ Part 1 _ _Test___"
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("  ... ") == "Manga"
    assert sanitize_filename("Title...") == "Title"


def test_natural_number_key_order() -> None:
    keys = ["10", "2", "1", "10.5", ""]
    assert sorted(keys, key=natural_number_key) == ["1", "2", "10", "10.5", ""]


def test_format_volume_filename() -> None:
    assert format_volume_display("1") == "Volume 1"
    assert format_volume_display("") == "Uncategorized (No Volume)"
    assert format_volume_display("Pack 01") == "Uncategorized — Pack 01"
    assert format_volume_filename("Berserk", "1") == "Berserk - Volume 01.cbz"
    assert format_volume_filename("Berserk", "12") == "Berserk - Volume 12.cbz"
    assert format_volume_filename("Berserk", "") == "Berserk - Uncategorized.cbz"


def test_default_settings_and_manga_languages() -> None:
    settings = AppSettings()
    assert settings.language == "en"
    assert {"en", "fr", "es", "de", "ja"}.issubset(set(LANGUAGE_LABELS.keys()))


def test_detect_image_extension_magic_bytes() -> None:
    assert detect_image_extension(b"\xff\xd8\xff\xe0" + b"\x00" * 16) == ".jpg"
    assert detect_image_extension(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16) == ".png"
    assert detect_image_extension(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8) == ".webp"
    assert detect_image_extension(b"GIF89a" + b"\x00" * 16) == ".gif"
    assert detect_image_extension(b"<html><body>404</body></html>") is None


def test_group_chapters_by_volume_deduplication_and_external() -> None:
    chapters = [
        ChapterInfo(id="c1a", volume="1", chapter="1", title="A", language="fr", pages=20, scanlation_group="TeamA"),
        ChapterInfo(id="c1b", volume="1", chapter="1", title="A", language="fr", pages=21, scanlation_group="TeamB"),
        ChapterInfo(id="c2a", volume="1", chapter="2", title="B", language="fr", pages=19, scanlation_group="TeamA"),
        ChapterInfo(
            id="c3ext",
            volume="2",
            chapter="10",
            title="Ext",
            language="fr",
            pages=0,
            scanlation_group="MangaPlus",
            external_url="https://mangaplus.shueisha.co.jp/123",
        ),
        ChapterInfo(id="c4", volume="", chapter="99", title="Latest", language="fr", pages=18, scanlation_group="TeamA"),
    ]
    covers = {
        "1": [
            VolumeCover(volume="1", locale="ja", filename="ja.jpg", manga_id="m1"),
            VolumeCover(volume="1", locale="fr", filename="fr.jpg", manga_id="m1"),
        ]
    }
    groups = group_chapters_by_volume(chapters, covers_by_volume=covers, preferred_lang="fr")
    assert [g.volume_key for g in groups] == ["1", "2", ""]

    vol1 = groups[0]
    assert vol1.downloadable_count == 2
    assert vol1.duplicate_count == 1
    assert vol1.chapters[0].scanlation_group == "TeamA"  # TeamA appears twice, TeamB once
    assert vol1.cover is not None and vol1.cover.locale == "fr"

    vol2 = groups[1]
    assert vol2.downloadable_count == 0
    assert len(vol2.external_chapters) == 1

    # Preferred group override works
    groups_pref = group_chapters_by_volume(chapters, preferred_lang="fr", preferred_group="TeamB")
    assert groups_pref[0].chapters[0].scanlation_group == "TeamB"


def test_pick_best_cover_priority() -> None:
    covers = [
        VolumeCover(volume="1", locale="kk", filename="kk.jpg", manga_id="m1"),
        VolumeCover(volume="1", locale="en", filename="en.jpg", manga_id="m1"),
        VolumeCover(volume="1", locale="ja", filename="ja.jpg", manga_id="m1"),
    ]
    assert pick_best_cover(covers, "fr").locale == "ja"
    assert pick_best_cover(covers, "en").locale == "en"


def test_build_comic_info_xml_valid_and_complete() -> None:
    manga = MangaInfo(
        id="m-123",
        title="Chainsaw Man",
        alt_titles={"fr": "Chainsaw Man FR"},
        descriptions={"fr": "<p>Denji <b>chasseur</b> de démons.</p>"},
        authors=["Tatsuki Fujimoto"],
        artists=["Tatsuki Fujimoto"],
        tags=["Action", "Dark Fantasy"],
        year=2018,
    )
    vol_groups = group_chapters_by_volume(
        [ChapterInfo(id="c1", volume="1", chapter="1", title="Ch1", language="fr", pages=50, scanlation_group="TeamFR")],
        preferred_lang="fr",
    )
    al = AniListMetadata(
        id=105778,
        site_url="https://anilist.co/manga/105778",
        genres=["Action", "Horror"],
        total_volumes=11,
        average_score=86,
        month=12,
        day=3,
    )
    xml_bytes = build_comic_info_xml(manga, vol_groups[0], language="fr", page_count=51, anilist=al)
    root = ET.fromstring(xml_bytes)
    assert root.tag == "ComicInfo"
    assert root.findtext("Series") == "Chainsaw Man FR"
    assert root.findtext("Volume") == "1"
    assert root.findtext("Count") == "11"
    assert root.findtext("Writer") == "Tatsuki Fujimoto"
    assert root.findtext("LanguageISO") == "fr"
    assert root.findtext("PageCount") == "51"
    assert root.findtext("Manga") == "YesAndRightToLeft"
    assert root.findtext("Summary") == "Denji chasseur de démons."
    assert root.findtext("CommunityRating") == "4.3"


def test_normalize_title_key_and_gap_interpolation() -> None:
    assert normalize_title_key("L'Attaque des Titans [Scantrad] (VF)") == "l attaque des titans"
    assert normalize_title_key("Yofukashi no Uta: Rakuen-hen") != normalize_title_key("Yofukashi no Uta")

    chapters = [
        ChapterInfo(id="v1", volume="1", chapter="", title="Volume 1", language="fr", pages=-1, source_id="sushiscan", is_volume_bundle=True),
        ChapterInfo(id="v2", volume="2", chapter="", title="Volume 2", language="fr", pages=-1, source_id="sushiscan", is_volume_bundle=True),
        ChapterInfo(id="c10", volume="", chapter="10", title="Ch 10", language="fr", pages=18, source_id="animesama"),
        ChapterInfo(id="c11", volume="", chapter="11", title="Ch 11", language="fr", pages=18, source_id="animesama"),
        ChapterInfo(id="c23", volume="", chapter="23", title="Ch 23", language="fr", pages=18, source_id="animesama"),
        ChapterInfo(id="c24.5", volume="", chapter="24.5", title="Bonus", language="fr", pages=6, source_id="animesama"),
        ChapterInfo(id="c25", volume="", chapter="25", title="Ch 25", language="fr", pages=18, source_id="animesama"),
    ]
    # Gap 11 is between Vol 1/2 native bundles (9->1, 10->1, 23->2), 24.5 is inside Vol 2/3 -> both resolved cleanly!
    mapping = {"9": "1", "10": "1", "23": "2", "25": "3", "24": "3"}
    groups = group_chapters_by_volume(chapters, chapter_to_volume=mapping, preferred_lang="fr")
    assert [g.volume_key for g in groups] == ["1", "2", "3"]
    assert [c.chapter for c in groups[2].chapters] == ["24", "24.5", "25"] or [c.chapter for c in groups[2].chapters] == ["24.5", "25"]
