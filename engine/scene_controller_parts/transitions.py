from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.scene_runtime.transitions import drop_queued_changes as _drop_queued_changes_runtime
from engine.scene_runtime.transitions import perform_scene_change as _perform_scene_change_runtime
from engine.scene_runtime.transitions import queue_scene_change as _queue_scene_change_runtime
from engine.scene_runtime.transitions import reload_scene as _reload_scene_runtime
from engine.scene_runtime.transitions import request_scene_change as _request_scene_change_runtime
from engine.scene_runtime.transitions import request_scene_reload as _request_scene_reload_runtime

if TYPE_CHECKING:
    from engine.scene_controller_core import SceneController


def request_scene_reload(self: SceneController, clear_assets: bool = False) -> None:
    """Request that the currently loaded scene reload on the next frame."""
    _request_scene_reload_runtime(self, clear_assets=clear_assets)


def request_scene_change(self: SceneController, scene_path: str) -> None:
    """Request that a different scene load on the next frame."""
    _request_scene_change_runtime(self, scene_path)


def queue_scene_change(self: SceneController, scene_path: str, spawn_id: str | None = None) -> None:
    """Request that the game switches to another scene at the end of the frame."""
    _queue_scene_change_runtime(self, scene_path, spawn_id=spawn_id)


def drop_queued_changes(self: SceneController) -> None:
    """Forget the room change asked for that hasn't run yet."""
    _drop_queued_changes_runtime(self)


def _perform_scene_change(self: SceneController, scene_path: str, spawn_id: str | None = None) -> None:
    """Load a new scene immediately and apply the requested spawn."""
    _perform_scene_change_runtime(self, scene_path, spawn_id=spawn_id)


def reload_scene(self: SceneController, new_path: str | None = None) -> bool:
    """Hot reload the current (or provided) scene immediately."""
    return bool(_reload_scene_runtime(self, new_path=new_path))


def reload_current_scene(self: SceneController) -> bool:
    """Hot reload the current scene immediately."""
    return bool(_reload_scene_runtime(self, new_path=self.current_scene_path))


def bind_transitions_methods(cls: Any) -> None:
    cls.request_scene_reload = request_scene_reload
    cls.request_scene_change = request_scene_change
    cls.queue_scene_change = queue_scene_change
    cls.drop_queued_changes = drop_queued_changes
    cls._perform_scene_change = _perform_scene_change
    cls.reload_scene = reload_scene
    cls.reload_current_scene = reload_current_scene
