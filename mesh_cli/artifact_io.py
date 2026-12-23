"""Reading the artifact files the CLI's reports are made from. Stdlib only: artifacts_diff and verify_report run without the
engine."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any


def _safe_read_json(path: Path) -> dict[str, Any] | None:
    """The JSON object in ``path``, a BOM read past. None: no file, unreadable or not an object. For reports only: a caller that writes the
    file back must not take a damaged file for an empty one (``engine.json_io.read_object``)."""
    if not path.exists() or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # (ValueError: not JSON, or not UTF-8)
        return None
    return payload if isinstance(payload, dict) else None


def _safe_read_toml(path: Path) -> dict[str, Any] | None:
    """The TOML table in ``path``. None: no file or unreadable."""
    if not path.exists() or not path.is_file():
        return None
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # (ValueError: not TOML, or not UTF-8)
        return None
