"""End-to-end mocked tests for CBZ archive construction."""

from __future__ import annotations

import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mngdl.cbz_builder import DownloadCancelled, build_volume_cbz
from mngdl.models import AniListMetadata, ChapterInfo, MangaInfo, VolumeCover, VolumeGroup

FAKE_JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_build_volume_cbz_creates_valid_archive(tmp_path: Path) -> None:
    client = MagicMock()
    client.get_chapter_image_urls.side_effect = [
        ["https://cdn.example/ch1_p1.jpg", "https://cdn.example/ch1_p2.png"],
        ["https://cdn.example/ch2_p1.jpg"],
    ]

    def fake_download(url: str, max_bytes: int = 40 * 1024 * 1024) -> bytes:
        if "cov" in url or url.endswith(".jpg"):
            return FAKE_JPG
        return FAKE_PNG

    client.download_bytes.side_effect = fake_download

    manga = MangaInfo(id="m1", title="Test Series", authors=["Auteur X"], year=2021)
    volume = VolumeGroup(
        volume_key="1",
        display_name="Volume 1",
        chapters=[
            ChapterInfo(id="c1", volume="1", chapter="1", title="One", language="fr", pages=2, scanlation_group="TeamFR"),
            ChapterInfo(id="c2", volume="1", chapter="2", title="Two", language="fr", pages=1, scanlation_group="TeamFR"),
        ],
        cover=VolumeCover(volume="1", locale="fr", filename="cov.jpg", manga_id="m1"),
    )
    anilist = AniListMetadata(id=1, genres=["Adventure"], total_volumes=5)

    cbz_path = build_volume_cbz(
        manga=manga,
        volume=volume,
        output_dir=tmp_path,
        language="fr",
        client=client,
        include_cover=True,
        anilist=anilist,
    )

    assert cbz_path.exists()
    assert cbz_path.name == "Test Series - Volume 01.cbz"
    assert not cbz_path.with_suffix(".cbz.part").exists()

    with zipfile.ZipFile(cbz_path, "r") as zf:
        names = zf.namelist()
        assert names == ["00000_cover.jpg", "00001.jpg", "00002.png", "00003.jpg", "ComicInfo.xml"]
        xml_root = ET.fromstring(zf.read("ComicInfo.xml"))
        assert xml_root.findtext("PageCount") == "4"
        assert xml_root.findtext("Volume") == "1"
        assert xml_root.findtext("LanguageISO") == "fr"
        assert xml_root.findtext("Genre") == "Adventure"


def test_build_volume_cbz_cancellation_cleans_part_file(tmp_path: Path) -> None:
    client = MagicMock()
    cancel_event = threading.Event()
    cancel_event.set()

    manga = MangaInfo(id="m1", title="Cancelled Series")
    volume = VolumeGroup(
        volume_key="1",
        display_name="Volume 1",
        chapters=[ChapterInfo(id="c1", volume="1", chapter="1", title="One", language="fr", pages=1)],
    )

    with pytest.raises(DownloadCancelled):
        build_volume_cbz(
            manga=manga,
            volume=volume,
            output_dir=tmp_path,
            language="fr",
            client=client,
            cancel_event=cancel_event,
        )

    series_dir = tmp_path / "Cancelled Series"
    assert list(series_dir.glob("*.part")) == []
    assert list(series_dir.glob("*.cbz")) == []
