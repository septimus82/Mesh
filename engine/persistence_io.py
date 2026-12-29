from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from . import json_io
from .log_utils import get_logger

logger = get_logger(__name__)

SAVE_FORMAT_VERSION = 1


def is_number(value: Any) -> bool:
    """A number a game can use as a place or a size. JSON text can also hold NaN, an infinity (1e999 is one) and whole
    numbers too large for a float."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) <= sys.float_info.max


def without_broken_numbers(data: Any) -> Any:
    """What a save holds, but for the numbers that are none (``is_number``): each is left out, as if it had never been
    written, so its reader does what it does without it. One such number in the game would end it at its next frame.
    One log line names what was left out (the next save of the game makes that final)."""
    left: list[str] = []

    def broken(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and not is_number(value)

    def clean(value: Any, where: str) -> Any:
        if isinstance(value, dict):
            kept = {}
            for key, item in value.items():
                if broken(item):
                    left.append(f"{where}/{key}")
                else:
                    kept[key] = clean(item, f"{where}/{key}")
            return kept
        if isinstance(value, list):
            kept_items = []
            for index, item in enumerate(value):
                if broken(item):
                    left.append(f"{where}[{index}]")
                else:
                    kept_items.append(clean(item, f"{where}[{index}]"))
            return kept_items
        return value

    cleaned = clean(data, "$")
    if left:
        shown = ", ".join(left[:5]) + (f" and {len(left) - 5} more" if len(left) > 5 else "")
        logger.warning("[Mesh] Left out %d damaged number(s): %s", len(left), shown)
    return cleaned


def migrate_save_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Migrate a persisted save payload to the current save format.

    Versioning policy:
    - Missing `save_format_version` is treated as v0.
    - Versions newer than this engine are rejected (raises ValueError).
    """
    if not isinstance(payload, dict):
        raise ValueError("Save payload must be a JSON object")

    raw_version = payload.get("save_format_version")
    if raw_version is None:
        version = 0
    else:
        try:
            version = int(raw_version)
        except (TypeError, ValueError, OverflowError):  # (OverflowError: an infinity)
            version = 0

    if version > SAVE_FORMAT_VERSION:
        raise ValueError(
            f"Unsupported save_format_version {version} (engine supports up to {SAVE_FORMAT_VERSION})"
        )

    # v0 -> v1: add save_format_version (no semantic changes).
    if version < 1:
        payload["save_format_version"] = 1
        version = 1

    # Ensure the field is present for current version too.
    payload["save_format_version"] = int(payload.get("save_format_version", SAVE_FORMAT_VERSION) or SAVE_FORMAT_VERSION)
    return payload


def dumps_json_deterministic(
    payload: Any,
    *,
    indent: int | None = 2,
    sort_keys: bool = True,
    trailing_newline: bool = True,
) -> str:
    _ = (indent, sort_keys)
    text = json_io.dumps_stable(payload)
    if trailing_newline:
        return text + "\n"
    return text


def write_text_atomic(
    path: Path | str,
    text: str,
    *,
    encoding: str = "utf-8",
    durable: bool = False,
) -> None:
    """Write text to `path` atomically (temp + replace)."""
    json_io.write_text_atomic(path, text, encoding=encoding, durable=durable)


def write_json_atomic(
    path: Path | str,
    payload: Any,
    *,
    indent: int | None = 2,
    sort_keys: bool = True,
    trailing_newline: bool = True,
    encoding: str = "utf-8",
    durable: bool = False,
) -> str:
    """Write ``payload`` to ``path``, whole or not at all; the text written."""
    _ = (indent, sort_keys, encoding)
    text = dumps_json_deterministic(payload, trailing_newline=trailing_newline)
    json_io.write_text_atomic(path, text, encoding="utf-8", durable=durable)
    return text


def read_json(path: Path | str, *, encoding: str = "utf-8") -> Any:
    _ = encoding
    return json_io.read_json(path)
