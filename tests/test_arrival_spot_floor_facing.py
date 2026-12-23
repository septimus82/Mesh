"""E18 (reported by a game built on Mesh, Saltwake): a door's arrival spot puts the arriving player on the floor there
and faces it the way the spot says.

- The floor rule (engine.scene_runtime.spawn.arrive with engine.hd2d.world.floor_near, door_level's rule) on the floors
  demo's crossing (tooling/hd2d_floors_demo.py: ground, west stairs, a solid platform 2 m up, a bridge deck over an open
  underpass), its World built the way the game builds it (no window, no GL). A 2D room: elevation untouched.
- Facing, in a real hidden game (tests/_real_game.py) through a door made by ``link_rooms``: a 4-way player, absent
  facing unchanged, and PlayerController, ``mesh_entity_data["facing"]`` and the Animator agreeing frame after
  frame (PlayerController reports its facing every frame: #777). A save made there loads facing the same way.
  tests/test_animator_eight_way_game.py has the 8-way player's arrival; tests/test_arrival_spot_floor_gpu.py walks the
  HD-2D rooms in a real window and loads a save in a fresh one (the gpu lane).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.hd2d.placement import PIXELS_PER_METRE as M
from engine.scene_runtime.spawn import arrive
from tests._real_game import HALL, RealGame, author, new_project, real_game

pytestmark = [
    pytest.mark.integration,  # (generated projects in temporary folders; hidden game windows)
]

REPO = Path(__file__).resolve().parents[1]
needs_window = pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")


# --- the floor rule ---------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def crossing(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The floors demo's crossing room's collision World, built as the game builds it."""
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import build_world

    sys.path.insert(0, str(REPO / "tooling"))
    try:
        import hd2d_floors_demo
    finally:
        sys.path.remove(str(REPO / "tooling"))
    project = hd2d_floors_demo.build(tmp_path_factory.mktemp("crossing") / "proj")
    scene = json.loads((project / "packs/core_regions/scenes/start.json").read_text(encoding="utf-8"))
    settings = scene["settings"]
    hd2d = parse_hd2d(settings["hd2d"], map_size_px=(settings["world_width"], settings["world_height"]), lenient=True)
    world, _models, _aside = build_world(hd2d, scene["entities"], lambda rel: project / rel)
    assert world is not None
    return world


# name: (feet x m, feet y m, the spot's saved elevation px, where the player stands m)
FLOORS = {
    # E18: a terrace (the solid platform 2 m up) whose arrival spot Studio saved at 0: the platform, the only floor there
    "terrace spot saved at 0": (11.0, 12.0, 0.0, 2.0),
    "terrace spot saved on it": (11.0, 12.0, 64.0, 2.0),
    "half way up the stairs, saved at 0": (10.0, 6.5, 0.0, 1.0),
    "at the stairs' foot": (10.0, 4.0, 0.0, 0.0),
    # under the open bridge deck, where the ground and the deck both stand: the one nearest what the spot saved
    "deck spot saved at 0: the ground under it": (16.0, 12.0, 0.0, 0.0),
    "deck spot saved on the deck": (16.0, 12.0, 64.0, 2.0),
    "deck spot saved nearer the deck": (16.0, 12.0, 40.0, 2.0),
    "deck spot saved midway: the lower": (16.0, 12.0, 32.0, 0.0),
    # inside the hut on the east platform nothing stands: the spot's saved elevation, as door_level has it
    "nothing stands there: its saved elevation": (22.0, 14.0, 16.0, 0.5),
}


def _player(x: float, y: float, elevation: float) -> SimpleNamespace:
    # (no collider: its feet box is its picture, centred where it is)
    return SimpleNamespace(center_x=x, center_y=y, width=32.0, height=48.0, mesh_behaviours_runtime=[],
                           mesh_entity_data={"id": "hero", "tag": "player", "elevation": elevation})


@pytest.mark.parametrize("case", list(FLOORS))
def test_an_arrival_stands_on_the_floor_nearest_its_spots_elevation(crossing: Any, case: str) -> None:
    x, y, saved, expected = FLOORS[case]
    hero = _player(x * M, y * M, 0.0 if expected else 64.0)  # (the room's saved player stood elsewhere, on another floor)
    arrive(SimpleNamespace(window=SimpleNamespace(hd2d_world=crossing)), hero, {"elevation": saved} if saved else {})
    assert hero.mesh_entity_data["elevation"] == expected * M, case


def test_a_2d_room_leaves_the_arriving_players_elevation_alone() -> None:
    hero = _player(100.0, 100.0, 96.0)
    arrive(SimpleNamespace(window=SimpleNamespace(hd2d_world=None)), hero, {"elevation": 0.0})
    assert hero.mesh_entity_data == {"id": "hero", "tag": "player", "elevation": 96.0}


# --- facing, in the game --------------------------------------------------------------------------------------------

def _rooms(project: Any) -> tuple[str, str]:
    start = project.start_key()
    return start, next(key for key, name, _path in project.rooms() if name == HALL)


def _linked(root: Path) -> Any:
    """A new project (Start and Hall, its player the template's 4-way one) linked by link_rooms, as Studio links
    rooms."""
    project = new_project(root)
    start, hall = _rooms(project)
    author(project, start, [{"op": "link_rooms", "key_a": start, "at_a": [320.0, 224.0], "key_b": hall,
                             "at_b": [320.0, 224.0]}])
    return project


def _spot(project: Any, room: str) -> dict[str, Any]:
    return next(e for e in project.scene(room)["entities"] if e.get("tag") == "spawn_point")


def _arrive(game: RealGame, facing: str | None) -> Any:
    """Through the Hall's door into Start, whose arrival spot faces ``facing`` (None: as authored). The player there."""
    start, hall = _rooms(game.project)
    if facing is not None:
        author(game.project, start, [{"op": "set_entity_fields", "entity_id": _spot(game.project, start)["id"],
                                      "fields": {"facing": facing}}])
    game.enter(hall)
    door = next(s for s in game.sc.all_sprites if getattr(s, "mesh_tag", "") == "door")
    hero = game.player()
    hero.center_x, hero.center_y = door.center_x, door.center_y
    for _ in range(120):
        game.frames(1)
        if str(game.sc.current_scene_path).replace("\\", "/").endswith(game.path(start).replace("\\", "/")):
            break
    else:
        raise AssertionError("the Hall's door didn't lead to Start")
    hero = game.player()
    spot = _spot(game.project, start)
    assert (hero.center_x, hero.center_y) == (spot["x"], spot["y"]), "at the arrival spot"
    return hero


def _facings(hero: Any, frames: int, game: RealGame) -> list[tuple[str, str, str]]:
    """(PlayerController's facing, mesh_entity_data["facing"], the Animator's facing) on each of ``frames`` frames."""
    controller = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "PlayerController")
    animator = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "SpriteAnimatorBehaviour")
    seen = []
    for _ in range(frames):
        game.frames(1)
        seen.append((controller._facing, hero.mesh_entity_data.get("facing"), animator._facing))
    return seen


@pytest.fixture(scope="module")
def four_way(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RealGame]:
    base = tmp_path_factory.mktemp("arrival4")
    project = _linked(base / "game")
    launch = base / "elsewhere"
    launch.mkdir()
    with real_game(project, launch) as started:
        yield started


@needs_window
def test_an_arrival_without_a_facing_changes_nothing(four_way: RealGame) -> None:
    game = four_way.resume()
    hero = _arrive(game, None)
    assert "facing" not in _spot(game.project, game.project.start_key())
    assert "elevation" not in hero.mesh_entity_data, "a 2D room: x and y only"
    assert _facings(hero, 10, game) == [("down", "down", "down")] * 10, "the player's own default"


@needs_window
@pytest.mark.parametrize(("facing", "shown"), [("left", "left"), ("up", "up"), ("up_left", "left")])
def test_a_4_way_player_faces_its_arrival_spots_facing(four_way: RealGame, facing: str, shown: str) -> None:
    """A diagonal on a 4-way player: its nearest cardinal by the Animator's NEAREST_4 (up_left: left)."""
    game = four_way.resume()
    hero = _arrive(game, facing)
    assert "elevation" not in hero.mesh_entity_data, "a 2D room: x and y only"
    assert _facings(hero, 10, game) == [(shown, shown, shown)] * 10


def _load(game: RealGame, slot: str) -> Any:
    """Continue from ``slot``: the production load and the queued room change a frame later. The player then."""
    from engine.scene_lifecycle_controller import handle_pending_scene_load

    assert game.window.save_manager.load_game(slot), "the load was refused"
    handle_pending_scene_load(game.sc)
    game.frames(2)
    return game.player()


def _slot(game: RealGame, slot: str) -> Path:
    return Path(game.window.save_manager.save_dir) / f"{slot}.json"


@needs_window
def test_a_save_made_after_arriving_loads_facing_the_same_way(four_way: RealGame) -> None:
    """The production save and Continue (the room rebuilt from the save: a new player object and PlayerController).
    The player's facing is kept in the save's meta, never on a saved object (an older engine refuses an object with a
    field its schema lacks, and drops meta keys it doesn't know); the arrival spot's facing comes from the room."""
    game = four_way.resume()
    hero = _arrive(game, "right")
    hero.center_x += 20.0  # (somewhere else than the spot: a load must not put it back there)
    game.frames(1)
    at = (hero.center_x, hero.center_y)
    assert _facings(hero, 2, game)[-1] == ("right", "right", "right")
    assert game.window.get_next_spawn_point() is None, "the arrival was consumed"
    assert game.window.save_manager.save_game("e18_facing")
    saved = json.loads(_slot(game, "e18_facing").read_text(encoding="utf-8"))
    assert saved["meta"]["player_facing"] == "right"
    assert [e.get("id") for e in saved["entities"] if "facing" in e] == [], "no saved object carries a facing"
    start = game.project.start_key()
    author(game.project, start, [{"op": "set_entity_fields", "entity_id": _spot(game.project, start)["id"],
                                  "fields": {"facing": "up"}}])  # (the room changes after the save)
    loaded = _load(game, "e18_facing")
    assert loaded is not hero, "rebuilt from the save"
    assert (loaded.center_x, loaded.center_y) == at, "where it was saved: no arrival applied again"
    assert game.window.get_next_spawn_point() is None
    assert _facings(loaded, 10, game) == [("right", "right", "right")] * 10
    spot = next(s for s in game.sc.all_sprites if getattr(s, "mesh_tag", "") == "spawn_point")
    assert spot.mesh_entity_data.get("facing") == "up", "the arrival spot's facing is the room's, as it is now"


@needs_window
def test_a_save_without_a_recorded_facing_loads_as_before(four_way: RealGame) -> None:
    """A save made before E18 has no ``meta.player_facing``: the player starts facing its default. One whose value
    is not one of the eight facings is ignored the same way."""
    game = four_way.resume()
    _arrive(game, "left")
    assert game.window.save_manager.save_game("e18_old")
    path = _slot(game, "e18_old")
    for value in (None, "sideways"):
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["meta"].pop("player_facing", None)
        if value is not None:
            saved["meta"]["player_facing"] = value
        path.write_text(json.dumps(saved), encoding="utf-8")
        loaded = _load(game, "e18_old")
        assert _facings(loaded, 5, game) == [("down", "down", "down")] * 5, value


@needs_window
def test_a_later_arrival_without_a_facing_never_takes_the_last_saves_facing(four_way: RealGame) -> None:
    """A Continue turns the player to its save's facing once: the next room load (a door, to a spot with no facing)
    gives the player its own default again, not the save's (the loader forgets it on every load)."""
    game = four_way.resume()
    start = game.project.start_key()
    author(game.project, start, [{"op": "set_entity_fields", "entity_id": _spot(game.project, start)["id"],
                                  "fields": {"facing": None}}])  # (no facing on the spot)
    assert "facing" not in _spot(game.project, start)
    _arrive(game, None)
    game.key("D", 3)
    assert game.player().mesh_entity_data["facing"] == "right"
    assert game.window.save_manager.save_game("e18_stale")
    assert _facings(_load(game, "e18_stale"), 3, game)[-1] == ("right", "right", "right"), "the save's facing"
    hero = _arrive(game, None)
    assert _facings(hero, 5, game) == [("down", "down", "down")] * 5, "the player's own default, not the save's"


@needs_window
def test_a_scene_snapshot_never_takes_the_players_live_facing(four_way: RealGame) -> None:
    """The editor's and console's scene save write this snapshot into the room file: the player's facing of the moment
    (PlayerController writes it every frame) must never reach it; an arrival spot's authored facing does."""
    game = four_way.resume()
    hero = _arrive(game, "left")
    game.key("D", 3)  # (turned by walking, too)
    assert hero.mesh_entity_data["facing"] == "right"
    snapshot = game.window.build_scene_snapshot()
    player = next(e for e in snapshot["entities"] if e.get("id") == hero.mesh_entity_data["id"])
    assert "facing" not in player
    spot = next(e for e in snapshot["entities"] if e.get("tag") == "spawn_point")
    assert spot["facing"] == "left"


def test_a_player_without_a_room_entry_never_copies_its_live_facing_into_a_snapshot() -> None:
    from engine.scene_runtime.persistence import _merge_authored_entity_fields

    player: dict[str, Any] = {}
    _merge_authored_entity_fields(player, {"id": "hero", "tag": "player", "x": 1.0, "facing": "left"})
    spot: dict[str, Any] = {}
    _merge_authored_entity_fields(spot, {"id": "spot", "tag": "spawn_point", "x": 1.0, "facing": "left"})
    assert "facing" not in player and spot["facing"] == "left"


def test_a_spawns_entry_turns_a_player_without_a_player_controller_as_before() -> None:
    """The ``spawns`` path wrote ``mesh_entity_data["facing"]`` directly before E18; a player with no
    PlayerController still gets that."""
    hero = _player(10.0, 10.0, 0.0)
    arrive(SimpleNamespace(window=SimpleNamespace(hd2d_world=None)), hero, {"x": 10, "y": 10, "facing": "north"})
    assert hero.mesh_entity_data["facing"] == "north"


def test_face_sets_the_controllers_facing_its_data_and_the_animator() -> None:
    from engine.behaviours.player_controller import PlayerController

    told: list[tuple[str, str]] = []
    animator = SimpleNamespace(set_facing=lambda f: told.append(("set", f)),
                               report_facing=lambda f: told.append(("report", f)))
    hero = SimpleNamespace(mesh_entity_data={"facing": "down"}, mesh_behaviours_runtime=[])
    controller = PlayerController(hero, SimpleNamespace())
    hero.mesh_behaviours_runtime = [controller, animator]
    assert controller.face("up_right") and controller._facing == "right"
    assert hero.mesh_entity_data["facing"] == "right"
    assert told == [("set", "up_right"), ("report", "right")]
    assert not controller.face("north") and controller._facing == "right", "anything else changes nothing"
