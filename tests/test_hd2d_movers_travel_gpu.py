"""E38 beside combat, in a real hidden GameWindow (the game's own update, movement and combat): a wolf's travelling attack
(E48) goes through a gateway while the gate in it is told to shut. The gate waits while the wolf's feet are in its reach and
nobody is left standing in a wall. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from engine import optional_arcade
from tests.test_pattern_attacker_travel_window import LEAP, PX, _entities, arena  # noqa: F401  # (arena: a fixture)

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real hidden window is opt-in (set MESH_GL_SMOKE=1)")]


@pytest.mark.parametrize("seconds", [0.3, 0.9, 3.0])
def test_a_travelling_attack_beside_a_gate_that_shuts_leaves_nobody_in_the_wall(arena: Any, seconds: float) -> None:  # noqa: F811
    from engine.hd2d.glb import Collider, Model
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import build_world

    models = {"gate.glb": Model(Path("gate.glb"), [], [Collider("wall", "wall", [], (-0.1, -2.0, 0.0), (0.1, 2.0, 3.0))])}
    arena.write_room(*_entities(LEAP))
    arena.enter()
    window = arena.window
    hd2d = parse_hd2d({"ground": {"to": [1024, 768]}, "structures": [
        {"id": "gate", "model": "gate.glb", "x": 5.5 * PX, "y": 4.25 * PX,
         "move": {"to": {"up": 3.0}, "seconds": seconds, "when": {"require_flags": ["gate_up"]}}}]})
    world, _models, _aside = build_world(hd2d, None, Path, models=models)
    assert world is not None
    window.hd2d_world, window.hd2d_renderer, world.tended = world, MagicMock(gate_flags=(), light_ease={}), True
    window.set_flag("gate_up")
    told: list[str] = []
    window.event_bus.subscribe("structure_move_held", lambda e: told.append("held"))
    window.event_bus.subscribe("structure_move_finished", lambda e: told.append("finished"))
    window.on_update(1 / 60)
    assert world.pose["gate"] == (0.0, 0.0, 3.0)
    window.set_flag("gate_up", False)  # (it comes down just as the wolf pounces through it)
    for _ in range(60 * 4):
        window.on_update(1 / 60)
    hero, wolf = arena.by_id("Hero"), arena.by_id("Wolf")
    assert world.stands(hero) and world.stands(wolf), "nobody is left in the wall"
    assert world.pose["gate"] == (0.0, 0.0, 0.0) and told == ["finished"], "it shut, with nobody to wait for"
    # (a gate down before the pounce stops it at the wall; one still high over its head lets it through)
    assert (wolf.center_x / PX > 5.6) == (seconds < 0.5)
