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
NAME_SETTINGS = frozenset({"follow_target", "target_name", "trigger_target", "zone_name", "collect_by_name"})  # (settings that name somebody)
_STRINGS = re.compile(r'"""(.*?)"""|\'\'\'(.*?)\'\'\'|"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', re.S)
_ITEMS = re.compile(r"[,;\n]")


def norm(name: Any) -> str:
    """A name as the game compares it."""
    return str(name).strip().casefold()


def found_in(node: Any, names: frozenset[str], *, own: bool = False, mesh_keys: frozenset[str] = frozenset()) -> set[str]:
    """Which of ``names`` (as ``norm`` gives them) a string of ``node`` is. ``own``: ``node`` is an object: its ``name`` and
    ``mesh_name`` are what it is called, not a use (nor the ``name`` of anything with an ``id``: an item, a quest). A key that is
    Mesh's own (``mesh_keys``: the behaviours, the rooms) and a setting ending in ``_tag`` are no names either."""
    hits: set[str] = set()
    if isinstance(node, str):
        parts = _ITEMS.split(node) if _ITEMS.search(node) else ()
        hits.update(n for n in (norm(node), *map(norm, parts)) if n in names)
    elif isinstance(node, list):
        for item in node:
            hits |= found_in(item, names, mesh_keys=mesh_keys)
    elif isinstance(node, dict):
        own = own or "id" in node
        for key, value in node.items():
            if (own and key in ("name", "mesh_name")) or key in NOT_NAMES or str(key).endswith("_tag"):
                continue
            if (key in SHOWN and isinstance(value, str)) or (key == "follow" and value == "player"):  # (words; the camera's "whoever")
                continue
            if norm(key) in names and key not in mesh_keys:
                hits.add(norm(key))
            if key == "entities" and isinstance(value, list):
                for item in value:
                    hits |= found_in(item, names, own=True, mesh_keys=mesh_keys)
            else:
                hits |= found_in(value, names, own=key == "entity" and isinstance(value, dict), mesh_keys=mesh_keys)  # (a template's object)
    return hits


def names_target(node: Any, fresh: str) -> bool:
    """Whether ``node`` has a defeat of somebody called ``fresh`` (a quest's ``died`` step) or one of the settings that name
    somebody (``NAME_SETTINGS``) set to it: the only places where a new name makes something count another object."""
    if isinstance(node, list):
        return any(names_target(item, fresh) for item in node)
    if not isinstance(node, dict):
        return False
    payload = node.get("payload")
    if node.get("type") == "died" and isinstance(payload, dict) and norm(payload.get("name", "")) == fresh:
        return True
    return any((key in NAME_SETTINGS and isinstance(value, str) and norm(value) == fresh) or names_target(value, fresh)
               for key, value in node.items())


def _in_python(text: str, names: frozenset[str]) -> set[str]:
    """Which ``names``, or every word of them, stand in the quoted strings of ``text`` (in any case)."""
    strings = [next(part for part in found if part) if any(found) else "" for found in _STRINGS.findall(text)]
    quoted = "\n".join(strings).casefold()
    return {n for n in names if n in quoted or all(word in quoted for word in n.split())}


def in_files(root: Path, names: frozenset[str], skip: set[str],
             mesh_keys: frozenset[str] = frozenset()) -> tuple[dict[str, list[str]], list[str]]:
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
            if suffix not in (".json", ".py", ".tmj") or rel in skip or rel.startswith("assets/tilesets/"):
                continue
            try:
                if path.stat().st_size > MAX_BYTES:
                    raise OSError("too large")
                text = path.read_text(encoding="utf-8")
                hits = _in_python(text, names) if suffix == ".py" else found_in(json.loads(text), names, mesh_keys=mesh_keys)
            except (OSError, ValueError):  # (unreadable, or a .json that isn't JSON)
                unread.append(rel)
                continue
            for name in hits:
                used.setdefault(name, []).append(rel)
    return used, unread


def said(new: str, old: str, used: list[str], unread: list[str]) -> str:
    """What a rename that keeps the old game's name tells: the game goes on finding the object as ``old``."""
    return f"Renamed. Players see '{new}'. {still(old, used, unread)}".strip()


def still(old: str, used: list[str], unread: list[str]) -> str:
    """What goes on finding an object by its old name ("" for nothing)."""
    parts = []
    if used:
        more = f" and {len(used) - 3} more" if len(used) > 3 else ""
        shown = f"{', '.join(used[:-1])} and {used[-1]}" if 1 < len(used) <= 3 else f"{', '.join(used[:3])}{more}"
        parts.append(f"Your {shown} {'goes' if len(used) == 1 else 'go'} on finding it as '{old}', so nothing breaks.")
    if unread:
        parts.append(f"{_capital(', '.join(unread[:3]))} could not be read, so it may be used there: it is still found as '{old}'.")
    return " ".join(parts)


def counts(places: list[str]) -> str:
    """What is said when the new name is one that something names already: it counts this object too."""
    more = f" and {len(places) - 3} more" if len(places) > 3 else ""
    shown = f"{', '.join(places[:-1])} and {places[-1]}" if 1 < len(places) <= 3 else f"{', '.join(places[:3])}{more}"
    return f"{_capital(shown)} now {'counts' if len(places) == 1 else 'count'} this one too."


def _capital(text: str) -> str:
    """``text`` as the start of a sentence: a quest or a room starts with a capital, a file's name keeps its own letters."""
    return text[0].upper() + text[1:] if text.startswith(("quest", "room")) else text
