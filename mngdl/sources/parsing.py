"""Shared HTML/JSON/label parsing helpers for manga source connectors."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from ..utils import normalize_chapter_number

_VOL_RE = re.compile(r"\b(?:volume|tome|vol\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_CH_RE = re.compile(r"\b(?:chapitre|chapter|ch\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_URL_VOL_RE = re.compile(r"/(?:volume|tome)-(\d+(?:\.\d+)?)", re.IGNORECASE)
_URL_CH_RE = re.compile(r"/(?:chapitre|chapter|ch)-(\d+(?:\.\d+)?)", re.IGNORECASE)


def parse_fr_chapter_label(label: str, url: str = "") -> tuple[str, str, bool]:
    """Extract (volume, chapter, is_volume_bundle) from a French chapter/volume label or URL."""
    vol_m = _VOL_RE.search(label or "") or _URL_VOL_RE.search(url or "")
    ch_m = _CH_RE.search(label or "") or _URL_CH_RE.search(url or "")

    if vol_m and not ch_m:
        return normalize_chapter_number(vol_m.group(1)), "", True

    ch_num = normalize_chapter_number(ch_m.group(1)) if ch_m else ""
    if not ch_num and label:
        m_num = re.search(r"(\d+(?:\.\d+)?)", label)
        ch_num = normalize_chapter_number(m_num.group(1)) if m_num else ""
    if not ch_num and url:
        m_url_num = re.search(r"[-/](\d+(?:\.\d+)?)/?$", url.split("?")[0])
        ch_num = normalize_chapter_number(m_url_num.group(1)) if m_url_num else ""

    vol_num = normalize_chapter_number(vol_m.group(1)) if vol_m else ""
    return vol_num, ch_num, False


def extract_json_array_after(text: str, key: str) -> Optional[list[Any]]:
    """Extract and parse a balanced JSON array value following '\"key\":[' (escaped or raw)."""
    for pattern in (f'"{key}":[', f'\\"{key}\\":['):
        escaped_mode = pattern.startswith('\\"')
        start_idx = 0
        while True:
            pos = text.find(pattern, start_idx)
            if pos == -1:
                break
            arr_start = pos + len(pattern) - 1
            if escaped_mode:
                # Decode one layer of JS string escaping (\\" -> \", \\\\ -> \\, \" -> ")
                segment = re.sub(r'\\(\\|")', lambda m: m.group(1), text[arr_start : arr_start + 500_000])
                candidate = _extract_balanced_bracket(segment, 0)
            else:
                candidate = _extract_balanced_bracket(text, arr_start)
            if candidate is not None:
                try:
                    parsed = json.loads(candidate)
                    if isinstance(parsed, list):
                        return parsed
                except ValueError:
                    pass
            start_idx = pos + len(pattern)
    return None


def _extract_balanced_bracket(text: str, start: int) -> Optional[str]:
    """Slice a balanced `[...]` JSON array starting at `start`, respecting string literals."""
    if start < 0 or start >= len(text) or text[start] != "[":
        return None
    depth = 0
    in_str = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def decode_nuxt3_payload(raw: list[Any], idx: int = 0) -> Any:
    """Resolve indexed references in a Nuxt 3 `#__NUXT_DATA__` JSON array."""
    memo: dict[int, Any] = {}
    tagged = {"ShallowReactive", "Reactive", "Ref", "ShallowRef", "NuxtError"}

    def _resolve(val: Any) -> Any:
        if not isinstance(val, int):
            return val
        if val < 0 or val >= len(raw):
            return None
        if val in memo:
            return memo[val]
        item = raw[val]
        memo[val] = None
        if isinstance(item, list):
            if len(item) == 2 and item[0] in tagged and isinstance(item[1], int):
                resolved = _resolve(item[1])
            else:
                resolved = [_resolve(el) for el in item]
        elif isinstance(item, dict):
            resolved = {k: _resolve(v) for k, v in item.items()}
        else:
            resolved = item
        memo[val] = resolved
        return resolved

    return _resolve(idx)
