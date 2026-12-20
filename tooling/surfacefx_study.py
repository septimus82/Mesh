"""SurfaceFX evidence (footstep effects; hidden windows only): a project built the way a creator builds one, walked
through dust, water, wet prints, a bridge and its stairs, and a 2D room.

    py -3.13 tooling/surfacefx_study.py evidence OUT   # frames, strips and clips for each scenario (+ report.json)
    py -3.13 tooling/surfacefx_study.py perf OUT       # update/draw cost off, on, on with 8 walkers; caps; GL counts

The project (``make_project``) is built only through Mesh's supported authoring paths: the blank template
(``create_project``), Studio's project model for a new HD-2D room and a model import (``Project.add_hd2d_room``,
``Project.import_model``), and everything else as authoring operations (``engine.authoring.apply``: what Studio's
buttons and the AI's tools run): the 2D room, the door between the rooms, painted earth, stone and sand, a pond, a
river under ``stone_crossing`` (its deck's Ground type: wood), and SurfaceFX added to the player with
``add_behaviour``.

Meadow (32 x 24 m, HD-2D): the crossing at (16, 12) m (platforms 2 m up west and east of a deck, stairs down south of
each), the brook running north-south under its deck; a pond at (4, 21) m with stone east of it, then earth; the door
to the Yard at (29, 3) m. Yard (2D): the starter's wood floor, a band of sand and a band of path (dirt).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tooling"))

PX = 32.0
SIZE = (1280, 720)  # the game's normal picture (the HD-2D camera draws the art's pixels at 2x)
CROSSING = REPO / "tooling" / "hd2d_assets" / "stone_crossing.glb"
NPC_PICTURE = "assets/sprites/starter_sign.png"
POND = (4.0, 21.0)  # m (north of the crossing: its platforms hide the ground 3.5 m behind them)
DECK_Y = 12.45  # m: the line across the deck (behind its south railing's shadow in the picture: 0.6 m tall, it hides
# the deck's first metre from the camera; short of the north railing)
DOWN_Y = 11.6  # m: the line on the east platform south of its hut, to its stairs
DOOR_MEADOW, DOOR_YARD = (29.0, 3.0), (2.0, 4.0)  # m (the yard's: tiles from its bottom-left)


def _rect_dabs(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    """Paint dabs (px) filling a rectangle given in metres."""
    return [[x * 16.0, y * 16.0, 1.0] for x in range(int(x0 * 2), int(x1 * 2) + 1) for y in range(int(y0 * 2), int(y1 * 2) + 1)]


def make_project(root: Path, *, npcs: int = 0) -> dict[str, Any]:
    """The study project at ``root`` (made afresh; ``root`` must not exist). Returns its rooms' keys and scene paths."""
    from engine import authoring
    from engine.project_scaffold import create_project
    from engine.studio_project import Project

    create_project(root, "SurfaceFX Study", template_id="blank")
    config_path = root / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.update(master_volume=0.0, tour_completed=True, vsync=False)  # (never heard: the owner's rule)
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    project = Project(root, config["world_file"])
    meadow, _kit = project.add_hd2d_room("Meadow", 32, 24)
    model = project.import_model(CROSSING, name="Stone crossing")
    project.save()

    def apply(changes: list[dict[str, Any]], room: str) -> None:
        authoring.apply(project, [{"room": room, **c} for c in changes])

    player = next(e["id"] for e in project.scene(meadow)["entities"] if e.get("tag") == "player"
                  or e.get("prefab_id") == "player")
    apply([
        {"op": "place_structure", "model": model.id, "x": 16 * PX, "y": 12 * PX, "structure_id": "crossing"},
        {"op": "set_structure", "structure_id": "crossing", "surface": "wood"},
        {"op": "add_river", "river_id": "brook", "points": [[16 * PX, 0.5 * PX, 3 * PX, 0.0], [16 * PX, 23.5 * PX, 3 * PX, 0.0]]},
        {"op": "carve_river_bed", "river_id": "brook", "depths": [0.35, 0.35]},  # (wadeable: under half a metre)
        {"op": "paint_terrain_stroke", "material": "stone", "dabs": _rect_dabs(6.0, 19.0, 12.0, 23.0), "radius": 20.0},
        {"op": "paint_terrain_stroke", "material": "earth", "dabs": _rect_dabs(12.5, 18.0, 13.5, 23.5), "radius": 20.0},
        {"op": "paint_terrain_stroke", "material": "earth", "dabs": _rect_dabs(19.0, 17.5, 30.0, 23.5), "radius": 20.0},
        {"op": "paint_terrain_stroke", "material": "earth", "dabs": _rect_dabs(1.5, 1.0, 8.0, 4.0), "radius": 20.0},
        {"op": "place_blank", "name": "Pond", "x": POND[0] * PX, "y": POND[1] * PX},
        {"op": "set_water", "entity_id": "@8", "preset": "natural_pond", "width": 96, "height": 80, "walkable": True},
        {"op": "place_blank", "name": "Deck puddle", "x": 12 * PX, "y": DECK_Y * PX},  # (on the west platform, 2 m up)
        {"op": "set_water", "entity_id": "@10", "preset": "puddle", "width": 48, "height": 40, "walkable": True},
        {"op": "set_entity_fields", "entity_id": "@10", "fields": {"elevation": 64}},
        {"op": "move_entity", "entity_id": player, "x": 4 * PX, "y": 2.5 * PX},
        {"op": "add_behaviour", "entity_id": player, "behaviour": "SurfaceFX"},
    ], meadow)
    for i in range(npcs):  # (the perf study's walkers: back and forth over the earth east of the brook)
        y = (18.2 + i * 0.65) * PX
        apply([{"op": "place_blank", "name": f"Walker {i + 1}", "x": 20 * PX, "y": y},
               {"op": "set_picture", "entity_id": "@0", "sprite": NPC_PICTURE},
               {"op": "add_behaviour", "entity_id": "@0", "behaviour": "Patrol"},
               {"op": "set_behaviour_param", "entity_id": "@0", "behaviour": "Patrol", "param": "patrol_points",
                "value": [{"x": 29 * PX, "y": y}, {"x": 20 * PX, "y": y}]},
               {"op": "set_behaviour_param", "entity_id": "@0", "behaviour": "Patrol", "param": "patrol_speed",
                "value": 110 + 10 * i},
               {"op": "add_behaviour", "entity_id": "@0", "behaviour": "SurfaceFX"}], meadow)
    authoring.apply(project, [{"op": "add_room", "label": "Yard"}])
    yard = next(key for key, label, _path in project.rooms() if label == "Yard")
    apply([{"op": "paint_tiles", "layer": "ground", "tile": 6, "cells": [[c, r] for c in range(3, 17) for r in range(5, 8)]},
           {"op": "paint_tiles", "layer": "ground", "tile": 3, "cells": [[c, r] for c in range(3, 17) for r in range(9, 11)]}],
          yard)
    authoring.apply(project, [{"op": "link_rooms", "key_a": meadow, "at_a": [DOOR_MEADOW[0] * PX, DOOR_MEADOW[1] * PX],
                               "key_b": yard, "at_b": [DOOR_YARD[0] * PX + 16, DOOR_YARD[1] * PX + 16]}])
    project.set_start_room(meadow)  # (Studio's "Set as starting room": a new game, and an export, start here)
    project.save()
    paths = {key: path for key, _label, path in project.rooms()}
    return {"root": root, "meadow": meadow, "yard": yard, "paths": paths, "player": player}


# ---------------------------------------------------------------------- walking and looking
class Walk:
    """The study project in a hidden game window, walked with the player's own key events."""

    def __init__(self, built: dict[str, Any], size: tuple[int, int] = SIZE) -> None:
        from hd2d_demo import HiddenGame

        self.built = built
        self.game = HiddenGame(Path(built["root"]), size=size)
        self.window = self.game.window
        self.keys = self.game.arcade.key

    def load(self, room: str) -> None:
        self.game.load(self.built["paths"][self.built[room]])
        self.game.step(20)

    @property
    def player(self) -> Any:
        return self.game.player()

    def feet(self) -> tuple[float, float]:
        p = self.player
        return float(p.center_x) / PX, float(p.bottom) / PX

    def put(self, x: float, y: float) -> None:
        """Stand the player at feet (x, y) m on the ground (a jump: no step) and settle."""
        p = self.player
        p.center_x, p.center_y = x * PX, y * PX + (p.center_y - p.bottom)
        data = getattr(p, "mesh_entity_data", None)
        if isinstance(data, dict):
            data["elevation"] = 0.0
        self.game.step(10)

    def marks(self) -> Any:
        from engine import surface_fx

        return surface_fx.marks_of(self.window)

    def clear(self) -> None:
        marks = self.marks()
        marks.prints.clear()
        marks.puffs.clear()

    def hold(self, keys: tuple[int, ...], frames: int, each: Any = None) -> None:
        for k in keys:
            self.window.dispatch_event("on_key_press", k, 0)
        for _ in range(frames):
            self.game.step(1)
            if each is not None:
                each()
        for k in keys:
            self.window.dispatch_event("on_key_release", k, 0)
        self.game.step(2)

    def walk_to(self, axis: int, target: float, each: Any = None, max_frames: int = 900) -> bool:
        k = self.keys
        key = (k.RIGHT if target > self.feet()[0] else k.LEFT) if axis == 0 else (k.UP if target > self.feet()[1] else k.DOWN)
        sign = 1 if key in (k.RIGHT, k.UP) else -1
        self.window.dispatch_event("on_key_press", key, 0)
        reached, stalled = False, 0
        for _ in range(max_frames):
            before = self.feet()[axis]
            if (before - target) * sign >= 0:
                reached = True
                break
            self.game.step(1)
            if each is not None:
                each()
            stalled = stalled + 1 if abs(self.feet()[axis] - before) < 1e-4 else 0
            if stalled > 12:
                break
        self.window.dispatch_event("on_key_release", key, 0)
        self.game.step(2)
        return reached

    def frame(self) -> Any:
        return self.game.draw().convert("RGB")

    def screen_of(self, x: float, y: float, z: float) -> tuple[float, float]:
        """Where (x, y, z) m is in the picture (px from its top-left), HD-2D."""
        hd = self.window.hd2d_renderer
        vp = hd.camera.view_projection(self.window.width / self.window.height)
        c = [sum(vp[r][i] * (x, y, z, 1.0)[i] for i in range(4)) for r in range(4)]
        w, h = self.window.get_framebuffer_size()
        return (c[0] / c[3] * 0.5 + 0.5) * w, (0.5 - c[1] / c[3] * 0.5) * h

    def crop_player(self, image: Any, size: tuple[int, int] = (480, 270)) -> Any:
        if self.window.hd2d_renderer is not None:
            fx, fy = self.feet()
            from engine.hd2d.world import elevation_of

            sx, sy = self.screen_of(fx, fy, elevation_of(self.player))  # (framebuffer px, as the picture)
        else:
            sx, sy = image.width / 2, image.height / 2
        left = min(max(0, round(sx - size[0] / 2)), image.width - size[0])
        top = min(max(0, round(sy - size[1] / 2)), image.height - size[1])
        return image.crop((left, top, left + size[0], top + size[1]))

    def close(self) -> None:
        self.game.close()


def _strip(frames: list[Any], path: Path) -> None:
    from PIL import Image

    if not frames:
        return
    w, h = frames[0].size
    sheet = Image.new("RGB", (w * len(frames), h))
    for i, f in enumerate(frames):
        sheet.paste(f, (i * w, 0))
    sheet.save(path)


def _gif(frames: list[Any], path: Path, ms: int = 66) -> None:
    if frames:
        frames[0].save(path, save_all=True, append_images=frames[1:], loop=0, duration=ms, optimize=True)


def _summary(marks: Any) -> dict[str, Any]:
    from engine import surface_fx as fx

    kinds = {fx.WET_RGB: "wet", **{v: k for k, v in fx.PRINT_RGB.items()}}
    return {"prints": len(marks.prints), "puffs": len(marks.puffs),
            "print_kinds": sorted({kinds.get(p[3], "?") for p in marks.prints}),
            "print_z": sorted({round(c[2], 2) for p in marks.prints for c in p[4]})}


# ---------------------------------------------------------------------- scenarios (each returns what it saw)
def dust(w: Walk, out: Path | None = None) -> dict[str, Any]:
    """A: east along the earth south of the meadow (y 2.5 m), at walking speed; then standing still."""
    w.load("meadow")
    w.put(3.0, 2.5)
    w.clear()
    frames: list[Any] = []
    tick = [0]

    def film() -> None:
        tick[0] += 1
        if out is not None and tick[0] % 3 == 0 and len(frames) < 40:
            frames.append(w.crop_player(w.frame()))

    w.walk_to(0, 8.5, each=film)
    walking = _summary(w.marks())
    walking["puffs_while_walking"] = len(w.marks().puffs)
    still = None
    if out is not None:
        still = w.crop_player(w.frame())
    w.game.step(60)  # standing a second: the dust settles, no new steps
    behaviour = next(b for b in w.player.mesh_behaviours_runtime if type(b).__name__ == "SurfaceFX")
    steps = behaviour.steps
    w.game.step(60)
    report = {**walking, "puffs_after_standing": len(w.marks().puffs), "steps_while_standing": behaviour.steps - steps}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        if still is not None:
            still.save(out / "A_dust_walking.png")
        w.crop_player(w.frame()).save(out / "A_dust_after_standing.png")
        _gif(frames, out / "A_dust.gif")
        _strip(frames[::5][:8], out / "A_dust_strip.png")
    return report


def water(w: Walk, out: Path | None = None) -> dict[str, Any]:
    """B and C: west to east through the pond, then out over the stone and on: ripples from WaterSurface, nothing of
    ours in the water, then fading wet prints on the stone."""
    from engine import surface_fx

    w.load("meadow")
    w.put(1.5, POND[1])
    w.clear()
    pond = next(b for b in w.window.environment.room.water_bodies)
    surface = next(b for b in pond.entity.mesh_behaviours_runtime if type(b).__name__ == "WaterSurface")
    before = surface.steps
    frames: list[Any] = []
    in_water: dict[str, int] = {}
    shots: dict[str, Any] = {}
    tick = [0]

    def film() -> None:
        tick[0] += 1
        x = w.feet()[0]
        if surface_fx.in_water(w.window, x * PX, w.feet()[1] * PX, 0.0):  # (in it by its outline, as the game asks)
            in_water["prints"] = len(w.marks().prints)
            in_water["puffs"] = len(w.marks().puffs)
        if out is not None and "C" not in shots and x > 10.5:
            shots["C"] = w.crop_player(w.frame())  # (on the stone, its wet prints behind)
        if out is not None and tick[0] % 3 == 0 and len(frames) < 60:
            frames.append(w.crop_player(w.frame()))

    w.walk_to(0, 13.5, each=film)  # (out over the stone, onto the earth: six wet steps)
    report = {"ripple_steps": surface.steps - before, "ripples_alive": len(w.window.environment.room.water_steps),
              "marks_in_water": in_water, **_summary(w.marks()),
              "wet_opacities": [round(p[2], 3) for p in w.marks().prints if p[3] == surface_fx.WET_RGB]}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        shots.get("C", w.crop_player(w.frame())).save(out / "C_wet_prints.png")
        _gif(frames, out / "BC_water_to_wet.gif")
        _strip(frames[::6][:10], out / "BC_water_to_wet_strip.png")
    w.game.step(int(9 * 60))
    report["prints_after_9s"] = len(w.marks().prints)
    return report


def bridge(w: Walk, out: Path | None = None) -> dict[str, Any]:
    """D: west through the brook (wet feet), up the west stairs (wet prints climbing them: wood), through the puddle on
    the platform and across the wooden deck over the brook (wet prints 2 m up, never on the ground below), down the
    east stairs; the prints' heights, and walking under the deck."""
    w.load("meadow")
    w.put(18.8, 3.5)
    w.clear()
    frames: list[Any] = []
    tick = [0]
    from engine.hd2d.world import elevation_of

    heights: list[float] = []

    shots: dict[str, Any] = {}

    def film() -> None:
        tick[0] += 1
        heights.append(elevation_of(w.player))
        x, y = w.feet()
        if out is not None and "deck" not in shots and x > 17.0 and elevation_of(w.player) > 1.9:
            shots["deck"] = w.crop_player(w.frame())  # (on the deck, its wet prints behind)
        if out is not None and "stairs" not in shots and y > 9.5 and x < 12:
            shots["stairs"] = w.crop_player(w.frame())  # (at the top of the stairs, its wet prints below)
        if out is not None and tick[0] % 4 == 0 and len(frames) < 60:
            frames.append(w.crop_player(w.frame()))

    w.walk_to(0, 10.0, each=film)  # through the brook and on to the foot of the west stairs
    waded = _summary(w.marks())
    w.walk_to(1, DECK_Y, each=film)  # up the stairs onto the west platform
    on_platform = elevation_of(w.player)
    stairs = _summary(w.marks())
    w.walk_to(0, 22.0, each=film)  # across the deck (to the hut on the east platform)
    w.walk_to(1, DOWN_Y, each=film)
    w.walk_to(0, 22.0, each=film)
    deck = [p for p in w.marks().prints if 13.5 < sum(c[0] for c in p[4]) / 4 < 18.5]
    report = {"after_the_brook": waded, "up_the_stairs": stairs, "feet_at_deck_end": w.feet(),
              "elevation_on_platform": on_platform, "deck_prints": len(deck),
              "deck_print_z": sorted({round(c[2], 3) for p in deck for c in p[4]}), **_summary(w.marks())}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        for name, picture in shots.items():
            picture.save(out / f"D_bridge_{name}.png")
    w.walk_to(1, 4.0, each=film)  # down the east stairs
    report["feet_after_stairs"] = w.feet()
    report["elevation_after_stairs"] = elevation_of(w.player)
    report["after_stairs"] = _summary(w.marks())
    w.put(16.0, 9.0)  # under the deck, in the brook: walk north beneath it
    w.clear()
    w.walk_to(1, 14.0)
    report["under_the_deck"] = {**_summary(w.marks()), "elevation": elevation_of(w.player)}
    if out is not None:
        _gif(frames, out / "D_bridge.gif")
        _strip(frames[::6][:10], out / "D_bridge_strip.png")
        w.frame().save(out / "D_bridge_full.png")
    return report


def diagonal(w: Walk, out: Path | None = None) -> dict[str, Any]:
    """North-east over the earth east of the brook, both keys held."""
    w.load("meadow")
    w.put(20.0, 18.5)
    w.clear()
    w.hold((w.keys.RIGHT, w.keys.UP), 70)
    angles = []
    for p in w.marks().prints:
        (x0, y0, _), (x1, y1, _) = p[4][0], p[4][1]
        angles.append(round(math.degrees(math.atan2(y1 - y0, x1 - x0)), 1))
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        w.crop_player(w.frame()).save(out / "diagonal.png")
    return {"angles": angles, **_summary(w.marks())}


def two_d(w: Walk, out: Path | None = None) -> dict[str, Any]:
    """The Yard (2D): east along its sand, then its path; prints under the player."""
    w.load("yard")
    p = w.player
    p.center_x, p.center_y = 4 * PX, 9.5 * PX  # (on the sand band: rows 5-7 from the top of 15)
    w.game.step(5)
    w.clear()
    frames: list[Any] = []
    tick = [0]

    def film() -> None:
        tick[0] += 1
        if out is not None and tick[0] % 4 == 0 and len(frames) < 30:
            frames.append(w.frame())

    w.walk_to(0, 14.0, each=film)
    sand = _summary(w.marks())
    p.center_x, p.center_y = 4 * PX, 5.5 * PX + (p.center_y - p.bottom)  # (feet on the path band: rows 9-10)
    w.game.step(5)
    w.walk_to(0, 14.0, each=film)
    w.frame()
    report = {"sand": sand, "then_path": _summary(w.marks()), "draw_calls": w.marks().draw_calls}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        w.frame().save(out / "twoD_yard.png")
        _gif(frames, out / "twoD_yard.gif", ms=100)
    return report


# ---------------------------------------------------------------------- the runs
def _gl_counts(window: Any) -> dict[str, int]:
    from hd2d_demo import _gl_counts as counts

    return dict(counts(window.ctx))


def evidence(out: Path, only: list[str] | None = None) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    built = make_project(out / "evidence_project")
    w = Walk(built)
    report: dict[str, Any] = {}
    try:
        for name, run in (("A_dust", dust), ("BC_water", water), ("D_bridge", bridge), ("diagonal", diagonal),
                          ("twoD", two_d)):
            if not only or name in only:
                report[name] = run(w, out / "frames")
    finally:
        w.close()
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    return report


def _timed(w: Walk, frames: int) -> dict[str, float]:
    """Mean update and draw time per frame (ms) over ``frames`` frames, the player walking east and west."""
    up, draw = [], []
    k = w.keys
    for i in range(frames):
        if i % 120 == 0:
            w.window.dispatch_event("on_key_release", k.LEFT if (i // 120) % 2 else k.RIGHT, 0)
            w.window.dispatch_event("on_key_press", k.RIGHT if (i // 120) % 2 == 0 else k.LEFT, 0)
        t0 = time.perf_counter()
        w.window.dispatch_event("on_update", 1 / 60)
        t1 = time.perf_counter()
        w.window.dispatch_event("on_draw")
        w.window.ctx.finish()
        t2 = time.perf_counter()
        w.window.ctx.gc()
        up.append((t1 - t0) * 1000)
        draw.append((t2 - t1) * 1000)
    w.window.dispatch_event("on_key_release", k.RIGHT, 0)
    w.window.dispatch_event("on_key_release", k.LEFT, 0)
    up.sort()
    draw.sort()
    return {"update_ms_median": round(up[len(up) // 2], 3), "draw_ms_median": round(draw[len(draw) // 2], 3),
            "update_ms_p90": round(up[int(len(up) * 0.9)], 3), "draw_ms_p90": round(draw[int(len(draw) * 0.9)], 3)}


def perf(out: Path, frames: int = 120) -> dict[str, Any]:
    """Short runs (a few seconds each) in the meadow, the player walking the earth: SurfaceFX off, on (the player),
    on with 8 walkers too; draw calls; the caps under forced steps; GL objects over room changes."""
    from engine import surface_fx as fx

    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}
    built = make_project(out / "perf_project", npcs=8)
    w = Walk(built)
    try:
        def setup(player_on: bool, walkers_on: bool) -> None:
            w.load("meadow")
            w.put(3.0, 2.5)
            for sprite in w.window.scene_controller.all_sprites:
                for b in getattr(sprite, "mesh_behaviours_runtime", None) or ():
                    if type(b).__name__ == "SurfaceFX" and b.settings is not None:
                        on = player_on if sprite is w.player else walkers_on
                        b.settings = dataclasses.replace(b.settings, enabled=on)
            w.clear()  # (what they made while the room settled, before being switched)
            w.game.step(30)

        # interleaved (off, on, on with walkers; three rounds), so a drift in the machine's speed shows as spread
        configs = (("off", False, False), ("on_player", True, False), ("on_player_and_8_walkers", True, True))
        for round_no in range(3):
            for name, player_on, walkers_on in configs:
                setup(player_on, walkers_on)
                timing = _timed(w, frames)
                marks = fx.marks_of(w.window)
                hd = w.window.hd2d_renderer
                report.setdefault(name, {"rounds": []})["rounds"].append(
                    {**timing, "renderer_draw_calls": hd.draw_calls, "surface_fx_draw_calls": marks.draw_calls,
                     "prints": len(marks.prints), "puffs": len(marks.puffs)})
        for name, _p, _w in configs:
            rounds = report[name]["rounds"]
            for key in ("update_ms_median", "draw_ms_median"):
                report[name][key + "_of_rounds"] = sorted(r[key] for r in rounds)[1]
        # the caps: every walker stepping every frame for 3 s
        setup(True, True)
        walkers = [b for s in w.window.scene_controller.all_sprites for b in getattr(s, "mesh_behaviours_runtime", ())
                   if type(b).__name__ == "SurfaceFX"]
        for b in walkers:
            b.clock.stride = 1.0
            b.settings = dataclasses.replace(b.settings, dust=2.0, lifetime=60.0)
        most = {"prints": 0, "puffs": 0}
        t0 = time.perf_counter()
        for _ in range(180):
            w.window.dispatch_event("on_update", 1 / 60)
            m = fx.marks_of(w.window)
            most = {"prints": max(most["prints"], len(m.prints)), "puffs": max(most["puffs"], len(m.puffs))}
        report["forced_steps_3s"] = {**most, "caps": [fx.MAX_PRINTS, fx.MAX_PUFFS],
                                     "update_ms_mean": round((time.perf_counter() - t0) * 1000 / 180, 3)}
        w.window.dispatch_event("on_draw")
        report["forced_steps_3s"]["surface_fx_draw_calls"] = fx.marks_of(w.window).draw_calls
        w.window.ctx.gc()
        # building a frame's vertices with the store full (CPU, Python): the most the marks add to a frame's CPU
        marks = fx.marks_of(w.window)
        t0 = time.perf_counter()
        for _ in range(100):
            fx.build(marks, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        report["build_vertices_ms"] = {"marks": [len(marks.prints), len(marks.puffs)],
                                       "ms": round((time.perf_counter() - t0) * 10, 3)}
        # GL objects over room changes (meadow -> yard -> meadow -> yard), each walked and drawn
        counts = []
        for room in ("meadow", "yard", "meadow", "yard", "meadow"):
            w.load(room)
            w.hold((w.keys.RIGHT,), 60)
            w.window.dispatch_event("on_draw")
            w.window.ctx.gc()
            counts.append(_gl_counts(w.window))
        report["gl_objects_after_each_room"] = counts
    finally:
        w.close()
    (out / "perf.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


# The exported game, run as its player runs it (its own folder's engine; hidden, never activated): settle, walk east
# over the painted earth, draw, and report what SurfaceFX left (stdout: one SURFACEFX-EXPORT line).
EXPORT_RUN = Path(__file__).with_name("hidden_windows.py").read_text(encoding="utf-8") + r'''
import json, runpy, sys
from pathlib import Path
game, evidence = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(game))
import engine.optional_arcade as optional_arcade
no_activate()
arcade = optional_arcade.arcade
shown = arcade.Window.__init__
def hidden(window, *args, **kwargs):
    kwargs["visible"] = False
    shown(window, *args, **kwargs)
arcade.Window.__init__ = hidden
from engine.game import GameWindow
facts = {}
def bounded(window):
    window._allow_dispatch_event = True
    def steps(n):
        for _ in range(n):
            window.dispatch_event("on_update", 1 / 60)
    steps(30)
    facts["scene"] = window.scene_controller.current_scene_path
    facts["hd2d"] = window.hd2d_renderer is not None
    window.dispatch_event("on_key_press", arcade.key.RIGHT, 0)
    steps(45)
    marks = window.environment.room.marks
    facts["prints"] = len(marks.prints) if marks else 0
    facts["puffs"] = len(marks.puffs) if marks else 0
    window.dispatch_event("on_draw")
    window.dispatch_event("on_key_release", arcade.key.RIGHT, 0)
    facts["draw_calls"] = marks.draw_calls if marks else 0
    arcade.get_image(0, 0, *window.get_framebuffer_size()).convert("RGB").save(evidence / "export_frame.png")
    window.close()
GameWindow.run = bounded
import engine
facts["engine"] = engine.__file__
runpy.run_path(str(game / "main.py"), run_name="__main__")
print("SURFACEFX-EXPORT " + json.dumps(facts), flush=True)
'''


def acceptance(root: Path, out: Path) -> dict[str, Any]:
    """The disposable acceptance project at ``root`` (made through authoring operations), walked through every
    scenario in a hidden window, a door into the 2D room, a save and a load; then ``mesh export build`` and the
    exported game run hidden from its own folder."""
    import os
    import subprocess

    from engine.scene_lifecycle_controller import handle_pending_scene_load

    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}
    built = make_project(root)
    report["project"] = {k: str(v) for k, v in built.items()}
    w = Walk(built)
    try:
        for name, run in (("A_dust", dust), ("BC_water", water), ("D_bridge", bridge), ("diagonal", diagonal),
                          ("twoD", two_d)):
            report[name] = run(w, out / "frames")
        # E: switched off, nothing is made, and the picture is the one without the behaviour at all
        pictures = []
        for removed in (False, True):
            w.load("meadow")
            b = next(b for b in w.player.mesh_behaviours_runtime if type(b).__name__ == "SurfaceFX")
            if removed:
                w.player.mesh_behaviours_runtime.remove(b)
            else:
                b.settings = dataclasses.replace(b.settings, enabled=False)
            w.put(3.0, 2.5)
            w.walk_to(0, 8.5)
            w.game.step(60)
            w.window.motion_time = w.window.water_time = 0.0
            pictures.append(w.crop_player(w.frame()))
            if not removed:
                report["E_disabled"] = {"surface_marks": None if w.window.environment.room.marks is None
                                        else _summary(w.marks())}
        report["E_disabled"]["same_picture_as_without_the_behaviour"] = list(pictures[0].getdata()) == list(
            pictures[1].getdata())
        pictures[0].save(out / "frames" / "E_disabled.png")
        pictures[1].save(out / "frames" / "E_without_behaviour.png")
        # a room transition: the player walks into the meadow's door, arrives in the yard
        w.load("meadow")
        w.put(DOOR_MEADOW[0], DOOR_MEADOW[1] + 2.5)
        w.hold((w.keys.RIGHT,), 2)
        w.walk_to(1, DOOR_MEADOW[1] - 1.0, max_frames=240)
        w.game.step(10)
        after = w.window.scene_controller.current_scene_path
        marks = w.window.environment.room.marks
        report["transition"] = {"arrived_in": after, "marks_on_arrival": None if marks is None else _summary(marks)}
        report["transition"]["arrived_at"] = w.feet()
        w.walk_to(1, 8.5, max_frames=240)  # (from the door's wood floor up onto the sand band)
        w.walk_to(0, 12.0, max_frames=400)
        report["transition"]["after_walking_in_the_yard"] = _summary(w.marks())
        # a save and a load (the production Continue)
        manager = w.window.save_manager
        report["save"] = manager.save_game("surfacefx_acceptance")
        report["load"] = manager.load_game("surfacefx_acceptance")
        handle_pending_scene_load(w.window.scene_controller)
        w.game.step(2)
        marks = w.window.environment.room.marks
        report["after_load"] = {"scene": w.window.scene_controller.current_scene_path,
                                "marks": None if marks is None else _summary(marks)}
        report["after_load"]["feet"] = w.feet()
        w.hold((w.keys.LEFT,), 40)  # (on the sand, where it was saved)
        report["after_load"]["after_walking"] = _summary(w.marks())
        report["save_file_mentions_surfacefx_marks"] = "surface_marks" in manager.get_save_path(
            "surfacefx_acceptance").read_text(encoding="utf-8")
    finally:
        w.close()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    exported = subprocess.run([sys.executable, "-m", "mesh_cli", "export", "build", "--deterministic"], cwd=root,
                              env={**env, "PYTHONPATH": str(REPO)}, capture_output=True, text=True, timeout=600)
    report["export"] = {"code": exported.returncode, "tail": (exported.stdout + exported.stderr)[-600:]}
    bundle = root / "dist" / "bundle"
    if exported.returncode == 0 and bundle.is_dir():
        script = out / "export_run.py"
        script.write_text(EXPORT_RUN, encoding="utf-8")
        ran = subprocess.run([sys.executable, str(script), str(bundle), str(out)], cwd=out, env=env,
                             capture_output=True, text=True, timeout=300)
        line = next((ln for ln in ran.stdout.splitlines() if ln.startswith("SURFACEFX-EXPORT ")), None)
        report["exported_game"] = json.loads(line.split(" ", 1)[1]) if line else {"code": ran.returncode,
                                                                                  "tail": (ran.stdout + ran.stderr)[-800:]}
    (out / "acceptance.json").write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("evidence", "perf", "acceptance"))
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="*", help="evidence: just these scenarios (A_dust BC_water D_bridge ...)")
    parser.add_argument("--project", type=Path, help="acceptance: where to build the project (must not exist)")
    args = parser.parse_args(argv)
    if args.mode == "acceptance":
        result = acceptance(args.project or args.out / "project", args.out)
    else:
        result = evidence(args.out, args.only) if args.mode == "evidence" else perf(args.out)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
