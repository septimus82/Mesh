"""The two names of an object. The game's name is what the game finds it by (quests, saves, markers, event payloads:
``mesh_name``, else ``name``, else the template's id); the shown name is what a player or a creator reads (``name``
first). They are one and the same until a rename keeps the old game's name (``mesh_name``) so nothing that names the
object stops working. Pure functions over an object as the game has it (its template's values merged in)."""

from __future__ import annotations

from typing import Any


def game_name(data: Any) -> str:
    """What the game finds the object by (``entity_factory`` sets the sprite's ``mesh_name`` from this)."""
    return str(data.get("mesh_name") or data.get("name") or data.get("prefab_id") or "")


def shown_name(data: Any) -> str:
    """What is shown to a player or a creator."""
    return str(data.get("name") or data.get("mesh_name") or data.get("prefab_id") or "")


def both(shown: str, found: str) -> str:
    """One name, or both where they differ: "Beast (found as Wolf)"."""
    return shown if found == shown else f"{shown} (found as {found})"


def both_names(data: Any, default: Any) -> str:
    """How an object is listed for a creator or an AI: what it is called (``default``: where it has no name), and what the
    game finds it by where that is another name."""
    shown = str(data.get("name") or data.get("mesh_name") or default)
    return both(shown, str(data.get("mesh_name") or shown))


def shown_of(sprite: Any, default: str = "") -> str:
    """The shown name of a running object (``mesh_shown_name``); the game's name for one made without it."""
    return str(getattr(sprite, "mesh_shown_name", None) or getattr(sprite, "mesh_name", None) or default)
