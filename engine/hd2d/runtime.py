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
import math
import weakref
from functools import partial
from typing import TYPE_CHECKING, Any

from engine.environment import environment_of
from engine.logging_tools import get_logger
from engine.player_identity import find_player_sprite

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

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


def _floor_m(world: Any, x: float, y: float, z: float) -> float:
    """The floor (m) at (x, y) m nearest ``z`` m (engine.hd2d.world.floor_near, which takes the point in px)."""
    from engine.hd2d.placement import PIXELS_PER_METRE  # noqa: PLC0415  (built only for HD-2D rooms)
    from engine.hd2d.world import floor_near  # noqa: PLC0415  (built only for HD-2D rooms)

    return floor_near(world, x * PIXELS_PER_METRE, y * PIXELS_PER_METRE, z)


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
        player = find_player_sprite(controller)
        for sprite in list(getattr(controller, "all_sprites", None) or ()):
            if sprite is player or hasattr(sprite, "mesh_hd2d_floor"):
                world.reseat(sprite)


# Who walks on the ground, and so gets a floor where something else than their own steps left them off any (the player:
# only where a cutscene or a loaded save did). Not a boat, a bird or a lamp: those keep the height they are given.
WALKERS = frozenset(("ChaseTarget", "EnemyAI", "FleeFromTarget", "FloorRoute", "FollowPath", "FollowTarget", "Patrol",
                     "PatrolChase", "PatrolPath", "PatternAttacker", "RangedEnemyAI", "Wander"))
STILL_S = 0.5  # s: one that a game's script may be carrying is let be until nothing has moved it for this long
SPOTS_A_FRAME = 100  # how many spots (World.search) are looked at in one frame, shared by all who wait


def _not_held(renderer: Any) -> Any:
    """The renderer as the collision world's hooks may keep it: not held (it holds this world: a cycle would keep its GL
    objects alive); a stand-in that can't be weakly referenced is held."""
    try:
        return weakref.proxy(renderer)
    except TypeError:
        return renderer


def put_down_the_moved(window: BehaviourWindow) -> None:
    """Once a frame, after everybody's update: a character that isn't where its own steps left it (placed or saved there,
    or set down there by a cutscene or a game's script), and can't stand there, is put on a floor, whether it chases,
    waits or strolls, one log line each. Everybody else costs a comparison.

    Nobody is touched while a cutscene runs (it may hold them in the air), or while their own sequence does; when it is
    over, at once. Otherwise once nothing has moved them for STILL_S (a script may be carrying them, or a cutscene about to
    begin with the room), and not while a conversation shows or input is locked: that time doesn't count. SPOTS_A_FRAME are
    shared by all who wait, so no frame is long and one long search holds nobody up. One that a script puts straight back
    where it was taken from is left there."""
    from engine.behaviours.utils import play_blocked  # noqa: PLC0415
    from engine.hd2d.world import place_of, world_of  # noqa: PLC0415  (built only for HD-2D rooms)

    world = world_of(window)
    if world is None:
        return
    if getattr(window.cutscene_controller, "is_running", False) is True:
        world.at_once = True
        return
    at_once, controller = world.at_once, window.scene_controller
    now = environment_of(window).time
    if not at_once and play_blocked(window):
        world.since = now
        return
    world.at_once, world.frame = False, world.frame + 1
    player, waiting = find_player_sprite(controller), []
    for sprite in list(controller.all_sprites):
        # (True: by a cutscene; a place, once a floor is looked for or a save was loaded: no more once they are elsewhere)
        carried = getattr(sprite, "mesh_hd2d_carried", False)
        if carried and carried is not True and carried != place_of(sprite):
            carried = sprite.mesh_hd2d_carried = False
        if not (carried if sprite is player else not WALKERS.isdisjoint(getattr(sprite, "mesh_behaviours", None) or ())):
            continue
        at = place_of(sprite), world.hidden
        if (getattr(sprite, "mesh_hd2d_stood", None) == at and not carried) or not sprite.visible:
            continue
        left = getattr(sprite, "mesh_hd2d_left", None)
        if left == (at, world.frame - 1):  # (put back where it was just taken from, or no spot near: it stays)
            sprite.mesh_hd2d_left = at, world.frame
            continue
        wait = getattr(sprite, "mesh_hd2d_wait", None)
        if wait is None or wait[0] != at:
            wait = sprite.mesh_hd2d_wait = [at, now, None]  # (where, since when, its search)
        if any(getattr(b, "talking", False) is True for b in sprite.mesh_behaviours_runtime):  # (its own sequence)
            wait[1] = -math.inf
            continue
        if at_once:
            wait[1] = -math.inf
        if wait[1] > -math.inf and now - max(wait[1], world.since) < STILL_S:
            continue
        if wait[2] is None:
            stands = world.stands(sprite)
            if (carried and world.settle_here(sprite)) or stands:  # (set down on a terrace: on it, not at its foot)
                sprite.mesh_hd2d_stood, sprite.mesh_hd2d_carried = (place_of(sprite), world.hidden), False
                if not stands:
                    _say_put_down(window, sprite, at[0])
                continue
            wait[2] = world.search(sprite, controller.solid_sprites or ())
            sprite.mesh_hd2d_carried = at[0]  # (the player is looked at by this alone, and a search takes many frames)
        waiting.append((sprite, wait))
    for sprite, (at, _still, search) in waiting:
        for _ in range(max(1, SPOTS_A_FRAME // len(waiting))):
            if next(search, _DONE) is _DONE:
                sprite.mesh_hd2d_left, sprite.mesh_hd2d_wait = (at, world.frame), None
                _say_put_down(window, sprite, at[0])
                break


_DONE = object()


def _say_put_down(window: BehaviourWindow, sprite: Any, before: tuple[float, float, float]) -> None:
    from engine.hd2d.world import place_of  # noqa: PLC0415  (built only for HD-2D rooms)

    now, room = place_of(sprite), window.scene_controller.current_scene_path or "this room"
    who = getattr(sprite, "mesh_name", None) or getattr(sprite, "mesh_id", None) or "a character"
    if now == before:
        logger.warning("[Mesh][HD-2D] %s can't stand at (%.0f, %.0f), %.2f m up, in %s, and there is no free spot near: "
                       "left there", who, *before, room)
        return
    logger.info("[Mesh][HD-2D] %s couldn't stand at (%.0f, %.0f), %.2f m up, in %s: put on the floor at (%.0f, %.0f), "
                "%.2f m up", who, *before, room, *now)
    for behaviour in sprite.mesh_behaviours_runtime:
        tell = getattr(behaviour, "put_down", None)
        if callable(tell):
            tell(now[0] - before[0], now[1] - before[1])


def settle_loaded_player(world: Any, player: Any, solids: Any = ()) -> None:
    """A save was loaded (never a door or a respawn: ``engine.scene_lifecycle_controller`` asks for a save slot only)
    into an HD-2D room whose character size is not 1 (``settings.hd2d.body_scale``): a player who doesn't fit where
    the save left them (a deck now too low over them) is put on the nearest spot they could have walked to
    (``World.unstick``), one log line. No such spot: they stay, a warning. A player who fits, or a room at size 1:
    nothing is touched."""
    if world is None or player is None or world.scale == 1.0:
        return
    from engine.hd2d.world import RESCUE_REACH  # noqa: PLC0415  (built only for HD-2D rooms)

    x, y = player.center_x, player.center_y
    result = world.unstick(player, solids)
    if result == "moved":
        logger.info("[Mesh][HD-2D] the saved player no longer fits at (%.0f, %.0f) in this room's character size %g: "
                    "moved to (%.0f, %.0f)", x, y, world.scale, player.center_x, player.center_y)
    elif result == "none":
        logger.warning("[Mesh][HD-2D] the saved player doesn't fit at (%.0f, %.0f) in this room's character size %g, "
                       "and no free spot they could have walked to is within %g m: left where they are", x, y, world.scale,
                       RESCUE_REACH)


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
    from engine.hd2d.settings import Hd2dSettingsError, load_hd2d, parse_scene_lights  # noqa: PLC0415
    from engine.paths import resolve_path  # noqa: PLC0415

    world = (settings.get("world_width"), settings.get("world_height"))
    map_size = (float(world[0]), float(world[1])) if all(isinstance(v, (int, float)) for v in world) else None
    try:
        hd2d = load_hd2d(raw, map_size_px=map_size)
        if hd2d.set_aside:  # (#393: a typo, or a newer Mesh's setting, costs the room only that)
            logger.warning("[Mesh][HD-2D] this room plays without what it can't use of its settings: %s", hd2d.said_aside())
        if hd2d.terrain_error:  # broken sculpted heights: the room plays on flat ground, the reason kept and logged
            window.hd2d_terrain_error = hd2d.terrain_error
            logger.error("[Mesh][HD-2D] this room's ground is drawn %s: %s", "unpainted"
                         if hd2d.terrain_error.startswith("its paint") else "flat", hd2d.terrain_error)
        if hd2d.scatter_error:  # broken scatter: none drawn, the rest of the room stands; the reason logged and shown
            window.hd2d_scatter_error = hd2d.scatter_error
            logger.error("[Mesh][HD-2D] this room's scattered decoration is set aside: %s", hd2d.scatter_error)
        if hd2d.body_scale_error:  # a character size that isn't allowed: 1, the room stands in 3D
            logger.error("[Mesh][HD-2D] this room's character size is set aside (1): %s", hd2d.body_scale_error)
        if hd2d.surface_error:  # a structure's footstep surface this engine doesn't know: none, the room stands
            logger.warning("[Mesh][HD-2D] %s", hd2d.surface_error)
        if hd2d.rivers_error:  # broken rivers: none drawn, the rest of the room stands
            window.hd2d_rivers_error = hd2d.rivers_error
            logger.error("[Mesh][HD-2D] this room's rivers are set aside: %s", hd2d.rivers_error)
        elif hd2d.rivers_clamped:  # numbers over or under their limits: the rivers drawn and met at the limits
            logger.warning("[Mesh][HD-2D] %s", "; ".join(hd2d.rivers_clamped))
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
        from engine.hd2d.movers import release_pose, show_pose  # noqa: PLC0415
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
        room_entities = scene.get("entities") if isinstance(scene, dict) else None
        collision, models, _set_aside = build_world(hd2d, room_entities, resolve, models=models)
        from engine.hd2d.river import ponds_of  # noqa: PLC0415

        window.hd2d_renderer = Hd2dRenderer(window, hd2d, resolve, models=models,  # (drawn from the same models)
                                            ponds=ponds_of(room_entities))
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
            collision.tended = True
            collision.set_hidden(window.hd2d_renderer.hidden)  # (what its flags hide now blocks nothing)
            window.hd2d_world.on_wade = partial(_wade, window)
            picture = _not_held(window.hd2d_renderer)
            window.hd2d_world.on_pose = partial(show_pose, picture)  # (a structure that moves: drawn there)
            window.hd2d_world.on_rest = partial(release_pose, picture)
            if window.hd2d_renderer.terrain is not None:  # one set of heights: what is drawn is what is walked on
                window.hd2d_world.update_terrain(window.hd2d_renderer.terrain)
            window.hd2d_renderer.floor_at = partial(_floor_m, collision)  # telegraphs lie on these floors
    except (Hd2dSettingsError, GlbError) as exc:
        window.hd2d_error = str(exc)
        logger.error("[Mesh][HD-2D] this scene is drawn 2D: %s", exc)
    except Exception as exc:  # noqa: BLE001  # REASON: a room's 3D build failing (a texture missing, the driver refusing) plays it 2D, said and logged, never takes the game or Studio down
        window.hd2d_renderer = window.hd2d_world = None
        window.hd2d_error = f"{type(exc).__name__}: {exc}"
        logger.error("[Mesh][HD-2D] this scene is drawn 2D: %s", window.hd2d_error, exc_info=True)



def set_hd2d_light(window: Any, *, seconds: float = 0.0, sun: Any = None, sun_color: Any = None,
                   sun_intensity: Any = None, ambient: Any = None, ambient_color: Any = None, sky: Any = None,
                   lamps: Any = None, post: Any = None, haze: Any = None, reset: bool = False) -> bool:
    """E33: change the shown HD-2D room's light, eased from where it is now to these values over ``seconds`` (0: at
    once) on the game clock, so it stops while the game is paused. Values are written as the room's settings.hd2d
    writes them: ``sun`` a direction [x, y, z], ``sun_color``, ``ambient_color`` and ``sky`` colours ("#rrggbb" or
    [r, g, b] 0-255), ``sun_intensity`` 0-10, ``ambient`` 0-1; ``lamps`` scales the room's own lamps' brightness (1:
    as the room has them; their lamp heads' glow stays). ``post`` and ``haze`` (blocks as settings.hd2d.post and
    .haze) switch at once, not eased. A key left out keeps what it is doing; a call mid-ease starts from the light now.
    ``reset``: every eased key goes back to the room's own light as the renderer was built with it (lamps x1); keys
    named with it are the targets instead.
    Runtime only: never saved, and the next room (or a load) shows its own light. Returns False in a room without
    HD-2D; a bad value raises Hd2dSettingsError and changes nothing."""
    renderer = getattr(window, "hd2d_renderer", None)
    if renderer is None:
        return False
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d, rgb  # noqa: PLC0415  # (HD-2D rooms only)

    sun_block = {k: v for k, v in (("direction", sun), ("color", sun_color), ("intensity", sun_intensity)) if v is not None}
    raw = {k: v for k, v in (("ambient", ambient), ("sky", sky), ("post", post), ("haze", haze)) if v is not None}
    parsed = parse_hd2d({**raw, "sun": sun_block})  # (checked as a room's settings are)
    given = {"sun": sun, "sun_color": sun_color, "sun_intensity": sun_intensity, "ambient": ambient, "sky": sky}
    target: dict[str, Any] = {key: getattr(parsed, key) for key, value in given.items() if value is not None}
    if ambient_color is not None:
        target["ambient_color"] = rgb(ambient_color)
        if target["ambient_color"] is None:
            raise Hd2dSettingsError(f"ambient_color must be a colour (got {ambient_color!r})")
    if lamps is not None:
        if not isinstance(lamps, (int, float)) or isinstance(lamps, bool) or not 0.0 <= lamps <= 10.0:
            raise Hd2dSettingsError(f"lamps must be a number from 0 to 10 (got {lamps!r})")
        target["lamps"] = float(lamps)
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 0.0 <= seconds < float("inf"):
        raise Hd2dSettingsError(f"seconds must be a number 0 or more (got {seconds!r})")
    if reset:
        target = {**{key: getattr(renderer.room_settings, key) for key in LIGHT_KEYS}, "lamps": 1.0, **target}
    instant = {key: getattr(parsed, key) for key, value in (("post", post), ("haze", haze)) if value is not None}
    if instant:
        renderer.settings = dataclasses.replace(renderer.settings, **instant)
    now = _light_now(renderer)
    renderer.light_ease.update({key: (now[key], value, float(seconds), 0.0) for key, value in target.items()})
    advance_light(renderer, 0.0)  # (seconds 0: there now)
    return True


LIGHT_KEYS = ("sun", "sun_color", "sun_intensity", "ambient", "ambient_color", "sky")  # the Hd2dSettings it eases


def _light_now(renderer: Any) -> dict[str, Any]:
    return {**{key: getattr(renderer.settings, key) for key in LIGHT_KEYS}, "lamps": renderer.lighting.lamp_scale}


def _mix(a: Any, b: Any, u: float) -> Any:
    if isinstance(a, tuple):
        return tuple(x + (y - x) * u for x, y in zip(a, b))
    return a + (b - a) * u


def advance_light(renderer: Any, delta_time: float) -> None:
    """Move the light set_hd2d_light is easing on by ``delta_time`` (s; the game loop's, while not paused)."""
    if not renderer.light_ease:
        return
    values: dict[str, Any] = {}
    for key, (start, end, seconds, run) in list(renderer.light_ease.items()):
        run += max(0.0, delta_time)
        u = 1.0 if run >= seconds else run / seconds
        values[key] = end if u >= 1.0 else _mix(start, end, u * u * (3.0 - 2.0 * u))  # (smoothstep: eases in and out)
        if u >= 1.0:
            del renderer.light_ease[key]
        else:
            renderer.light_ease[key] = (start, end, seconds, run)
    lighting = renderer.lighting
    lighting.lamp_scale = values.pop("lamps", lighting.lamp_scale)
    if "sun" in values and sum(c * c for c in values["sun"]) < 1e-12:  # (opposite suns mix through zero: keep the last)
        values["sun"] = renderer.settings.sun
    if values:
        renderer.settings = lighting.settings = dataclasses.replace(renderer.settings, **values)
    if "sun" in values:  # (the sun's shadow map turns with it: drawn every frame)
        from engine.hd2d.lighting import _unit  # noqa: PLC0415

        lighting.sun = _unit(values["sun"])
        lighting.set_world_box(*renderer.world_box())
