"""RangedAttackAI with a Shooter on the same object, in a real (hidden) GameWindow: the player is hit, each event once;
without a Shooter it only announces. GL-gated: MESH_GL_SMOKE=1. Silent."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, hero, hp_of, make_window

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]


def _archer(with_shooter: bool) -> dict[str, Any]:
    names = ["RangedAttackAI"] + (["Shooter"] if with_shooter else [])
    return {"id": "archer", "name": "Archer", "x": 250, "y": 50, "sprite": PIC, "layer": "entities", "behaviours": names,
            "behaviour_config": {"RangedAttackAI": {"attack_range": 300.0, "attack_cooldown": 1.0},
                                 "Shooter": {"damage": 4.0, "cooldown": 0.1, "projectile_speed": 400.0, "range": 400.0}}}


def _run(tmp_path: Path, with_shooter: bool) -> tuple[list[str], float | None]:
    window = make_window()
    try:
        arena = Arena(window, tmp_path)
        arena.write_room(hero(), _archer(with_shooter))
        arena.enter()
        events: list[str] = []
        for name in ("projectile_fired", "combat_attack"):
            window.event_bus.subscribe(name, lambda *a, _n=name, **kw: events.append(_n))
        for _ in range(150):  # 2.5 s of game time: shots at 0 s and 1 s (and 2 s)
            window.on_update(1 / 60)
        return events, hp_of(arena.by_id("hero"))
    finally:
        close_window(window)


def test_with_a_shooter_the_player_is_hit_and_each_event_comes_once_a_shot(tmp_path: Path) -> None:
    events, hp = _run(tmp_path, True)
    assert events.count("projectile_fired") == events.count("combat_attack") >= 2
    assert hp is not None and hp < 10.0


def test_without_a_shooter_nobody_is_hit(tmp_path: Path) -> None:
    events, hp = _run(tmp_path, False)
    assert events.count("projectile_fired") == events.count("combat_attack") >= 2
    assert hp == 10.0
