from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict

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
    loaded = getattr(self, "_loaded_scene_data", None)
    if isinstance(loaded, dict):
        return loaded
    return None


def bind_loading_methods(cls: Any) -> None:
    # The transactional room entry (``engine.scene_lifecycle_controller.load_scene``, TD2-S1) IS the method: no
    # forwarding frames between ``SceneController.load_scene`` and it.
    cls.load_scene = _load_scene_runtime
    cls.get_nav_grid = get_nav_grid
    cls.current_scene_data = property(_current_scene_data)
