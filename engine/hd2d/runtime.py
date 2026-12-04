"""Setting up and releasing a scene's HD-2D renderer (``window.hd2d_renderer``) on scene load and window close; the
game loop (``engine.game_runtime.tick``) updates and draws it. A scene without ``settings.hd2d`` never gets a
renderer, so 2D games are untouched. A scene whose structures carry collision (``engine.hd2d.glb``) also gets
``window.hd2d_world``: height-aware movement over its floors (``engine.hd2d.world``), built by the one builder
the net authority uses too (``build_world``: it reads the models, and the renderer draws those same ones).

A scene whose HD-2D settings or models are broken still loads (drawn 2D) and the reason is logged and kept on
``window.hd2d_error``, so a bad .glb never takes the game down.
"""

from __future__ import annotations

import dataclasses
from functools import partial
from typing import Any

from engine.logging_tools import get_logger

logger = get_logger(__name__)


def release(window: Any) -> None:
    renderer = getattr(window, "hd2d_renderer", None)
    if renderer is not None:
        renderer.release()
    window.hd2d_renderer = None
    window.hd2d_world = None


def _contained(resolve: Any) -> Any:
    """``resolve`` (engine.paths.resolve_path), refusing a file that, links followed, lies outside every content
    root: a scene can name only the project's own assets."""
    from pathlib import Path  # noqa: PLC0415

    from engine.hd2d.settings import Hd2dSettingsError  # noqa: PLC0415
    from engine.paths import is_path_under_content_roots  # noqa: PLC0415

    def resolve_inside(rel: str) -> Path:
        path = Path(resolve(rel))
        if not is_path_under_content_roots(path):  # links followed
            raise Hd2dSettingsError(f"'{rel}' lies outside the project's content (a link out of it?)")
        return path

    return resolve_inside


def _wade(window: Any, sprite: Any, feet: tuple[float, float], river: str) -> None:
    """A step through a river's shallow water (#461 R3): a ripple where it lands and a ``water_step`` event, as a
    step through a pond (engine.behaviours.water_surface)."""
    from engine import water as water_mod  # noqa: PLC0415
    from engine.event_emit import emit_gameplay_event  # noqa: PLC0415

    water_mod.add_step(window, feet[0] / water_mod.PX_PER_M, feet[1] / water_mod.PX_PER_M)
    emit_gameplay_event(window, "water_step", {"who": str(getattr(sprite, "mesh_name", "") or ""), "water": river,
                                              "x": round(feet[0], 1), "y": round(feet[1], 1)},
                        source_entity_id=None, source_behaviour="River")


def flag_reader(window: Any) -> Any:
    """What a structure's ``show_when`` reads the flags with: the game's own, or None (every structure shown, as
    authored) in Mesh Studio's edit mode, where nothing of the game is running."""
    studio = getattr(window, "studio", None)
    if studio is not None and getattr(studio, "mode", "edit") == "edit":
        return None
    getter = getattr(window, "get_flag", None)
    return getter if callable(getter) else None


def refresh_structures(window: Any) -> None:
    """Show and hide the room's structures by their ``show_when`` under the flags as they are now (each frame, from
    the tick: a room without a ``show_when`` returns at once, one with it compares the few flags it reads with those
    last read, and only a change rebuilds anything): the renderer stops drawing a hidden one and the collision world
    drops its floors and walls. A save loaded, a flag set by a script or a quest: all are seen here, with no hook.
    A character the change leaves unable to stand (a structure appeared over it, its floor went) is put on the
    nearest spot it can (``World.reseat``): the player, and whoever has moved on the room's floors."""
    renderer = getattr(window, "hd2d_renderer", None)
    if renderer is None or not renderer.gate_flags or renderer.gate_snapshot() == renderer.gate_seen:
        return
    hidden = renderer.hidden_now()
    if hidden != renderer.hidden:
        renderer.set_hidden_ids(hidden)
    world = getattr(window, "hd2d_world", None)
    if world is not None and hidden != world.hidden:
        world.set_hidden(hidden)
        controller = getattr(window, "scene_controller", None)
        for sprite in list(getattr(controller, "all_sprites", None) or ()):
            if getattr(sprite, "mesh_tag", None) == "player" or hasattr(sprite, "mesh_hd2d_floor"):
                world.reseat(sprite)


def configure_scene(window: Any, settings: Any, scene: Any = None) -> None:
    """Called while a scene loads: drop the previous scene's renderer, make this one's if it asks for HD-2D."""
    release(window)
    window.hd2d_error = None
    window.hd2d_terrain_error = None
    window.hd2d_scatter_error = None
    window.hd2d_motion_error = None
    window.hd2d_rivers_error = None
    window.hd2d_dof_message = None  # (#460) why this room's depth of field isn't shown, if it is set but isn't
    raw = settings.get("hd2d") if isinstance(settings, dict) else None
    if raw is None:
        return
    from engine.hd2d.glb import GlbError, Model, shared_glb  # noqa: PLC0415  # only HD-2D scenes load the 3D code
    from engine.hd2d.renderer import Hd2dRenderer  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d, parse_scene_lights  # noqa: PLC0415
    from engine.paths import resolve_path  # noqa: PLC0415

    world = (settings.get("world_width"), settings.get("world_height"))
    map_size = (float(world[0]), float(world[1])) if all(isinstance(v, (int, float)) for v in world) else None
    try:
        hd2d = parse_hd2d(raw, map_size_px=map_size, lenient=True)
        if hd2d.terrain_error:  # broken sculpted heights: the room plays on flat ground, the reason kept and logged
            window.hd2d_terrain_error = hd2d.terrain_error
            logger.error("[Mesh][HD-2D] this room's ground is drawn %s: %s", "unpainted"
                         if hd2d.terrain_error.startswith("its paint") else "flat", hd2d.terrain_error)
        if hd2d.scatter_error:  # broken scatter: none drawn, the rest of the room stands; the reason logged and shown
            window.hd2d_scatter_error = hd2d.scatter_error
            logger.error("[Mesh][HD-2D] this room's scattered decoration is set aside: %s", hd2d.scatter_error)
        if hd2d.surface_error:  # a structure's footstep surface this engine doesn't know: none, the room stands
            logger.warning("[Mesh][HD-2D] %s", hd2d.surface_error)
        if hd2d.rivers_error:  # broken rivers: none drawn, the rest of the room stands
            window.hd2d_rivers_error = hd2d.rivers_error
            logger.error("[Mesh][HD-2D] this room's rivers are set aside: %s", hd2d.rivers_error)
        lights = scene.get("lights") if isinstance(scene, dict) else None
        hd2d = dataclasses.replace(hd2d, **parse_scene_lights(lights, settings))  # the room's own lights
        from engine.wind import WindError, parse_wind  # noqa: PLC0415

        if hd2d.motion_error:  # (its motion settings set aside: its decoration stands still)
            window.hd2d_motion_error = hd2d.motion_error
            logger.error("[Mesh][HD-2D] this room's decoration stands still: %s", hd2d.motion_error)
        try:  # the room's wind (Milestone 20E): its plants sway in it, as its rain falls in it
            hd2d = dataclasses.replace(hd2d, wind=parse_wind(settings.get("wind")))
        except WindError as exc:  # (still air, the reason kept: the room stands, its decoration flutters as in calm)
            window.hd2d_motion_error = window.hd2d_motion_error or f"its wind is set aside (still air): {exc}"
            logger.error("[Mesh][HD-2D] this room's wind is set aside (still air): %s", exc)
        from engine.hd2d.world import build_world  # noqa: PLC0415

        resolve = _contained(resolve_path)
        # (the collision world and the models first: a structure that can't be read fails here, the room drawn 2D; a
        # scatter model that can't be read is left out, and the scatter layer sets it aside and says so, as before.
        # R4B: its ponds that block or are waded to a depth do so by their outline; a room without a World keeps their
        # 2D box, as before)
        models: dict[str, Model] = {}  # (this room's alone; each path is resolved, and contained, on every load)
        for st in hd2d.structures:
            if st.model not in models:
                models[st.model] = shared_glb(resolve(st.model))
        collision, models, _set_aside = build_world(hd2d, scene.get("entities") if isinstance(scene, dict) else None,
                                                    resolve, models=models)
        window.hd2d_renderer = Hd2dRenderer(window, hd2d, resolve, models=models)  # (drawn from the same models)
        if hd2d.dof_error:  # (a block that can't be read: off, the rest of the room stands)
            window.hd2d_dof_message = f"its depth of field is set aside (off): {hd2d.dof_error}"
            logger.error("[Mesh][HD-2D] this room's depth of field is set aside (off): %s", hd2d.dof_error)
        elif window.hd2d_renderer.dof_status()[0] == "unavailable":  # (software rendering: bypassed, said, never
            window.hd2d_dof_message = window.hd2d_renderer.dof_unavailable  # pretended)
            logger.warning("[Mesh][HD-2D] %s", window.hd2d_dof_message)
        if hd2d.post_error:  # (a block that can't be read: the original picture, the rest of the room stands)
            logger.error("[Mesh][HD-2D] this room's colour grade is set aside (off): %s", hd2d.post_error)
        if hd2d.haze_error:  # (likewise its haze)
            logger.error("[Mesh][HD-2D] this room's haze is set aside (off): %s", hd2d.haze_error)
        if hd2d.bloom_error:  # (and its bloom)
            logger.error("[Mesh][HD-2D] this room's bloom is set aside (off): %s", hd2d.bloom_error)
        if hd2d.backdrop_error:  # (and its backdrop: the sky colour alone)
            logger.error("[Mesh][HD-2D] this room's backdrop is set aside (off): %s", hd2d.backdrop_error)
        if collision is not None:  # (floors and walls authored in the GLBs; rivers' deep water, #461 R3)
            window.hd2d_world = collision
            collision.set_hidden(window.hd2d_renderer.hidden)  # (what its flags hide now blocks nothing)
            window.hd2d_world.on_wade = partial(_wade, window)
            if window.hd2d_renderer.terrain is not None:  # one set of heights: what is drawn is what is walked on
                window.hd2d_world.update_terrain(window.hd2d_renderer.terrain)
    except (Hd2dSettingsError, GlbError) as exc:
        window.hd2d_error = str(exc)
        logger.error("[Mesh][HD-2D] this scene is drawn 2D: %s", exc)
    except Exception as exc:  # noqa: BLE001  # REASON: a room's 3D build failing (a texture missing, the driver refusing) plays it 2D, said and logged, never takes the game or Studio down
        window.hd2d_renderer = window.hd2d_world = None
        window.hd2d_error = f"{type(exc).__name__}: {exc}"
        logger.error("[Mesh][HD-2D] this scene is drawn 2D: %s", window.hd2d_error, exc_info=True)

