from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, NamedTuple

from engine import optional_arcade, room_name_card
from engine.background_layers import parse_background_layers, parse_foreground_layers
from engine.depth_tint_model import parse_depth_tint_settings
from engine.environment import enter_room
from engine.event_emit import emit_gameplay_event
from engine.hd2d.runtime import configure_scene as configure_hd2d_scene
from engine.hd2d.runtime import settle_loaded_player
from engine.hd2d.world import place_of
from engine.logging_tools import get_logger
from engine.parallax_model import parse_background_planes
from engine.paths import on_project_changed, resolve_path
from engine.scene_lifecycle_model import SceneLoadInputs, build_scene_load_plan
from engine.scene_particles import configure as configure_scene_particles
from engine.scene_particles import release as release_particles
from engine.scene_runtime import room_memory
from engine.scene_runtime.index_build import build_scene_index_from_sprites
from engine.scene_runtime.persistence import restore_player_state, snapshot_player_state
from engine.session_state import BossToasts, OlderSave, session_state_of
from engine.sound_emitters import reset as reset_sounds
from engine.sprite_outline_model import parse_outline_settings
from engine.surface_fx import release as release_surface_fx
from engine.swallowed_exceptions import _log_swallow
from engine.ui import (
    maybe_enqueue_controls_hint_toast,
    maybe_enqueue_preset_mode_toast,
    maybe_enqueue_shadowmask_enabled_toast,
)
from engine.water import release as release_water

logger = get_logger(__name__)


def _restore_camera(window: Any, pos: tuple[float, float], zoom: float | None) -> None:
    window.camera_controller.arrival_at = None  # (put back on purpose: the room's first follow doesn't cut it)
    camera = window.camera
    if camera:
        move_to = getattr(camera, "move_to", None)
        if callable(move_to):
            move_to(pos, 1.0)
        else:
            setattr(camera, "position", pos)
    if zoom is not None:
        window.set_camera_zoom_target(zoom, speed=999.0)



def configure_scene_lighting(window: Any, scene: dict[str, Any], settings: Any, scene_path: str,
                             room: str | None = None) -> None:
    """Set the lighting up for a scene that is loading (before its objects spawn).

    Lights carried by the previous scene's objects are dropped (this scene's objects register their own),
    and a room that doesn't set its own ambient gets the project's, not whatever the last room had. ``room``: the room's
    own file, for messages, when ``scene_path`` is a save slot's.
    """
    lighting = getattr(window, "lighting", None)
    if lighting is None:
        return
    clear_dynamic = getattr(lighting, "clear_dynamic_lights", None)
    if callable(clear_dynamic):
        clear_dynamic()
    # A room may switch lighting on or off; one that doesn't say gets the project's setting. (Before this the
    # scene key was documented and used by demo scenes but never read.) Set before objects spawn: their lights
    # only register while lighting is on.
    project_default = getattr(getattr(window, "engine_config", None), "lighting_enabled", None)
    wanted = settings.get("lighting_enabled", project_default) if isinstance(settings, dict) else project_default
    if wanted is not None:
        lighting.enabled = bool(wanted) and bool(getattr(lighting, "available", True))
    lights_cfg = scene.get("lights")
    if isinstance(lights_cfg, list):
        lighting.configure_scene_lights(lights_cfg)
    else:
        lighting.configure_scene_lights(None)
    ambient_tint = settings.get("ambient_light_rgba") if isinstance(settings, dict) else None
    if ambient_tint is None:  # a room without its own ambient goes back to the project's, not the last room's
        ambient_tint = getattr(getattr(window, "engine_config", None), "ambient_light_rgba", None) or (255, 255, 255, 255)
    try:
        lighting.set_ambient_tint(ambient_tint)
    except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
        _log_swallow("SCEN-003", "engine/scene_lifecycle_controller.py pass-only blanket swallow")
    # How light the room is away from its lamps: its own ambient colour, else the project's (never the last
    # room's). While the day/night clock runs in this room, the clock sets the ambient light instead.
    if not getattr(getattr(window, "day_night", None), "enabled", False):
        base_ambient = getattr(lighting, "base_ambient_color", None)
        room_ambient: Any = settings.get("lighting_ambient_color") if isinstance(settings, dict) else None
        try:
            r, g, b = (max(0, min(255, int(c))) for c in room_ambient[:3])
            lighting.ambient_color = (r, g, b, 255)
        except (TypeError, ValueError):  # not set (or unreadable): the project's
            if base_ambient is not None:
                lighting.ambient_color = base_ambient

    occluders_cfg = scene.get("occluders")
    try:
        from engine.lighting.occluders import (  # noqa: PLC0415
            build_entity_occluders_from_scene_payload,
            build_occluders_from_scene_payload,
        )

        entity_occluders = build_entity_occluders_from_scene_payload(scene)
    except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
        entity_occluders = []

    if "occluders" in scene and isinstance(occluders_cfg, list):
        merged = list(occluders_cfg)
        if entity_occluders:
            merged.extend(entity_occluders)
        lighting.configure_scene_occluders(merged)
    else:
        try:
            revision = int(getattr(window, "scene_dirty_counter", 0) or 0)
            auto_occluders = build_occluders_from_scene_payload(scene, scene_path=scene_path, revision=revision)
            if entity_occluders:
                auto_occluders.extend(entity_occluders)
            lighting.configure_scene_occluders(auto_occluders)
        except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
            lighting.configure_scene_occluders(None)

    try:
        settings_block = scene.get("settings", {})
        settings_block = settings_block if isinstance(settings_block, dict) else {}
        cfg = getattr(window, "engine_config", None)
        # A room without its own setting, or with a word that isn't one, follows the project's (or a developer's
        # override): the previous room's must not carry over.
        from engine.lighting import SHADOWS_MODES, known_shadows_mode  # noqa: PLC0415

        word = settings_block.get("lighting_shadows_mode")
        mode = known_shadows_mode(word)
        if mode is None:
            if word is not None:
                _warn_once(f"{room or scene_path}: settings.lighting_shadows_mode {word!r} is not one of "
                           f"{', '.join(SHADOWS_MODES)}: the room follows the project's", "Lighting")
            project = os.environ.get("MESH_SHADOWS_MODE") or getattr(cfg, "lighting_shadows_mode", None)
            if project is not None:  # (a word that isn't one was reported when the project's settings were applied)
                mode = known_shadows_mode(project) or "none"
        if mode is not None:
            setter = getattr(lighting, "set_shadows_mode", None)
            if callable(setter):
                setter(mode)
            else:
                lighting.shadows_mode = mode
        apply_shadow_look(lighting, settings_block, getattr(cfg, "lighting_shadow_softness", "sharp"))
    except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
        _log_swallow("SCEN-004", "engine/scene_lifecycle_controller.py pass-only blanket swallow")
        pass


def handle_pending_scene_load(controller: Any) -> bool:
    if controller._pending_scene_path is None:
        return False

    path = controller._pending_scene_path
    controller._pending_scene_path = None

    inputs = SceneLoadInputs(
        scene_path=path,
        current_scene_path=controller.current_scene_path,
        preserved_camera_state=controller._preserved_camera_state,
        clear_assets_on_next_load=controller._clear_assets_on_next_load,
        has_assets=controller.window.assets is not None,
        has_audio=controller.window.audio is not None,
        camera_center=controller.window.get_camera_center() if hasattr(controller.window, "get_camera_center") else None,
        camera_zoom=(
            float(controller.window.camera_controller.zoom_state.current)
            if hasattr(controller.window, "camera_controller")
            else None
        ),
    )

    plan = build_scene_load_plan(inputs)

    # Prefer explicitly preserved state (from request_scene_reload), fallback to current
    hot_reload = controller._preserved_camera_state is not None  # (a load of the room one is in, a respawn's, isn't one)
    controller._preserved_camera_state = None

    # A queued reload checks the scene before anything is cleared (F7): refused, the running scene stays as it was.
    from engine.scene_runtime import reload_check  # noqa: PLC0415
    from engine.scene_runtime.transitions import drop_old_room_events, fade_target  # noqa: PLC0415

    scene = None
    if plan.is_reload:
        scene, refusal = reload_check.check(controller, path, "queued")
        if refusal is not None:
            controller._clear_assets_on_next_load = False
            print(f"[Mesh][Scene] {refusal['message']}")
            if fade_target(controller) is None:  # (else the older save's own load may be on its way, behind the fade)
                session_state_of(controller.window).older_save = OlderSave()  # (its position isn't the next room's)
            reload_check.publish(controller, refusal)
            return True

    waiting = drop_old_room_events(controller.window)  # (the room being left's events)

    if plan.should_clear_assets:
        print("[Mesh][Assets] Clearing texture cache before reload")
        controller.window.assets.clear()
        if controller.window.audio is not None:
            controller.window.audio.clear_cache()
    controller._clear_assets_on_next_load = False

    print(f"[Mesh][Scene] Loading pending scene '{path}'")
    try:
        reload_check.hand_over(controller, path, scene)
        controller.load_scene(path)
    except reload_check.RoomEntryError as err:  # (D3: refused or undone; the game runs on, told why)
        cause = err.__cause__ or err
        if err.stage == "preflight" and waiting is not None:
            controller.window._mesh_event_queue = waiting  # refused: the room that runs on keeps its events (C-05a)
        if plan.is_reload and err.stage == "construction":
            reload_check.publish(controller, reload_check.result(
                ok=False, scene_path=path, route="queued", reason="construction_failed", stage="construction",
                message=(f"Scene reload failed while it was being built ({type(cause).__name__}: {cause}); the scene "
                         "that was running had already been cleared. Fix it and reload again."),
                preserved=False, errors=[f"{type(cause).__name__}: {cause}"]))
        reload_check.report(controller, err)
        return True
    finally:
        reload_check.take(controller, path)

    if hot_reload and plan.is_reload and plan.saved_camera_pos is not None:
        print(f"[Mesh][Scene] Restoring camera to {plan.saved_camera_pos}")
        _restore_camera(controller.window, plan.saved_camera_pos, plan.saved_zoom)
    if plan.is_reload:
        reload_check.publish(controller, reload_check.result(ok=True, scene_path=path, route="queued",
                                                             message="Scene reloaded."))

    return True


def handle_pending_scene_change(controller: Any) -> bool:
    if not controller._pending_scene_change:
        return False
    info = controller._pending_scene_change
    controller._pending_scene_change = None
    controller._perform_scene_change(info["scene_path"], info.get("spawn_id"))
    return True


_MUSIC_WARNED: set[str] = set()


@on_project_changed
def clear_music_warnings() -> None:
    """Another project's same mistake is warned of again (TD0 B-12)."""
    _MUSIC_WARNED.clear()


def _warn_once(message: str, area: str = "Audio") -> None:
    if message not in _MUSIC_WARNED:
        _MUSIC_WARNED.add(message)
        logger.warning("[Mesh][%s] %s", area, message)


def _number(settings: dict[str, Any], key: str, default: float) -> float:
    value = settings.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        if key in settings:
            _warn_once(f"settings.{key} is not a number ({value!r}): {default} used")
        return float(default)
    return float(value)


def apply_scene_music(window: Any, settings: Any) -> None:
    """A room's music, as the room is entered (also a loaded save's room, and a room entered again):

    - no ``music`` setting: the music playing carries on (a track, or silence);
    - ``"music": null`` or ``""``: silence (the music playing stops, or fades out);
    - ``"music": "<path>"``: that track at ``music_volume``. The track already playing carries on uninterrupted
      (only its volume eased to this room's); a track that can't be played leaves the music as it was (logged once);
    - anything else (a number, an object: never valid): treated as no setting, with a warning.

    Changes crossfade (both tracks playing during the fade) when ``music_crossfade_enabled`` is on in the project's
    config or the room's settings, over ``music_crossfade_out_s`` / ``music_crossfade_in_s``; otherwise they're
    immediate. Mesh Studio's editor turns room music off (``audio.scene_music``): it plays in play-tests only."""
    audio = getattr(window, "audio", None)
    if audio is None or not getattr(audio, "scene_music", True) or not isinstance(settings, dict) or "music" not in settings:
        return
    music = settings["music"]
    if music is not None and not isinstance(music, str):
        _warn_once(f"settings.music must be a path or null, not {music!r}: the music playing carries on")
        return
    cfg = getattr(window, "engine_config", None)
    crossfade = bool(settings.get("music_crossfade_enabled", getattr(cfg, "music_crossfade_enabled", False)))
    fade_out = _number(settings, "music_crossfade_out_s", float(getattr(cfg, "music_crossfade_out_s", 0.25))) if crossfade else 0.0
    fade_in = _number(settings, "music_crossfade_in_s", float(getattr(cfg, "music_crossfade_in_s", 0.25))) if crossfade else 0.0
    audio.transition_music(music or "", fade_out_s=fade_out, fade_in_s=fade_in,
                           volume=_number(settings, "music_volume", 1.0) if music else 0.0)


def _player_health(controller: Any) -> Any:
    player = controller._find_player_sprite()
    return next((b for b in getattr(player, "mesh_behaviours_runtime", None) or [] if type(b).__name__ == "Health"), None)


def _same_room(a: str | None, b: str) -> bool:
    if not a:
        return False
    return a == b or resolve_path(a).resolve() == resolve_path(b).resolve()


# What a room entry changes on the controller before its objects are built: put back as it was when the build fails.
_ROOM_STATE = ("current_scene_path", "loaded_scene_file", "room_path", "_room_session", "_room_idless",
               "loaded_scene_data", "_loaded_scene_source_data", "_loaded_from_save", "open_edits", "unsaved_edits")
# What a room's top-level ``state`` block replaces (GameStateController.import_state): put back if the room fails.
_IMPORTED_STATE = ("flags", "counters", "variables", "values", "chapter", "main_quest_id", "playtime_seconds", "level",
                   "xp", "equipment", "perks")


def load_scene(controller: Any, scene_path: str, *, strict: bool = True) -> dict[str, Any]:
    """Enter a room: load its JSON scene file and build sprites for it (D3: transactionally).

    The room is read, and validated strictly, before anything of the room being left is taken down: one that can't be
    read or isn't valid raises ``RoomEntryError`` (stage "preflight") and the room that was running is untouched.
    ``strict=False`` (Mesh Studio's editor, which must open an invalid room to fix it) keeps the loader's empty
    fallback for a room that fails validation. A room that fails while it is built is undone (``_undo_entry``), the
    room that was left entered again where there is one, and ``RoomEntryError`` (stage "construction") raised."""
    from engine.scene_runtime import reload_check  # noqa: PLC0415

    print(f"[Mesh][Scene] Loading scene '{scene_path}'")
    controller._fade_target = None  # a faded change still waiting is stale now: this load is the room change (E31)
    checked = reload_check.take(controller, scene_path)  # (a reload checked this scene before clearing anything)
    scene = checked
    if scene is None:
        scene, problem = reload_check.read(controller, scene_path, strict=strict)
        if problem is not None:
            reason, detail, errors = problem
            running = controller.current_scene_path
            if running and _other_game(controller, scene_path, getattr(controller, "_room_session", None)):
                # The room running belongs to the game this entry was to replace (its state already replaced): it
                # can't run on with the new game's state (a save would record the mix). No room, as after a build.
                _leave_nothing(controller, {name: None for name in _ROOM_STATE})
                _stop_music(controller.window)
                raise reload_check.RoomEntryError(
                    scene_path, f"Room not entered: {detail}. The game it was to start is left without a room.",
                    stage="preflight", reason=reason, recovered=False, errors=errors)
            _drop_entry_requests(controller)
            still = "The room that was running is still running, unchanged." if running else ""
            raise reload_check.RoomEntryError(scene_path, f"Room not entered: {detail}. {still}".strip(),
                                              stage="preflight", reason=reason, recovered=True, errors=errors)
        if scene is None:  # (a stand-in loader: no strict read to check with)
            scene = controller.window.scene_loader.load_scene(scene_path)
    window = controller.window
    left = {name: getattr(controller, name, None) for name in _ROOM_STATE}
    health = _player_health(controller)
    audio: Any = getattr(window, "audio", None)
    queue = getattr(window, "_mesh_event_queue", None)
    before = _Before(
        room=left, player=(snapshot_player_state(controller), float(health.hp) if health is not None else None),
        from_save=_from_save(window, scene_path),
        state=_game_state_before(window, scene),
        music=audio.snapshot_music() if callable(getattr(audio, "snapshot_music", None)) else None,
        events=list(queue) if isinstance(queue, list) else None)
    try:
        return _build_room(controller, scene_path, scene, checked)
    except Exception as exc:  # D3: any failure while the room is built is undone, then raised as RoomEntryError
        raise _undo_entry(controller, scene_path, before, exc, strict) from exc


class _Before(NamedTuple):
    """What entering a room may change, as it was before: put back if the room fails while it is built."""

    room: dict[str, Any]  # the room paths (_ROOM_STATE)
    player: tuple[Any, float | None]  # the player's position, and HP
    from_save: bool  # entered from a save, whose game state has replaced this game's
    state: tuple[Any, dict[str, Any], Any] | None  # what the room's ``state`` block replaces (None: it has none)
    music: Any  # the music playing (the audio's snapshot)
    events: list[Any] | None  # the gameplay events waiting


def _from_save(window: Any, scene_path: str) -> bool:
    """Whether this entry loads a save (a slot, or the legacy Continue that names its room), whose game state has
    replaced this game's already."""
    return (room_memory.is_save_slot(window, scene_path)
            or session_state_of(window).older_save.scene_path is not None)


def _other_game(controller: Any, scene_path: str, room_session: Any) -> bool:
    """Whether this entry belongs to another game than the room ``room_session`` was built in: a new game (New Game,
    Studio's Play: the game session was replaced) or a save loading."""
    return _from_save(controller.window, scene_path) or room_session is not room_memory.session(controller.window)


def _game_state_before(window: Any, scene: Any) -> tuple[Any, dict[str, Any], Any] | None:
    gsc = window.game_state_controller
    state = getattr(gsc, "state", None)
    if not isinstance(scene, dict) or not isinstance(scene.get("state"), dict) or state is None:
        return None
    quests = getattr(gsc, "quests", None)
    to_dict = getattr(quests, "to_dict", None)
    return (state, copy.deepcopy({name: getattr(state, name) for name in _IMPORTED_STATE if hasattr(state, name)}),
            copy.deepcopy(to_dict()) if callable(to_dict) else None)


def _put_game_state_back(window: Any, before: tuple[Any, dict[str, Any], Any] | None) -> None:
    if before is None:
        return
    state, values, quests = before
    for name, value in values.items():
        setattr(state, name, value)
    load = getattr(getattr(window.game_state_controller, "quests", None), "load_from_dict", None)
    if quests is not None and callable(load):
        load(quests)


def _drop_entry_requests(controller: Any) -> None:
    """What was queued for the room that wasn't entered must not reach the next room: its spawn point, a loaded save's
    object states and player position (and the legacy Continue's room)."""
    window = controller.window
    set_spawn = getattr(window, "set_next_spawn_point", None)
    if callable(set_spawn):
        set_spawn(None)
    controller._pending_saved_entities = None
    session_state_of(window).older_save = OlderSave()


def _undo_entry(controller: Any, scene_path: str, before: _Before, exc: Exception, strict: bool) -> Exception:
    """A room failed while it was built: leave nothing of it behind, then enter the room that was left again where
    that is possible (a game's room entry, in the same game, from a room that isn't the one that failed); else stay in
    the safe state: an empty room, its settings, backgrounds and room music gone. Returns the RoomEntryError to raise.

    Never back into the room that was left when this entry began a different game (New Game, Studio's Play: the game
    session changed) or came from a save (its game state replaced this game's): that room with the other game's state
    is a mix a save would record. Then the safe state names no room (nothing to save) and the main menu opens."""
    from engine.scene_runtime import reload_check  # noqa: PLC0415

    window = controller.window
    logger.error("[Mesh][Scene] '%s' failed while it was being built", scene_path, exc_info=exc)
    if before.events is not None:
        window._mesh_event_queue = before.events  # (none its behaviours queued while it was built)
    _put_game_state_back(window, before.state)  # (its ``state`` block)
    other_game = before.from_save or before.room["_room_session"] is not room_memory.session(window)
    # The room paths name the room that was left again (a save names it, not this one); in another game, no room.
    _leave_nothing(controller, {name: None for name in before.room} if other_game else before.room)
    back = before.room["current_scene_path"]
    recovered = False
    if strict and back and not other_game and not _same_room(back, scene_path):
        try:
            load_scene(controller, back)
        except reload_check.RoomEntryError as again:
            logger.error("[Mesh][Scene] the room that was left, '%s', couldn't be entered again either: %s", back, again)
        else:
            recovered = True
            position, hp = before.player
            restore_player_state(controller, position)
            health = _player_health(controller)
            if health is not None and hp is not None:
                health.hp = min(hp, float(health.max_hp))
    if recovered and before.music is not None:
        window.audio.restore_music(before.music)  # (the room left may have no music of its own: the failed room's stops)
    elif not recovered:
        _stop_music(window)
    outcome = (f"back in {Path(back).name}" if recovered else
               f"the game is left empty{f' in {Path(back).name}' if back and not other_game else ''}")
    return reload_check.RoomEntryError(
        scene_path, f"Room not entered: {Path(scene_path).name} failed while it was being built "
                    f"({type(exc).__name__}: {exc}); {outcome}.",
        stage="construction", reason="construction_failed", recovered=recovered, errors=[f"{type(exc).__name__}: {exc}"])


def _leave_nothing(controller: Any, room: dict[str, Any]) -> None:
    """The safe state: no object, subscription, queued spawn or request of the room being built (or of the room that
    ran, for another game); the room paths set to ``room``; none of its settings, backgrounds, weather sounds or
    emitters; the UI and fade overlay registered again; input unlocked."""
    window = controller.window
    controller.entities._pending_ops.clear()  # its objects queued so far: never added to a later room (#791)
    controller._clear_scene_event_subscriptions()  # the subscriptions its behaviours made
    controller._clear_layers()  # its objects already built
    for name, value in room.items():
        setattr(controller, name, value)
    # Room memory: nothing of this room's (leaving the empty room must not note its objects as collected); the room
    # that was left was noted as it was left.
    controller._room_spawned_ids, controller._room_respawn_ids = set(), set()
    controller._room_player_ids, controller._room_fact_ids, controller._room_file_ids = set(), set(), {}
    controller.live_conditions = None
    controller.scene_settings = {}
    controller._background_layers = parse_background_layers({})
    controller._foreground_layers = parse_foreground_layers({})
    controller._background_planes = parse_background_planes({})
    controller._background_plane_texture_cache.clear()
    reset_sounds(window, "", {})
    _drop_entry_requests(controller)
    controller._rebuild_ui_for_scene()  # the UI and the fade overlay, which _clear_layers took down
    window.clear_input_locks()


def leave_room(controller: Any) -> None:
    """No room at all: the safe state, naming no room, its music stopped (Mesh Studio, when the room it edits can't be
    shown: nothing of an earlier room, a play-test's or a half-built one, stays on the map)."""
    _leave_nothing(controller, {name: None for name in _ROOM_STATE})
    _stop_music(controller.window)


def _stop_music(window: Any) -> None:
    stop = getattr(getattr(window, "audio", None), "stop_music", None)
    if callable(stop):
        stop()


def _build_room(controller: Any, scene_path: str, scene: dict[str, Any], checked: dict[str, Any] | None,
                ) -> dict[str, Any]:
    carried_hp: float | None = None
    if getattr(controller, "_carry_player_hp", False):
        controller._carry_player_hp = False
        health = _player_health(controller)  # (read now: the room being left is still built)
        if health is not None and health.hp > 0:
            carried_hp = float(health.hp)
    # Every room change comes through here: note what was collected or defeated in the room being left.
    # Not when loading a save: its game state, room memory included, has just replaced this one.
    from_save = room_memory.is_save_slot(controller.window, scene_path)
    if not from_save:
        room_memory.remember_removed(controller)
    controller._clear_scene_event_subscriptions()
    try:
        from engine.lighting.occluders import reset_entity_occluder_cache  # noqa: PLC0415

        reset_entity_occluder_cache()
    except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
        _log_swallow("SCEN-001", "engine/scene_lifecycle_controller.py pass-only blanket swallow")
        pass
    left_room, left_session = getattr(controller, "room_path", None), getattr(controller, "_room_session", None)
    # The room this is, also when it comes from a save slot (which records the room it was made in): after a load, the
    # room's path as a fresh entry gives it, never the save file's (E23 / #745).
    room = getattr(controller.window.scene_loader, "last_saved_from", None) or scene_path
    controller.current_scene_path = room
    controller.loaded_scene_file = scene_path
    if getattr(controller.window, "switch_room_pending", False) is True:
        controller.window.switch_room_pending = False  # (#721: the switched-to project's room is built now)
    # (B-09: the save's own id-less objects are told from its room's by this; None: not loaded from a save)
    controller._room_idless = None if checked is not None else getattr(controller.window.scene_loader, "last_room_idless", None)
    controller.room_path = room_memory.room_key(room)
    # A real entry (``scene_loaded``'s ``entered``): a door into another room, or a new game (New Game, Studio's Play);
    # never a save loading, a hot reload, the same room again (a reload, a respawn where the player fell).
    # A new game wins: New Game from the menu into the room behind it is queued as a reload of that room.
    # (engine.savegame's legacy Continue names its room just before asking for it: read once, by this very load; its
    # player position, ``older_save.player_pos``, is applied further down. Another room, whose change overtook it,
    # gets neither)
    from engine.scene_runtime.transitions import _resolve_scene_path  # noqa: PLC0415

    older_save = session_state_of(controller.window).older_save
    legacy_continue, older_save.scene_path = older_save.scene_path, None
    continued = bool(legacy_continue) and _same_room(_resolve_scene_path(controller, str(legacy_continue)), scene_path)
    if not continued:
        older_save.player_pos = None
    if from_save or continued:  # (what the HUD said of a boss since that save was made hasn't happened in it)
        session_state_of(controller.window).boss_toasts = BossToasts()
    controller.room_entered = not from_save and not continued and (
        left_session is not room_memory.session(controller.window)
        or (checked is None and not _same_room(left_room, controller.room_path)))
    controller.loaded_scene_data = scene
    controller.sensors_runtime.reset()
    # The room as its file has it, apart from the scene the game builds and changes: what the room tools edit and save
    # (the filled-in scene, saved, would freeze every prefab into the room). After a save: the room, not the save.
    take = getattr(controller.window.scene_loader, "take_as_read", None)
    as_read = take(scene) if callable(take) else None
    if isinstance(as_read, tuple):
        room_as_read, controller._loaded_from_save = as_read
        controller._loaded_scene_source_data = room_as_read if room_as_read is not None else controller._loaded_from_save
    else:  # (a stand-in loader)
        controller._loaded_scene_source_data = copy.deepcopy(scene) if isinstance(scene, dict) else {}
        controller._loaded_from_save = None
    controller.open_edits, controller.unsaved_edits = None, []
    controller._background_layers = parse_background_layers(scene)
    controller._foreground_layers = parse_foreground_layers(scene)
    controller._background_planes = parse_background_planes(scene)
    controller._background_plane_texture_cache.clear()  # Clear texture cache on scene load

    try:
        recorder = getattr(controller.window, "record_recent_scene", None)
        if callable(recorder):
            recorder(scene_path)
    except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
        _log_swallow("SCEN-002", "engine/scene_lifecycle_controller.py pass-only blanket swallow")
        pass

    controller._apply_theme_runtime(scene)

    controller.scene_settings = scene.get("settings", {})
    # Load render sort mode from scene settings
    raw_sort_mode = controller.scene_settings.get("render_sort_mode", "y_sort")
    controller._render_sort_mode = str(raw_sort_mode) if raw_sort_mode in ("y_sort", "explicit_z") else "y_sort"
    # Load shadows enabled setting (default True)
    controller._shadows_enabled = bool(controller.scene_settings.get("shadows_enabled", True))
    # Load contact shadows setting (default True when shadows enabled)
    controller._shadows_contact_enabled = bool(controller.scene_settings.get("shadows_contact_enabled", True))
    # Load AO shadows setting (default False - subtle, opt-in)
    controller._shadows_ao_enabled = bool(controller.scene_settings.get("shadows_ao_enabled", False))
    # Load depth tint settings (default disabled)
    controller._depth_tint_settings = parse_depth_tint_settings(controller.scene_settings)
    # Load outline settings (default disabled)
    controller._outline_settings = parse_outline_settings(controller.scene_settings)
    controller._apply_scene_settings(controller.scene_settings)
    controller._apply_scene_state(scene.get("state"))
    controller._configure_camera_from_scene(controller.scene_settings)

    # Reset collision rules to default
    controller.collision_rules = dict(controller._default_collision_rules)
    scene_rules = scene.get("collision_rules")
    if isinstance(scene_rules, dict):
        controller._apply_collision_rules_overrides(scene_rules)

    controller.window.world_width = controller.scene_settings.get("world_width")
    controller.window.world_height = controller.scene_settings.get("world_height")
    configure_scene_lighting(controller.window, scene, controller.scene_settings, scene_path, controller.room_path)
    configure_hd2d_scene(controller.window, controller.scene_settings, scene)
    release_particles(controller.window)  # the last room's 2D weather, 2D water and marks' GPU objects freed ...
    release_water(controller.window)
    release_surface_fx(controller.window)
    enter_room(controller.window)  # ... then its own environment starts empty, its clock at 0: no water, campfires,
    # weather or footprints of the last room's (engine.environment); its water and campfires register as their objects
    # are made
    configure_scene_particles(controller.window, controller.scene_settings, scene)  # after the renderer: HD-2D's own them
    reset_sounds(controller.window, str(controller.room_path or scene_path), controller.scene_settings)  # emitters too

    apply_scene_music(controller.window, controller.scene_settings)

    controller._ensure_layers(scene.get("layers", []))
    controller._clear_layers()
    scene_dir = Path(scene_path).resolve().parent
    controller._load_tilemap_layers(scene, scene_dir)

    total_spawned = 0
    from engine.scene_entity_gating import filter_entities_by_flags, is_player_entity_payload  # noqa: PLC0415
    from engine.scene_runtime.live_conditions import LiveConditions  # noqa: PLC0415

    getter = getattr(controller.window, "get_flag", None)
    getter = getter if callable(getter) else None
    # (Studio's editing view shows all of them, see-through)
    entities_payload = (list(scene.get("entities", [])) if getattr(controller, "show_gated_objects", False) is True else
                        filter_entities_by_flags(scene.get("entities", []), get_flag=getter))
    gone = room_memory.removed_ids(controller.window, controller.room_path)  # collected or defeated earlier
    conditions = controller.live_conditions = LiveConditions(controller, scene.get("entities", []), getter, gone)
    entities_payload = [e for e in entities_payload
                        if not (isinstance(e, dict) and e.get("id") in gone and not is_player_entity_payload(e)
                                and e.get("respawn") is not True)]  # (#750; one that respawns is always back)
    in_file = controller._loaded_scene_source_data.get("entities")  # (never what a loaded save adds)
    controller._room_file_ids = room_memory.id_counts(in_file if isinstance(in_file, list) else [])
    # Room memory is of the room's own objects: one spawned in play is gone from the next save once it is defeated, and
    # its id is free for another.
    controller._room_spawned_ids = room_memory.spawned_ids(entities_payload) & controller._room_file_ids.keys()
    controller._room_respawn_ids = room_memory.respawn_ids(entities_payload)  # (never remembered as removed)
    controller._room_session = room_memory.session(controller.window)  # (what it records belongs to this game)
    all_entities = scene.get("entities")  # (all of them: an id shared with a gated or removed object still is)
    controller._room_player_ids = room_memory.player_ids(all_entities if isinstance(all_entities, list) else [])
    controller._room_fact_ids = room_memory.fact_ids(all_entities if isinstance(all_entities, list) else [])
    for entity in entities_payload:
        sprite = controller._create_sprite(entity)  # (TD2 tests inject faults at the private name: T3a keeps it here)
        conditions.made(entity, sprite)
        if not sprite:
            continue
        layer_name = entity.get("layer", "entities")
        if layer_name not in controller.layers:
            print(f"[Mesh][Scene] WARNING: Layer '{layer_name}' missing, creating on the fly")
            controller.layers[layer_name] = optional_arcade.arcade.SpriteList()
        is_solid = bool(entity.get("solid", False))
        sprite.mesh_is_solid = is_solid
        controller.entities.enqueue_spawn(sprite, layer_name=layer_name, is_solid=is_solid)
        total_spawned += 1

    conditions.settled()

    # Build deterministic per-scene entity index once per load.
    # Use the same iteration order as legacy lookup paths (layer order).
    controller.entities.apply_pending_ops(controller, stage="load")
    from engine.behaviours.drop_table import lay_remembered_loot  # noqa: PLC0415

    lay_remembered_loot(controller)  # what defeated enemies left on the ground (#627)
    health = _player_health(controller) if carried_hp is not None else None
    if health is not None and carried_hp is not None:  # (before a loaded save's states: those win)
        health.hp = min(carried_hp, float(health.max_hp))
    pending = getattr(controller, "_pending_saved_entities", None)
    if pending is not None:  # a loaded save's object states belong to this room, now that it exists
        controller._pending_saved_entities = None
        from engine.save_runtime import entity_state  # noqa: PLC0415

        if isinstance(pending, entity_state.PendingSavedEntities):  # (a save's: with the identity context it carries)
            entity_state.apply_pending_saved_entities(controller, pending)
        else:
            entity_state.apply_entities(controller, pending)
    if from_save and getattr(controller.window.scene_loader, "last_player_height_lost", False) is True:
        _stand_on_the_floor(controller)
    if from_save and getattr(controller.window.hd2d_world, "scale", 1.0) != 1.0:  # (a save into a room of another
        # character size: the player may stand where it no longer lets them; not a door. At size 1 and in a room without
        # a World nothing is read or touched: exactly as before)
        settle_loaded_player(controller.window.hd2d_world, controller._find_player_sprite(), controller.solid_sprites)
    if from_save and (loaded := controller._find_player_sprite()) is not None:
        loaded.mesh_hd2d_carried = place_of(loaded)  # (HD-2D: put on a floor if a cutscene had left them off any)
    facing = None if checked is not None else getattr(controller.window.scene_loader, "last_player_facing", None)
    player = controller._find_player_sprite() if facing else None
    if player is not None:  # a loaded save's player faces the way it did (E18: kept in the save's meta)
        from engine.scene_runtime.spawn import turn  # noqa: PLC0415

        turn(player, facing)
    controller._scene_index = build_scene_index_from_sprites(controller.all_sprites)
    controller.entities.invalidate("scene_load")

    print(f"[Mesh][Scene] Scene ready with {total_spawned} sprite(s)")
    editor = getattr(controller.window, "editor_controller", None)
    record_recent = getattr(editor, "record_recent_scene", None) if editor is not None else None
    if callable(record_recent):
        record_recent(controller.current_scene_path)
    refresh_live_bridge = getattr(editor, "refresh_live_bridge_scene", None) if editor is not None else None
    if callable(refresh_live_bridge):
        refresh_live_bridge()
    # Auto-apply HD2D defaults if configured and scene lacks HD2D keys
    auto_apply_hd2d = getattr(editor, "maybe_auto_apply_hd2d_defaults", None) if editor is not None else None
    if callable(auto_apply_hd2d):
        try:
            auto_apply_hd2d()
        except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
            _log_swallow("SCEN-005", "engine/scene_lifecycle_controller.py pass-only blanket swallow")
            pass
    controller._rebuild_ui_for_scene()
    maybe_enqueue_controls_hint_toast(controller.window, scene_id=controller.current_scene_path, seconds=4.0)
    maybe_enqueue_preset_mode_toast(controller.window, scene_id=controller.current_scene_path, seconds=4.0)
    maybe_enqueue_shadowmask_enabled_toast(controller.window, seconds=4.0)
    controller._apply_pending_spawn_point()
    try:
        from engine.savegame import _apply_pending_savegame_player_pos  # noqa: PLC0415

        if _apply_pending_savegame_player_pos(controller.window):
            _stand_on_the_floor(controller)
    except Exception:  # noqa: BLE001  # REASON: scene lifecycle controller fallback isolation
        _log_swallow("SCEN-006", "engine/scene_lifecycle_controller.py pass-only blanket swallow")
        pass
    # CameraFollow is paused in the editor; keep a newly opened scene on the canvas.
    frame_scene = getattr(editor, "frame_scene_on_canvas", None) if editor is not None else None
    if callable(frame_scene) and getattr(editor, "active", False):
        frame_scene()
    controller.window.clear_input_locks()
    # The room is built, its player placed and its UI up: games and plugins hook room changes here (#806 E28).
    # (noted now, before scene_loaded: a game saving on it saves this room as entered)
    controller.room_first_visit = controller.room_entered and room_name_card.note_entry(controller.window, controller)
    emit_gameplay_event(controller.window, "scene_loaded",  # (the room, also after a save load)
                        {"scene": controller.room_path, "entered": controller.room_entered})
    return scene


def _stand_on_the_floor(controller: Any) -> None:
    """The player, placed by a save that knows no height (an older one) or a damaged one: in an HD-2D room, on the floor
    there nearest the height the room gives them."""
    from engine.scene_runtime.spawn import arrive  # noqa: PLC0415

    player = controller._find_player_sprite()
    arrive(controller, player, {"elevation": (getattr(player, "mesh_entity_data", None) or {}).get("elevation", 0.0)})


def apply_shadow_look(lighting: Any, settings_block: dict[str, Any], default_softness: str = "sharp") -> None:
    """A room's shadow edges and their fine-tuning. Each falls back to its default, so one room's never carries
    into the next."""
    softness = settings_block.get("lighting_shadow_softness", default_softness)
    lighting.shadow_softness = softness if softness in ("sharp", "soft", "softer") else "sharp"
    edge = settings_block.get("lighting_shadow_edge")
    lighting.shadow_edge_px = float(edge) if isinstance(edge, (int, float)) else None
    strength = settings_block.get("lighting_shadow_strength")
    lighting.shadow_strength = float(strength) if isinstance(strength, (int, float)) else 1.0
    quality = settings_block.get("lighting_shadow_quality")
    lighting.shadow_quality = quality if quality in ("low", "normal", "high") else "normal"
    lighting.character_shadows = settings_block.get("lighting_character_shadows") is not False
