"""A room's character size (``settings.hd2d.body_scale``) through the real pipelines: the talk reach at 1.65 is 118.8 px
in single-player (the prompt's choice, E, R: engine.interaction) and in the net authority (use and take) and its client,
and every one of them refuses at 120 and accepts at 118; the authority and single-player build the same World;
the authority refuses a room whose size single-player plays as 1.

The floors demo's project (tooling/hd2d_floors_demo.py build) with ``body_scale`` 1.65, its open ground south of the
crossing. Headless."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import MagicMock

import pytest

from engine.hd2d.world import World
from engine.interaction import cycle_interaction, perform_interaction, resolve_interaction_candidate
from mesh_net.scene_client import SceneView
from mesh_net.scene_room import SceneRoom, Unsupported, disposable_project, hd2d_world
from tests.test_hd2d_net_parity import SCENE, single_player_world, sprite
from tests.test_hd2d_same_level import ENEMY, LEVER, OPEN_AT, TARGETS, Lever, Thing, authority

pytestmark = pytest.mark.integration  # (builds a project in a folder, loads its room from files)

REPO = Path(__file__).resolve().parents[1]
BIG = 1.65


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    sys.path.insert(0, str(REPO / "tooling"))
    try:
        import hd2d_floors_demo
    finally:
        sys.path.remove(str(REPO / "tooling"))
    built = hd2d_floors_demo.build(tmp_path_factory.mktemp("bodyscale") / "proj")
    files = {p.relative_to(built).as_posix(): p.read_bytes() for p in built.rglob("*") if p.is_file()}
    scene = json.loads(files[SCENE])
    scene["settings"]["hd2d"]["body_scale"] = BIG
    scene["entities"] += json.loads(json.dumps(TARGETS))
    with disposable_project({**files, SCENE: json.dumps(scene).encode()}, scaffold=False) as root:
        yield root


@pytest.fixture(scope="module")
def room(project: Path) -> SceneRoom:
    room = SceneRoom(project / SCENE, project)
    assert room.world is not None and set(room.levers) == {LEVER} and set(room.enemies) == {ENEMY}
    return room


@pytest.fixture(scope="module")
def world(project: Path, room: SceneRoom) -> World:
    world = single_player_world(project)[0]
    assert world.scale == BIG
    return world


def test_single_player_and_the_authority_build_the_same_world_of_the_same_size(room: SceneRoom, world: World) -> None:
    assert room.world is not None and room.world.scale == BIG
    assert world.collision_digest() == room.digest, "one World: the digest holds the size's metres"
    assert (world.step, world.body, world.deep) == (room.world.step, room.world.body, room.world.deep)
    assert room.use_reach() == pytest.approx(118.8)


def single_player_uses(world: World, actor_at: tuple[float, float], gap: float) -> bool:
    """Whether the game's own interaction, through ``window.hd2d_world``, uses a lever ``gap`` px east of the player."""
    hero: Any = sprite(*actor_at, (32.0, 48.0), {"id": "hero", "elevation": 0.0, "facing": "right",
                                                    "components": {"collider": {"kind": "box", "auto": True}}})
    hero.mesh_tag = hero.mesh_name = "player"
    hero.angle = hero.change_x = hero.change_y = 0.0
    lever = Thing(**vars(sprite(actor_at[0] + gap, actor_at[1], (0.0, 0.0), {"id": "lever", "elevation": 0.0})))
    lever.mesh_tag, lever.mesh_name, lever.visible = "", "lever", True
    lever.mesh_behaviours_runtime = [Lever()]
    window = MagicMock()
    window.hd2d_world, window.game_state_controller, window.all_sprites = world, None, [hero, lever]
    asked = resolve_interaction_candidate(window, actor=hero)  # (what the prompt shows)
    cycled = cycle_interaction(window, actor=hero)  # (R)
    performed = perform_interaction(window, actor=hero)  # (E)
    assert (asked is not None) == (cycled is not None) == performed == lever.mesh_behaviours_runtime[0].used
    return performed


@pytest.mark.parametrize(("gap", "reached"), [(118.0, True), (118.8, True), (120.0, False), (72.0, True)])
def test_the_prompt_e_and_r_reach_118_8_px_at_size_1_65(world: World, gap: float, reached: bool) -> None:
    assert single_player_uses(world, OPEN_AT, gap) is reached


def test_at_size_one_the_reach_is_72_px_as_before(project: Path, world: World) -> None:
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import build_world
    from mesh_net.scene_room import contained

    scene = json.loads((project / SCENE).read_text(encoding="utf-8"))
    del scene["settings"]["hd2d"]["body_scale"]
    base = build_world(parse_hd2d(scene["settings"]["hd2d"]), scene["entities"], contained(project))[0]
    assert isinstance(base, World) and base.scale == 1.0
    assert single_player_uses(base, OPEN_AT, 72.0) and not single_player_uses(base, OPEN_AT, 74.0)
    assert single_player_uses(world, OPEN_AT, 74.0), "and at 1.65 the same gap is in reach"


@pytest.mark.parametrize(("gap", "reached"), [(118.0, True), (120.0, False)])
def test_the_authority_uses_and_takes_within_118_8_px_not_beyond(room: SceneRoom, gap: float, reached: bool) -> None:
    ax, ay = OPEN_AT
    actor, target = (ax, ay, 0.0), (ax + gap, ay, 0.0)
    assert authority(room, actor, target, "use") is reached
    assert authority(room, actor, target, "take") is reached


def test_an_objects_own_reach_stays_the_authors_number_in_the_authority(room: SceneRoom) -> None:
    ax, ay = OPEN_AT
    lever, cfg = room.levers[LEVER][0], room.levers[LEVER][1]
    assert cfg.get("event_id") == "open"
    try:
        lever["interact_radius"] = 50.0  # (the author's: 50 px, whatever the room's size)
        assert authority(room, (ax, ay, 0.0), (ax + 40.0, ay, 0.0), "use") is True
        assert authority(room, (ax, ay, 0.0), (ax + 60.0, ay, 0.0), "use") is False
        lever["interact_radius"] = 300.0  # (more than the room's reach: capped at it, as before)
        assert authority(room, (ax, ay, 0.0), (ax + 118.0, ay, 0.0), "use") is True
        assert authority(room, (ax, ay, 0.0), (ax + 120.0, ay, 0.0), "use") is False
    finally:
        lever.pop("interact_radius", None)


def test_the_client_asks_the_same_reach_for_a_drop(room: SceneRoom) -> None:
    state = {"enemies": [["bandit", 3.0, 0, 500.0, 300.0, 0.0, None]], "drops": ["bandit"]}
    asks: Any = SimpleNamespace(room=room, drops_at=SceneView.drops_at)
    assert SceneView.near_drop(asks, 500.0 - 118.0, 300.0, state) is True
    assert SceneView.near_drop(asks, 500.0 - 120.0, 300.0, state) is False


def test_the_authority_refuses_a_room_whose_size_single_player_plays_as_one(project: Path) -> None:
    scene = json.loads((project / SCENE).read_text(encoding="utf-8"))
    scene["settings"]["hd2d"]["body_scale"] = 9
    with pytest.raises(Unsupported, match="body_scale"):
        hd2d_world(scene, project)
    scene["settings"]["hd2d"]["body_scale"] = BIG
    assert hd2d_world(scene, project) is not None


def test_the_debugger_explains_the_same_reach(world: World) -> None:
    from engine import runtime_diagnose

    hero: Any = sprite(*OPEN_AT, (32.0, 48.0), {"id": "hero", "elevation": 0.0, "facing": "right",
                                                   "components": {"collider": {"kind": "box", "auto": True}}})
    hero.mesh_tag = hero.mesh_name = "player"
    lever = Thing(**vars(sprite(OPEN_AT[0] + 100.0, OPEN_AT[1], (0.0, 0.0), {"id": "lever", "elevation": 0.0})))
    lever.mesh_tag, lever.mesh_name, lever.visible, lever.mesh_behaviours_runtime = "", "lever", True, [Lever()]
    window = MagicMock()
    window.hd2d_world, window.game_state_controller, window.all_sprites = world, None, [hero, lever]
    first = runtime_diagnose._reach_and_selection(window, lever, hero)[0]
    assert first["detail"]["radius"] == pytest.approx(118.8, abs=0.1) and first["ok"] is True, first


def test_the_servers_floor_check_allows_a_step_of_the_rooms_size(room: SceneRoom) -> None:
    from mesh_net.scene_room import Body, floor_under

    ax, ay = OPEN_AT
    body = Body(ax, ay, 32.0, 32.0, {"id": "p"})
    for elevation_m, expected in ((0.57, True), (0.585, False)):  # a step at 1.65 is 0.5775 m (at 1: 0.35)
        assert floor_under(room, body, "ground", elevation_m * 32.0) is expected, elevation_m


def test_the_servers_loot_take_reaches_the_rooms_distance(room: SceneRoom) -> None:
    from mesh_net.persistence import Progress

    for gap, taken in ((100.0, True), (125.0, False)):  # 118.8 px at 1.65 (72 at 1)
        notices: list[str] = []
        enemy = SimpleNamespace(body=SimpleNamespace(center_x=gap, center_y=0.0))
        inst = SimpleNamespace(id="i", room=SimpleNamespace(
            world=room.world, enemies={"e": enemy}, players={1: SimpleNamespace(body=SimpleNamespace(center_x=0.0, center_y=0.0))}))
        progress: Any = SimpleNamespace(
            characters={7: SimpleNamespace(id="c")}, loot={"i": {("e", "c"): [("coin", 1)]}}, run="r",
            store=SimpleNamespace(claim=lambda *a: SimpleNamespace(id="c")))
        world: Any = SimpleNamespace(instances={"x": inst}, _notice=lambda m, what: notices.append(what))
        Progress._take(progress, world, SimpleNamespace(instance="x", eid=1, pid=7))
        assert (notices == ["picked_up"]) is taken, gap
