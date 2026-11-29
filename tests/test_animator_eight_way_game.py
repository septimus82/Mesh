"""An 8-way player's scripted facing in a real hidden game (tests/_real_game.py; PR #777).

PlayerController reports its last walked 4-way facing to the Animator every frame, standing still too. A scripted
``set_facing("up_right")`` used to last one frame when that stale facing was "down" or "left" (one the diagonal doesn't
contain). Now it stands until the player walks; walking the stale way still turns the character.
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
    author(project, project.add_room(FIELD), [  # (the new project's player already has an Animator)
        {"op": "set_behaviour_param", "entity_id": "Player", "behaviour": "Animator", "param": k, "value": v}
        for k, v in params.items()])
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
