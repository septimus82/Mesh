"""Editor edits to a room's ``settings`` that reach both the runtime scene and the authored copy a save writes.

Everything goes through ``SceneController.apply_authored_edit`` (see there): the edit is made on a copy of each dict, so
runtime-only values never reach the file, and undo/redo move only the keys the edit changed.
"""

from __future__ import annotations

import json
from typing import Any, Callable


def same_value(a: Any, b: Any) -> bool:
    """Equal in value and type: 1, 1.0 and True are three different values in a saved file."""
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def _authored_settings(sc: Any) -> dict[str, Any]:
    """A copy of the authored copy's settings (empty when it has none)."""
    import copy  # noqa: PLC0415

    authored = sc._loaded_scene_source_data
    value = authored.get("settings") if isinstance(authored, dict) else None
    return copy.deepcopy(value) if isinstance(value, dict) else {}


def edit_settings(sc: Any, model: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Apply an HD-2D model function (scene payload in, new scene payload out; it only touches ``settings``).

    Returns the authored settings before and after, for the undo command: undo and redo restore the authored copy from
    these, never from the runtime snapshots (which hold runtime-only keys, such as a workspace's auto-applied default).
    """
    before = _authored_settings(sc)
    sc.apply_authored_edit("settings", lambda s: model({"settings": s}).get("settings", {}), default={})
    return {"before_authored": before, "after_authored": _authored_settings(sc)}


def _delta(from_settings: dict[str, Any], to_settings: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    changed = {k: to_settings.get(k) for k in set(from_settings) | set(to_settings)
               if not same_value(from_settings.get(k, _MISSING), to_settings.get(k, _MISSING))}
    return changed, {k for k in changed if k not in to_settings}


def _mover(from_settings: dict[str, Any], to_settings: dict[str, Any]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    changed, gone = _delta(from_settings, to_settings)

    def mutate(settings: dict[str, Any]) -> dict[str, Any]:
        for k, v in changed.items():
            if k in gone:
                settings.pop(k, None)
            else:
                settings[k] = json.loads(json.dumps(v)) if isinstance(v, (dict, list)) else v
        return settings

    return mutate


def move_settings(sc: Any, from_settings: dict[str, Any], to_settings: dict[str, Any],
                  from_authored: dict[str, Any] | None = None, to_authored: dict[str, Any] | None = None) -> None:
    """Undo/redo of a settings edit: the keys that differ between two snapshots take their ``to`` value (or go). The
    runtime scene moves by the runtime snapshots, the authored copy by the authored ones (the runtime ones when the
    command has none: an older command), and every other key, runtime-only ones included, is left alone."""
    sc.apply_authored_edit("settings", _mover(from_settings, to_settings), default={}, only="runtime")
    if from_authored is None or to_authored is None:
        from_authored, to_authored = from_settings, to_settings
    sc.apply_authored_edit("settings", _mover(from_authored, to_authored), default={}, only="authored")


_MISSING = object()


def set_background_planes(sc: Any, planes: list[dict[str, Any]]) -> None:
    """Make ``planes`` the room's background planes in the runtime scene and the authored copy (the same list for both:
    nothing at runtime writes planes, so the runtime list is the authored one plus the edit). No planes is saved as no
    ``background_planes`` key (what a room that never had one has), so undoing the first add leaves the file as it was."""
    import copy  # noqa: PLC0415

    sc.apply_authored_edit("background_planes", lambda _old: copy.deepcopy(planes), default=[])
    if not planes:
        for scene in (sc.loaded_scene_data, sc._loaded_scene_source_data):
            if isinstance(scene, dict):
                scene.pop("background_planes", None)
