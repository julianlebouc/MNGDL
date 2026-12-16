# MNGDL — Multi-Source Manga Volume Downloader (.cbz)

Lightweight desktop application (Python + CustomTkinter) for searching manga across **multiple sources** in your chosen **manga language**, selecting **volumes** (native full-volume bundles or chapters automatically grouped by official volume), enriching metadata (`ComicInfo.xml`), and exporting `.cbz` archives ready for your readers (Kavita, Komga, CDisplayEx, Mihon, e-readers).

## Features

- **3-Tab Workspace**:
  - **Home**: Paginated popular manga discovery (`18` titles per page with dynamic scroll loading) synced with your chosen manga language.
  - **Library**: Local `.cbz` collection explorer — scan your manga folder, inspect `ComicInfo.xml` metadata, and spot missing volumes at a glance.
  - **Downloader**: On-demand multi-source search & volume downloader with automatic volume mapping and `.cbz` export.
- **English Interface, Any Manga Language**: The application UI is in English while allowing you to freely select your preferred **manga language** (`en`, `fr`, `es`, `es-la`, `de`, `it`, `pt-br`, `ja`, `ko`, `zh`, `pl`, `ru`).
- **All Combined (Auto)**: Queries all sources compatible with the selected manga language in parallel, merges matching titles across sources, and **combines their chapters/volumes into a single unified volume list**:
  - **English (`en`)**: **MangaDex**, **WeebCentral (EN)**, **MangaKatana (EN)**, **MangaPill (EN)**, **FlameComics (EN)**, **TCBScans (EN)**.
  - **French (`fr`)**: **Anime-Sama (FR)**, **SushiScan (FR)** (native full volumes + chapters), **MangasKai (FR)**, **Scan-VF (FR)**, **Lelmanga (FR)**, **LelscanFR (FR)**, **Manga-Scantrad (FR)**, **SolarisScans (FR)**, **BlossomScans (FR)**, **BigSolo (FR)**, **PoseidonScans (FR)**, **Pantheon-Scan (FR)**, **FMTeam (FR)**, **Manga-Corporation (FR)**, **FuryoSociety (FR)**, **ScantradUnion (FR)**, **AstralManga (FR)**, **PunkRecordz (FR)**, **DassouScan (FR)**, **YureiScan (FR)**, **TeamScanR (FR)**, **LanorTrad (FR)**, **MangaDex**.
  - **Other languages (`es`, `de`, `it`, `pt-br`, `ja`, etc.)**: **MangaDex**.
- **Automatic Volume Mapping**: For chapter-only sources (WeebCentral, MangaPill, FMTeam, recent SushiScan chapters, etc.), MNGDL automatically queries MangaDex + AniList to group chapters into official volumes, fetch volume covers, and populate `ComicInfo.xml`.
- **Flexible Unassigned Chapter Packing**: Optionally split chapters without an assigned volume into packs of 10, 15, or 20 chapters.

## Getting Started

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Launch the application via `launch.bat` (Windows) or:
   ```bash
   python main.py
   ```

## Tests

```bash
python -m pytest -v
```
