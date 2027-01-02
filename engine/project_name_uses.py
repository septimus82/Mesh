"""Who uses an object's game name (``engine.entity_naming.game_name``): what a rename has to keep working.

A name is *used* where a string of a project's JSON file (a value, a key, or one item of a list in one text), or the text
of a quoted string of a Python file, is that name, read as the game reads it: without spaces around it, in any case. The
words a player reads (a speaker, a line, a title) and an object's own ``name`` and ``mesh_name`` are not uses. In Python
the name, or every word of it, anywhere in a quoted string counts (names put together there can't be seen). One pass over
the files; saves and ``.mesh`` folders are never read."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

SKIP_DIRS = frozenset({".git", ".mesh", "node_modules", "__pycache__", ".venv", "venv"})
SKIP_AT_ROOT = frozenset({"saves", "build", "dist"})
NOT_NAMES = frozenset({"id", "placed_from", "prefab_id", "base", "base_prefab_id", "variant_id", "type", "tag", "tags", "sprite"})
SHOWN = frozenset({"speaker", "text", "title", "label", "description", "display_name", "interact_label"})
MAX_BYTES = 8_000_000
_STRINGS = re.compile(r'"""(.*?)"""|\'\'\'(.*?)\'\'\'|"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', re.S)
_ITEMS = re.compile(r"[,;\n]")


def norm(name: Any) -> str:
    """A name as the game compares it."""
    return str(name).strip().casefold()


def found_in(node: Any, names: frozenset[str], *, own: bool = False) -> set[str]:
    """Which of ``names`` (as ``norm`` gives them) a string of ``node`` is. ``own``: ``node`` is an object: its ``name`` and
    ``mesh_name`` are what it is called, not a use."""
    hits: set[str] = set()
    if isinstance(node, str):
        parts = _ITEMS.split(node) if _ITEMS.search(node) else ()
        hits.update(n for n in (norm(node), *map(norm, parts)) if n in names)
    elif isinstance(node, list):
        for item in node:
            hits |= found_in(item, names)
    elif isinstance(node, dict):
        for key, value in node.items():
            if (own and key in ("name", "mesh_name")) or key in NOT_NAMES or (key in SHOWN and isinstance(value, str)):
                continue
            if norm(key) in names:
                hits.add(norm(key))
            if key == "entities" and isinstance(value, list):
                for item in value:
                    hits |= found_in(item, names, own=True)
            else:
                hits |= found_in(value, names, own=key == "entity" and isinstance(value, dict))  # (a template's object)
    return hits


def _in_python(text: str, names: frozenset[str]) -> set[str]:
    """Which names, or every word of them, stand in the quoted strings of ``text`` (in any case)."""
    quoted = "\n".join(next(part for part in found if part) if any(found) else "" for found in _STRINGS.findall(text)).casefold()
    return {n for n in names if n in quoted or all(word in quoted for word in n.split())}


def in_files(root: Path, names: frozenset[str], skip: set[str]) -> tuple[dict[str, list[str]], list[str]]:
    """``(name -> files using it, files that could not be read)`` under ``root``, except ``skip`` (relative, ``/``)."""
    used: dict[str, list[str]] = {}
    unread: list[str] = []
    for folder, dirs, files in os.walk(root):
        at_root = Path(folder) == Path(root)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (at_root and d in SKIP_AT_ROOT))
        for file in sorted(files):
            path = Path(folder, file)
            rel = path.relative_to(root).as_posix()
            suffix = path.suffix.lower()
            if suffix not in (".json", ".py", ".tmj") or rel in skip:
                continue
            try:
                if path.stat().st_size > MAX_BYTES:
                    raise OSError("too large")
                text = path.read_text(encoding="utf-8")
                hits = _in_python(text, names) if suffix == ".py" else found_in(json.loads(text), names)
            except (OSError, ValueError):  # (unreadable, or a .json that isn't JSON)
                unread.append(rel)
                continue
            for name in hits:
                used.setdefault(name, []).append(rel)
    return used, unread


def said(new: str, old: str, used: list[str], unread: list[str], clash: str = "") -> str:
    """What a rename that keeps the old game's name tells: the game goes on finding the object as ``old``."""
    parts = []
    if used:
        more = f" and {len(used) - 3} more" if len(used) > 3 else ""
        shown = f"{', '.join(used[:-1])} and {used[-1]}" if 1 < len(used) <= 3 else f"{', '.join(used[:3])}{more}"
        parts.append(f"Your {shown} {'goes' if len(used) == 1 else 'go'} on finding it as '{old}', so nothing breaks.")
    if unread:
        parts.append(f"{', '.join(unread[:3])} could not be read, so it may be used there: it is still found as '{old}'.")
    if clash:
        parts.append(clash)
    return " ".join([f"Renamed. Players see '{new}'.", *parts])
