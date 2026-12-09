from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from engine.logging_tools import get_logger
from engine.paths import is_path_under_content_roots, resolve_path
from engine.scene_transition_policy_model import (
    SceneTransitionRequest,
    decide_scene_transition,
)

if TYPE_CHECKING:
    from engine.game import GameWindow


logger = get_logger(__name__)


def resolve_game_start_scene(
    *,
    engine_config: Any,
    world_controller: Any | None,
) -> str | None:
    """Resolve the playable start scene for the active project.

  Prefer the loaded project world's start scene when it points at an existing
  file under the project's content roots. Otherwise fall back to
  ``engine_config.start_scene`` so engine/default worlds cannot leak in.
    """
    cfg_scene = str(getattr(engine_config, "start_scene", "") or "").strip() or None
    return _world_start_scene(world_controller) or cfg_scene


def _world_start_scene(world_controller: Any | None) -> str | None:
    """The world's start room, if it names one that exists under the content roots."""
    if world_controller is None:
        return None
    getter = getattr(world_controller, "get_start_scene_key", None)
    start_key = getter() if callable(getter) else None
    if not start_key:
        return None

    path_getter = getattr(world_controller, "get_scene_path", None)
    if not callable(path_getter):
        return None

    try:
        world_scene = str(path_getter(start_key) or "").strip() or None
    except Exception:
        return None

    if not world_scene:
        return None

    resolved = resolve_path(world_scene)
    if not resolved.exists() or not is_path_under_content_roots(resolved):
        return None

    return world_scene


def start_game(window: "GameWindow", config: Any, *, menu_on_failure: bool = True) -> dict[str, Any]:
    """Load the room a game opens on, as every launcher does (``main.py``, a project's ``main.py``, ``mesh play``):
    its main menu room if it has one, else its world's start room at the world's start spawn, else
    ``config.start_scene``. (``mesh play`` used to load ``config.start_scene`` whatever the world said, #806 E1.)

    A start room that can't be entered (D3: it isn't valid, or fails while it is built) opens the main menu with the
    error on screen (``first_room_failed``); ``menu_on_failure=False`` raises its ``RoomEntryError`` instead (``mesh
    play`` reports it and exits with status 1)."""
    from engine.scene_runtime.reload_check import RoomEntryError  # noqa: PLC0415

    try:
        return _enter_start_room(window, config)
    except RoomEntryError as err:
        if not menu_on_failure:
            raise
        return first_room_failed(window, err)


def first_room_failed(window: "GameWindow", err: Exception) -> dict[str, Any]:
    """The first room a game enters couldn't be entered (D3): reported (on screen, in the log and the diagnostics) and
    the main menu opened, the game empty. No main menu to open: one line naming the room, and the game exits with
    status 1 (no traceback)."""
    from engine.scene_runtime import reload_check  # noqa: PLC0415

    if getattr(window, "main_menu_overlay", None) is None or not isinstance(err, reload_check.RoomEntryError):
        print(f"[Mesh] The game couldn't start: {err}", file=sys.stderr)
        raise SystemExit(1)
    reload_check.report(window.scene_controller, err)
    return {}


def _enter_start_room(window: "GameWindow", config: Any) -> dict[str, Any]:
    if getattr(config, "main_menu_scene", None):
        return window.load_scene(config.main_menu_scene)
    wc = getattr(window, "world_controller", None)
    world_start = _world_start_scene(wc)
    if world_start is None or wc is None:  # (no world, or its start room isn't there: nor is its spawn)
        return window.load_scene(config.start_scene)
    window.game_state_controller.set_var("world_id", wc.id)
    window.game_state_controller.set_var("world_scene_key", wc.get_start_scene_key())
    spawn_id = wc.get_start_spawn()
    if spawn_id:
        window.set_next_spawn_point(spawn_id)
    return window.load_scene(world_start)


def load_scene(window: "GameWindow", scene_path: str) -> dict[str, Any]:
    """Load entities from a JSON scene file and build sprites for them."""
    return window.scene_controller.load_scene(scene_path)


def request_scene_reload(window: "GameWindow", *, clear_assets: bool = False) -> None:
    """Request that the currently loaded scene reload on the next frame."""
    window.scene_controller.request_scene_reload(clear_assets)


def request_reload_current_scene(window: "GameWindow", *, clear_assets: bool = False) -> None:
    """Request that the currently loaded scene reload on the next frame."""
    window.request_scene_reload(clear_assets=clear_assets)


def request_scene_change(window: "GameWindow", scene_path: str) -> None:
    """Request that a different scene load on the next frame."""
    controller = window.scene_controller
    editor = getattr(window, "editor_controller", None)
    is_editor = bool(editor is not None and getattr(editor, "active", False))
    has_unsaved = False
    if is_editor and editor is not None:
        dirty_state = getattr(editor, "dirty_state", None)
        has_unsaved = bool(getattr(dirty_state, "is_dirty", False))
    req = SceneTransitionRequest(
        from_scene_path=getattr(controller, "current_scene_path", None),
        to_scene_path=str(scene_path),
        reason="Switch Scene",
        is_editor=is_editor,
        has_unsaved_changes=has_unsaved,
    )
    decision = decide_scene_transition(req)
    if decision.allowed:
        controller.request_scene_change(scene_path)
        return
    if decision.requires_confirm and editor is not None:
        blocker = getattr(editor, "confirm_unsaved_changes", None)
        if callable(blocker):
            blocked = blocker("Switch Scene", lambda: controller.request_scene_change(scene_path))
            if isinstance(blocked, bool) and blocked:
                return
    controller.request_scene_change(scene_path)


def queue_scene_change(window: "GameWindow", scene_path: str, *, spawn_id: str | None = None) -> None:
    """Request that the game switches to another scene at the end of the frame."""
    controller = window.scene_controller
    editor = getattr(window, "editor_controller", None)
    is_editor = bool(editor is not None and getattr(editor, "active", False))
    has_unsaved = False
    if is_editor and editor is not None:
        dirty_state = getattr(editor, "dirty_state", None)
        has_unsaved = bool(getattr(dirty_state, "is_dirty", False))
    req = SceneTransitionRequest(
        from_scene_path=getattr(controller, "current_scene_path", None),
        to_scene_path=str(scene_path),
        reason="Switch Scene",
        is_editor=is_editor,
        has_unsaved_changes=has_unsaved,
    )
    decision = decide_scene_transition(req)
    if decision.allowed:
        controller.queue_scene_change(scene_path, spawn_id=spawn_id)
        return
    if decision.requires_confirm and editor is not None:
        blocker = getattr(editor, "confirm_unsaved_changes", None)
        if callable(blocker):
            blocked = blocker(
                "Switch Scene",
                lambda: controller.queue_scene_change(scene_path, spawn_id=spawn_id),
            )
            if isinstance(blocked, bool) and blocked:
                return
    controller.queue_scene_change(scene_path, spawn_id=spawn_id)


def reload_scene(window: "GameWindow", new_path: str | None = None) -> bool:
    """Hot reload the current (or provided) scene immediately."""
    window.particle_manager.clear()
    return window.scene_controller.reload_scene(new_path)


def reload_current_scene(window: "GameWindow") -> None:
    """Debug: Reload the current scene from disk."""
    logger.info("[Mesh][Debug] Reloading current scene...")
    reload_scene(window)


def warp_to_scene(window: "GameWindow", scene_path: str) -> None:
    """Debug: Warp to a specific scene."""
    logger.info("[Mesh][Debug] Warping to %s...", scene_path)
    request_scene_change(window, scene_path)
