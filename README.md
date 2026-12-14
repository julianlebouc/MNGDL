# MNGDL — Téléchargeur Multi-Sources de Volumes Manga (.cbz)

Application graphique légère pour Windows (Python + CustomTkinter) permettant de rechercher des mangas sur **plusieurs sources** selon la langue, sélectionner des **volumes** (natifs ou chapitres concaténés automatiquement par tome), enrichir les métadonnées (`ComicInfo.xml`) et enregistrer des archives `.cbz` prêtes pour vos lecteurs (Kavita, Komga, CDisplayEx, Mihon, liseuses).

## Sources intégrées

- **Toutes combinées (Auto)** : interroge simultanément toutes les sources compatibles avec la langue choisie, fusionne les résultats par titre (avec correspondance multi-titres) et **combine leurs chapitres/volumes en une liste unique de tomes** :
  - **Français (`fr`)** : **Anime-Sama (VF)**, **SushiScan (VF)** (volumes complets natifs + chapitres), **MangasKai (VF)**, **Scan-VF (VF)**, **Lelmanga (VF)**, **LelscanFR (VF)**, **Manga-Scantrad (VF)**, **SolarisScans (VF)**, **BlossomScans (VF)**, **BigSolo (VF)**, **PoseidonScans (VF)**, **Pantheon-Scan (VF)**, **FMTeam (VF)**, **Manga-Corporation (VF)**, **FuryoSociety (VF)**, **ScantradUnion (VF)**, **AstralManga (VF)**, **PunkRecordz (VF)**, **DassouScan (VF)**, **YureiScan (VF)**, **TeamScanR (VF)**, **LanorTrad (VF)**, **MangaDex**.
  - **Anglais (`en`)** : **MangaDex**, **WeebCentral (EN)**, **MangaKatana (EN)**, **MangaPill (EN)**, **FlameComics (EN)**, **TCBScans (EN)**.
  - **Autres langues (`es`, `de`, `it`, `pt-br`, `ja`, etc.)** : **MangaDex**.
- **Mapping automatique des tomes** : pour les sources qui listent uniquement les chapitres (WeebCentral, MangaPill, FMTeam, chapitres récents SushiScan), MNGDL interroge automatiquement l'agrégat MangaDex + AniList pour regrouper les chapitres dans leurs tomes officiels, récupérer les couvertures de tomes et remplir `ComicInfo.xml`.
- **Découpage optionnel des hors-tomes** : possibilité de regrouper les chapitres sans volume attribué par paquets de 10, 15 ou 20 chapitres.

## Lancement

1. Installer les dépendances :
   ```bash
   pip install -r requirements.txt
   ```
2. Lancer l'application via `launch.bat` ou :
   ```bash
   python main.py
   ```

## Tests

```bash
python -m pytest -v
```
