from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from engine.paths import resolve_path
from engine.session_state import session_state_of
from engine.world_controller import room_path

if TYPE_CHECKING:
    from ..game import GameWindow
    from ..scene_controller_core import SceneController

logger = logging.getLogger(__name__)


def _resolve_scene_path(controller: Any, scene_path: str) -> str:
    """Resolve world scene keys before queueing a runtime scene load."""
    getter = getattr(getattr(getattr(controller, "window", None), "world_controller", None), "get_scene_path", None)
    return room_path(scene_path, getter if callable(getter) else None, lambda path: resolve_path(path).exists())


def request_scene_reload(controller: Any, *, clear_assets: bool = False) -> None:
    """Request that the currently loaded scene reload on the next frame."""
    controller._carry_player_hp = False  # only a door carries HP (N1): never a stale mark into a reload
    if controller.current_scene_path:
        controller._pending_scene_path = controller.current_scene_path
        controller._clear_assets_on_next_load = clear_assets

        # Capture camera state for hot reload
        if hasattr(controller.window, "camera"):
            cx, cy = controller.window.get_camera_center()
            controller._preserved_camera_state = {
                "x": cx,
                "y": cy,
                "zoom": controller.window.camera_controller.zoom_state.current,
                "target_zoom": controller.window.camera_controller.zoom_state.target,
            }

        print(f"[Mesh][Scene] Queued reload for '{controller.current_scene_path}' (clear_assets={clear_assets})")


def request_scene_change(controller: Any, scene_path: str) -> None:
    """Request that a different scene load on the next frame."""
    controller._carry_player_hp = False  # New Game, Continue, menus, editor: not a door (a door marks it after this)
    scene_path = _resolve_scene_path(controller, scene_path)
    if not scene_path:
        return
    if _try_fade_scene_change(controller, scene_path, spawn_id=None):
        return
    controller._pending_scene_path = scene_path
    controller._clear_assets_on_next_load = False
    print(f"[Mesh][Scene] Queued scene change to '{scene_path}'")


def fade_target(controller: Any) -> list[Any] | None:
    """[scene_path, spawn_id] a fade-out that is running will load, else None (a mark left with no fade running is none)."""
    overlay = getattr(getattr(controller, "window", None), "transition_fade_overlay", None)
    target = getattr(controller, "_fade_target", None)
    return target if target is not None and getattr(overlay, "is_fading_out", False) else None


def change_coming(controller: Any) -> bool:
    """A room load has been asked for and hasn't run yet (queued for the next frame, or behind a fade-out): a door, a
    load, New Game, a respawn."""
    return bool(getattr(controller, "_pending_scene_path", None) or getattr(controller, "_pending_scene_change", None)
                or fade_target(controller) is not None)


def mark_new_game_fade(controller: Any) -> None:
    """A New Game's fade-out is running (called by ``scene_flow.request_start_scene`` right after it asked for the start
    room): remember which fade, so that only this fade holds the event queue (S12-D2). Nothing is marked when the change
    wasn't faded; a later request that retargets the fade keeps the mark, a fade that ends clears it."""
    controller._fade_new_game = fade_target(controller)


def new_game_fade_running(controller: Any) -> bool:
    """The fade-out running now is a New Game's (or a project switch's): its old room and its new game must not hear each
    other's events. Not a door, a respawn, a console warp or any other same-game room change."""
    target = fade_target(controller)
    return target is not None and getattr(controller, "_fade_new_game", None) is target


def drop_old_room_events(window: GameWindow | None) -> list[Any] | None:
    """Before a room loads: the events the room being left queued are dropped; a new game's own (the session reset's,
    ``SessionState.start_events``: its quests starting) are kept for the new room (S4-D4). Both the queued change and a
    menu New Game's fade-out end here (S12-D2)."""
    if window is None:
        return None
    waiting = window._mesh_event_queue
    session = session_state_of(window)
    kept, session.start_events = session.start_events, []
    window._mesh_event_queue = [event for event in waiting or [] if any(event is k for k in kept)]
    return waiting if isinstance(waiting, list) else None


def menu_fade_running(controller: Any) -> bool:
    """A fade-out is running whose request left the HP carry mark clear: New Game, Continue, a menu or a load, not a
    door or a scene exit (those set the mark). A door or exit does not take such a change over."""
    return fade_target(controller) is not None and not getattr(controller, "_carry_player_hp", False)


def queue_scene_change(controller: Any, scene_path: str, *, spawn_id: str | None = None) -> None:
    """Request that the game switches to another scene at the end of the frame."""
    scene_path = _resolve_scene_path(controller, scene_path)
    if not scene_path:
        return
    if menu_fade_running(controller):
        return  # (a scene exit doesn't take over a menu / load / New Game change that is fading out: E31)
    controller._carry_player_hp = True  # a gameplay room change: the player's HP goes with them (N1)
    if _try_fade_scene_change(controller, scene_path, spawn_id=spawn_id):
        return
    controller._pending_scene_change = {
        "scene_path": scene_path,
        "spawn_id": spawn_id,
    }
    print(f"[Mesh][Scene] Queued scene change to '{scene_path}' (spawn={spawn_id})")


def drop_queued_changes(controller: Any) -> None:
    """A new game session (``reset_session``): the last one's room change, door or load that hasn't run yet doesn't
    happen in it, nor does what that change was to bring (the player's HP, a loaded save's object states)."""
    controller._pending_scene_path = None
    controller._pending_scene_change = None
    controller._carry_player_hp = False
    controller._pending_saved_entities = None


def _try_fade_scene_change(controller: Any, scene_path: str, spawn_id: str | None) -> bool:
    window = getattr(controller, "window", None)
    overlay = window.transition_fade_overlay if window is not None else None
    if overlay is None:
        return False
    if not _fade_enabled(controller):
        return False
    fade_out_s, fade_in_s = _fade_durations(controller)
    pending = fade_target(controller)
    if pending is not None:  # a fade-out is running: the newest request sets where it ends, it doesn't restart it (E31)
        pending[:] = [scene_path, spawn_id]
        return True
    controller._fade_target = target = [scene_path, spawn_id]

    def _complete() -> None:
        try:
            if controller._fade_target is target:  # (a load since made this change stale: only the fade-in remains)
                controller._fade_target = None
                waiting = None
                if getattr(controller, "_fade_new_game", None) is target:  # (a New Game's fade: it held the queue)
                    controller._fade_new_game = None
                    waiting = drop_old_room_events(window)
                if not perform_scene_change(controller, str(target[0]), spawn_id=target[1]) and waiting is not None and window is not None:
                    window._mesh_event_queue = waiting  # refused: the room that runs on keeps its events (C-05a)
                settle = getattr(controller, "settle_camera", None)  # (no fade-in: the next picture shows the room)
                if callable(settle):
                    settle(1 / 60)
        finally:  # (also when the load raised: the screen comes back; and not over a change asked for during the load)
            if not overlay.is_fading_out:
                overlay.start_fade_in(fade_in_s, after_load=True)

    overlay.start_fade_out(fade_out_s, on_complete=_complete)
    return True


def _fade_enabled(controller: Any) -> bool:
    window = getattr(controller, "window", None)
    if window is None:
        return False
    cfg = window.engine_config
    enabled = bool(getattr(cfg, "scene_fade_enabled", False))
    settings = getattr(controller, "scene_settings", None)
    if isinstance(settings, dict) and "scene_fade_enabled" in settings:
        enabled = bool(settings.get("scene_fade_enabled"))
    return enabled


def _fade_durations(controller: Any) -> tuple[float, float]:
    window = getattr(controller, "window", None)
    cfg = window.engine_config if window is not None else None
    fade_out = float(getattr(cfg, "scene_fade_out_s", 0.2))
    fade_in = float(getattr(cfg, "scene_fade_in_s", 0.2))
    settings = getattr(controller, "scene_settings", None)
    if isinstance(settings, dict):
        if "scene_fade_out_s" in settings:
            fade_out = float(settings.get("scene_fade_out_s", fade_out))
        if "scene_fade_in_s" in settings:
            fade_in = float(settings.get("scene_fade_in_s", fade_in))
    return (max(0.0, fade_out), max(0.0, fade_in))


def perform_scene_change(controller: SceneController, scene_path: str, spawn_id: str | None = None) -> bool:
    """Load a new scene immediately and apply the requested spawn. False when nothing was loaded (no scene, or the room
    was refused and the room that was left runs on)."""
    if not str(scene_path or "").strip():
        return False
    from .reload_check import RoomEntryError, report

    try:
        controller.load_scene(scene_path)
    except RoomEntryError as err:  # (D3: refused, or undone and the room that was left entered again: told why)
        report(controller, err)
        return False

    wc = controller.window.world_controller
    gs = controller.window.game_state_controller

    if wc is not None and gs is not None:
        key = wc.find_scene_key_by_path(scene_path)
        if key:
            try:
                gs.set_var("world_id", wc.id)
                gs.set_var("world_scene_key", key)
            except Exception as exc:
                logger.warning("Failed to persist world vars on scene change: %s", exc, exc_info=True)

    controller.apply_spawn(spawn_id)

    gs = controller.window.game_state_controller
    if gs is not None:
        try:
            gs.set_var("last_scene_path", scene_path)
            gs.set_var("last_spawn_id", spawn_id)
        except Exception as exc:
            logger.warning("Failed to persist last scene vars: %s", exc, exc_info=True)
    return True


def reload_scene(controller: SceneController, new_path: str | None = None) -> bool:
    """Hot reload the current (or provided) scene immediately. The scene is checked first (F7,
    ``reload_check``): one that can't be loaded is refused and the running scene is left exactly as it was.
    ``controller.last_reload_result`` says what happened either way."""
    from . import reload_check
    from .persistence import (
        restore_camera_state,
        restore_player_state,
        snapshot_camera_state,
        snapshot_player_state,
    )

    scene_path = str(new_path or controller.current_scene_path or "").strip()
    controller._carry_player_hp = False

    def _log(msg: str) -> None:
        controller.window.console_log(f"[HotReload] {msg}")

    if not scene_path:
        _log("No active scene to reload")
        reload_check.publish(controller, reload_check.result(
            ok=False, scene_path="", route="immediate", reason="no_scene", stage="preflight",
            message="No active scene to reload", preserved=True))
        return False

    controller._pending_scene_path = None

    scene, refusal = reload_check.check(controller, scene_path, "immediate")
    if refusal is not None:
        _log(refusal["message"])
        reload_check.publish(controller, refusal)
        return False

    gs_controller = controller.window.game_state_controller
    state_snapshot = gs_controller.export_state() if gs_controller is not None else None

    player_snapshot = snapshot_player_state(controller)
    camera_snapshot = snapshot_camera_state(controller)
    entity_count = sum(1 for _ in controller.all_sprites)

    _log(f"Reloading scene: {scene_path}")
    _log(f"Clearing {entity_count} entities...")

    # load_scene clears the layers and the scene's subscriptions itself, after noting what the player removed from
    # the room. Clearing them here first made every object look removed, so a reload came back empty (F7).
    if hasattr(controller.window, "_mesh_event_queue"):
        controller.window._mesh_event_queue = []

    _log("Rebuilding layers...")
    try:
        reload_check.hand_over(controller, scene_path, scene)
        controller.load_scene(scene_path)
    except Exception as exc:
        cause = exc.__cause__ or exc  # (D3's RoomEntryError wraps the error the build raised: that one is named)
        _log(f"Scene reload failed: {exc}")
        logger.exception("Scene reload failed for path: %s", scene_path)
        reload_check.publish(controller, reload_check.result(
            ok=False, scene_path=scene_path, route="immediate", reason="construction_failed", stage="construction",
            message=(f"Scene reload failed while it was being built ({type(cause).__name__}: {cause}); the scene "
                     "that was running had already been cleared. Fix it and reload again."),
            preserved=False, errors=[f"{type(cause).__name__}: {cause}"]))
        return False
    finally:
        reload_check.take(controller, scene_path)  # (not taken by a stand-in loader: dropped)

    if gs_controller is not None and state_snapshot is not None:
        gs_controller.import_state(state_snapshot)

    restore_player_state(controller, player_snapshot)
    restore_camera_state(controller, camera_snapshot)

    _log("Instantiating behaviours:")
    behaviour_lines = controller._build_behaviour_instantiation_lines()
    if behaviour_lines:
        for line in behaviour_lines:
            _log(f"  - {line}")
    else:
        _log("  <no behaviours>")

    _log("Scene reload complete.")
    reload_check.publish(controller, reload_check.result(ok=True, scene_path=scene_path, route="immediate",
                                                         message="Scene reloaded."))
    return True
