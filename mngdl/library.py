"""Local CBZ manga library scanner, ComicInfo.xml reader, and missing-volume detector."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image

_VOL_FILENAME_RE = re.compile(
    r"(?:^|[\s\-_.])(?:volume|tome|vol\.?|t\.?)\s*0*(\d+(?:\.\d+)?)\b"
    r"|(?:^|[\s\-_])v0*(\d+(?:\.\d+)?)\b",
    re.IGNORECASE,
)
_UNCAT_RE = re.compile(r"(?:uncategorized|hors[-_\s]?tome|pack\s*\d+)", re.IGNORECASE)
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


@dataclass
class LocalVolumeFile:
    """Represents a single local .cbz archive on disk."""

    path: Path
    filename: str
    volume_number: Optional[int]  # Integer volume number if standard volume, else None
    volume_label: str  # e.g. "Volume 1", "Volume 1.5", "Uncategorized", or stem
    size_bytes: int
    page_count: Optional[int] = None
    official_total_volumes: Optional[int] = None


@dataclass
class LocalMangaSeries:
    """Aggregated local manga series scanned from a folder on disk."""

    title: str
    folder_path: Path
    volumes: list[LocalVolumeFile] = field(default_factory=list)
    owned_volume_numbers: list[int] = field(default_factory=list)
    missing_volume_numbers: list[int] = field(default_factory=list)
    uncategorized_files: list[LocalVolumeFile] = field(default_factory=list)
    official_total_volumes: Optional[int] = None
    writers: str = ""
    genres: str = ""
    summary: str = ""
    language: str = ""
    total_size_bytes: int = 0
    cover_source_cbz: Optional[Path] = None

    @property
    def file_count(self) -> int:
        return len(self.volumes)

    @property
    def total_size_mb(self) -> float:
        return self.total_size_bytes / (1024 * 1024)


def parse_volume_from_filename(filename: str) -> tuple[Optional[int], str, bool]:
    """Extract (int_volume, display_label, is_uncategorized) from a CBZ filename."""
    stem = Path(filename).stem
    if _UNCAT_RE.search(stem):
        m_pack = re.search(r"(pack\s*0*(\d+))", stem, re.IGNORECASE)
        if m_pack:
            return None, f"Pack {int(m_pack.group(2))}", True
        return None, "Uncategorized", True

    m = _VOL_FILENAME_RE.search(stem)
    if m:
        raw_num = m.group(1) or m.group(2)
        if raw_num:
            if "." in raw_num:
                return None, f"Volume {raw_num}", False
            vol_int = int(raw_num)
            return vol_int, f"Volume {vol_int}", False

    return None, stem, True


def compute_missing_volumes(
    owned_numbers: list[int],
    official_total: Optional[int] = None,
) -> list[int]:
    """Compute missing integer volume numbers from owned numbers and optional official total."""
    if not owned_numbers and not official_total:
        return []
    owned_set = {n for n in owned_numbers if n > 0}
    if not owned_set and official_total:
        return list(range(1, official_total + 1))
    upper = max(owned_set) if owned_set else 0
    if official_total and official_total > upper:
        upper = official_total
    if upper <= 0:
        return []
    return [n for n in range(1, upper + 1) if n not in owned_set]


def _read_comic_info_summary(cbz_path: Path) -> dict[str, str]:
    """Safely read key fields from ComicInfo.xml inside a CBZ archive without extracting images."""
    meta: dict[str, str] = {}
    try:
        with zipfile.ZipFile(cbz_path, "r") as zf:
            names = zf.namelist()
            xml_name = next((n for n in names if n.lower().endswith("comicinfo.xml")), None)
            if not xml_name:
                return meta
            raw = zf.read(xml_name)
            root = ET.fromstring(raw)
            for tag in ("Series", "Volume", "Count", "Writer", "Genre", "Summary", "LanguageISO", "PageCount"):
                val = root.findtext(tag)
                if val and val.strip():
                    meta[tag] = val.strip()
    except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError):
        pass
    return meta


def extract_cbz_cover_image(cbz_path: Path) -> Optional[Image.Image]:
    """Load the cover (or first page) PIL image from a local CBZ archive."""
    try:
        with zipfile.ZipFile(cbz_path, "r") as zf:
            img_names = sorted(
                n for n in zf.namelist() if Path(n).suffix.lower() in _IMAGE_EXTS and not n.endswith("/")
            )
            if not img_names:
                return None
            cover_name = next((n for n in img_names if "cover" in Path(n).stem.lower()), img_names[0])
            raw = zf.read(cover_name)
            return Image.open(io.BytesIO(raw)).convert("RGB")
    except (OSError, zipfile.BadZipFile, ValueError):
        return None


def scan_library_folder(root_dir: Path, read_metadata: bool = True) -> list[LocalMangaSeries]:
    """Scan a root manga folder for series subdirectories (and root CBZs) and detect missing volumes."""
    if not root_dir.exists() or not root_dir.is_dir():
        return []

    series_buckets: dict[str, tuple[Path, list[Path]]] = {}

    try:
        entries = sorted(root_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    for entry in entries:
        if entry.is_dir():
            try:
                cbz_files = sorted(
                    (f for f in entry.iterdir() if f.is_file() and f.suffix.lower() == ".cbz"),
                    key=lambda p: p.name.lower(),
                )
            except OSError:
                cbz_files = []
            if cbz_files:
                series_buckets[entry.name] = (entry, cbz_files)
        elif entry.is_file() and entry.suffix.lower() == ".cbz":
            # Group loose root CBZ files by stripped series prefix if present
            series_name = re.split(r"\s+-\s+(?:volume|tome|vol\.?|uncategorized|hors[-_\s]?tome|pack)\b", entry.stem, maxsplit=1, flags=re.IGNORECASE)[0].strip() or entry.stem
            if series_name not in series_buckets:
                series_buckets[series_name] = (root_dir, [])
            series_buckets[series_name][1].append(entry)

    results: list[LocalMangaSeries] = []
    for folder_title, (folder_path, cbz_files) in sorted(series_buckets.items(), key=lambda kv: kv[0].lower()):
        vol_files: list[LocalVolumeFile] = []
        owned_nums: list[int] = []
        uncat_files: list[LocalVolumeFile] = []
        total_bytes = 0
        official_total: Optional[int] = None
        series_meta: dict[str, str] = {}

        for idx, cbz_path in enumerate(cbz_files):
            try:
                size_bytes = cbz_path.stat().st_size
            except OSError:
                size_bytes = 0
            total_bytes += size_bytes

            vol_int, vol_label, is_uncat = parse_volume_from_filename(cbz_path.name)

            # Read ComicInfo.xml from the first archive (and any missing Count/Volume info)
            page_count: Optional[int] = None
            file_total: Optional[int] = None
            if read_metadata and (idx == 0 or vol_int is None or official_total is None):
                xml_meta = _read_comic_info_summary(cbz_path)
                if idx == 0:
                    series_meta = xml_meta
                elif xml_meta:
                    for k, v in xml_meta.items():
                        series_meta.setdefault(k, v)
                if "Volume" in xml_meta and vol_int is None and not is_uncat:
                    try:
                        vol_int = int(xml_meta["Volume"])
                        vol_label = f"Volume {vol_int}"
                    except ValueError:
                        pass
                if "Count" in xml_meta:
                    try:
                        file_total = int(xml_meta["Count"])
                        if file_total > 0:
                            official_total = max(official_total or 0, file_total)
                    except ValueError:
                        pass
                if "PageCount" in xml_meta:
                    try:
                        page_count = int(xml_meta["PageCount"])
                    except ValueError:
                        pass

            lv = LocalVolumeFile(
                path=cbz_path,
                filename=cbz_path.name,
                volume_number=vol_int,
                volume_label=vol_label,
                size_bytes=size_bytes,
                page_count=page_count,
                official_total_volumes=file_total,
            )
            vol_files.append(lv)
            if vol_int is not None:
                owned_nums.append(vol_int)
            elif is_uncat:
                uncat_files.append(lv)

        # Sort volumes naturally: numbered volumes first, then uncategorized
        vol_files.sort(key=lambda v: (0 if v.volume_number is not None else 1, v.volume_number or 999999, v.filename.lower()))
        unique_owned = sorted(set(owned_nums))
        missing = compute_missing_volumes(unique_owned, official_total)

        results.append(
            LocalMangaSeries(
                title=series_meta.get("Series") or folder_title,
                folder_path=folder_path,
                volumes=vol_files,
                owned_volume_numbers=unique_owned,
                missing_volume_numbers=missing,
                uncategorized_files=uncat_files,
                official_total_volumes=official_total,
                writers=series_meta.get("Writer", ""),
                genres=series_meta.get("Genre", ""),
                summary=series_meta.get("Summary", ""),
                language=series_meta.get("LanguageISO", ""),
                total_size_bytes=total_bytes,
                cover_source_cbz=vol_files[0].path if vol_files else None,
            )
        )

    return results
