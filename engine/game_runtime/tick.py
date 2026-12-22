from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine import environment, scene_particles, sound_emitters, surface_fx
from engine.action_runtime.registry import maybe_auto_open_quest_log
from engine.game_runtime import defeat
from engine.logging_tools import get_logger
from engine.quest_ui import maybe_enqueue_demo_interior_hint, maybe_enqueue_quest_progress_toast
from engine.swallowed_exceptions import _log_swallow, record_swallowed
from engine.window_pause import set_paused

if TYPE_CHECKING:
    from engine.game import GameWindow


logger = get_logger(__name__)


# Module-level ghosting cache state
_ghosting_cache: dict[str, Any] = {
    "previous_state": None,
    "snapshots": [],
    "sprites_by_id": {},
}


def _apply_editor_sprite_ghosting(window: "GameWindow") -> tuple[list, dict]:
    """Apply editor sprite ghosting if alt-drag duplicate is active.

    Uses caching to avoid redundant sprite mutations when state hasn't changed.

    Returns:
        Tuple of (snapshots, sprites_by_id) for restore, or ([], {}) if inactive.
    """
    editor = window.editor_controller
    if editor is None or not getattr(editor, "active", False):
        _ghosting_cache["previous_state"] = None
        return [], {}

    # Get ghost settings from editor controller
    ghost_enabled = getattr(editor, "get_ghost_originals_enabled", lambda: True)()
    if not ghost_enabled:
        _ghosting_cache["previous_state"] = None
        return [], {}

    alt_dup_active = getattr(editor, "_alt_dup_active", False)
    if not alt_dup_active:
        _ghosting_cache["previous_state"] = None
        return [], {}

    original_ids = getattr(editor, "_alt_dup_original_selection", None)
    if not original_ids:
        _ghosting_cache["previous_state"] = None
        return [], {}

    # Get settings
    ghost_alpha = getattr(editor, "get_ghost_originals_alpha", lambda: 90)()
    ghost_dim_scale = getattr(editor, "get_ghost_originals_dim_scale", lambda: 0.65)()

    try:
        from engine.editor.editor_sprite_ghosting import (
            apply_ghosting_to_sprites,
            build_sprite_lookup_for_ghosting,
            make_ghosting_cache_key,
            should_reapply_ghosting,
        )

        # Check if we need to reapply ghosting
        current_state = make_ghosting_cache_key(
            ghost_ids=original_ids,
            alpha=ghost_alpha,
            dim_scale=ghost_dim_scale,
            enabled=ghost_enabled,
            alt_dup_active=alt_dup_active,
        )
        previous_state = _ghosting_cache.get("previous_state")

        if not should_reapply_ghosting(current_state, previous_state):
            # Cache hit - return cached snapshots and sprites
            return _ghosting_cache["snapshots"], _ghosting_cache["sprites_by_id"]

        # Cache miss - need to reapply ghosting
        sprites_by_id = build_sprite_lookup_for_ghosting(editor, original_ids)
        if not sprites_by_id:
            _ghosting_cache["previous_state"] = None
            return [], {}

        snapshots = apply_ghosting_to_sprites(
            sprites_by_entity_id=sprites_by_id,
            ghost_entity_ids=original_ids,
            ghost_alpha=ghost_alpha,
            ghost_color_scale=ghost_dim_scale,
        )

        # Update cache
        _ghosting_cache["previous_state"] = current_state
        _ghosting_cache["snapshots"] = snapshots
        _ghosting_cache["sprites_by_id"] = sprites_by_id

        return snapshots, sprites_by_id
    except Exception as exc:  # noqa: BLE001  # REASON: editor ghosting is visual-only and should log without breaking the runtime tick
        _log_swallow("GTCK-001", "engine/game_runtime/tick.py blanket swallow", once=True)
        # Ghosting is visual polish only, but we still count swallow sites.
        record_swallowed("engine.game_runtime.tick._apply_editor_sprite_ghosting", exc)
        _ghosting_cache["previous_state"] = None
        return [], {}


def _restore_editor_sprite_ghosting(snapshots: list, sprites_by_id: dict) -> None:
    """Restore sprites after ghosting."""
    if not snapshots:
        return

    try:
        from engine.editor.editor_sprite_ghosting import restore_ghosted_sprites
        restore_ghosted_sprites(snapshots, sprites_by_id)
    except Exception as exc:  # noqa: BLE001  # REASON: editor ghosting restoration is visual-only and should log without breaking the runtime tick
        _log_swallow("GTCK-002", "engine/game_runtime/tick.py blanket swallow", once=True)
        record_swallowed("engine.game_runtime.tick._restore_editor_sprite_ghosting", exc)


def on_draw(window: "GameWindow") -> None:
    # Match cameras before clear/draw so GL viewport covers the full framebuffer at boot.
    window.camera_controller.sync_gui_camera_to_window()

    # --- Post-processing: capture world rendering into offscreen FBO ---
    pp = window.post_process_pipeline
    if pp is not None:
        pp.begin(window)

    window.clear()
    window.camera.use()
    render_queue = window.render_queue
    if render_queue is not None:
        render_queue.begin_frame()

    main_menu = window.main_menu_overlay
    menu_visible = bool(getattr(main_menu, "visible", False))

    # Apply editor sprite ghosting (for alt-drag duplicate)
    ghost_snapshots, ghost_sprites = _apply_editor_sprite_ghosting(window)

    try:
        lighting = window.lighting
        hd2d = getattr(window, "hd2d_renderer", None)
        if hd2d is not None:  # an HD-2D scene: its 3D world replaces the 2D world drawing (engine.hd2d)
            if not menu_visible:
                hd2d.draw()
        elif lighting is not None and lighting.enabled:
            with lighting.begin():
                if not menu_visible:
                    window.scene_controller.draw()
                    window.particle_manager.draw()
                    scene_particles.draw_2d(window)
                    window.editor_controller.draw_world()
            # LightLayer draws/composites in screen space; ensure we are on the GUI camera
            # before calling lighting.end() so the lighting output isn't transformed by the
            # world camera projection.
            window.camera_controller.use_gui_camera()
            lighting.end()
        elif not menu_visible:
            window.scene_controller.draw()
            window.particle_manager.draw()
            scene_particles.draw_2d(window)
            window.editor_controller.draw_world()
    finally:
        # Always restore ghosted sprites even if an exception occurs
        _restore_editor_sprite_ghosting(ghost_snapshots, ghost_sprites)

    fog_overlay = window.fog_overlay
    if fog_overlay is not None and not menu_visible:
        window.camera.use()
        fog_overlay.draw_world()
        window.camera_controller.use_gui_camera()

    if render_queue is not None:
        render_queue.finalize(window.perf_stats)

    # --- Post-processing: apply effect chain and blit to screen ---
    if pp is not None:
        pp.end(window)

    # Switch to GUI camera for UI elements
    window.camera_controller.use_gui_camera()
    from engine.resize_diagnostics import maybe_draw_dpi_visual_markers, maybe_log_draw_frame_sizes

    maybe_log_draw_frame_sizes(window, window.camera_controller, site="tick.ui_draw")
    maybe_draw_dpi_visual_markers(window)

    if window.show_debug:
        window._draw_debug_overlay()
    window.ui_controller.draw()
    window.editor_controller.draw_overlay()

    if window.ai_debug_overlay_enabled:
        window.ai_debug_overlay.draw(window)

    # Draw debug overlay last
    if window.engine_config.debug_mode:
        window.draw_debug_overlay()

    # Draw shadowcast debug overlay
    if os.environ.get("MESH_SHADOWCAST_DEBUG") == "1":
        window._draw_shadowcast_debug()


def shake_hd2d_camera(window: Any, hd2d: Any, delta_time: float) -> None:
    """Camera shake and trauma move an HD-2D room's camera too: the 2D offset (world px), in metres."""
    camera_controller = window.camera_controller
    if camera_controller is None:
        return
    from engine.hd2d.settings import PIXELS_PER_METRE  # noqa: PLC0415  # REASON: HD-2D rooms only

    sx, sy = camera_controller.shake_offset_for_frame(delta_time)
    hd2d.camera.shake = (sx / PIXELS_PER_METRE, sy / PIXELS_PER_METRE)


def on_update(window: "GameWindow", delta_time: float) -> None:
    # The player finder's memo lasts one frame, paused or over too (the scene's own update, which also ticks, is
    # skipped then: an editor edit, Studio's edit mode, the pause menu, game over). player_identity.find_player_sprite.
    scene = getattr(window, "scene_controller", None)
    if scene is not None:
        scene.mesh_tick = getattr(scene, "mesh_tick", 0) + 1
    # Always update input to ensure we catch menu actions
    window.input_controller.update(delta_time)
    watcher = getattr(window, "asset_hot_reload_watcher", None)
    update_watcher = getattr(watcher, "update", None) if watcher is not None else None
    if callable(update_watcher):
        update_watcher(delta_time)
    audio = getattr(window, "audio", None)
    if audio is not None:
        try:
            audio.update(delta_time)
            sound_emitters.update(window, delta_time)  # the room's emitters and weather, from where the player is
        except Exception as exc:  # noqa: BLE001  # REASON: audio update failures should log once without aborting the runtime tick
            _log_swallow("GTCK-003", "engine/game_runtime/tick.py blanket swallow", once=True)
            if not getattr(window, "_mesh_audio_update_error_logged", False):
                logger.warning("[Mesh][Audio] WARNING: update failed: %r", exc)
                setattr(window, "_mesh_audio_update_error_logged", True)

    if window.game_over:
        # Check for restart (SPACE or Attack). SPACE counts when pressed on this screen: a SPACE held since before
        # (the death, or the last retry) retries once it is released and pressed again, not every few frames.
        space_down = window.input.is_key_down(optional_arcade.arcade.key.SPACE)
        space_pressed = space_down and getattr(window.game_over_screen, "space_was_down", None) is False
        window.game_over_screen.space_was_down = space_down
        if window.input.was_action_pressed("attack") or space_pressed:
            window.game_over = False
            window.game_over_screen.visible = False
            set_paused(window, False, "game over retry")
            defeat.retry(window)
        return

    if window.paused:
        window.ui_controller.update(delta_time)
        return

    if getattr(window, "cutscene_controller", None) is not None:
        window.cutscene_controller.update(delta_time)

    defeat.settle(window)  # a respawn whose room has loaded (and its player been placed) is finished
    window.scene_controller.update(delta_time)
    # the one presentation clock (water, motion, weather, footprints, flicker, the wind heard): once a frame, after the
    # scene's update (its footsteps are stamped at the clock before it), never while paused or over (returned above)
    environment.advance(window, delta_time)
    if getattr(window, "cutscene_controller", None) is not None:
        window.cutscene_controller.handle_dialogue_input()
    hd2d = getattr(window, "hd2d_renderer", None)
    if hd2d is not None:
        hd2d.update(delta_time)
        from engine.hd2d.runtime import advance_light, refresh_structures  # noqa: PLC0415  # (loaded: this room has a renderer)

        advance_light(hd2d, delta_time)  # a light set_hd2d_light is easing (E33): on the game clock, so not while paused
        refresh_structures(window)  # a flag changed (or a save loaded): structures with a show_when appear or go
        shake_hd2d_camera(window, hd2d, delta_time)
    scene_particles.refresh(window)  # a flag changed (or a save loaded): its rain, snow or leaves with a show_when go or come
    scene_particles.follow_clock(window)  # its rain, snow or leaves at the room's clock (2D or HD-2D)
    surface_fx.follow_clock(window)  # its footprints and dust age by it (and fade)
    window.particle_manager.update()
    lighting = getattr(window, "lighting", None)
    if lighting is not None:
        lighting.update(delta_time, environment.environment_of(window).time)
    window.ui_controller.update(delta_time)
    if hasattr(window, "day_night") and not window.paused and not window.game_over:
        try:
            window.day_night.update(delta_time)
            # Persist time-of-day into game state
            window.game_state_controller.set_var("time_of_day_hours", window.day_night.hour)
            if lighting is not None and getattr(window.day_night, "enabled", False):
                r, g, b = window.day_night.compute_ambient_rgb()
                lighting.set_ambient_rgb(r, g, b)
        except Exception as exc:  # noqa: BLE001  # REASON: day-night updates are best-effort and should log without aborting the runtime tick
            _log_swallow("GTCK-004", "engine/game_runtime/tick.py blanket swallow", once=True)
            if not getattr(window, "_mesh_day_night_error_logged", False):
                logger.warning("[Mesh][DayNight] WARNING: update failed: %r", exc)
                setattr(window, "_mesh_day_night_error_logged", True)
    gs_controller = getattr(window, "game_state_controller", None)
    if gs_controller is not None:
        gs_controller.update(delta_time)

    # (S12-D2: a New Game's fade-out (a menu's, or a project switch's: ``scene_flow.request_start_scene`` marks it) holds
    # the event queue until its room loads: the old room's events don't reach the new game, and the new game's don't reach
    # the old room. The load drops what the old room queued and keeps what the session reset did. Every other room change,
    # a door, a respawn, a warp, game code's, is the same game and delivers as ever.)
    from engine.scene_runtime.transitions import new_game_fade_running  # noqa: PLC0415

    events = [] if new_game_fade_running(window.scene_controller) else window.consume_events()
    if events and window.game_state_controller:
        for event in events:
            try:
                window.game_state_controller.handle_event(event)
            except Exception as exc:  # noqa: BLE001  # REASON: event handler failures should log without blocking delivery of later runtime events
                _log_swallow("GTCK-005", "engine/game_runtime/tick.py blanket swallow", once=True)
                logger.error("[Mesh][Game] ERROR handling '%s': %s", event.type, exc)
    window._debug_print_events(events)
    if events:
        window.scene_controller._deliver_events_to_behaviours(events)

    maybe_auto_open_quest_log(window, getattr(window, "quest_manager", None))
    maybe_enqueue_quest_progress_toast(window, getattr(window, "quest_manager", None))
    maybe_enqueue_demo_interior_hint(window, dt=delta_time)
