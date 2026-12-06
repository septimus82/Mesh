"""Online Step 3 (owner decision D-H): server-authoritative solid patrols, generic, through the engine's own behaviours.

- A solid non-enemy whose only mover is ``PatrolPath`` or ``Patrol`` walks it on the authority each tick (1/HZ s of the
  game clock): the engine's behaviour itself (create_behaviour), on the server's body. Single-player and the authority
  trace the same walk tick by tick (waypoints, pauses, loop, ping-pong; markers and tags), in an HD-2D room over its
  stairs (World.move with the authority's sweep) and in a 2D room (where nothing solid can touch it).
- Players never block it, as single-player's player (not solid) doesn't: it walks through one standing in its way. It
  blocks them, here and in a window's prediction where the snapshot puts it.
- Wire v4: its row (``movers``) carries where it is; a late joiner sees it at the position the tick gives.
- What the authority can't reproduce is refused at load (a 2D patrol something solid could touch, an HD-2D patroller
  without a sized collider, a solid player template, a waypoint that is the player), and ``--strip-unsupported``
  stands it still.
"""

from __future__ import annotations

import asyncio
import copy
import json
from contextlib import AsyncExitStack
from types import SimpleNamespace
from typing import Any

import pytest

from mesh_net import protocol as wire
from mesh_net.client import connect
from mesh_net.playback import Playback
from mesh_net.scene_room import (
    COOP_SCENE,
    SceneRoom,
    Unsupported,
    check_state,
    coop_files,
    disposable_project,
    ignored_lines,
    picture_size,
)
from mesh_net.server import Server
from tests.test_floor_route_model import crossing, walker
from tooling.m4_latency_probe import crossing_files

pytestmark = pytest.mark.integration  # (builds projects in folders, loads rooms from files)

SCENE = COOP_SCENE  # (the crossing's start room is at the same path)
NPC = "keeper"
DT = 1 / wire.HZ  # single-player's fixed frame here: the authority's tick
Row = tuple[float, float, float, "str | None"]

# (behaviour, start x/y px, its settings). HD-2D: the crossing (tooling/hd2d_floors_demo.py): its ground, and the west
# stairs from the ground (y 122) up to the platform 2 m up (y 400).
HD2D = {
    "stairs ping-pong": ("PatrolPath", (320.0, 140.0), {"waypoints": [[320, 400], [320, 122]], "speed": 50.0,
                                                         "wait_time": 0.5, "mode": "pingpong"}),
    "ground loop": ("PatrolPath", (560.0, 122.0), {"waypoints": [[680, 122], [680, 180], [560, 180]], "speed": 60.0,
                                                   "wait_time": 0.3}),
    "patrol": ("Patrol", (560.0, 122.0), {"patrol_points": [{"x": 680, "y": 122}, {"x": 680, "y": 180},
                                                            {"x": 560, "y": 160}], "patrol_speed": 70.0}),
}
# 2D: the co-op room's open west half (x 32-416, y 32-480 inside its walls; the spawn at 128, 256 is a player's).
POSTS = [{"id": "post_a", "x": 300.0, "y": 160.0, "tags": ["beat"]}, {"id": "post_b", "x": 128.0, "y": 352.0,
                                                                        "tags": ["beat"]}]
TWO_D = {
    "loop": ("PatrolPath", (128.0, 160.0), {"waypoints": [[300, 160], [300, 352], [128, 352]], "speed": 60.0,
                                            "wait_time": 0.4}),
    "ping-pong": ("PatrolPath", (128.0, 160.0), {"waypoints": [[300, 160], [300, 352]], "speed": 75.0,
                                                 "wait_time": 0.25, "mode": "pingpong"}),
    "markers": ("PatrolPath", (128.0, 160.0), {"waypoints": ["post_a", [300, 352], "post_b"], "speed": 60.0}),
    "tag": ("PatrolPath", (200.0, 250.0), {"waypoint_tag": "beat", "speed": 60.0, "wait_time": 0.2}),
    "patrol": ("Patrol", (128.0, 160.0), {"patrol_points": [{"x": 300, "y": 160}, {"x": 300, "y": 352}],
                                          "patrol_speed": 80.0}),
}


def keeper(behaviour: str, at: tuple[float, float], cfg: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """A solid villager (its feet box automatic) at ``at`` walking ``behaviour`` with ``cfg``."""
    return {"id": NPC, "mesh_name": "Keeper", "x": at[0], "y": at[1], "solid": True, "scale": 0.5,
            "sprite": "assets/sprites/starter_villager.png", "components": {"collider": {"kind": "box", "auto": True}},
            "behaviours": [behaviour], "behaviour_config": {behaviour: copy.deepcopy(cfg)}, **changes}


def with_entities(files: dict[str, bytes], *entities: dict[str, Any]) -> dict[str, bytes]:
    scene = json.loads(files[SCENE])
    scene["entities"] += [copy.deepcopy(e) for e in entities]
    return {**files, SCENE: json.dumps(scene).encode()}


def room_of(files: dict[str, bytes], strip: bool = False) -> SceneRoom:
    with disposable_project(files, scaffold=False) as root:
        return SceneRoom(root / SCENE, root, strip=strip)


@pytest.fixture(scope="module")
def hd2d() -> dict[str, bytes]:
    return crossing_files()


def row(body: Any) -> Row:
    return body.center_x, body.center_y, body.mesh_entity_data.get("elevation", 0.0), getattr(body, "mesh_hd2d_floor", None)


def markers(entities: list[dict[str, Any]], sprite: Any) -> list[Any]:
    """The room's sprites as a behaviour finds waypoint markers among them (id, name, tags, centre); ``sprite`` is the
    patroller's own."""
    found = []
    for e in entities:
        tags = [t for t in e.get("tags") or [] if isinstance(t, str)]
        found.append(sprite if e["id"] == NPC else SimpleNamespace(
            mesh_id=e["id"], mesh_name=e.get("mesh_name") or e.get("name"), mesh_tags=tags,
            center_x=float(e.get("x", 0.0)), center_y=float(e.get("y", 0.0))))
    return found


def single_player(files: dict[str, bytes], name: str, ticks: int) -> list[Row]:
    """Single-player's own behaviour (create_behaviour, as the game builds it) on the patroller's sprite, at DT. HD-2D:
    the World the game builds and engine.hd2d.world.walk with the game's sweep (Arcade's physics runtime), its solids
    the room's. 2D: the game's move_entity_with_collision with Arcade's own collision check, the patroller's sprite
    its picture (its hit box Arcade's), every other solid a box of its size, and the room's edges its map's rectangle
    (engine.physics_runtime.room_bounds, as the tilemap sets the camera's bounds)."""
    from engine.behaviours import patrol, patrol_path  # noqa: F401  # (registers them)
    from engine.behaviours.registry import create_behaviour
    from engine.scene_loader import SceneLoader

    with disposable_project(files, scaffold=False) as root:
        entities = SceneLoader().load_scene(str(root / SCENE))["entities"]
        entity = next(e for e in entities if e["id"] == NPC)
        cfg = entity["behaviour_config"][name]
        size = picture_size(entity, root)
        assert size is not None
        if json.loads(files[SCENE]).get("settings", {}).get("hd2d") is not None:
            world, *_ = crossing(root)
            sprite = walker(entity, size)
            solids = [sprite if e is entity else walker(e, picture_size(e, root) or (0.0, 0.0))
                      for e in entities if e.get("solid")]
            window = SimpleNamespace(hd2d_world=world, scene_controller=SimpleNamespace(
                solid_sprites=solids, all_sprites=markers(entities, sprite)))
        else:
            import arcade

            from engine.scene_controller_parts.gameplay_runtime import move_entity_with_collision

            room = SceneRoom(root / SCENE, root, strip=True)  # (only its solids: a refused patrol still walks here)
            from engine.repo_root import bundled_file

            local = root / entity["sprite"]
            sprite = arcade.Sprite(local if local.is_file() else bundled_file(entity["sprite"]), scale=entity["scale"])
            sprite.center_x, sprite.center_y = float(entity["x"]), float(entity["y"])
            sprite.mesh_entity_data, sprite.mesh_id, sprite.mesh_name = entity, NPC, "Keeper"
            walls = arcade.SpriteList(lazy=True)
            walls.append(sprite)
            for b in room.solids_ever():
                if b.mesh_entity_data.get("id") != NPC:
                    wall = arcade.SpriteSolidColor(max(1, int(b.width)), max(1, int(b.height)), color=(0, 0, 0, 255))
                    wall.center_x, wall.center_y = b.center_x, b.center_y
                    walls.append(wall)
            tilemap = json.loads(files[SCENE])["tilemap"]
            rect = (0.0, 0.0, tilemap["width"] * tilemap["tilewidth"], tilemap["height"] * tilemap["tileheight"])
            edges = SimpleNamespace(hd2d_world=None, camera_controller=SimpleNamespace(world_rect=lambda: rect))
            controller = SimpleNamespace(solid_sprites=walls, window=edges, all_sprites=markers(entities, sprite))
            controller.move_entity_with_collision = lambda s, dx, dy: move_entity_with_collision(controller, s, dx, dy)
            window = SimpleNamespace(hd2d_world=None, scene_controller=controller,
                                     move_entity_with_collision=controller.move_entity_with_collision)
        behaviour = create_behaviour(name, sprite, window, config=cfg)
        trace = []
        for _ in range(ticks):
            behaviour.update(DT)
            trace.append(row(sprite))
        return trace


def authority(room: SceneRoom, ticks: int) -> list[Row]:
    trace = []
    for _ in range(ticks):
        room.step()
        r = next(r for r in room.snapshot()["movers"] if r[0] == NPC)
        body = room.patrols[NPC].body
        assert r[1:] == [round(body.center_x, 2), round(body.center_y, 2), *room.level(body)]
        trace.append(row(body))
    return trace


def assert_same(single: list[Row], served: list[Row]) -> None:
    for tick, (a, b) in enumerate(zip(single, served, strict=True)):
        assert abs(a[0] - b[0]) <= 1e-6 and abs(a[1] - b[1]) <= 1e-6, f"tick {tick + 1}: x/y {a[:2]} != {b[:2]}"
        assert a[2:] == b[2:], f"tick {tick + 1}: (elevation, floor) {a[2:]} != {b[2:]}"


def visits(trace: list[Row], points: list[tuple[float, float]], radius: float) -> list[int]:
    """The waypoints the trace reaches, in order (each arrival once)."""
    order: list[int] = []
    for x, y, *_ in trace:
        near = [i for i, (px, py) in enumerate(points) if (x - px) ** 2 + (y - py) ** 2 <= (radius + 1e-6) ** 2]
        if near and (not order or order[-1] != near[0]):
            order.append(near[0])
    return order


def longest_stand(trace: list[Row]) -> int:
    best = run = 0
    for a, b in zip(trace, trace[1:]):
        run = run + 1 if a[:2] == b[:2] else 0
        best = max(best, run)
    return best


@pytest.mark.parametrize("case", sorted(HD2D))
def test_hd2d_single_player_and_the_authority_walk_one_patrol_alike(hd2d: dict[str, bytes], case: str) -> None:
    name, at, cfg = HD2D[case]
    files = with_entities(hd2d, keeper(name, at, cfg))
    ticks = 900
    single, served = single_player(files, name, ticks), authority(room_of(files), ticks)
    assert_same(single, served)
    if name == "PatrolPath":
        points = [tuple(map(float, p)) for p in cfg["waypoints"]]
        order = visits(served, points, 4.0)
        cycle = [0, 1] * 3 if cfg.get("mode") == "pingpong" else [0, 1, 2] * 3
        assert order[:len(cycle)] == cycle, order
        assert longest_stand(served) >= round(cfg["wait_time"] * wire.HZ) - 1, "and it waits at each"
    else:
        order = visits(served, [(p["x"], p["y"]) for p in cfg["patrol_points"]], 0.0)
        assert order[:6] == [0, 1, 2, 0, 1, 2], order
    if case == "stairs ping-pong":
        floors = {r[3] for r in served}
        assert {"ground", "crossing/col_stairs_west", "crossing/col_platform_west"} <= floors, floors
        assert max(r[2] for r in served) == 64.0 and min(r[2] for r in served) == 0.0, "up the stairs and down"


@pytest.mark.parametrize("case", sorted(TWO_D))
def test_2d_single_player_and_the_authority_walk_one_patrol_alike(case: str) -> None:
    name, at, cfg = TWO_D[case]
    files = with_entities(coop_files(), keeper(name, at, cfg), *POSTS)
    ticks = 700
    single, served = single_player(files, name, ticks), authority(room_of(files), ticks)
    assert_same(single, served)
    assert len({r[:2] for r in served}) > 50, "it walked"
    if case == "markers":  # (post_a, then a point, then post_b; looping)
        assert visits(served, [(300.0, 160.0), (300.0, 352.0), (128.0, 352.0)], 4.0)[:6] == [0, 1, 2, 0, 1, 2]
    if case == "tag":  # (sorted by x, then y: post_b at x 128 first, then post_a)
        assert visits(served, [(128.0, 352.0), (300.0, 160.0)], 4.0)[:4] == [0, 1, 0, 1]


def test_each_tick_its_row_carries_where_it_is_and_clients_accept_it(hd2d: dict[str, bytes]) -> None:
    """Every tick the snapshot's mover row is its body (x/y to the wire's 0.01 px, elevation, floor), a client's own
    room accepts it (check_state: a floor under it, on the stairs too), and it walks at most speed/HZ a tick."""
    name, at, cfg = HD2D["stairs ping-pong"]
    files = with_entities(hd2d, keeper(name, at, cfg))
    room, client = room_of(files), room_of(files)
    body = room.patrols[NPC].body
    for _ in range(400):
        before = (body.center_x, body.center_y)
        room.step()
        assert ((body.center_x - before[0]) ** 2 + (body.center_y - before[1]) ** 2) ** 0.5 <= 50.0 / wire.HZ + 1e-9
        state = room.snapshot()
        assert state["movers"] == [[NPC, round(body.center_x, 2), round(body.center_y, 2), *room.level(body)]]
        check_state(state, client.identity, client)
    for bad, why in ((["nobody", 1.0, 2.0, 0.0, "ground"], "names a mover this room does not have"),
                     ([NPC, 320.0, 122.0, 0.0, "nowhere"], "a floor this room does not have"),
                     ([NPC, 320.0, 122.0, 64.0, "ground"], "not under it")):
        with pytest.raises(wire.Invalid, match=why):
            check_state({**state, "movers": [bad]}, client.identity, client)
    for bad in ([[NPC, 1.0, 2.0, 0.0]], [[NPC, float("nan"), 2.0, 0.0, None]], [[NPC, 1, 2, 0, None]] * 2, "x"):
        with pytest.raises(wire.Invalid, match="invalid movers"):
            check_state({**state, "movers": bad})
    with pytest.raises(wire.Invalid):  # (a v4 snapshot has it: one without is malformed)
        check_state({k: v for k, v in state.items() if k != "movers"})


def test_a_player_standing_in_its_way_is_walked_through_as_in_single_player(hd2d: dict[str, bytes]) -> None:
    """Single-player's player isn't solid, so a patroller walks on through one in its way; here too: its trace with a
    player standing on its path is the trace without one, and the standing player isn't moved. Two clients, each
    checking the same snapshots against its own room, show it at the same place and predict against it there."""
    name, at, cfg = HD2D["ground loop"]
    files = with_entities(hd2d, keeper(name, at, cfg))
    alone, crowded = room_of(files), room_of(files)
    eid = crowded.join()
    player = crowded.players[eid].body
    player.center_x, player.center_y = 620.0, 122.0  # (on its first leg)
    a, b = room_of(files), room_of(files)
    shown_a, shown_b = Playback(lambda s: check_state(s, a.identity, a)), Playback(lambda s: check_state(s, b.identity, b))
    overlapped = 0
    for tick in range(1, 300):
        alone.step()
        crowded.step()
        assert row(crowded.patrols[NPC].body) == row(alone.patrols[NPC].body), f"tick {tick}"
        assert (player.center_x, player.center_y) == (620.0, 122.0), "a standing player stays where it stands"
        from engine.physics_model import entity_aabb

        npc, me = entity_aabb(crowded.patrols[NPC].body), entity_aabb(player)
        overlapped += abs(npc.x - me.x) < (npc.w + me.w) / 2 and abs(npc.y - me.y) < (npc.h + me.h) / 2
        state = crowded.snapshot()
        shown_a.push(state, tick / wire.HZ)
        shown_b.push(state, tick / wire.HZ)
        shown = shown_a.enemies(tick / wire.HZ)
        assert shown == shown_b.enemies(tick / wire.HZ)
        if tick > 2:  # (two ticks behind the latest: that state's row, as Playback shows peers)
            two_back = next(r for r in shown_a.states if r["tick"] == tick - 2)["movers"][0]
            assert shown[NPC] == tuple(two_back[1:]), "each window shows it where the server had it"
        assert [(x.center_x, x.center_y) for x in a.solids(state) if x.mesh_entity_data.get("id") == NPC] == [
            (x.center_x, x.center_y) for x in b.solids(state) if x.mesh_entity_data.get("id") == NPC] == [
            tuple(state["movers"][0][1:3])]
    assert overlapped > 5, "it walked through the player"


def test_it_blocks_players_here_and_in_the_prediction(hd2d: dict[str, bytes]) -> None:
    """A solid patroller is a solid of the room: a player walking into it stops at its box (the same sweep as for any
    solid), wherever it has walked to; a window's prediction blocks on it where the snapshot puts it."""
    from engine.physics_model import entity_aabb

    name, at, cfg = HD2D["ground loop"]
    files = with_entities(hd2d, keeper(name, at, {**cfg, "wait_time": 30.0}))  # (it waits at its first point)
    room, client = room_of(files), room_of(files)
    for _ in range(80):
        room.step()
    npc = entity_aabb(room.patrols[NPC].body)
    room.step()
    assert entity_aabb(room.patrols[NPC].body) == npc and abs(npc.x - 680.0) <= 4.0, "waiting at its first point"
    eid = room.join()
    me = room.players[eid].body
    me.center_x = 600.0
    me.center_y += npc.y - entity_aabb(me).y  # (its feet on the patroller's line)
    for seq in range(1, 60):
        room.input(eid, wire.input_frame(eid, seq, 1, 0, room.tick + 1))
        room.step()
    mine = entity_aabb(me)
    assert mine.x + mine.w / 2 == pytest.approx(npc.x - npc.w / 2), "stopped at its box"
    state = room.snapshot()
    placed = [b for b in client.solids(state) if b.mesh_entity_data.get("id") == NPC]
    assert [(b.center_x, b.center_y) for b in placed] == [tuple(state["movers"][0][1:3])]
    twin = copy.deepcopy(me)
    twin.center_x -= 20.0
    client.walk(twin, 1, 0, client.solids(state))
    client.walk(twin, 1, 0, client.solids(state))
    assert entity_aabb(twin).x + mine.w / 2 <= npc.x - npc.w / 2 + 1e-6, "the prediction stops there too"


def test_a_late_joiner_sees_it_where_the_tick_puts_it(hd2d: dict[str, bytes]) -> None:
    """Over the server: a window joining late gets, in its first state, the patroller where a fresh room stepped to
    that tick has it (the game clock alone decides it), and both windows get the same row for the same tick."""
    name, at, cfg = HD2D["stairs ping-pong"]
    files = with_entities(hd2d, keeper(name, at, cfg))
    room = room_of(files)
    seen: dict[str, dict[int, Any]] = {"a": {}, "b": {}}

    async def run() -> wire.Message:
        server = Server(room)
        port = await server.start()
        checks = {"check": lambda m: check_state(m, room.identity), "check_input": lambda m, e: None}
        try:
            async with AsyncExitStack() as stack:
                a = await stack.enter_async_context(connect(port, **checks))
                async with asyncio.timeout(10):
                    while (s := await a.receive())["tick"] < 40:
                        seen["a"][s["tick"]] = s["movers"]
                b = await stack.enter_async_context(connect(port, **checks))
                first = b.state
                seen["b"][first["tick"]] = first["movers"]
                async with asyncio.timeout(10):
                    while (s := await a.receive())["tick"] < first["tick"] + 5:
                        seen["a"][s["tick"]] = s["movers"]
                    for _ in range(5):
                        s = await b.receive()
                        seen["b"][s["tick"]] = s["movers"]
                return first
        finally:
            await server.close()

    first = asyncio.run(run())
    assert first["tick"] >= 40
    fresh = room_of(files)
    for _ in range(first["tick"]):
        fresh.step()
    assert first["movers"] == fresh.snapshot()["movers"], "where the tick puts it"
    assert first["movers"][0][1:3] != [320.0, 140.0], "and it had walked"
    shared = set(seen["a"]) & set(seen["b"])
    assert shared and all(seen["a"][t] == seen["b"][t] for t in shared), "both windows: one row per tick"


def test_every_n7_instance_walks_its_own_patroller(hd2d: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    """N7: each instance is a copy of the room; each walks its own patroller (its own body, behaviour and stage)."""
    from mesh_net.world import WORLD_FILE, World

    name, at, cfg = HD2D["ground loop"]
    files = {**with_entities(hd2d, keeper(name, at, cfg)),
             WORLD_FILE: json.dumps({"id": "main", "start_scene": "start", "scenes": {"start": {"path": SCENE}}}).encode()}
    with disposable_project(files, scaffold=False) as root:
        world = World(root)
    monkeypatch.setattr(world, "_cleanup", lambda: None)
    party, hub = world._create("start", 7), world.hub
    a, b = hub.room.patrols[NPC], party.room.patrols[NPC]
    assert a.body is not b.body and a.behaviour is not b.behaviour and hub.room.stage is not party.room.stage
    assert a.behaviour.entity is a.body and b.behaviour.entity is b.body and b.behaviour.window is party.room.stage
    for _ in range(30):
        world.step()
    assert row(a.body) == row(b.body) and row(a.body)[:2] != at, "both walked, alike"


def open_room(*entities: dict[str, Any]) -> dict[str, bytes]:
    """The co-op room with no painted walls (its map's 768 x 512 px rectangle all open), holding ``entities``."""
    files = with_entities(coop_files(), *entities)
    scene = json.loads(files[SCENE])
    del scene["tilemap"]["collision_layer_id"]
    for layer in scene["tilemap"]["tile_layers"]:
        layer["collision"] = False
    return {**files, SCENE: json.dumps(scene).encode()}


def test_2d_room_edges_stop_it_in_single_player_so_a_route_past_them_is_refused() -> None:
    """Single-player's 2D move keeps a mover inside its room (keep_inside): a patroller sent to a waypoint at x 8 stops
    with its hit box at the edge and never arrives. The server doesn't model that edge, so it refuses such a patrol at
    load (rather than walk it to x 8 and on); a route inside the room still runs, alike in both."""
    out = open_room(keeper("PatrolPath", (128.0, 160.0), {"waypoints": [[8, 160], [128, 300]], "speed": 80.0}))
    trace = single_player(out, "PatrolPath", 200)
    assert min(x for x, *_ in trace) > 8.0 + 4.0, "single-player stops it at the room's edge, short of x 8"
    assert len({r[:2] for r in trace[-60:]}) == 1, "and it stands there, never arriving"
    with pytest.raises(Unsupported, match=r"'keeper' walks where the room's edge \(0.0, 0.0, 768.0, 512.0\) could stop"):
        room_of(out)
    inside = open_room(keeper("PatrolPath", (128.0, 160.0), {"waypoints": [[60, 160], [128, 300]], "speed": 80.0}))
    assert_same(single_player(inside, "PatrolPath", 300), authority(room_of(inside), 300))


@pytest.mark.parametrize("case", ["2d wall", "2d two patrollers", "2d collision polygon", "2d far unknown solid",
                                  "hd2d no collider", "solid template", "waypoint is the player", "patrol and wander", "enemy patrol path"])
def test_what_the_authority_cant_reproduce_is_refused_at_load(hd2d: dict[str, bytes], case: str) -> None:
    loop = TWO_D["loop"]
    files, expected = {
        "2d wall": (with_entities(coop_files(), keeper("PatrolPath", (128.0, 160.0), {"waypoints": [[380, 160]]})),
                    "the patrolling solid 'keeper' walks where a painted collision tile could block it"),
        "2d two patrollers": (with_entities(coop_files(), keeper(*loop), {**keeper(*loop), "id": "other", "x": 300.0}),
                              "the patrolling solid 'keeper' walks where 'other' could block it"),
        "2d collision polygon": (with_entities(coop_files(), keeper(*loop, collision_poly=[[-8, -8], [8, -8], [0, 8]])),
                                 "'keeper' has a picture whose size is not known"),
        "2d far unknown solid": (with_entities(coop_files(), keeper(*loop), {
            "id": "statue", "x": 600.0, "y": 400.0, "solid": True, "sprite": "assets/sprites/starter_villager.png",
            "collision_poly": [[-8, -8], [8, -8], [0, 8]]}),
            "the room holds the solid 'statue', whose size is not known .* can't rule out that it blocks the "
            "patrolling solid 'keeper'"),
        "hd2d no collider": (with_entities(hd2d, keeper(*HD2D["ground loop"], components={})),
                             "HD-2D: the patrolling solid 'keeper' needs a sized box or circle collider"),
        "solid template": (with_entities(coop_files(), keeper(*loop)), "the player template '.*' is solid"),
        "waypoint is the player": (with_entities(coop_files(), keeper("PatrolPath", (128.0, 160.0),
                                                                      {"waypoint_tag": "player"})),
                                   "the solid 'keeper' patrols to the player"),
        "patrol and wander": (with_entities(hd2d, keeper(*HD2D["ground loop"], behaviours=["PatrolPath", "Wander"])),
                              "the solid 'keeper' moves by Wander"),
        "enemy patrol path": (with_entities(hd2d, keeper(*HD2D["ground loop"], tag="enemy",
                                                         behaviours=["PatrolPath", "Health"])),
                              "the enemy 'keeper' moves by PatrolPath"),
    }[case]
    if case == "solid template":
        scene = json.loads(files[SCENE])
        next(e for e in scene["entities"] if e.get("prefab_id") == "player" or "player" in e["id"])["solid"] = True
        files = {**files, SCENE: json.dumps(scene).encode()}
    with pytest.raises(Unsupported, match=expected):
        room_of(files)


def test_strip_unsupported_stands_a_refused_patroller_still(hd2d: dict[str, bytes]) -> None:
    files = with_entities(coop_files(), keeper("PatrolPath", (128.0, 160.0), {"waypoints": [[380, 160]]}))
    room = room_of(files, strip=True)
    assert any("the patrolling solid 'keeper' walks where" in line for line in room.stripped)
    body = room.patrols[NPC].body
    for _ in range(40):
        room.step()
    assert (body.center_x, body.center_y) == (128.0, 160.0)


def test_the_server_runs_it_so_nothing_says_it_doesnt(hd2d: dict[str, bytes]) -> None:
    """A run patroller's behaviour is not listed as doing nothing online (the server and the windows print that
    list; mesh_net.audit reports it); a non-solid walker's still is, and the audit loads the room."""
    from mesh_net.audit import audit

    name, at, cfg = HD2D["ground loop"]
    files = with_entities(hd2d, keeper(name, at, cfg), {**keeper(name, at, cfg), "id": "stroller", "solid": False})
    room = room_of(files)
    assert set(room.patrols) == {NPC}
    assert not any(f"'{NPC}'" in line for line in room.ignored), room.ignored
    assert "PatrolPath on 'stroller'" in room.ignored
    assert ignored_lines(json.loads(files[SCENE])) == room.ignored
    with disposable_project(files, scaffold=False) as root:
        report = audit(root)
    assert "**The server loads it.**" in report and f"PatrolPath on '{NPC}'" not in report


def test_the_authority_walks_patrollers_without_graphics(hd2d: dict[str, bytes], tmp_path: Any) -> None:
    """In a fresh process: a room with a patroller loads and it walks, importing neither Arcade, pyglet, the game, its
    physics runtime nor Studio."""
    import subprocess
    import sys

    name, at, cfg = HD2D["stairs ping-pong"]
    project = tmp_path / "proj"
    for rel, data in with_entities(hd2d, keeper(name, at, cfg)).items():
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_bytes(data)
    code = ("import sys; from pathlib import Path; from mesh_net.scene_room import *\n"
            f"files = {{p.relative_to(r).as_posix(): p.read_bytes() for r in [Path({str(project)!r})] for p in r.rglob('*') if p.is_file()}}\n"
            f"with disposable_project(files, scaffold=False) as root: room = SceneRoom(root / {SCENE!r}, root)\n"
            f"body = room.patrols[{NPC!r}].body; start = (body.center_x, body.center_y)\n"
            "for _ in range(40): room.step()\n"
            "assert (body.center_x, body.center_y) != start\n"
            "bad = [k for k in ('arcade', 'pyglet', 'engine.game', 'engine.studio', 'engine.physics_runtime') if k in sys.modules]\n"
            "assert not bad, bad\n"
            "print('ok')")
    done = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
    assert done.stdout.strip().splitlines()[-1] == "ok"


def test_wire_version_4_carries_movers() -> None:
    """Protocol v4 (owner decision D1's rules): the version moved on with the new snapshot key, and a frame of v3 is
    refused as another version, never read as this one."""
    assert wire.VERSION == 4
    with pytest.raises(wire.VersionMismatch, match="protocol version 3: this Mesh speaks version 4 only"):
        wire.fields({"v": 3, "type": "join", "resume": None}, "join", "resume")
    room = room_of(coop_files())
    assert room.snapshot()["movers"] == [] and room.snapshot()["v"] == 4
