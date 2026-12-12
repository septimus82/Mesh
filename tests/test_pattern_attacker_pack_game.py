"""PatternAttacker ``pack`` in a real hidden GameWindow: the player's AutoAttack hurts one member of pack "north", and
its packmate, 2.3 m away and outside its own aggro_range, engages the player too (Health's combat_hit, delivered to
the behaviours' on_event by the scene controller). Without a pack the same hit engages no one.

One generated project (blank template, the shared player given Health and AutoAttack), authored as Studio authors it
(tests/_real_game.py), a room per case.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests._real_game import RealGame, author, batch, new_project, place, real_game

pytestmark = [pytest.mark.integration,  # (a generated project in a temporary folder; one hidden game window)
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

ROOMS: dict[str, str] = {}
PACK, ALONE, ONESHOT = "Pack", "Alone", "Oneshot"


def _enemy(name: str, x: float, pack: str, hp: float = 1000.0) -> list[dict[str, Any]]:
    # aggro_range 8 px: the player, 30 px off, never comes that near; only being hurt (or the pack) engages them
    config: dict[str, Any] = {"aggro_range": 8.0, "leash_range": 400.0, "speed": 0.0}
    if pack:
        config["pack"] = pack
    return place(name, x, 120, ("Health", {"max_hp": hp, "hp": hp}), ("PatternAttacker", config), tag="enemy")


@pytest.fixture(scope="module")
def running(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RealGame]:
    base = tmp_path_factory.mktemp("pack")
    project = new_project(base / "game")
    rooms = {name: project.add_room(name) for name in (PACK, ALONE, ONESHOT)}
    project.save()
    (shared,) = project.shared_players(rooms[PACK])
    param = {"op": "set_behaviour_param", "entity_id": shared}
    author(project, rooms[PACK], [{"op": "add_behaviour", "entity_id": shared, "behaviour": "Health"},
                                  {**param, "behaviour": "Health", "param": "max_hp", "value": 100.0},
                                  {**param, "behaviour": "Health", "param": "hp", "value": 100.0},
                                  {"op": "add_behaviour", "entity_id": shared, "behaviour": "AutoAttack"}])
    author(project, rooms[PACK], batch(_enemy("Struck", 200, "north"), _enemy("Partner", 274, "north")))
    author(project, rooms[ALONE], batch(_enemy("Struck", 200, ""), _enemy("Partner", 274, "")))
    author(project, rooms[ONESHOT], batch(_enemy("Struck", 200, "north", hp=5.0), _enemy("Partner", 274, "north")))
    launch = base / "elsewhere"
    launch.mkdir()
    ROOMS.update(rooms)
    with real_game(project, launch) as started:
        yield started


def _strike(game: RealGame, room: str) -> tuple[Any, Any]:
    """Enter ``room``, stand 30 px west of Struck facing it, engage it (Space) and let a few swings land."""
    g = game.resume()
    g.window.game_over = g.window.paused = g.window.game_over_screen.visible = False
    g.enter(ROOMS[room])
    hero = g.player()
    hero.center_x, hero.center_y = 170, 120
    next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "PlayerController").face("right")
    g.frames(1)
    struck, partner = g.behaviour("Struck", "PatternAttacker"), g.behaviour("Partner", "PatternAttacker")
    assert struck.target is None and partner.target is None
    g.key("SPACE")
    g.frames(2 * 60)
    assert [h["target"] for h in g.events("auto_attack_hit")][:1] == ["Struck"]
    return struck, partner


def test_hurting_one_member_engages_its_packmate(running: RealGame) -> None:
    struck, partner = _strike(running, PACK)
    assert struck.pack == partner.pack == "north"
    hero = running.player()
    assert struck.target is hero and partner.target is hero
    assert [e["attacker"] for e in running.events("enemy_engaged")] == ["Struck", "Partner"]
    running.key("SPACE")  # (cancel)


def test_without_a_pack_the_hit_engages_no_one(running: RealGame) -> None:
    struck, partner = _strike(running, ALONE)
    assert struck.provoked and struck.target is None and partner.target is None
    assert not running.events("enemy_engaged")
    running.key("SPACE")


def test_a_killing_blow_on_one_member_engages_its_packmate(running: RealGame) -> None:
    """Struck (5 HP) falls to the first swing and leaves the room before events are delivered; Partner takes up the
    combat_death naming it."""
    _struck, partner = _strike(running, ONESHOT)
    assert running.named("Struck") is None and running.events("auto_attack_hit")[0]["defeated"]
    assert partner.target is running.player()
    assert [e["attacker"] for e in running.events("enemy_engaged")] == ["Partner"]
