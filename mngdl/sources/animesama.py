"""Anime-Sama (anime-sama.tv) French scanlation source."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

from ..models import ChapterInfo, MangaInfo, VolumeCover
from ..utils import normalize_chapter_number
from .base import BaseMangaSource, SourceError

ANIME_SAMA_BASE = "https://anime-sama.tv"

_PANNEAU_RE = re.compile(
    r'panneauScan\(\s*["\']([^"\']+)["\']\s*,\s*["\']([^"\']+)["\']\s*\)'
)
_CMD_RE = re.compile(
    r"\b(resetListe|creerListe|newSP|newSPF|finirListe)\(\s*([^)]*)\)"
)
_NUM_RE = re.compile(r"(\d+(?:[.,]\d+)?)")


def _strip_comments(text: str) -> str:
    """Remove HTML and JS comments without breaking https:// URLs."""
    cleaned = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"(?<!:)//[^\n]*", "", cleaned)
    return cleaned


def _parse_anime_sama_chapter_labels(script_text: str, nb_chap_map: dict[str, Any]) -> list[tuple[int, str, str, int]]:
    """Simulate Anime-Sama's scans.js custom list builder to map folder_idx -> (ch_num, label, pages)."""
    clean_js = _strip_comments(script_text)
    max_folder = 0
    for k in nb_chap_map:
        if str(k).isdigit():
            max_folder = max(max_folder, int(k))
    if max_folder <= 0:
        return []

    cmds = _CMD_RE.findall(clean_js)
    # Ignore function definition signatures if matched
    cmds = [
        (fn, arg.strip())
        for fn, arg in cmds
        if not any(kw in arg for kw in ("debut", "fin", "special", "spe"))
    ]

    entries: list[str] = []
    chap_retards = 0
    has_custom = any(fn != "resetListe" for fn, _ in cmds)

    if not has_custom:
        entries = [f"Chapitre {i}" for i in range(1, max_folder + 1)]
    else:
        for fn, arg in cmds:
            if fn == "resetListe":
                entries.clear()
                chap_retards = 0
            elif fn == "creerListe":
                parts = [p.strip() for p in arg.split(",")]
                if len(parts) == 2 and parts[0].lstrip("-").isdigit() and parts[1].lstrip("-").isdigit():
                    start, end = int(parts[0]), int(parts[1])
                    for i in range(start, end + 1):
                        entries.append(f"Chapitre {i}")
            elif fn == "newSP":
                val = arg.strip().strip("\"'")
                entries.append(f"Chapitre {val}")
                chap_retards += 1
            elif fn == "newSPF":
                val = arg.strip().strip("\"'")
                entries.append(val)
                chap_retards += 1
            elif fn == "finirListe":
                if arg.lstrip("-").isdigit():
                    start = int(arg)
                    end = max_folder - chap_retards
                    for i in range(start, end + 1):
                        entries.append(f"Chapitre {i}")

    result: list[tuple[int, str, str, int]] = []
    for idx, label in enumerate(entries, start=1):
        pages_raw = nb_chap_map.get(str(idx))
        try:
            pages = int(pages_raw or 0)
        except (TypeError, ValueError):
            pages = 0
        if pages <= 0:
            continue
        m_num = _NUM_RE.search(label)
        ch_num = normalize_chapter_number(m_num.group(1).replace(",", ".")) if m_num else ""
        result.append((idx, ch_num, label, pages))
    return result


class AnimeSamaSource(BaseMangaSource):
    """French manga scan source powered by anime-sama.tv catalog & /s2/scans/ API."""

    source_id = "animesama"
    display_name = "Anime-Sama (VF)"
    supported_languages = ("fr",)

    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 18) -> None:
        super().__init__(session=session, timeout=timeout)

    def _get_json(self, url: str, params: Optional[dict[str, str]] = None, referer: Optional[str] = None) -> dict[str, Any]:
        self._ensure_https(url)
        headers = {"Referer": referer} if referer else None
        try:
            resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise SourceError("Réponse JSON inattendue d'Anime-Sama.")
            return data
        except (requests.RequestException, ValueError) as exc:
            raise SourceError(f"Erreur réseau Anime-Sama ({url}): {exc}") from exc

    def search(
        self,
        query: str,
        language: str,
        allow_suggestive: bool = True,
        limit: int = 20,
    ) -> list[MangaInfo]:
        cleaned = (query or "").strip()
        params: dict[str, str] = {"type[]": "Scans"}
        if cleaned:
            params["search"] = cleaned
        html = self._get_text(f"{ANIME_SAMA_BASE}/catalogue/", params=params)
        soup = BeautifulSoup(html, "html.parser")

        results: list[MangaInfo] = []
        seen: set[str] = set()

        for card in soup.select(".as-carte-oeuvre"):
            link = card.select_one("a.as-carte-lien[href], a[href*='/catalogue/']")
            raw_url = (card.get("data-url") or (link.get("href") if link else "") or "").strip()
            if not raw_url:
                continue
            full_url = urljoin(ANIME_SAMA_BASE, raw_url).rstrip("/") + "/"
            if full_url in seen:
                continue
            seen.add(full_url)

            title = (card.get("data-nom") or "").strip()
            if not title:
                t_el = card.select_one(".as-carte-titre, h2, h3")
                title = t_el.get_text(" ", strip=True) if t_el else ""
            if not title:
                continue

            img = card.select_one(".as-carte-image img, img")
            cover_url = None
            if img and (img.get("src") or img.get("data-src")):
                cover_url = urljoin(ANIME_SAMA_BASE, (img.get("src") or img.get("data-src") or "").strip())
            elif card.get("data-img"):
                cover_url = urljoin(ANIME_SAMA_BASE, str(card.get("data-img")).strip())

            results.append(
                MangaInfo(
                    id=full_url,
                    title=title,
                    source_id=self.source_id,
                    source_url=full_url,
                    direct_cover_url=cover_url,
                    available_languages=["fr"],
                )
            )
            if len(results) >= limit:
                break

        return results

    def load_series(
        self,
        manga: MangaInfo,
        language: str,
        allow_suggestive: bool = True,
    ) -> tuple[MangaInfo, list[ChapterInfo], dict[str, list[VolumeCover]]]:
        series_url = (manga.source_url or manga.id).rstrip("/") + "/"
        html = self._get_text(series_url, referer=f"{ANIME_SAMA_BASE}/catalogue/")
        soup = BeautifulSoup(html, "html.parser")

        t_el = soup.select_one("#titreOeuvre")
        if t_el and t_el.get_text(strip=True):
            manga.title = t_el.get_text(" ", strip=True)

        alt_el = soup.select_one("#titreAlter")
        if alt_el and alt_el.get_text(strip=True):
            for idx, part in enumerate(alt_el.get_text(" ", strip=True).split(",")):
                cleaned_alt = part.strip()
                if cleaned_alt and cleaned_alt.lower() != manga.title.lower():
                    manga.alt_titles[f"alt_{idx}"] = cleaned_alt

        for h2 in soup.select("h2"):
            heading = h2.get_text(" ", strip=True).lower()
            nxt = h2.find_next_sibling()
            if not nxt:
                continue
            txt = nxt.get_text(" ", strip=True)
            if "synopsis" in heading and txt and not manga.descriptions.get("fr"):
                manga.descriptions["fr"] = txt
            elif "genre" in heading and txt and not manga.tags:
                manga.tags = [g.strip() for g in txt.split(",") if g.strip()]

        cov_el = soup.select_one("#coverOeuvre")
        if cov_el and cov_el.get("src") and not manga.direct_cover_url:
            manga.direct_cover_url = urljoin(ANIME_SAMA_BASE, cov_el["src"].strip())

        clean_html = _strip_comments(html)
        raw_panels = _PANNEAU_RE.findall(clean_html)

        # Keep main VF scan panels (primary scan/vf + B&W/color variants), avoiding spin-off panels
        chosen_panels: list[tuple[str, str]] = []
        for label, path in raw_panels:
            norm_path = path.strip("/")
            lower_label = label.lower()
            lower_path = norm_path.lower()
            if not lower_path.endswith("/vf") and "/vf" not in lower_path:
                continue
            if lower_path == "scan/vf" or "noir" in lower_path or "couleur" in lower_path or "scan" in lower_label:
                chosen_panels.append((label.strip(), norm_path))
        if not chosen_panels:
            for label, path in raw_panels:
                if "/vf" in path.lower() or path.lower().endswith("vf"):
                    chosen_panels.append((label.strip(), path.strip("/")))
                    break

        # Prefer B&W / standard Scans before colored variants when deduplicating chapters
        chosen_panels.sort(key=lambda item: (1 if "couleur" in item[0].lower() else 0, item[1]))

        chapters: list[ChapterInfo] = []
        for panel_label, panel_path in chosen_panels:
            panel_url = urljoin(series_url, panel_path + "/")
            try:
                panel_html = self._get_text(panel_url, referer=series_url)
            except SourceError:
                continue

            panel_soup = BeautifulSoup(panel_html, "html.parser")
            oeuvre_el = panel_soup.select_one("#titreOeuvre")
            oeuvre_name = oeuvre_el.get_text(strip=True) if oeuvre_el else manga.title
            if not oeuvre_name:
                continue

            try:
                nb_map = self._get_json(
                    f"{ANIME_SAMA_BASE}/s2/scans/get_nb_chap_et_img.php",
                    params={"oeuvre": oeuvre_name},
                    referer=panel_url,
                )
            except SourceError:
                continue

            group_label = (
                "Anime-Sama"
                if panel_label.lower() in ("scans", "scan")
                else f"Anime-Sama ({panel_label})"
            )
            for folder_idx, ch_num, ch_label, pages in _parse_anime_sama_chapter_labels(panel_html, nb_map):
                chapters.append(
                    ChapterInfo(
                        id=f"{oeuvre_name}||{folder_idx}||{pages}",
                        volume="",
                        chapter=ch_num,
                        title=ch_label,
                        language="fr",
                        pages=pages,
                        source_id=self.source_id,
                        scanlation_group=group_label,
                        referer=panel_url,
                    )
                )

        return manga, chapters, {}

    def get_chapter_image_urls(self, chapter: ChapterInfo, quality: str = "data") -> list[str]:
        parts = chapter.id.split("||")
        if len(parts) != 3:
            raise SourceError(f"Identifiant de chapitre Anime-Sama invalide: {chapter.id}")
        oeuvre_name, folder_idx, pages_str = parts
        try:
            nb_pages = int(pages_str)
        except ValueError as exc:
            raise SourceError(f"Nombre de pages invalide sur Anime-Sama: {pages_str}") from exc
        if nb_pages <= 0:
            raise SourceError(f"Aucune image disponible sur Anime-Sama pour {chapter.title or chapter.id}.")

        encoded_oeuvre = quote(oeuvre_name, safe="")
        return [
            f"{ANIME_SAMA_BASE}/s2/scans/{encoded_oeuvre}/{folder_idx}/{page}.jpg"
            for page in range(1, nb_pages + 1)
        ]
