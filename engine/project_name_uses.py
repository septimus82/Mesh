"""Who uses an object's game name (``engine.entity_naming.game_name``): what a rename has to keep working.

A name is *used* where a whole string of a project's JSON file, or a whole quoted string of a Python file, is that name
(a quest's ``died`` filter, a cutscene step, a door's arrival spot, a setting that follows somebody, ``main.py``). The
words a player reads (a speaker, a line, a title) and an object's own ``name`` and ``mesh_name`` are not uses. One pass
over the files; saves and ``.mesh`` folders are never read."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

SKIP_DIRS = frozenset({".git", ".mesh", "saves", "node_modules", "__pycache__", ".venv", "venv", "build", "dist"})
SHOWN = frozenset({"speaker", "text", "title", "label", "description", "display_name", "interact_label"})
MAX_BYTES = 8_000_000


def in_doc(node: Any, name: str, *, own: bool = False) -> bool:
    """Whether a string of ``node`` is exactly ``name``. ``own``: ``node`` is an object: its ``name`` and ``mesh_name`` are
    what it is called, not a use."""
    if isinstance(node, str):
        return node == name
    if isinstance(node, list):
        return any(in_doc(item, name) for item in node)
    if not isinstance(node, dict):
        return False
    for key, value in node.items():
        if (own and key in ("name", "mesh_name")) or (key in SHOWN and isinstance(value, str)):
            continue
        if key == "entities" and isinstance(value, list):
            if any(in_doc(item, name, own=True) for item in value):
                return True
        elif key == "entity" and isinstance(value, dict):  # (a template's object)
            if in_doc(value, name, own=True):
                return True
        elif in_doc(value, name):
            return True
    return False


def in_files(root: Path, name: str, skip: set[str]) -> tuple[list[str], list[str]]:
    """``(files using the name, files that could not be read)`` under ``root``, except ``skip`` (relative, ``/``)."""
    used: list[str] = []
    unread: list[str] = []
    quoted = re.compile("[\"']" + re.escape(name) + "[\"']")
    escaped = json.dumps(name)[1:-1]
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for file in sorted(files):
            path = Path(folder, file)
            rel = path.relative_to(root).as_posix()
            if path.suffix not in (".json", ".py") or rel in skip:
                continue
            try:
                if path.stat().st_size > MAX_BYTES:
                    raise OSError("too large")
                text = path.read_text(encoding="utf-8")
                if name not in text and escaped not in text:
                    continue
                hit = bool(quoted.search(text)) if path.suffix == ".py" else in_doc(json.loads(text), name)
            except (OSError, ValueError):  # (unreadable, or a .json that isn't JSON)
                unread.append(rel)
                continue
            if hit:
                used.append(rel)
    return used, unread


def said(name: str, new: str, used: list[str], unread: list[str]) -> str:
    """What a rename that keeps the old game's name tells."""
    parts = []
    if used:
        parts.append(f"{', '.join(used[:4])}{f' and {len(used) - 4} more' if len(used) > 4 else ''} still call it '{name}'; that goes on working")
    if unread:
        parts.append(f"{', '.join(unread[:3])} could not be read, so it may be used there")
    return f"Now called '{new}'. " + "; ".join(parts) + f". New quests and settings name it '{name}'."
