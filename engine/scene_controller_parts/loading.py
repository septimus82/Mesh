from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any, Callable, Dict

from engine.pathfinding import NavGrid
from engine.scene_lifecycle_controller import load_scene as _load_scene_runtime

if TYPE_CHECKING:
    from engine.scene_controller_core import SceneController


def get_nav_grid(self: SceneController) -> NavGrid | None:
    scene_path = self.current_scene_path
    revision = int(getattr(self.window, "scene_dirty_counter", 0) or 0)
    return self.navigation.get_nav_grid(scene_path=scene_path, revision=revision, tilemap_instance=self.tilemap_instance)


def _current_scene_data(self: SceneController) -> Dict[str, Any] | None:
    """
    Best-effort access to the current authored scene payload for authoring tools.

    Prefers the pre-runtime copy so persisting does not bake runtime-only mutations
    (e.g. themed placeholder resolution).
    """
    source = getattr(self, "_loaded_scene_source_data", None)
    if isinstance(source, dict):
        return source
    loaded = getattr(self, "loaded_scene_data", None)
    if isinstance(loaded, dict):
        return loaded
    return None


def _filled_in_room(self: Any) -> Any:
    """What a snapshot (a save) starts from: the room as its file has it, after loading a save with what play had changed,
    its prefabs and defaults filled in as when the game built it."""
    source = self._loaded_from_save if isinstance(self._loaded_from_save, dict) else self._loaded_scene_source_data
    fill = getattr(self.window.scene_loader, "filled_in", None)
    filled = fill(source, str(self.current_scene_path or "")) if callable(fill) and isinstance(source, dict) else None
    return filled if isinstance(filled, dict) else source  # (None: a stand-in loader, or no room)


def _apply_authored_edit(self: Any, key: str, mutate: Callable[[Any], Any], *, default: Any = None,
                         only: str | None = None) -> Any:
    """The one way an editor edit reaches both scene dicts: the runtime scene (what the editor shows) and the authored
    copy (``_loaded_scene_source_data``, what Ctrl+S starts from).

    ``mutate`` gets a deep copy of ``scene[key]`` (of ``default`` when the key is missing), once for each dict, and edits
    it in place or returns a replacement. So the authored value is the authored one plus the edit, never copied from the
    runtime dict: values only the runtime has (an injected theme light, an ``encounter_budget``) cannot ride along.
    ``settings`` is updated in place, as ``scene_settings`` is the same dict; so is each of the room's objects.
    Returns the new runtime value.

    ``only="runtime"`` or ``only="authored"`` edits just that dict: undo/redo restore each from its own snapshot, and a
    caller that already changed the runtime scene brings the authored copy along.

    Loads, restores and play-mode never come through here: they set the runtime scene only.
    """
    result: Any = None
    runtime, authored = self.loaded_scene_data, self._loaded_scene_source_data
    for scene in (runtime,) if authored is runtime else (runtime, authored):
        if not isinstance(scene, dict):
            continue
        if (only == "runtime" and scene is not runtime) or (only == "authored" and scene is not authored):
            continue
        work = copy.deepcopy(scene[key]) if key in scene else copy.deepcopy(default)
        returned = mutate(work)
        new = work if returned is None else returned
        current = scene.get(key)
        if isinstance(current, dict) and isinstance(new, dict):
            current.clear()
            current.update(new)
            new = current
        elif key == "entities" and scene is not runtime and isinstance(current, list) and len(current) == len(new):
            for entry, value in zip(current, new):  # (each object's entry stays the same one: ``room_edits`` holds on to it)
                entry.clear()
                entry.update(value)
        else:
            scene[key] = new
        if scene is runtime or result is None:
            result = new
    return result


def bind_loading_methods(cls: Any) -> None:
    # The transactional room entry (``engine.scene_lifecycle_controller.load_scene``, TD2-S1) IS the method: no
    # forwarding frames between ``SceneController.load_scene`` and it.
    cls.load_scene = _load_scene_runtime
    cls.get_nav_grid = get_nav_grid
    cls.apply_authored_edit = _apply_authored_edit
    cls.filled_in_room = _filled_in_room
    cls.current_scene_data = property(_current_scene_data)
