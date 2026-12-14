"""Persistent JSON settings storage."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .models import AppSettings


def default_output_dir() -> Path:
    return Path.home() / "Downloads" / "Mangas"


def config_path() -> Path:
    return Path.home() / ".mngdl_settings.json"


def load_settings(path: Path | None = None) -> AppSettings:
    target = path or config_path()
    settings = AppSettings(output_dir=str(default_output_dir()))
    if not target.exists():
        return settings
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key in asdict(settings).keys():
                if key in raw and raw[key] is not None:
                    setattr(settings, key, raw[key])
    except (OSError, ValueError):
        pass
    if not settings.output_dir:
        settings.output_dir = str(default_output_dir())
    return settings


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    target = path or config_path()
    try:
        target.write_text(json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
