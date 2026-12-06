"""Online Step 3 (S3-1): the world server (mesh_net.world, N7) places a player where single-player does, facing the
way single-player turns it: a door's arrival (E18, engine.scene_runtime.spawn.arrive), found in single-player's own
order (resolve_spawn_target), and a new game's start (the world's ``start_spawn``, scene_flow.start_game). The facing
is the avatar's and every snapshot's, and a window turns a new avatar to it. mesh_net.audit says what the server
refuses. Fixtures: the committed Studio-built expedition (tooling/make_expedition.py), edited with Studio's own
operations (engine.project_ops)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any, Callable

import pytest

import engine.optional_arcade as optional_arcade
from engine import project_ops as ops
from engine.behaviours.animator import FACINGS_8
from engine.schema_validation import SchemaValidationError
from mesh_net.audit import audit
from mesh_net.scene_room import FACING_NAMES, Unsupported
from mesh_net.world import WORLD_FILE, arrival, expedition_files
from tests.test_mesh_net_hd2d import DECK_SCENE, crossing, world_files  # noqa: F401  # (crossing: a fixture)
from tests.test_mesh_net_world import HUB, R1, SCENES, Driver, make_world

pytestmark = pytest.mark.integration  # (builds projects in folders, loads rooms from files)

R1_ARRIVAL = f"{R1}_arrival_start_64_160_0_0"  # where the hub's door lands in Layer 1 (spawn_id from_start)
HUB_ARRIVAL = f"{HUB}_arrival_{R1}_704_160_0_0"  # where Layer 1's door lands in the hub
HUB_DOOR = f"{HUB}_door_to_{R1}_704_256_0_0"
DOWN = FACING_NAMES.index("down")  # a new player's facing (PlayerController starts facing down)
# Every facing single-player takes (PlayerController.face: the 8-way ones; the scene schema refuses any other), as
# the server keeps it: an index into FACINGS, a diagonal its nearest cardinal (animator.NEAREST_4); none: as is
FACINGS = {**{f: FACING_NAMES.index(f) for f in FACING_NAMES}, "up_right": 0, "down_right": 0, "up_left": 2,
           "down_left": 2, None: DOWN}


def scene(files: dict[str, bytes], key: str) -> dict[str, Any]:
    return json.loads(files[SCENES[key]])


def edited(key: str, change: Callable[[dict[str, Any]], dict[str, Any]],
           files: dict[str, bytes] | None = None) -> dict[str, bytes]:
    files = files or expedition_files()
    return {**files, SCENES[key]: json.dumps(change(scene(files, key))).encode()}


def with_world(files: dict[str, bytes], **fields: Any) -> dict[str, bytes]:
    doc = json.loads(files[WORLD_FILE])
    doc.update(fields)
    return {**files, WORLD_FILE: json.dumps(doc).encode()}


def faced(scene_doc: dict[str, Any], entity_id: str, facing: str | None) -> dict[str, Any]:
    return scene_doc if facing is None else ops.set_entity_fields(scene_doc, entity_id, facing=facing)


def row(frame_state: dict[str, Any], eid: int) -> list[Any]:
    return next(r for r in frame_state["players"] if r[0] == eid)


def through_hub_door(d: Driver, pid: int) -> None:
    d.ask(pid, "create")  # (Layer 1 is an expedition: a party of one)
    d.through_hub_door(pid)
    assert d.room(pid).key == R1


@pytest.mark.parametrize("facing", list(FACINGS), ids=repr)
def test_a_door_lands_facing_its_arrival_markers_facing(facing: str | None) -> None:
    """A door's arrival marker's ``facing``: the arriving avatar's facing on the server, in the enter frame's state
    and in every snapshot after (both windows read the room's one snapshot); a marker without one leaves a new
    player's facing. The way back into the shared hub, the same."""
    assert set(FACINGS_8) == set(FACINGS) - {None}  # (every one; the scene schema refuses any other)
    with pytest.raises(ops.OpError, match="is not one of"):
        faced(scene(expedition_files(), R1), R1_ARRIVAL, "sideways")
    files = edited(R1, lambda s: faced(s, R1_ARRIVAL, facing))
    files = edited(HUB, lambda s: faced(s, HUB_ARRIVAL, facing), files)
    d = Driver(make_world(files))
    a, _ = d.join()
    b, _ = d.join()
    expected = FACINGS[facing]
    through_hub_door(d, a)
    assert d.at(a) == (64.0, 160.0), "the marker's x/y, as before"
    assert d.player(a).facing == expected
    assert row(d.frames(a, "enter")[-1]["state"], d.m(a).eid)[3] == expected
    d.step()
    assert row(d.frames(a, "room_state")[-1]["state"], d.m(a).eid)[3] == expected
    # back into the hub, where b stands: b's snapshot shows a arriving facing the hub marker's way
    for _ in range(20):  # up from the arrival into Layer 1's door back (just above it)
        d.send(a, 0, 1)
        d.step()
        if d.room(a).key == HUB:
            break
    assert d.room(a).key == HUB and d.at(a) == (704.0, 160.0)
    d.frames(b, "room_state")
    d.step()
    assert d.player(a).facing == expected
    assert row(d.frames(b, "room_state")[-1]["state"], d.m(a).eid)[3] == expected


def blank(scene_doc: dict[str, Any], name: str, at: tuple[float, float], **fields: Any) -> tuple[dict[str, Any], str]:
    scene_doc, eid = ops.place_blank(scene_doc, R1, name, *at)
    return (ops.set_entity_fields(scene_doc, eid, **fields) if fields else scene_doc), eid


def hub_door_to(spawn: str, files: dict[str, bytes]) -> dict[str, bytes]:
    def change(s: dict[str, Any]) -> dict[str, Any]:
        door = ops.find_entity(s, HUB_DOOR)
        door["behaviour_config"]["SceneTransition"]["spawn_id"] = spawn
        return s

    return edited(HUB, change, files)


def arrive(files: dict[str, bytes]) -> tuple[tuple[float, float], int]:
    d = Driver(make_world(files))
    a, _ = d.join()
    through_hub_door(d, a)
    return d.at(a), d.player(a).facing


def test_an_arrival_without_a_marker_is_found_in_single_players_order() -> None:
    """engine.scene_runtime.spawn.resolve_spawn_target's order, which the server runs itself: a spawn_point marker
    (by spawn_id or name), then any object by id, by a TriggerZone's zone_id, by name, then the scene's ``spawns``
    (the entry, else its ``default``); each at its x/y, facing the way it says. A marker named like another object's
    id wins; an id wins over a name."""
    def r1(change: Callable[[dict[str, Any]], dict[str, Any]], spawn: str) -> dict[str, bytes]:
        return hub_door_to(spawn, edited(R1, change))

    def by_id(s: dict[str, Any]) -> dict[str, Any]:
        s, _ = blank(s, "Statue", (128.0, 192.0), facing="right")
        return s

    statue = f"{R1}_statue_128_192_0_0"
    assert arrive(r1(by_id, statue)) == ((128.0, 192.0), 0), "an object, by its id"
    assert arrive(r1(by_id, statue.upper())) == ((128.0, 192.0), 0), "case aside, as single-player"

    def zone(s: dict[str, Any]) -> dict[str, Any]:
        s, eid = blank(s, "Plaza", (160.0, 224.0), facing="up")
        s = ops.add_behaviour(s, eid, "TriggerZone")
        ops.find_entity(s, eid)["behaviour_config"] = {"TriggerZone": {"zone_id": "plaza_zone"}}  # (no Studio field)
        return s

    assert arrive(r1(zone, "plaza_zone")) == ((160.0, 224.0), 1), "a TriggerZone, by its zone_id"

    def named(s: dict[str, Any]) -> dict[str, Any]:
        s, _ = blank(s, "Old Well", (192.0, 192.0), facing="left")
        return s

    assert arrive(r1(named, "old well")) == ((192.0, 192.0), 2), "an object, by its name"

    def marker_first(s: dict[str, Any]) -> dict[str, Any]:
        s, _ = blank(s, "Statue", (128.0, 192.0), facing="right")
        s, _ = blank(s, statue, (224.0, 224.0), tag="spawn_point", facing="up")  # a marker named like its id
        return s

    assert arrive(r1(marker_first, statue)) == ((224.0, 224.0), 1), "the marker first"

    def id_before_name(s: dict[str, Any]) -> dict[str, Any]:
        s, _ = blank(s, "Well", (192.0, 192.0), facing="left")
        s, _ = blank(s, "Bench", (256.0, 192.0), facing="up")
        return ops.set_entity_fields(s, f"{R1}_bench_256_192_0_0", name=f"{R1}_well_192_192_0_0")

    assert arrive(r1(id_before_name, f"{R1}_well_192_192_0_0")) == ((192.0, 192.0), 2), "the id before a name"



def test_a_scenes_spawns_entry_comes_last() -> None:
    """resolve_spawn_target's last step, a scene's ``spawns`` (the entry by key, else ``default``; x or y missing:
    the player's own). This engine's scene schema refuses a ``spawns`` key, so neither runtime loads such a room;
    the server keeps the step as single-player has it."""
    gate, default = {"x": 96.0, "y": 288.0, "facing": "up_left"}, {"y": 320.0}
    spawns = {"entities": [{"id": "gate", "x": 1.0, "y": 2.0}], "spawns": {"gate": gate, "default": default}}
    assert arrival(spawns, "gate") == (1.0, 2.0, {"id": "gate", "x": 1.0, "y": 2.0, "behaviours": [],
                                                   "behaviour_config": {}}), "an object first"
    assert arrival({**spawns, "entities": []}, "gate") == (96.0, 288.0, gate)
    assert arrival({**spawns, "entities": []}, "elsewhere") == (None, 320.0, default)
    assert arrival({"entities": []}, "elsewhere") is None
    with pytest.raises(Unsupported, match="lacks"):
        make_world(hub_door_to("nowhere", expedition_files()))
    files = edited(R1, lambda s: {**s, "spawns": {"default": default}})
    with pytest.raises(SchemaValidationError, match="'spawns' was unexpected"):
        make_world(files)


def test_an_arrival_nothing_answers_is_refused_and_the_audit_says_so(tmp_path: Path) -> None:
    """Where nothing in single-player's order answers (single-player logs it and leaves the player where the room
    has it), the world server refuses the world, as before; the audit names the same door."""
    files = hub_door_to("nowhere", expedition_files())
    message = f"door '{HUB_DOOR}' arrives at 'nowhere', which room '{R1}' lacks"
    with pytest.raises(Unsupported) as refused:
        make_world(files)
    assert refused.value.reasons == [message]
    assert f"- {message}" in audit(project(tmp_path / "missing", files))
    assert "arrives at" not in audit(project(tmp_path / "ok", expedition_files()))


def project(root: Path, files: dict[str, bytes]) -> Path:
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


def test_a_new_player_starts_at_the_worlds_start_spawn_facing_its_way() -> None:
    """single-player starts a game at the world's ``start_spawn`` (scene_flow.start_game), landing and turning as an
    arrival does: so does a new player online, one sent back to the start room (leaving a party's expedition) and
    one whose retained room is gone on resuming. A retained resume keeps where it stood and its facing. Without a
    start spawn, as before: where the room has its player, facing down."""
    d = Driver(make_world())
    a, _ = d.join()
    assert (d.room(a).key, d.at(a), d.player(a).facing) == (HUB, (128.0, 256.0), DOWN)
    files = with_world(edited(HUB, lambda s: faced(s, HUB_ARRIVAL, "left")), start_spawn="from_ancient_ruins_layer_1")
    d = Driver(make_world(files))
    a, token = d.join()
    assert (d.room(a).key, d.at(a), d.player(a).facing) == (HUB, (704.0, 160.0), 2)
    assert row(d.frames(a, "enter")[-1]["state"], d.m(a).eid)[3] == 2
    through_hub_door(d, a)
    d.place(a, 200.0, 256.0, facing=1)
    d.ask(a, "leave")  # out of the party: back to the start room, as a new player
    assert (d.room(a).key, d.at(a), d.player(a).facing) == (HUB, (704.0, 160.0), 2)
    d.place(a, 300.0, 256.0, facing=0)
    d.w.disconnect(a)
    a, token = d.join(token)
    assert (d.at(a), d.player(a).facing) == ((300.0, 256.0), 0), "retained: as it stood"
    through_hub_door(d, a)
    d.w.disconnect(a)
    d.w._destroy(d.room(a))  # its expedition ended meanwhile
    a, _ = d.join(token)
    assert (d.room(a).key, d.at(a), d.player(a).facing) == (HUB, (704.0, 160.0), 2)


def test_a_stale_start_spawn_starts_players_where_the_room_has_them_with_a_warning(tmp_path: Path) -> None:
    """A ``start_spawn`` left from another start room (set with MCP's set_world_start, then Studio's "Set as starting
    room", which changes only ``start_scene``): single-player logs it and starts the player where the room has it
    (engine/scene_runtime/spawn.py:116-118). So does the server; the world loads, and the audit warns, not refuses."""
    stale = json.loads(expedition_files()[WORLD_FILE])
    stale.update(start_scene=R1, start_spawn="from_start")  # (Layer 1's arrival: the start spawn of that start room)
    files = {**expedition_files(), WORLD_FILE: json.dumps(ops.set_start_room(stale, HUB)).encode()}
    d = Driver(make_world(files))
    a, _ = d.join()
    assert (d.room(a).key, d.at(a), d.player(a).facing) == (HUB, (128.0, 256.0), DOWN), "as single-player"
    report = audit(project(tmp_path / "stale", files))
    assert "no world-level refusal." in report
    assert ("World server warning: the world's start spawn 'from_start' is not in room 'start': players start where "
            "the room has its player, as in single-player.") in report


def test_an_hd2d_start_spawn_lands_on_its_floor_and_one_that_cant_stand_starts_where_the_room_has_it(
        crossing: dict[str, bytes], tmp_path: Path) -> None:  # noqa: F811
    """In an HD-2D start room the start spawn lands as E18 lands an arrival (the floor there nearest the spot's
    elevation: the deck room's player stands 2 m up, its ``low`` spot is on the ground) and turns as it says. One
    where nothing stands (``walled``, inside the hut): single-player has no rule for it (it leaves the player inside,
    at floor_near's answer); the server can't run a body there, so it starts players where the room has its player,
    and the audit warns."""
    def deck_world(spawn: str) -> dict[str, bytes]:
        files = world_files(crossing, [])
        deck = json.loads(files[DECK_SCENE])
        files[DECK_SCENE] = json.dumps(ops.set_entity_fields(deck, "low", facing="down_right")).encode()
        return with_world(files, start_scene="deck", start_spawn=spawn)

    def started(world: Any) -> tuple[float, float, float, int]:
        pid, _ = world.connect(None)
        player = world.hub.room.players[world.members[pid].eid]
        return player.body.center_x, player.body.center_y, player.body.mesh_entity_data["elevation"], player.facing

    world = make_world(deck_world("low"))
    assert world.begin == (512.0, 114.0, 0.0, FACING_NAMES.index("right"))
    assert started(world) == (512.0, 114.0, 0.0, 0)
    files = deck_world("walled")
    assert started(make_world(files)) == (707.0, 384.0, 64.0, DOWN), "the deck room's player's place, 2 m up"
    assert ("World server warning: the world's start spawn 'walled' is where a player can't stand in room 'deck': "
            "players start where the room has its player") in audit(project(tmp_path / "walled", files))


needs_window = pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")


def world_window(monkeypatch: pytest.MonkeyPatch, body: Callable[[Any, Any, int], None]) -> None:
    """``body(arena, world, pid)``: a real world window (mesh_net.world_client.WorldArena, as ``python -m
    mesh_net.world_client`` opens it; hidden, never activated, muted; a 2D room, so no GPU lane) holding the frames a
    World sent a new player: its start room at the world's ``start_spawn``, whose marker faces left."""
    import engine.config
    from mesh_net.demo import open_arena
    from mesh_net.world_client import SIZE, WorldArena
    from tooling.hidden_windows import no_activate

    files = with_world(edited(HUB, lambda s: faced(s, HUB_ARRIVAL, "left")), start_spawn="from_ancient_ruins_layer_1")
    world = make_world(files)
    pid, _ = world.connect(None)
    no_activate()
    shown, load = optional_arcade.arcade.Window.__init__, engine.config.load_config
    monkeypatch.setattr(optional_arcade.arcade.Window, "__init__",
                        lambda self, *a, **k: shown(self, *a, **{**k, "visible": False}))
    monkeypatch.setattr(engine.config, "load_config", lambda *a, **k: dataclasses.replace(load(*a, **k), master_volume=0.0))
    with open_arena(files, SIZE, WorldArena) as arena:
        arena.phase = "loading"  # (as its session sets it on the welcome)
        for frame in world.take(pid):
            arena.on_frame(frame, 0.0)
        body(arena, world, pid)


@needs_window
def test_a_window_turns_a_new_avatar_the_way_its_row_faces(monkeypatch: pytest.MonkeyPatch) -> None:
    """The window shows the room the enter named: SceneView (scene_client's and world_client's) spawns each avatar
    from the room's player definition, with its Animator, and turns a new one to its row's facing (an arrival's,
    here the start spawn's: left); from then on the Animator turns it by how it moves, so a later row never turns it
    again."""
    def check(arena: Any, world: Any, pid: int) -> None:
        arena.draw(0.0)
        avatar = arena.avatars[arena.entity]
        animator = next(b for b in avatar.mesh_behaviours_runtime if type(b).__name__ == "SpriteAnimatorBehaviour")
        assert animator._facing == "left"
        own = arena.state["players"][0]
        arena.state = {**arena.state, "players": [[*own[:3], 1, *own[4:]]]}  # (a later row: facing up)
        arena.draw(0.05)
        assert arena.avatars[arena.entity] is avatar and animator._facing == "left", "only a new avatar"

    world_window(monkeypatch, check)


@needs_window
def test_entering_a_room_lets_go_of_the_held_direction_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Single-player's door arrival releases every held key (engine/scene_runtime/spawn.py:131-135), so the arrival's
    facing holds until a key is pressed again. The world window lets go of its held direction keys when the room an
    enter named shows (it sends nothing before): its first input there stands still; a key pressed again walks."""
    def check(arena: Any, world: Any, pid: int) -> None:
        key = arena.arcade.key
        arena.press(key.D, 0)  # (held from walking into the door, while the room loads)
        assert arena.keys == [key.D]
        arena.draw(0.0)
        assert arena.phase == "playing" and arena.keys == [] and arena.outgoing()[0] == (0, 0), "standing"
        arena.prediction.sent(1)  # (as its session says before the input goes)
        arena.press(key.W, 0)
        assert arena.outgoing()[0] == (0, 1), "a key pressed again walks"

    world_window(monkeypatch, check)
