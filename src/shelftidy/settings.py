"""Shelftidy's small settings file: for now, just where the local copy of Open Library is.

It's ``settings.json`` in the user config folder (on Windows,
``%LOCALAPPDATA%\\shelftidy``; on a Mac, ``~/Library/Application Support/shelftidy``).
"""

import json
import os
from pathlib import Path
from typing import Any

from platformdirs import user_config_dir, user_data_dir


def settings_path() -> Path:
    return Path(user_config_dir("shelftidy", appauthor=False)) / "settings.json"


def default_local_copy_folder() -> Path:
    return Path(user_data_dir("shelftidy", appauthor=False)) / "open-library"


def local_copy_folder() -> Path:
    """Where the local copy of Open Library is (or will be) kept."""
    folder = _load().get("local_copy_folder")
    return Path(folder) if isinstance(folder, str) and folder else default_local_copy_folder()


def set_local_copy_folder(folder: Path | None) -> None:
    """Remember ``folder`` for the local copy (None: go back to the default)."""
    settings = _load()
    if folder is None:
        settings.pop("local_copy_folder", None)
    else:
        settings["local_copy_folder"] = str(Path(folder).absolute())
    _save(settings)


def _load() -> dict[str, Any]:
    try:
        settings = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def _save(settings: dict[str, Any]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(temporary, path)
