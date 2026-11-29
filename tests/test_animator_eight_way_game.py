"""An 8-way player's scripted facing in a real hidden game (tests/_real_game.py; PR #777).

PlayerController reports its last walked 4-way facing to the Animator every frame, standing still too. A scripted
``set_facing("up_right")`` used to last one frame when that stale facing was "down" or "left" (one the diagonal doesn't
contain). Now it stands until the player walks; walking the stale way still turns the character.

E18: a door's arrival spot facing a diagonal shows the diagonal; PlayerController aims by its nearest cardinal.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

import engine.optional_arcade as optional_arcade
from tests._real_game import RealGame, author, new_project, real_game

pytestmark = [
    pytest.mark.integration,  # (a generated project in a temporary folder; one hidden game window)
    pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)"),
]

FIELD = "Field"
FACINGS = ("right", "up_right", "up", "up_left", "left", "down_left", "down", "down_right")
CLIPS = {f"{kind}_{f}": ["assets/sprites/starter_sign.png"] for kind in ("idle", "walk") for f in FACINGS}
AT = (320.0, 240.0)


@pytest.fixture(scope="module")
def running(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RealGame]:
    base = tmp_path_factory.mktemp("animator8")
    project = new_project(base / "game")
    params = {"animations": CLIPS, "directional_mode": "8-way", "enable_auto_state": True, "idle_clip": "idle_down",
              "walk_clip": "walk_down", "speed_threshold": 5.0, "animation_state": "idle_down"}
    field = project.add_room(FIELD)
    author(project, field, [  # (the new project's player already has an Animator)
        {"op": "set_behaviour_param", "entity_id": "Player", "behaviour": "Animator", "param": k, "value": v}
        for k, v in params.items()])
    # (doors well away from AT: the Field's leads to Start, whose arrival spot E18's test turns)
    author(project, field, [{"op": "link_rooms", "key_a": project.start_key(), "at_a": [480.0, 352.0],
                             "key_b": field, "at_b": [560.0, 400.0]}])
    launch = base / "elsewhere"
    launch.mkdir()
    with real_game(project, launch) as started:
        yield started


@pytest.fixture()
def game(running: RealGame) -> RealGame:
    return running.resume()


@pytest.mark.parametrize(("key", "stale"), [("S", "down"), ("A", "left")])
def test_a_scripted_diagonal_outlasts_the_player_controllers_stale_facing(game: RealGame, key: str, stale: str) -> None:
    game.enter(game.room(FIELD))
    hero = game.player()
    animator = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "SpriteAnimatorBehaviour")
    hero.center_x, hero.center_y = AT
    game.key(key, 4)  # walk, then stand: PlayerController's facing stays this way
    game.frames(5)
    assert hero.mesh_entity_data["facing"] == stale
    animator.set_facing("up_right")
    shown = []
    for _ in range(20):
        game.frames(1)
        shown.append(animator.current_state)
    assert shown == ["idle_up_right"] * 20, "the scripted facing stands, frame after frame"
    game.key("S", 6)  # walking the way PlayerController still says (for S) turns the character all the same
    assert animator.current_state == "idle_down"


@pytest.mark.parametrize(("facing", "cardinal"), [("up_left", "left"), ("down_right", "right"), ("up", "up")])
def test_an_arrival_spots_diagonal_shows_and_the_controller_aims_by_its_cardinal(game: RealGame, facing: str,
                                                                                cardinal: str) -> None:
    """E18: through the Field's door into Start, whose arrival spot faces ``facing``. The Animator shows it; PlayerController
    (what interaction and attacks aim by, ``mesh_entity_data["facing"]``) takes its NEAREST_4 cardinal, which the
    diagonal contains, so its report every frame never turns the character back (#777)."""
    start, project = game.project.start_key(), game.project
    spot = next(e for e in project.scene(start)["entities"] if e.get("tag") == "spawn_point")
    author(project, start, [{"op": "set_entity_fields", "entity_id": spot["id"], "fields": {"facing": facing}}])
    game.enter(game.room(FIELD))
    door = next(s for s in game.sc.all_sprites if getattr(s, "mesh_tag", "") == "door")
    game.player().center_x, game.player().center_y = door.center_x, door.center_y
    target = game.path(start).replace("\\", "/")
    for _ in range(120):
        game.frames(1)
        if str(game.sc.current_scene_path).replace("\\", "/").endswith(target):
            break
    hero = game.player()
    assert (hero.center_x, hero.center_y) == (spot["x"], spot["y"]), "arrived at Start's arrival spot"
    controller = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "PlayerController")
    animator = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "SpriteAnimatorBehaviour")
    seen = []
    for _ in range(20):
        game.frames(1)
        seen.append((controller._facing, hero.mesh_entity_data.get("facing"), animator._facing, animator.current_state))
    assert seen == [(cardinal, cardinal, facing, f"idle_{facing}")] * 20
