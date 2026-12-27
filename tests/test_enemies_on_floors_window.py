"""An enemy on HD-2D floors in a real hidden GameWindow (the game's own loading, update, combat and saving): it comes down
the stone crossing's stairs to the player and the two hit each other (TD6: it stood 2 m up in the air over the grass, and
neither could), and one an old save left hanging is on the ground after loading. The World is the crossing's, given to
the window as engine.hd2d.runtime would. Every mover's cases: tests/test_movers_hd2d.py. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real hidden window is opt-in (set MESH_GL_SMOKE=1)")]

CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Any]:
    from tests._b01_arena import Arena, close_window, make_window

    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _person(eid: str, tag: str, x: float, y: float, elevation: float, enemy: str, **behaviours: Any) -> dict[str, Any]:
    """A 32 px person whose feet box (the bottom quarter) is centred at (x, y) m."""
    from tests._b01_arena import PIC

    config = {"Health": {"max_hp": 50, "hp": 50},
              "Combat": {"target_tag": enemy, "damage": 5, "cooldown": 0.2, "range": 24}, **behaviours}
    return {"id": eid, "name": eid, "tag": tag, "x": x * 32, "y": y * 32 + 8, "sprite": PIC, "scale": 0.5,
            "layer": "entities", "elevation": elevation, "components": {"collider": {"kind": "box", "auto": True}},
            "behaviours": list(config), "behaviour_config": config}


def _floors(window: Any) -> None:
    from engine.hd2d.glb import load_glb
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    window.hd2d_world = World(parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512, "y": 384}],
                                          "ground": {"to": [1024, 768]}}), {"c.glb": load_glb(CROSSING)})


CHASE = {"detect_radius": 600, "lose_radius": 900, "attack_radius": 34, "speed": 120}


def _swing(sprite: Any, toward: Any) -> None:
    combat = next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "Combat")
    combat.attack(toward=(toward.center_x - sprite.center_x, toward.center_y - sprite.center_y))


def test_an_enemy_comes_down_the_stairs_and_both_can_hit_each_other(arena: Any) -> None:
    from tests._b01_arena import hp_of

    arena.write_room(_person("Hero", "player", 10, 3, 0, "enemy"),
                     _person("Goblin", "enemy", 10, 12, 64, "player", EnemyAI=CHASE))
    arena.enter()
    _floors(arena.window)
    hero, goblin = arena.by_id("Hero"), arena.by_id("Goblin")
    for _ in range(80):  # 4 s: 9 m, down the stairs (a 2.4 s walk), then it swings
        arena.window.on_update(0.05)
    assert goblin.mesh_entity_data["elevation"] == 0.0 and goblin.mesh_hd2d_floor == "ground"
    assert hp_of(hero) < 50, "it hits the player"
    _swing(hero, goblin)
    for _ in range(3):
        arena.window.on_update(0.05)
    assert hp_of(goblin) == 45, "and the player hits it"


def test_an_enemy_an_old_save_left_in_the_air_is_on_the_ground_when_play_goes_on(arena: Any) -> None:
    arena.write_room(_person("Hero", "player", 10, 3, 0, "enemy"),
                     _person("Goblin", "enemy", 10, 12, 64, "player", EnemyAI={**CHASE, "detect_radius": 10}))
    arena.enter()
    _floors(arena.window)
    goblin = arena.by_id("Goblin")
    goblin.center_x, goblin.center_y = 14 * 32, 3 * 32 + 8  # (walked off the hill at its height, as before)
    arena.save()
    assert arena.load()
    _floors(arena.window)
    goblin = arena.by_id("Goblin")
    assert (goblin.center_x, goblin.mesh_entity_data["elevation"]) == (448, 64), "the save has it 2 m up over the grass"
    arena.window.on_update(0.05)
    assert (goblin.center_x, goblin.center_y, goblin.mesh_entity_data["elevation"]) == (448, 104, 0.0)
