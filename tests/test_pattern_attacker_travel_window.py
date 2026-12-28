"""E48 in a real hidden GameWindow, 2D and HD-2D (the game's own update, movement and combat): a wolf whose pounce has
``travel`` arrives with its blow and stops short of the player; a wall stops it while the drawn area stays where the blow
lands; the path is the same at 20, 60 and 144 frames a second; a pattern without ``travel`` stays put. GL-gated:
MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import MagicMock

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real hidden window is opt-in (set MESH_GL_SMOKE=1)")]

PX = 32.0
POUNCE = {"name": "pounce", "windup_s": 0.5, "lock_s": 0.25, "active_s": 0.05, "recovery_s": 0.3, "damage": 3.0,
          "start_range": 3.0, "telegraph": True, "area": {"shape": "circle", "reach": 2.0, "radius": 0.75}}
LEAP = {**POUNCE, "travel": {"distance": 3.0, "short": 0.2}}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Any]:
    from engine.behaviours import load_builtin_behaviours
    from tests._b01_arena import Arena, close_window, make_window

    load_builtin_behaviours()
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _entities(pattern: dict[str, Any], *, wall: float | None = None, vertical: bool = False) -> list[dict[str, Any]]:
    from tests._b01_arena import PIC

    def person(eid: str, tag: str, x: float, behaviours: dict[str, Any]) -> dict[str, Any]:
        y = 4 * PX + 8 + ((x - 4.0) * PX if vertical else 0.0)  # (up/down: the wolf 3 m above the player, not east of it)
        x = 4.0 if vertical else x
        return {"id": eid, "name": eid, "tag": tag, "x": x * PX, "y": y, "sprite": PIC, "scale": 0.5, "layer": "entities",
                "components": {"collider": {"kind": "box", "auto": True}}, "behaviours": list(behaviours),
                "behaviour_config": behaviours}

    found = [person("Hero", "player", 4.0, {"Health": {"max_hp": 50, "hp": 50}}),
             person("Wolf", "enemy", 7.0, {"Health": {"max_hp": 50, "hp": 50},
                                           "PatternAttacker": {"speed": 0.0, "aggro_range": 400, "leash_range": 400,
                                                               "patterns": [pattern]}})]
    if wall is not None:
        found.append({"id": "wall", "name": "Wall", "x": wall * PX, "y": 132.5, "sprite": PIC, "layer": "entities",
                      "scale": 0.25, "solid": True, "components": {"collider": {"kind": "box", "auto": True}}})
    return found


def _ground(window: Any) -> None:
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World

    window.hd2d_world = World(parse_hd2d({"ground": {"to": [1024, 768]}}), {})
    window.hd2d_renderer, window.hd2d_world.tended = MagicMock(gate_flags=(), light_ease={}), True


def _play(arena: Any, entities: list[dict[str, Any]], *, hd2d: bool, fps: int = 60, seconds: float = 1.2) -> dict[str, Any]:
    arena.write_room(*entities)
    arena.enter()
    if hd2d:
        _ground(arena.window)
    wolf = arena.by_id("Wolf")
    drawn: list[tuple[float, float]] = []
    impact: list[float] = []
    arena.window.event_bus.subscribe("enemy_attack_impact", lambda e: impact.append(wolf.center_x / PX))
    blocked: list[dict[str, Any]] = []
    arena.window.event_bus.subscribe("enemy_attack_blocked", lambda e: blocked.append(dict(e.payload)))
    xs: list[float] = []
    for _ in range(round(seconds * fps)):
        arena.window.on_update(1 / fps)
        xs.append(wolf.center_x / PX)
        area = getattr(wolf, "mesh_telegraph", None)
        if area:
            drawn.append((area["x"], area["y"]))
    from engine.behaviours.auto_attack import pad_m

    return {"xs": xs, "impact": impact, "blocked": blocked, "drawn": drawn, "hero": arena.by_id("Hero").center_x / PX,
            "gap": pad_m(arena.by_id("Hero")) + pad_m(wolf)}


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_the_wolf_arrives_with_its_blow_and_stops_short_of_the_player(arena: Any, hd2d: bool) -> None:
    seen = _play(arena, _entities(LEAP), hd2d=hd2d)
    assert seen["impact"] and seen["impact"][0] == pytest.approx(4.0 + seen["gap"] + 0.2, abs=0.02)  # (0.2 m short of the hero's edge)
    assert seen["xs"][0] == pytest.approx(7.0, abs=0.05) and seen["hero"] == pytest.approx(4.0)
    assert min(seen["xs"]) >= 4.0 + seen["gap"] - 0.01


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_a_wall_stops_it_and_the_drawn_area_is_where_the_blow_lands(arena: Any, hd2d: bool) -> None:
    seen = _play(arena, _entities(LEAP, wall=5.8), hd2d=hd2d)  # (a low post below the line of sight: it stops the body, not the wolf's view of the player)
    assert seen["impact"] and seen["impact"][0] >= 5.9, "stopped at the post, not past it (unblocked it lands at 4.8)"
    assert {(round(x, 3), round(y, 3)) for x, y in seen["drawn"]} == {(7.0, seen["drawn"][0][1])}, "laid where it locked"


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_the_landing_is_the_same_at_any_frame_rate(arena: Any, hd2d: bool) -> None:
    landed = [_play(arena, _entities(LEAP), hd2d=hd2d, fps=fps, seconds=0.7)["impact"][0] for fps in (20, 60, 144)]
    assert max(landed) - min(landed) < 0.06, landed


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_a_pattern_without_travel_stays_where_it_stood(arena: Any, hd2d: bool) -> None:
    seen = _play(arena, _entities(POUNCE), hd2d=hd2d)
    assert seen["impact"] and set(round(x, 3) for x in seen["xs"]) == {7.0}


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
@pytest.mark.parametrize("vertical", [False, True], ids=["sideways", "up_down"])
def test_the_gap_to_the_player_is_between_the_real_boxes_whichever_way_it_pounces(arena: Any, hd2d: bool, vertical: bool) -> None:
    from engine.physics_model import entity_aabb

    pattern = {**LEAP, "travel": {"distance": 4.0, "short": 0.2}}
    arena.write_room(*_entities(pattern, vertical=vertical))
    arena.enter()
    if hd2d:
        _ground(arena.window)
    for _ in range(80):
        arena.window.on_update(1 / 60)
    hero, wolf = entity_aabb(arena.by_id("Hero")), entity_aabb(arena.by_id("Wolf"))
    centre, size = (abs(wolf.y - hero.y), (wolf.h + hero.h) / 2) if vertical else (abs(wolf.x - hero.x), (wolf.w + hero.w) / 2)
    assert (centre - size) / PX == pytest.approx(0.2, abs=0.03)


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_a_charge_after_the_blow_runs_on_into_the_recovery_and_a_wall_says_so(arena: Any, hd2d: bool) -> None:
    charge = {**POUNCE, "name": "charge", "recovery_s": 0.8,
              "travel": {"distance": 6.0, "when": "after", "over_s": 0.35, "short": -3.0}}
    seen = _play(arena, _entities(charge), hd2d=hd2d, seconds=1.8)
    assert seen["impact"] and seen["impact"][0] == pytest.approx(7.0, abs=0.05), "the blow lands from where it stood"
    assert min(seen["xs"]) < 3.0 and not seen["blocked"], "then it carries on, into the recovery"
    seen = _play(arena, _entities(charge, wall=5.8), hd2d=hd2d, seconds=1.8)
    assert seen["impact"][0] == pytest.approx(7.0, abs=0.05) and min(seen["xs"]) >= 5.9
    assert len(seen["blocked"]) == 1 and seen["blocked"][0]["attacker"] == "Wolf" and 0 < seen["blocked"][0]["travelled"] < 2.0
