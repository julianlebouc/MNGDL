"""Unit tests for local CBZ library scanning, ComicInfo.xml parsing, and missing volume detection."""

from __future__ import annotations

import zipfile
from pathlib import Path

from mngdl.library import (
    compute_missing_volumes,
    extract_cbz_cover_image,
    parse_volume_from_filename,
    scan_library_folder,
)

FAKE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
    b"\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_parse_volume_from_filename_variants() -> None:
    assert parse_volume_from_filename("Berserk - Volume 01.cbz") == (1, "Volume 1", False)
    assert parse_volume_from_filename("Berserk - Tome 12.cbz") == (12, "Volume 12", False)
    assert parse_volume_from_filename("One Piece Vol. 3.cbz") == (3, "Volume 3", False)
    assert parse_volume_from_filename("Naruto v07.cbz") == (7, "Volume 7", False)
    assert parse_volume_from_filename("Berserk - Uncategorized.cbz") == (None, "Uncategorized", True)
    assert parse_volume_from_filename("Berserk - Pack 02.cbz") == (None, "Pack 2", True)


def test_compute_missing_volumes() -> None:
    assert compute_missing_volumes([1, 2, 4]) == [3]
    assert compute_missing_volumes([1, 2, 4], official_total=6) == [3, 5, 6]
    assert compute_missing_volumes([1, 2, 3], official_total=3) == []
    assert compute_missing_volumes([]) == []


def test_scan_library_folder_and_cover_extraction(tmp_path: Path) -> None:
    berserk_dir = tmp_path / "Berserk"
    berserk_dir.mkdir()

    xml = (
        "<ComicInfo>"
        "<Series>Berserk</Series>"
        "<Volume>1</Volume>"
        "<Count>5</Count>"
        "<Writer>Kentaro Miura</Writer>"
        "<Genre>Dark Fantasy</Genre>"
        "<PageCount>200</PageCount>"
        "<LanguageISO>en</LanguageISO>"
        "</ComicInfo>"
    ).encode("utf-8")

    with zipfile.ZipFile(berserk_dir / "Berserk - Volume 01.cbz", "w") as zf:
        zf.writestr("00000_cover.png", FAKE_PNG)
        zf.writestr("ComicInfo.xml", xml)

    with zipfile.ZipFile(berserk_dir / "Berserk - Volume 03.cbz", "w") as zf:
        zf.writestr("00001.png", FAKE_PNG)

    with zipfile.ZipFile(berserk_dir / "Berserk - Uncategorized.cbz", "w") as zf:
        zf.writestr("00001.png", FAKE_PNG)

    series_list = scan_library_folder(tmp_path)
    assert len(series_list) == 1
    ser = series_list[0]
    assert ser.title == "Berserk"
    assert ser.owned_volume_numbers == [1, 3]
    assert ser.official_total_volumes == 5
    assert ser.missing_volume_numbers == [2, 4, 5]
    assert len(ser.uncategorized_files) == 1
    assert ser.writers == "Kentaro Miura"
    assert ser.genres == "Dark Fantasy"
    assert ser.language == "en"
    assert ser.file_count == 3

    img = extract_cbz_cover_image(ser.cover_source_cbz)  # type: ignore[arg-type]
    assert img is not None and img.size == (1, 1)
