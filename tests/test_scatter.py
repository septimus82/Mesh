"""Milestone 20D: scattered decoration, headless: its storage (explicit, sorted, never regenerated), the brush (density,
spacing, clumps, the rules: slope, material, water, structures; thin and remove), the checked edits Studio, the CLI and
AI share, collision (only what blocks blocks, standing on the ground as it is now) and what is said when something
stands in the way. The drawing is tests/test_terrain_gpu.py."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.hd2d.scatter import ASSETS, MAX_INSTANCES, Scatter, parse_scatter, stored
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.hd2d.terrain import Terrain
from engine.hd2d.world import World

pytestmark = pytest.mark.fast
PX = 32.0


def _room(size: tuple[int, int] = (1024, 768)) -> dict[str, Any]:
    return {"entities": [], "settings": {"world_width": size[0], "world_height": size[1],
                                         "hd2d": {"ground": {"from": [0, 0], "to": list(size)}}}}


def _rows(room: dict[str, Any]) -> dict[str, list[list[int]]]:
    return room["settings"]["hd2d"].get("scatter", {})


def _all(room: dict[str, Any]) -> list[tuple[str, list[int]]]:
    return [(a, r) for a, rows in _rows(room).items() for r in rows]


def _line(y: float = 384.0) -> list[list[float]]:
    return [[96.0 + 16 * k, y] for k in range(52)]


def test_scatter_is_stored_explicitly_sorted_and_the_same_every_time() -> None:
    a = ops.scatter_stroke(_room(), "Meadow", _line(), 64, seed=4)
    assert a == ops.scatter_stroke(_room(), "Meadow", _line(), 64, seed=4), "the same stroke, the same scatter"
    assert a != ops.scatter_stroke(_room(), "Meadow", _line(), 64, seed=5), "the seed decides where"
    rows = _rows(a)
    assert list(rows) == [n for n in ASSETS if n in rows], "assets in a fixed order"
    for items in rows.values():
        assert items == sorted(items, key=lambda r: (r[1], r[0], r[2], r[3]))
        assert all(len(r) == 4 and all(type(v) is int for v in r) for r in items)
    assert stored(parse_scatter(rows)) == rows, "read and written again: the same text"
    assert set(rows) <= {"grass_tuft", "grass_tall", "flowers_yellow", "flowers_pink"}


def test_density_spacing_and_clumps() -> None:
    room = ops.scatter_stroke(_room(), {"grass_tuft": 1}, [[512, 384]], 160, density=2.0, clumping=0.0, seed=1)
    n = len(_all(room))
    expected = 2.0 * math.pi * (160 / PX) ** 2
    assert 0.85 * expected <= n <= expected + 1, (n, expected)
    pts = [r for _a, r in _all(room)]
    nearest = min(math.dist(p[:2], q[:2]) for i, p in enumerate(pts) for q in pts[i + 1:])
    assert nearest >= ASSETS["grass_tuft"].spacing * PX - 1
    again = ops.scatter_stroke(room, {"grass_tuft": 1}, [[512, 384]] * 5, 160, density=2.0, clumping=0.0, seed=2)
    assert len(_all(again)) == n, "filled to the density: going over it again adds nothing"
    clumped = ops.scatter_stroke(_room(), {"grass_tuft": 1}, [[512, 384]], 160, density=2.0, clumping=1.0, seed=1)
    assert len(_all(clumped)) <= n, "clumps leave gaps"


def test_rules_keep_scatter_off_paths_steep_ground_water_and_structures() -> None:
    room = ops.sculpt_terrain_stroke(_room(), "raise", [[800, 600, 120]] * 3, 96)  # a steep mound
    room = ops.paint_terrain_stroke(room, "earth", [[128 + 16 * k, 200, 1.0] for k in range(40)], 40)  # a path
    room, pond = ops.place_blank(room, "r", "Pond", 300, 520)
    room = ops.set_water(room, pond, preset="natural_pond", width=160, height=128)
    room["settings"]["hd2d"]["structures"] = [{"id": "hut", "model": "assets/models/none.glb", "x": 700.0, "y": 300.0}]
    sweep = [[x, y] for x in range(64, 1000, 48) for y in range(64, 720, 48)]
    grass = ops.scatter_stroke(room, "Meadow", sweep, 64, seed=3)
    terrain = Terrain.from_ground(ops._parsed_ground(room))
    ground, _spots, _routes = ops.scatter_context(room)
    for name, (x, y, _t, _s) in _all(grass):
        assert terrain.material_at(x, y) == "grass", (name, x, y)
        assert terrain.surface_at(x, y)[1] >= math.cos(math.radians(35)) - 1e-6
        assert ground.water(x, y) is None or name.startswith("reeds")
        assert not ground.structure(x, y)
    assert not any(abs(x - 700) < 32 and abs(y - 300) < 32 for _n, (x, y, _t, _s) in _all(grass)), "the hut's spot"
    reeds = ops.scatter_stroke(room, "Pond edge", [[300, 520]], 96, seed=3)
    assert any(ground.water(x, y) is not None for _n, (x, y, _t, _s) in _all(reeds)), "reeds stand in the shallows"
    rocks = ops.scatter_stroke(room, "Rocks", [[x, 200] for x in range(140, 760, 48)], 48, seed=3)
    assert any(terrain.material_at(x, y) == "earth" for _n, (x, y, _t, _s) in _all(rocks)), "rocks may lie on paths"
    only_paths = ops.scatter_stroke(room, "Rocks", [[x, 200] for x in range(140, 760, 48)], 48, seed=3, on=["earth"])
    assert _all(only_paths) and all(terrain.material_at(x, y) == "earth" for _n, (x, y, _t, _s) in _all(only_paths))


def test_thinning_takes_a_share_once_and_removing_takes_all() -> None:
    room = ops.scatter_stroke(_room(), "Meadow", _line(), 96, seed=6)
    n = len(_all(room))
    thinned = ops.scatter_stroke(room, "all", _line(), 96, mode="thin", share=0.5, seed=1)
    assert 0.35 * n <= len(_all(thinned)) <= 0.65 * n, (n, len(_all(thinned)))
    gone = ops.scatter_stroke(room, "all", _line(), 128, mode="remove")
    assert "scatter" not in gone["settings"]["hd2d"]
    flowers_only = ops.scatter_stroke(room, "Wildflowers", _line(), 128, mode="remove")
    assert {a for a, _r in _all(flowers_only)} <= {"grass_tall"}
    assert ops.clear_scatter(room) == ops.clear_scatter(ops.clear_scatter(room))
    assert set(_rows(ops.clear_scatter(room, ["grass_tuft"]))) == set(_rows(room)) - {"grass_tuft"}


@pytest.mark.parametrize(("kwargs", "words"), [
    ({"collection": "Jungle"}, "Scatter one of"),
    ({"dabs": []}, "at least one"),
    ({"dabs": [[1, 2, 3]]}, r"must be \[x, y\]"),
    ({"density": 50}, "density"),
    ({"radius": 2}, "radius"),
    ({"mode": "grow"}, "adds, thins or removes"),
    ({"seed": 1.5}, "seed"),
    ({"on": ["lava"]}, "Scatter on"),
    ({"slope": 95}, "steepest slope"),
    ({"collection": {"grass_tuft": 1, "palm": 2}}, "Scatter one of"),
])
def test_bad_strokes_are_refused_with_the_reason(kwargs: dict[str, Any], words: str) -> None:
    args: dict[str, Any] = {"collection": "Meadow", "dabs": [[100, 100]], **kwargs}
    with pytest.raises(ops.OpError, match=words):
        ops.scatter_stroke(_room(), args.pop("collection"), args.pop("dabs"), **args)


@pytest.mark.parametrize(("raw", "words"), [
    ({"palm": [[1, 1, 0, 100]]}, "unknown asset"),
    ({"grass_tuft": [[1, 1, 0]]}, r"\[x, y, turn, size\]"),
    ({"grass_tuft": [[1.5, 1, 0, 100]]}, "whole numbers"),
    ({"grass_tuft": [[1, 1, 400, 100]]}, "out of range"),
    ({"grass_tuft": "x"}, "must be a list"),
    ({"grass_tuft": [[1, 1, 0, 100]] * (MAX_INSTANCES + 1)}, "at most"),
])
def test_broken_scatter_is_named_and_set_aside_alone(raw: Any, words: str) -> None:
    hd2d = {"ground": {"from": [0, 0], "to": [640, 480]}, "scatter": raw}
    with pytest.raises(Hd2dSettingsError, match=words):
        parse_hd2d(hd2d)
    lenient = parse_hd2d(hd2d, lenient=True)
    assert lenient.scatter == {} and lenient.scatter_error and lenient.ground is not None
    with pytest.raises(ops.OpError):
        ops.set_scatter(_room(), raw)


def test_only_what_blocks_blocks_and_it_stands_on_the_ground_as_it_is_now() -> None:
    from engine.hd2d.glb import load_glb

    models = {ASSETS["boulder"].model: load_glb(Path(ASSETS["boulder"].model))}
    room = ops.scatter_stroke(_room(), "Meadow", [[x, y] for x in range(64, 1000, 64) for y in range(64, 720, 64)],
                              64, seed=1)
    plain = World(parse_hd2d(_room()["settings"]["hd2d"]), models)
    grassy = World(parse_hd2d(room["settings"]["hd2d"]), models)
    assert grassy.walls == plain.walls and grassy._nav_grid() == plain._nav_grid(), "grass is walked through"
    room = ops.set_scatter(_room(), {"boulder": [[512, 384, 0, 100]]})
    world = World(parse_hd2d(room["settings"]["hd2d"]), models)
    assert [w.name for w in world.walls] == ["scatter:boulder"]
    assert world.stand(16.0, 12.0, 0.0, 0.25, 0.15) is None and world.stand(12.0, 12.0, 0.0, 0.25, 0.15) is not None
    raised = ops.sculpt_terrain_stroke(room, "raise", [[512, 384, 48]], 160)
    world.update_terrain(Terrain.from_ground(ops._parsed_ground(raised)))
    top = Terrain.from_ground(ops._parsed_ground(raised)).height(512, 384) / PX
    assert world.walls[0].lo[2] == pytest.approx(top, abs=0.05), "the boulder rose with the ground"
    assert _rows(raised) == _rows(room), "sculpting moves no instance"


def test_set_scatter_leaves_the_callers_room_as_it_was() -> None:
    """A-20a: set_scatter popped the old scatter off the caller's room and put it back last, reordering its keys."""
    room = ops.set_scatter(_room(), {"boulder": [[512, 384, 0, 100]]})
    room["settings"]["hd2d"]["sky"] = "dusk"  # (a key after scatter, which the pop and put back moved before it)
    hd2d, rows = room["settings"]["hd2d"], room["settings"]["hd2d"]["scatter"]
    before, order = json.dumps(room), list(hd2d)
    out = ops.set_scatter(room, {"grass_tuft": [[300, 310, 0, 100]]})
    assert json.dumps(room) == before and list(room["settings"]["hd2d"]) == order == ["ground", "scatter", "sky"]
    assert room["settings"]["hd2d"] is hd2d and hd2d["scatter"] is rows
    assert out["settings"]["hd2d"]["scatter"] == {"grass_tuft": [[300, 310, 0, 100]]} and out["settings"] is not \
        room["settings"]


def test_what_stands_in_the_way_and_what_breaks_its_own_rules_is_said() -> None:
    room = _room()
    room["entities"] = [{"id": "door", "name": "Cellar door", "x": 300, "y": 300, "behaviours": ["SceneTransition"]},
                        {"id": "npc", "name": "Elder", "x": 600, "y": 600,
                         "behaviour_config": {"Patrol": {"waypoints": [{"x": 600, "y": 600}, {"x": 900, "y": 600}]}}}]
    room = ops.set_scatter(room, {"boulder": [[310, 300, 0, 100], [750, 610, 0, 100], [100, 700, 0, 100]],
                                  "grass_tuft": [[300, 310, 0, 100]]})
    blocked, out_of_rule = ops.scatter_report(room)
    assert len(blocked) == 2 and "the door 'Cellar door'" in blocked[0] and "Elder's route" in blocked[1], blocked
    assert out_of_rule == {}
    painted = ops.paint_terrain_stroke(room, "stone", [[300, 310, 1.0]], 48)
    assert ops.scatter_report(painted)[1] == {"grass_tuft": 1}, "grass left standing on stone: said, not moved"


def test_ai_and_cli_scatter_with_studio_s_operations(tmp_path: Path) -> None:
    from engine import authoring_session
    from engine.project_scaffold import create_project
    from engine.studio_project import Project

    root = tmp_path / "game"
    create_project(root, "Game", template_id="hd2d_rpg")
    assert {"scatter_stroke", "set_scatter", "clear_scatter"} <= set(authoring.operations())
    for name in ("foliage.png", "rock_small.glb", "rock_medium.glb", "boulder.glb", "fallen_branch.glb"):
        assert (root / "assets" / "hd2d_starter" / "scatter" / name).is_file()
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    room = project.current
    before = json.loads(json.dumps(project.scene(room)))
    authoring.apply(project, [{"op": "scatter_stroke", "room": room, "collection": "Wildflowers",
                               "dabs": [[200, 200], [260, 220]], "radius": 64}])
    assert _rows(project.scene(room))
    lines = authoring._scatter_lines("Village", before, project.scene(room))
    assert lines and lines[0].startswith("Village: scatter +"), lines
    with pytest.raises(authoring.ChangeError, match="Scatter one of"):
        authoring.apply(project, [{"op": "scatter_stroke", "room": room, "collection": "Jungle", "dabs": [[1, 1]]}])
    project.save()
    result = authoring_session.apply(root, [{"op": "clear_scatter", "room": room}])
    assert result["ok"], result
    fresh = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    assert "scatter" not in fresh.scene(room)["settings"]["hd2d"]


def test_the_brush_s_index_keeps_up_with_adds_and_removes() -> None:
    s = Scatter({"grass_tuft": [(10, 10, 0, 100)]})
    s.add("rock_small", (40, 40, 0, 100))
    assert {a for a, _r in s.near(30, 30, 20)} == {"rock_small"}
    s.remove("grass_tuft", (10, 10, 0, 100))
    assert s.count() == 1 and list(s.near(10, 10, 5)) == []


# --- Technical QA's findings (Stage 20D), kept fixed ------------------------------------------------------------------
def test_an_extreme_dab_stays_quick() -> None:
    import time

    start = time.perf_counter()
    room = ops.scatter_stroke(_room((2048, 2048)), "Meadow", [[1024, 1024]], 16 * PX, density=20.0, seed=1)
    assert time.perf_counter() - start < 2.0, "a 16 m dab at the densest adds a bounded share, then stops"
    from engine.hd2d.scatter import PER_DAB

    assert len(_all(room)) <= PER_DAB


def test_collections_put_each_thing_only_where_it_grows() -> None:
    room = ops.paint_terrain_stroke(_room(), "stone", [[512, 384, 1.0]] * 3, 240)
    deadfall = ops.scatter_stroke(room, "Deadfall", [[512, 384]], 200, on=["grass", "earth", "stone"], seed=2)
    ground, _s, _r = ops.scatter_context(deadfall)
    assert all(name in ("rock_small",) or ground.material(x, y) in ASSETS[name].on
               for name, (x, y, _t, _s2) in _all(deadfall))
    assert ops.scatter_report(deadfall)[1] == {}, "nothing it just placed is out of its own rules"


def test_the_way_onto_stairs_is_kept_clear_and_a_patrol_s_whole_round_is_watched() -> None:
    room = _room()
    room["settings"]["hd2d"]["structures"] = [
        {"id": "stairs", "model": "assets/hd2d_starter/models/stairs.glb", "x": 300.0, "y": 300.0},
        {"id": "crate", "model": "assets/hd2d_starter/models/crate.glb", "x": 700.0, "y": 300.0}]
    room["entities"] = [{"id": "npc", "name": "Elder", "x": 600, "y": 600, "behaviour_config": {"Patrol": {
        "waypoints": [{"x": 700, "y": 600}, {"x": 700, "y": 700}, {"x": 600, "y": 700}]}}}]
    _ground, spots, _routes = ops.scatter_context(room)
    labels = [label for label, _at in spots]
    assert any("stairs" in s for s in labels) and not any("crate" in s for s in labels), labels
    beside_crate = ops.set_scatter(room, {"boulder": [[700, 350, 0, 100]]})
    assert ops.scatter_report(beside_crate)[0] == [], "a boulder by a crate is in nobody's way"
    on_the_way_back = ops.set_scatter(room, {"boulder": [[600, 650, 0, 100]]})  # (the leg back to his start)
    assert ops.scatter_report(on_the_way_back)[0] and "Elder's route" in ops.scatter_report(on_the_way_back)[0][0]


def test_a_model_on_a_slope_stands_on_its_lowest_ground() -> None:
    from engine.hd2d.scatter_layer import foot_height

    def slope(x: float, y: float) -> float:  # (rising 1 px a px eastwards)
        return x

    assert foot_height(slope, 100.0, 50.0, 20.0, 0.0) == 80.0, "the low side touches: nothing floats"
    assert foot_height(lambda x, y: 7.0, 100.0, 50.0, 20.0, 33.0) == 7.0


# --- E13 (#806): scatter keeps off where a structure stands on the ground, not off its whole box --------------------

def _model(colliders: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]],
           quads: list[tuple[float, ...]]) -> Any:
    """A model in memory: ``colliders`` (kind, lo, hi; m) and drawn flat quads (x0, y0, x1, y1; m, at z 0), or
    triangles (x0, y0, x1, y1, x2, y2)."""
    from array import array  # noqa: PLC0415

    from engine.hd2d.glb import Collider, Material, Model, Part  # noqa: PLC0415

    parts = []
    for q in quads:
        corners = list(zip(q[::2], q[1::2])) if len(q) == 6 else [(q[0], q[1]), (q[2], q[1]), (q[2], q[3]), (q[0], q[3])]
        vertices = array("f", [c for x, y in corners for c in (x, y, 0, 0, 0, 1, 0, 0)])
        parts.append(Part("quad", Material("m", None), vertices, array("I", [0, 1, 2, 0, 2, 3][:len(corners) * 3 - 6])))
    return Model(Path("in_memory.glb"), parts, [Collider(n, kind, [], lo, hi) for n, (kind, lo, hi) in
                                               enumerate(colliders)])


def _ground_with(model: Any, rotation: float = 0.0) -> Any:
    room = _room()
    room["settings"]["hd2d"]["structures"] = [{"id": "s", "model": "m.glb", "x": 512.0, "y": 384.0,
                                               "rotation": rotation}]
    return ops.scatter_context(room, {"m.glb": model})[0]


def test_an_l_shaped_house_leaves_its_corner_free_and_its_overhang_too() -> None:
    house = _model([("wall", (-3.0, -1.0, 0.0), (3.0, 1.0, 3.0)),  # an L: a wing along x ...
                    ("wall", (-3.0, -1.0, 0.0), (-1.0, 5.0, 3.0)),  # ... and one up y
                    ("wall", (1.0, 1.0, 2.5), (3.0, 5.0, 3.0))],  # a beam overhead, over the L's corner
                   [(-3.0, -1.0, 3.0, 5.0)])  # its roof covers the whole box
    for turn in (0.0, 90.0, 33.0):
        ground = _ground_with(house, turn)
        a = math.radians(turn)

        def at(x: float, y: float, a: float = a) -> tuple[float, float]:
            return 512 + PX * (x * math.cos(a) - y * math.sin(a)), 384 + PX * (x * math.sin(a) + y * math.cos(a))

        assert ground.structure(*at(0.0, 0.0)) and ground.structure(*at(-2.0, 4.0)), turn  # the two wings
        assert ground.structure(*at(1.1, 1.1)), turn  # (0.3 m clear of its walls)
        assert not ground.structure(*at(2.0, 3.0)), turn  # the corner of the L, under the beam: free (its box: not)


def test_a_path_without_colliders_is_kept_off_where_it_is_drawn() -> None:
    lanes = _model([], [(-6.0, -0.5, 6.0, 0.5), (-0.5, 0.5, 0.5, 6.0),  # two lanes, a T, and a triangle
                        (6.0, -0.5, 10.0, -0.5, 6.0, 3.5)])
    ground = _ground_with(lanes)
    assert ground.structure(512 + 5 * PX, 384) and ground.structure(512, 384 + 5 * PX)  # on the lanes
    assert ground.structure(512 + 4 * PX, 384 + 0.7 * PX)  # (0.3 m clear of their edge)
    assert not ground.structure(512 + 4 * PX, 384 + 4 * PX)  # between them: its box held this too, before
    assert not ground.structure(512 + 4 * PX, 384 + 0.9 * PX)
    assert ground.structure(512 + 7 * PX, 384 + 2 * PX) and ground.structure(512 + 8 * PX, 384 + 1.6 * PX)
    assert not ground.structure(512 + 9 * PX, 384 + 2.5 * PX)  # (in the triangle's box, not near it)


def test_a_structure_whose_footprint_is_its_box_keeps_scatter_off_exactly_as_before() -> None:
    crate = _model([("solid", (-0.5, -0.5, 0.0), (0.5, 0.5, 1.0))], [(-0.5, -0.5, 0.5, 0.5)])
    for turn in (0.0, 30.0):
        ground = _ground_with(crate, turn)
        a, margin = math.radians(-turn), 0.3 * PX

        def before(x: float, y: float, a: float = a) -> bool:  # (the old rule, with the model's box)
            lx = (x - 512) * math.cos(a) - (y - 384) * math.sin(a)
            ly = (x - 512) * math.sin(a) + (y - 384) * math.cos(a)
            return abs(lx) <= 0.5 * PX + margin and abs(ly) <= 0.5 * PX + margin

        points = [(512 + dx * 0.37, 384 + dy * 0.41) for dx in range(-90, 91) for dy in range(-90, 91)]
        assert [ground.structure(*p) for p in points] == [before(*p) for p in points], turn
