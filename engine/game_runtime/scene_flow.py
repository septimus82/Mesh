from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn

from engine.logging_tools import get_logger
from engine.paths import is_path_under_content_roots, resolve_path
from engine.scene_transition_policy_model import (
    SceneTransitionRequest,
    decide_scene_transition,
)

if TYPE_CHECKING:
    from engine.game import GameWindow
    from engine.save_manager import SaveManager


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
    from engine.world_controller import choose_start_scene  # noqa: PLC0415

    return choose_start_scene(world_start_scene(world_controller), cfg_scene)


def window_start_scene(window: GameWindow) -> str | None:
    """The room the game on ``window`` starts in (``resolve_game_start_scene`` with the window's config and world)."""
    return resolve_game_start_scene(
        engine_config=getattr(window, "engine_config", None), world_controller=getattr(window, "world_controller", None)
    )


def world_start_scene(world_controller: Any | None) -> str | None:
    """The world's start room, if it names one that exists under the content roots."""
    from engine.world_controller import real_start_scene  # noqa: PLC0415

    def is_real(path: str) -> bool:
        resolved = resolve_path(path)
        return resolved.exists() and is_path_under_content_roots(resolved)

    return real_start_scene(world_controller, is_real)


def start_game(window: "GameWindow", config: Any) -> dict[str, Any]:
    """Load the room a game opens on, as every launcher does (``main.py``, a project's ``main.py``, ``mesh play``, the web):
    its main menu room if it has one, else its world's start room at the world's start spawn, else
    ``config.start_scene``. (``mesh play`` used to load ``config.start_scene`` whatever the world said, #806 E1.)
    A start room that can't be entered ends the game (``first_room_failed``)."""
    from engine.scene_runtime.reload_check import RoomEntryError  # noqa: PLC0415

    try:
        return _enter_start_room(window, config)
    except RoomEntryError as err:
        first_room_failed(err)


def first_room_failed(err: Exception) -> NoReturn:
    """The first room a game enters couldn't be entered (D3: no room before it to go back to, so the safe state is a
    clean exit): one line naming the room and why, in the loader's own words, and exit status 1 (no traceback)."""
    print(f"[Mesh] The game couldn't start: {err}", file=sys.stderr)
    from engine.startup_errors import report_startup_failure  # noqa: PLC0415

    report_startup_failure(f"The game couldn't start: {err}")  # (without a console: the box, engine.startup_errors)
    raise SystemExit(1)


def _enter_start_room(window: "GameWindow", config: Any) -> dict[str, Any]:
    if getattr(config, "main_menu_scene", None):
        return window.load_scene(config.main_menu_scene)
    return window.load_scene(_begin_in_the_world(window) or config.start_scene)


def _begin_in_the_world(window: "GameWindow") -> str | None:
    """The world's start room, None without one; the game about to load it is then told the world, the room's name in it
    and the start spawn (no world, or its start room isn't there: nor is its spawn)."""
    wc = getattr(window, "world_controller", None)
    room = world_start_scene(wc)
    set_var = getattr(getattr(window, "game_state_controller", None), "set_var", None)
    if room is None or wc is None or set_var is None:  # (no set_var: a stand-in window's state)
        return room
    set_var("world_id", wc.id)
    set_var("world_scene_key", wc.get_start_scene_key())
    spawn_id = wc.get_start_spawn()
    if spawn_id:
        window.set_next_spawn_point(spawn_id)
    return room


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


# ---------------------------------------------------------------------------------------------------- game flow
# (TD3-T2a-3) How a game session starts, continues and resets, in one place. Every New Game (the main-menu overlay, the
# main-menu behaviour, a project switch), Continue (both menus, the pause menu's Load, the quick-load action) and session
# reset (Studio's Play and Stop) goes through these. Each takes only the window; none holds state. It is here, with the
# start-room rule, because a module of its own joined the import cycle (it may only shrink).
#  - reset_session: ``game_state_controller.reset_session`` (what it clears is there).
#  - new_game: reset, then ask for the project's start room (``resolve_game_start_scene``: the world's, else config's).
#    A reset that fails refuses the new game (MAIN-001): the caller shows it.
#  - continue_game: load a save into the same session (no reset, by design).

@dataclass(frozen=True)
class NewGameResult:
    """``refused``: the session could not be reset (logged and reported; nothing started). ``started``: a start room was
    asked for (False when the project has none, or the window can't)."""

    refused: bool = False
    started: bool = False


def reset_session(window: GameWindow) -> None:
    """A new game session's reset (``engine.game_state_controller.reset_session``); raises if the game state can't be
    replaced, with the game it found left as it was."""
    from engine.game_state_controller import reset_session as reset  # noqa: PLC0415

    reset(window)


def reset_refusing(window: GameWindow, *, source: str = "engine.ui_overlays.main_menu_overlay") -> bool:
    """``reset_session`` for a New Game: False, logged and reported (``source`` names the caller), when the game state
    can't be replaced: the old game must not go on as a "new" one (MAIN-001)."""
    try:
        reset_session(window)
    except Exception as exc:  # (any failure refuses the new game: the caller shows it; logged, reported)
        logger.exception("[Mesh][MainMenu] New game refused: the game state could not be reset")
        from engine.diagnostics import error as diag_error  # noqa: PLC0415

        diag_error("main_menu.new_game_refused",
                   f"New Game refused: the last game's state could not be cleared ({type(exc).__name__}: {exc})", source)
        return False
    return True


def request_start_scene(window: GameWindow) -> bool:
    """Ask for the project's start room (at the world's start spawn, as ``start_game``) on the next frame; False when it
    has none (or the window can't)."""
    target_scene = window_start_scene(window)
    requester = getattr(window, "request_scene_change", None)
    if callable(requester) and target_scene is not None:
        _begin_in_the_world(window)
        requester(target_scene)
        from engine.scene_runtime.transitions import mark_new_game_fade  # noqa: PLC0415

        controller = getattr(window, "scene_controller", None)  # (a test stub has none: no fade to mark)
        if controller is not None:  # (a New Game's fade-out holds the event queue: S12-D2)
            mark_new_game_fade(controller)
        return True
    return False


def new_game(window: GameWindow, *, source: str = "engine.ui_overlays.main_menu_overlay") -> NewGameResult:
    """Start a new game: reset the session, then ask for the start room."""
    if not reset_refusing(window, source=source):
        return NewGameResult(refused=True)
    return NewGameResult(started=request_start_scene(window))


def continue_game(saves: "SaveManager", slot: str) -> bool:
    """Load ``slot`` into this session (``SaveManager.load_game``: True when it loaded; it gets only the save manager).
    Raises what the load raises."""
    return bool(saves.load_game(slot))
