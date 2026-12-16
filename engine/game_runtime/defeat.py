"""#806 E26: what a defeat does. Config ``defeat_mode``: "game_over" (the default: the game-over screen, as always) or
"respawn": the player comes back in ``respawn_room`` (default: the room they were defeated in) at ``respawn_spawn``
(default: where that room puts its player) through the ordinary room load (the room-transition fade when
``scene_fade_enabled``), then gets full health and an optional ``respawn_message`` toast. Events ``player_defeated``
(either mode) and ``player_respawned``. Single player: online rooms don't defeat the player.

A respawn asks for its room, then ``settle`` (each frame, from the game tick) finishes it once no room load is on its
way any more: after the whole room change, spawn placement included (a faded change places the player after
``scene_loaded``). It is finished only if that load was the respawn's: the room it asked for, in the same game
session, with a player. A Continue, New Game or Studio Play/Stop that took over the fade, or a load that failed, just
drops it."""

from __future__ import annotations

from typing import Any, NamedTuple

from engine.event_emit import emit_gameplay_event
from engine.i18n import tr
from engine.log_utils import get_logger
from engine.paths import resolve_path
from engine.scene_runtime import room_memory
from engine.scene_runtime.transitions import _resolve_scene_path, fade_target
from engine.window_pause import set_paused

logger = get_logger(__name__)

PENDING = "_mesh_respawn_pending"  # window attribute while a respawn is on its way (a Respawn)
RETRY = "_mesh_retry_pending"  # window attribute from SPACE on the game-over screen until its room reload has settled


class Retry(NamedTuple):
    path: str | None  # the room being reloaded (room_memory.room_key)
    session: Any  # the game session it began in (as Respawn.session)


def retry(window: Any) -> None:
    """SPACE on the game-over screen: reload this room, and show the screen again if that brings no player back."""
    window.request_scene_reload()
    controller = getattr(window, "scene_controller", None)
    path = room_memory.room_key(getattr(controller, "loaded_scene_file", None))
    setattr(window, RETRY, Retry(path, room_memory.session(window)))


class Respawn(NamedTuple):
    path: str  # the room file the respawn's load builds (as the load resolves it)
    spawn: str | None
    session: Any  # the game session it began in (room_memory.session: New Game, Studio Play/Stop replace it)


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
    if getattr(window, PENDING, None) is not None:
        if _loading(controller):
            return True  # (the respawn's room is still on its way: one defeat, one respawn)
        settle(window)  # (its room is up: finished first, then this defeat is a new one)
    room = getattr(controller, "room_path", None)
    room = room if isinstance(room, str) else None
    target = respawn_target(getattr(window, "engine_config", None), room,
                            room_exists=lambda r: resolve_path(_resolve_scene_path(controller, r)).is_file())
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
    setattr(window, PENDING, Respawn(_resolve_scene_path(controller, room), spawn, room_memory.session(window)))
    if spawn:
        window.set_next_spawn_point(spawn)
    window.request_scene_change(room)  # (a fresh room entry: HP isn't carried, the fade runs if the game has one)
    return True


def _loading(controller: Any) -> bool:
    """A room load has been asked for and hasn't run yet (queued for the next frame, or behind a fade-out)."""
    return bool(getattr(controller, "_pending_scene_path", None) or getattr(controller, "_pending_scene_change", None)
                or fade_target(controller) is not None)


def settle(window: Any) -> None:
    """Finish the respawn on its way once its room has loaded (else drop it); nothing while a load is still coming."""
    pending = getattr(window, PENDING, None)
    controller = getattr(window, "scene_controller", None)
    retrying = getattr(window, RETRY, None)
    if retrying is not None and controller is not None and not _loading(controller):
        setattr(window, RETRY, None)
        loaded = room_memory.room_key(getattr(controller, "loaded_scene_file", None))
        same_game = room_memory.session(window) is retrying.session and loaded == retrying.path
        if same_game and controller._find_player_sprite() is None:  # (the reload was refused or failed: still no player)
            logger.warning("retry didn't bring the player back: the game-over screen again")
            show_game_over(window)
            return
    if pending is None or controller is None or _loading(controller):
        return
    setattr(window, PENDING, None)
    player = controller._find_player_sprite()
    same_game = room_memory.session(window) is pending.session
    if player is None and same_game:  # (its load failed, or was refused: the defeated player is gone from the room)
        logger.warning("respawn in %s didn't bring the player back: the game-over screen instead", pending.path)
        show_game_over(window)
        return
    # (the load that ran was the respawn's only if it read the respawn's room: a Continue reads its save slot)
    loaded = room_memory.room_key(getattr(controller, "loaded_scene_file", None))
    if player is None or loaded != room_memory.room_key(pending.path) or not same_game:
        logger.info("respawn in %s dropped: another room load or a new game took its place", pending.path)
        return
    for behaviour in getattr(player, "mesh_behaviours_runtime", None) or ():
        if type(behaviour).__name__ == "Health":  # (matched by name, as everywhere: reloads make new classes)
            behaviour.hp = float(behaviour.max_hp)
    message = str(getattr(window.engine_config, "respawn_message", None) or "").strip()
    hud = getattr(window, "player_hud", None)
    if message and hud is not None:
        hud.enqueue_toast(tr(message), seconds=3.0)
    emit_gameplay_event(window, "player_respawned", {"scene": controller.room_path, "spawn": pending.spawn})


def show_game_over(window: Any) -> None:
    """The game-over screen (defeat_mode "game_over", or a respawn that couldn't bring the player back)."""
    window.game_over = True
    window.game_over_screen.visible = True
    window.game_over_screen.space_was_down = None  # (a SPACE held from the death isn't a retry)
    set_paused(window, True, "game over screen")
