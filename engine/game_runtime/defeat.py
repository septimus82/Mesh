"""#806 E26: what a defeat does. Config ``defeat_mode``: "game_over" (the default: the game-over screen, as always) or
"respawn": the player comes back in ``respawn_room`` (default: the room they were defeated in) at ``respawn_spawn``
(default: where that room puts its player) with full health, through the ordinary room load (the room-transition fade
when ``scene_fade_enabled``), with an optional ``respawn_message`` toast. Events ``player_defeated`` (either mode)
and ``player_respawned`` (once the room is built and the player placed). Single player: online rooms don't defeat
the player."""

from __future__ import annotations

from typing import Any

from engine.event_emit import emit_gameplay_event
from engine.i18n import tr
from engine.log_utils import get_logger
from engine.paths import resolve_path

logger = get_logger(__name__)

PENDING = "_mesh_respawn_pending"  # window attribute while a respawn's room load is on its way: (unsubscribe, spawn)


def respawn_target(config: Any, current_room: str | None, *, room_exists: Any = None) -> tuple[str, str | None] | None:
    """(room, spawn id) a defeat brings the player back at, or None: the game-over screen. ``room_exists(room)``
    (optional) refuses a configured room that isn't there: game over, as without the setting, never a game stuck
    without its player."""
    if str(getattr(config, "defeat_mode", "game_over") or "").strip() != "respawn":
        return None
    chosen = str(getattr(config, "respawn_room", None) or "").strip()
    room = chosen or str(current_room or "").strip()
    if not room:
        return None
    if chosen and room_exists is not None and not room_exists(room):
        logger.warning("respawn_room %r not found: the game-over screen instead", chosen)
        return None
    return room, (str(getattr(config, "respawn_spawn", None) or "").strip() or None)


def player_defeated(window: Any) -> bool:
    """The player was just defeated: say so, and bring them back if the game chose respawn. False: game over."""
    controller = getattr(window, "scene_controller", None)
    room = getattr(controller, "room_path", None)
    room = room if isinstance(room, str) else None
    if getattr(window, PENDING, None) is not None:
        return True  # (a respawn is already on its way: one defeat, one respawn)
    target = respawn_target(getattr(window, "engine_config", None), room,
                            room_exists=lambda r: _room_exists(controller, r))
    emit_gameplay_event(window, "player_defeated", {"scene": room, "mode": "game_over" if target is None else "respawn"})
    if target is None:
        return False
    room, spawn = target
    cutscenes = getattr(window, "cutscene_controller", None)
    if cutscenes is not None:
        cutscenes.stop()  # (what the defeat interrupted ends: the room load clears input locks and rebuilds the UI)
    ui = getattr(window, "ui_controller", None)
    if ui is not None:
        ui.close_dialogue()
    unsubscribe = window.event_bus.subscribe("scene_loaded", lambda _event: _respawned(window))
    setattr(window, PENDING, (unsubscribe, spawn))
    if spawn:
        window.set_next_spawn_point(spawn)
    window.request_scene_change(room)  # (a fresh room entry: HP isn't carried, the fade runs if the game has one)
    return True


def _room_exists(controller: Any, room: str) -> bool:
    from engine.scene_runtime.transitions import _resolve_scene_path  # noqa: PLC0415  # (a world key or a file)

    return resolve_path(_resolve_scene_path(controller, room)).is_file()


def _respawned(window: Any) -> None:
    pending = getattr(window, PENDING, None)
    if pending is None:
        return
    setattr(window, PENDING, None)
    unsubscribe, spawn = pending
    unsubscribe()
    controller = window.scene_controller
    player = controller._find_player_sprite()
    for behaviour in getattr(player, "mesh_behaviours_runtime", None) or ():
        if type(behaviour).__name__ == "Health":  # (matched by name, as everywhere: reloads make new classes)
            behaviour.hp = float(behaviour.max_hp)
    message = str(getattr(window.engine_config, "respawn_message", None) or "").strip()
    hud = getattr(window, "player_hud", None)
    if message and hud is not None:
        hud.enqueue_toast(tr(message), seconds=3.0)
    emit_gameplay_event(window, "player_respawned", {"scene": controller.room_path, "spawn": spawn})
