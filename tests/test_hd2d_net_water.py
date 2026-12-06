"""Online Step 3 (owner decision D-B, reopening D4): the server runs an HD-2D room's water as single-player does.

One room built with Mesh's own Studio operations (a blank project; Make HD-2D room; Add river and Carve river bed;
Add object + Water; Sculpt), 40 x 30 m:

- ``brook``: a 5 m river, ``passable`` auto, its bed carved 0.8 m deep: waded near its banks, deep (blocking) in its
  middle;
- ``ford``: a 3 m river, ``passable`` wade to 1 m, carved 0.75 m: waded all the way across;
- ``race``: a short river, ``passable`` block: never entered;
- ``pool``: a pond that blocks (Walk through it: Off);
- ``marsh``: a pond waded to 0.4 m, its shore the sculpted ground, over a bowl lowered into it: waded in, then too deep;
- ``sunken``: a puddle set solid by hand (Studio's Solid tick), half a metre under the ground: single-player's
  WaterSurface rule (engine.hd2d.world._on_level) lets a character on the ground walk over its box.

Single-player (the game's PlayerController moving its sprite through World.move, Arcade's sweep, ``dt = 1/20``) and
the authority (SceneRoom.step, one input a tick) are given the same scripted inputs. Each tick each records x, y,
elevation, floor, how far it moved (its speed: single-player has no wading slow-down or current, so neither has the
server), whether it was blocked, its wading (``mesh_hd2d_wading``) and its deep-water escape cap
(``mesh_hd2d_deep_cap``); the traces must match. Walks start on the ground; escapes start in deep or blocking water,
as single-player can have a character put there (nobody joins or arrives there online: SceneRoom.join, World.stand).
"""

from __future__ import annotations

import asyncio
import json
import math
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine.hd2d.world import DEEP_SLACK, World
from engine.physics_model import entity_aabb
from mesh_net import protocol as wire
from mesh_net.scene_room import (
    ROUNDING,
    Body,
    Player,
    Prediction,
    SceneRoom,
    Unsupported,
    check_state,
    config,
    disposable_project,
    parse_input,
)
from tests.test_hd2d_net_parity import SCENE, Keys, single_player_world, ticks

pytestmark = pytest.mark.integration  # (builds a project in a folder, loads its room from files)

PX = 32.0
DT = 1 / wire.HZ
POOL, MARSH, RACE_Y = (640.0, 704.0), (640.0, 160.0), 880.0  # px
SUNKEN = (832.0, 462.0)  # px: on the ford walk's line, its box 64 x 48
FEET = 18.0  # px: the template's feet box centre is this far under its sprite centre (48 px picture)
Row = tuple[float, float, float, "str | None", float, bool, Any, Any]


def build(root: Path) -> None:
    """The water room, as Studio's operations make it, into the blank project at ``root`` (its start room)."""
    from engine import project_ops as ops
    from engine.paths import get_content_roots, set_content_roots

    scene = json.loads((root / SCENE).read_text(encoding="utf-8"))
    scene, map_path, skeleton = ops.make_hd2d_room(scene, SCENE, 40, 30)
    (root / map_path).write_text(json.dumps(skeleton), encoding="utf-8")
    roots = list(get_content_roots())
    set_content_roots([root])  # (the operations read the room's files from its project, as Studio does)
    try:
        scene = ops.add_river(scene, "brook", [[256, 0, 160, 0], [256, 960, 160, 0]])
        scene = ops.carve_river_bed(scene, "brook", [0.8, 0.8])
        scene = ops.add_river(scene, "ford", [[1024, 0, 96, 0], [1024, 960, 96, 0]], passable="wade", wade_depth=1.0)
        scene = ops.carve_river_bed(scene, "ford")
        scene = ops.add_river(scene, "race", [[384, RACE_Y, 64, 0], [896, RACE_Y, 64, 0]], passable="block",
                              ends="round")
        scene = ops.carve_river_bed(scene, "race", [0.4, 0.4])
        scene, pool = ops.place_blank(scene, "start", "Pool", *POOL)
        scene = ops.set_water(scene, pool, preset="natural_pond", width=192, height=128, walkable=False)
        scene = ops.sculpt_terrain(scene, "lower", *MARSH, radius=160, strength=24)
        scene, marsh = ops.place_blank(scene, "start", "Marsh", *MARSH)
        scene = ops.set_water(scene, marsh, preset="natural_pond", width=320, height=256, passable="wade",
                              wade_depth=0.4, shore="terrain")
        scene, sunken = ops.place_blank(scene, "start", "Sunken", *SUNKEN)
        scene = ops.set_water(scene, sunken, preset="puddle", walkable=True)
        scene = ops.set_entity_fields(scene, sunken, solid=True, elevation=-16.0)
        scene = ops.set_collider(scene, sunken, "box", w=64, h=48)
    finally:
        set_content_roots(roots)
    (root / SCENE).write_text(json.dumps(scene, indent=2), encoding="utf-8")


@pytest.fixture(scope="module")
def project() -> Iterator[Path]:
    """The water room's project, as the current folder and the engine's user locations while this module runs."""
    with disposable_project({}, "HD-2D water", scaffold=True) as root:
        build(root)
        yield root


@pytest.fixture(scope="module")
def room(project: Path) -> SceneRoom:
    return SceneRoom(project / SCENE, project)


def ids(room: SceneRoom, name: str) -> str:
    return next(i for i in room.ids if f"_{name}_" in i)


# --- the two runtimes -----------------------------------------------------------------------------------------------


class Sprite(SimpleNamespace):
    """A game sprite as World.move, its wading and the physics sweep read it: ``bottom`` its picture's bottom edge."""

    @property
    def bottom(self) -> float:
        return self.center_y - self.height / 2


def single_player(root: Path) -> tuple[World, list[Any]]:
    """single-player's World and solid sprites (tests/test_hd2d_net_parity.py), each solid with its behaviours' names
    as the game's entity factory gives them (World._on_level reads them)."""
    world, solids = single_player_world(root)
    for s in solids:
        s.mesh_behaviours = [b if isinstance(b, str) else b.get("type") for b in s.mesh_entity_data.get("behaviours", [])]
    return world, solids


def trace_row(body: Any, before: tuple[float, float], wanted: tuple[int, int], step: float) -> Row:
    moved = math.hypot(body.center_x - before[0], body.center_y - before[1])
    return (body.center_x, body.center_y, body.mesh_entity_data.get("elevation", 0.0),
            getattr(body, "mesh_hd2d_floor", None), moved, bool(wanted != (0, 0) and moved < step - 1e-9),
            getattr(body, "mesh_hd2d_wading", None), getattr(body, "mesh_hd2d_deep_cap", None))


def run_single(sp: tuple[World, list[Any]], room: SceneRoom, starts: list[tuple[float, float, float]],
               scripts: list[list[tuple[int, int]]]) -> list[list[Row]]:
    """Each actor a sprite with the room template's PlayerController in a window whose ``hd2d_world`` is the World and
    whose solids are the room's, updated once a tick at ``dt = 1/20``."""
    from engine.behaviours.player_controller import PlayerController

    world, scenery = sp
    w, h = room._template_size()
    actors = [Sprite(center_x=x, center_y=y, width=w, height=h, scale_x=1.0,
                     mesh_entity_data=json.loads(json.dumps({**room.template, "elevation": z}))) for x, y, z in starts]
    keys = [Keys() for _ in actors]
    controllers = [PlayerController(me, SimpleNamespace(input=held, hd2d_world=world,
                                                        scene_controller=SimpleNamespace(solid_sprites=scenery)),
                                    **(config(room.template, "PlayerController") or {}))
                   for me, held in zip(actors, keys)]
    traces: list[list[Row]] = [[] for _ in actors]
    for tick in range(len(scripts[0])):
        for i, (me, pc) in enumerate(zip(actors, controllers)):
            keys[i].x, keys[i].y = scripts[i][tick]
            before = (me.center_x, me.center_y)
            pc.update(DT)
            traces[i].append(trace_row(me, before, scripts[i][tick], room.step_px))
    return traces


def run_authority(room: SceneRoom, starts: list[tuple[float, float, float]],
                  scripts: list[list[tuple[int, int]]]) -> list[list[Row]]:
    """Each actor a player in the room (one put in water it can't stand in has its floor given, as single-player's
    sprite simply is there), an input frame each tick, the room stepped once a tick."""
    size = room._template_size()
    eids = []
    for x, y, z in starts:
        body = Body(x, y, *size, {**room.template, "elevation": z})
        if not room.stands(body):
            body.mesh_hd2d_floor = "ground"
        eids.append(room.join(Player(body)))
    traces: list[list[Row]] = [[] for _ in eids]
    for tick in range(len(scripts[0])):
        before = []
        for i, eid in enumerate(eids):
            room.input(eid, wire.input_frame(eid, tick + 1, *scripts[i][tick]))
            body = room.players[eid].body
            before.append((body.center_x, body.center_y))
        room.step()
        for i, eid in enumerate(eids):
            traces[i].append(trace_row(room.players[eid].body, before[i], scripts[i][tick], room.step_px))
    for eid in eids:
        room.leave(eid)
    return traces


def assert_same(a: list[Row], b: list[Row], label: str) -> None:
    assert len(a) == len(b)
    for tick, (p, q) in enumerate(zip(a, b)):
        assert abs(p[0] - q[0]) <= 1e-6 and abs(p[1] - q[1]) <= 1e-6, f"{label} tick {tick}: x/y {p[:2]} != {q[:2]}"
        assert abs(p[4] - q[4]) <= 1e-6, f"{label} tick {tick}: speed {p[4]} != {q[4]}"
        assert p[2:4] + p[5:7] == q[2:4] + q[5:7], f"{label} tick {tick}: {p[2:]} != {q[2:]}"
        assert (p[7] is None) == (q[7] is None) and (p[7] is None or abs(p[7] - q[7]) <= 1e-9), (
            f"{label} tick {tick}: deep-water cap {p[7]} != {q[7]}")


def floor_z(room: SceneRoom, x: float, y: float) -> float:
    """The elevation (px) of the highest floor under a sprite centred at (x, y) px: where one put there stands."""
    feet = entity_aabb(Body(x, y, *room.size, room.template))
    assert room.world is not None
    return round(max(h for h, _s in room.world.heights_at(feet.x / PX, feet.y / PX)) * PX, 3)


SPAWN_WALKS = {  # from the spawn (feet at 20 m, 14.4 m), each (dx, dy, ticks)
    "brook": [(-1, 0, 60), (-1, 1, 10), (-1, -1, 10), (1, 0, 25)],  # west into its deep middle; along it; out
    "ford": [(1, 0, 75), (1, -1, 8), (-1, 0, 30), (0, 0, 3)],  # east over the sunken puddle, across, back in
    "pool": [(0, 1, 30), (1, 1, 10), (-1, 1, 10), (0, -1, 10)],  # north into the blocking pond, along its edge
    "marsh": [(0, -1, 40), (-1, -1, 8), (1, -1, 8), (0, 1, 10)],  # south, wading down the bowl until too deep
}
ESCAPES = {  # (where its sprite is put: x px, y px), then (dx, dy, ticks)
    "deep": ((275.2, 480.0), [(-1, 0, 6), (0, 1, 4), (1, 0, 40)]),  # 8.6 m: the brook's deep middle; out east
    "race": ((640.0, RACE_Y + FEET), [(1, 0, 5), (0, -1, 15)]),  # along the blocking river: refused; out north
    "pool": ((POOL[0], POOL[1] + FEET), [(0, 1, 20)]),  # in the middle of the blocking pond: out north
}


@pytest.fixture(scope="module")
def runs(project: Path, room: SceneRoom) -> dict[str, tuple[list[Row], list[Row]]]:
    names = [*SPAWN_WALKS, *(f"escape {k}" for k in ESCAPES)]
    starts = [(*room.spawn, 0.0)] * len(SPAWN_WALKS) + [(*at, floor_z(room, *at)) for at, _ in ESCAPES.values()]
    scripts = [ticks(s) for s in SPAWN_WALKS.values()] + [ticks(s) for _, s in ESCAPES.values()]
    longest = max(map(len, scripts))
    scripts = [s + [(0, 0)] * (longest - len(s)) for s in scripts]
    single = run_single(single_player(project), room, starts, scripts)
    authority = run_authority(room, starts, scripts)
    return {n: (a, b) for n, a, b in zip(names, single, authority)}


def test_the_water_room_loads_and_is_built_alike(project: Path, room: SceneRoom) -> None:
    """Rivers and ponds no longer refuse a room (D4 reopened by D-B): the server's World holds exactly the water
    single-player's does (one collision digest), and the sunken puddle is a solid of both."""
    world, solids = single_player(project)
    assert room.world is not None and room.digest == world.collision_digest()
    assert {r.id for r in world._river_specs} == {"brook", "ford", "race"}
    assert {p.id for p, _box in room.world.ponds} == {ids(room, "pool"), ids(room, "marsh")}
    assert sorted(s.mesh_entity_data["id"] for s in solids) == sorted(b.mesh_entity_data["id"] for b in room.solids())
    assert {ids(room, "pool"), ids(room, "sunken")} <= {b.mesh_entity_data["id"] for b in room.solids()}


def test_the_two_runtimes_trace_the_same_walks_and_escapes(runs: dict) -> None:
    for name, (single, authority) in runs.items():
        assert_same(single, authority, name)


def test_deep_water_stops_a_walk_and_its_shallows_are_waded(room: SceneRoom, runs: dict) -> None:
    trace = runs["brook"][0]
    waded = [t for t, r in enumerate(trace) if r[6] is not None]
    assert waded and {r[6][1] for r in trace if r[6] is not None} == {"brook"}
    assert trace[59][5], "pressing west into the deep middle: blocked"
    assert 9.0 < (trace[59][0]) / PX < 10.5 and trace[59][2] < 0.0, "stopped in its shallows, down its bank"
    assert all(r[7] is None for r in trace), "walked in from dry ground: never over its limit, so no cap"
    assert room.world is not None
    for r in trace:  # never anywhere deeper than it may wade (World.stand's own limit)
        feet = entity_aabb(Body(r[0], r[1], *room.size, room.template))
        hw, hh = feet.w / 2 / PX, feet.h / 2 / PX
        assert room.world.excess(feet.x / PX, feet.y / PX, r[2] / PX, hw, hh) <= DEEP_SLACK + 1e-9
    assert trace[-1][6] is None and trace[-1][0] > trace[59][0] + 100, "back out, dry"


def test_a_wading_river_is_crossed_at_full_speed(room: SceneRoom, runs: dict) -> None:
    trace = runs["ford"][0]
    crossing = [r for r in trace[:75] if r[6] is not None]
    assert crossing and {r[6][1] for r in crossing} == {"ford"} and min(r[2] for r in crossing) < -16.0
    assert trace[74][0] / PX > 34.0, "on the far bank"
    assert all(abs(r[4] - room.step_px) <= 1e-9 for r in trace[:75]), "no slow-down: none in single-player either"
    assert not any(r[5] for r in trace[:75]), "nothing stops it, the sunken puddle's box included"


def test_blocking_and_wade_limited_ponds_stop_a_walk(runs: dict) -> None:
    pool = runs["pool"][0]
    assert pool[29][5] and (pool[29][1] - FEET) / PX < (POOL[1] - 44) / PX, "stopped at the pond's edge"
    marsh = runs["marsh"][0]
    assert marsh[39][5] and marsh[39][2] < -8.0, "waded down into the marsh, then too deep"
    assert min(r[2] for r in marsh) > -16.0, "never where its water is over 0.4 m"


def test_put_in_deep_or_blocking_water_a_body_only_wades_out(runs: dict) -> None:
    deep = runs["escape deep"][0]
    caps = [r[7] for r in deep]
    assert caps[0] is not None and len(set(c for c in caps if c is not None)) == 1, "found over its limit: one cap, held"
    out = caps.index(None)
    assert all(c is None for c in caps[out:]), "dropped once within its limit, never set again"
    assert deep[-1][6] is None and deep[-1][2] == 0.0 and deep[-1][0] / PX > 10.0, "out on the bank, dry"
    race = runs["escape race"][0]
    assert all(r[5] and r[0] == 640.0 for r in race[:5]), "along blocking water: refused"
    assert race[-1][6] is None and race[-1][1] - FEET < RACE_Y - 48, "out of it northwards"
    pool = runs["escape pool"][0]
    assert pool[-1][1] - FEET > POOL[1] + 64, "out of the pond, north"


def refusal(project: Path, change: Any) -> str:
    """Why the server refuses the water room with ``change`` made to its scene (a copy of its files)."""
    files = {p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()}
    scene = json.loads(files[SCENE])
    change(scene)
    with disposable_project({**files, SCENE: json.dumps(scene).encode()}, scaffold=False) as root:
        with pytest.raises(Unsupported) as refused:
            SceneRoom(root / SCENE, root)
    return str(refused.value)


def test_a_start_in_deep_water_is_refused_naming_the_water_and_only_then(project: Path, room: SceneRoom) -> None:
    """Single-player would let a character start in deep water and wade out; online none starts there (the room is
    refused), and the refusal says it is the water, never when it is the floors."""
    deep = (275.2, 480.0)  # px: the brook's deep middle (ESCAPES)
    z = floor_z(room, *deep)

    def template_in_the_brook(scene: dict[str, Any]) -> None:
        player = next(e for e in scene["entities"] if e.get("tag") == "player" or e.get("prefab_id") == "player")
        player.update(x=deep[0], y=deep[1], elevation=z)

    def enemy_in_the_brook(scene: dict[str, Any]) -> None:
        scene["entities"].append({"id": "eel", "x": deep[0], "y": deep[1], "elevation": z, "tag": "enemy",
                                  "components": {"collider": {"kind": "box", "w": 16, "h": 12}},
                                  "behaviours": ["Health", "FloorRoute"],
                                  "behaviour_config": {"Health": {"max_hp": 3},
                                                       "FloorRoute": {"route": [[640.0, 462.0, 0.0]]}}})

    def template_in_the_air(scene: dict[str, Any]) -> None:
        player = next(e for e in scene["entities"] if e.get("tag") == "player" or e.get("prefab_id") == "player")
        player["elevation"] = 64.0  # 2 m up over open ground: no floor

    why = refusal(project, template_in_the_brook)
    assert "player template" in why and "in deep or blocking water" in why, why
    why = refusal(project, enemy_in_the_brook)
    assert "enemy 'eel' walks a FloorRoute" in why and "in deep or blocking water" in why, why
    why = refusal(project, template_in_the_air)
    assert "no floor within a step" in why and "water" not in why, why


# --- two clients, and a window's prediction -------------------------------------------------------------------------


def test_a_prediction_over_water_matches_the_server(project: Path, room: SceneRoom) -> None:
    """A window's own copy of the room predicts its avatar three ticks ahead of the server (each input read, each
    snapshot seen, three ticks late) into the brook's deep water and across the ford: every reconciliation agrees
    with the server's row within the snapshot's rounding, elevation and floor exactly; nothing hidden is carried
    (the server never has a cap on a player: it joined where it stands)."""
    from tooling.m4_latency_probe import CORRECTED

    mine = SceneRoom(project / SCENE, project)
    assert mine.digest == room.digest
    eid = room.join()
    try:
        prediction = Prediction()
        prediction.start(mine, room.snapshot(), eid)
        script = ticks([(-1, 0, 60), (1, 0, 50), (1, 0, 80), (0, 0, 8)])
        late = 3
        inbox: list[tuple[int, wire.Message]] = []
        snapshots: list[tuple[int, wire.Message]] = []
        corrections = []
        for t, d in enumerate(script):
            prediction.next(d)
            prediction.sent(t + 1)
            inbox.append((t + late, wire.input_frame(eid, t + 1, *d, room.tick + late)))
            for msg in [m for due, m in inbox if due == t]:
                room.input(eid, msg)
            room.step()
            assert getattr(room.players[eid].body, "mesh_hd2d_deep_cap", None) is None
            snapshots.append((t + late, room.snapshot()))
            for state in [s for due, s in snapshots if due == t]:
                check_state(state, mine.identity, mine)
                corrections.append(prediction.reconcile(state, eid))
            assert prediction.body is not None and getattr(prediction.body, "mesh_hd2d_deep_cap", None) is None, t
        assert corrections and max(c[0] for c in corrections) <= CORRECTED
        assert not any(c[1] or c[2] for c in corrections), "elevation and floor never corrected"
        body = room.players[eid].body
        assert body.center_x / PX > 34.0, "it crossed the ford"
    finally:
        room.leave(eid)


def test_two_clients_in_a_water_room_see_the_same_authoritative_positions(project: Path) -> None:
    """Two clients on loopback, each checking every snapshot against its own copy of the room (check_state: its floors
    and water): one wades into the brook until its deep water stops it, the other into the blocking pond. Both see
    both where the server has them."""
    from mesh_net.client import connect
    from mesh_net.server import Server

    room, mine = SceneRoom(project / SCENE, project), SceneRoom(project / SCENE, project)  # (the server's, a client's)

    async def run() -> None:
        server = Server(room)
        port = await server.start(0)
        checks = {"check": lambda m: check_state(m, mine.identity, mine), "check_input": parse_input}
        try:
            async with AsyncExitStack() as stack:
                a = await stack.enter_async_context(connect(port, **checks))
                b = await stack.enter_async_context(connect(port, **checks))
                for n, (da, db) in ((60, ((-1, 0), (0, 1))), (10, ((0, 0), (0, 0)))):
                    for _ in range(n):
                        await a.input(*da)
                        await b.input(*db)
                        for c in (a, b):
                            await c.receive()
                truth = {eid: p.body for eid, p in room.players.items()}
                assert truth[a.entity].center_x / PX < 10.5, "the brook's deep water stopped one"
                assert 19.5 < (truth[b.entity].center_y - FEET) / PX < (POOL[1] - 44) / PX, "the pond the other"
                rows = [{r[0]: r[1:6] for r in c.state["players"]} for c in (a, b)]
                assert rows[0] == rows[1], "both clients see the same positions"
                for eid, body in truth.items():
                    x, y, _facing, z, floor = rows[0][eid]
                    assert abs(x - body.center_x) <= ROUNDING and abs(y - body.center_y) <= ROUNDING
                    assert (z, floor) == room.level(body)
                assert rows[0][a.entity][3] < 0.0, "down in the brook's bank"
        finally:
            await server.close()

    asyncio.run(run())


def test_the_audit_agrees_the_water_room_loads(project: Path) -> None:
    """mesh_net.audit loads each room by SceneRoom itself: the water room loads, and its WaterSurface objects are
    listed with what of them runs (their water) and what doesn't (their ripples and sounds)."""
    from mesh_net.audit import audit

    report = audit(project)
    row = next(line for line in report.splitlines() if line.startswith("| ") and "start" in line)
    assert "**loads**" in row, row
    assert "WaterSurface on" in report and "any collision or wading limit it has runs on the server" in report
