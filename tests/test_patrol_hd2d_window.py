"""#806 E17 in a real hidden GameWindow: a Patrol made by the game's own scene loading walks up the stone crossing's
stairs through the window's ``hd2d_world``, and a real solid sprite on its level stops another (the game's own 2D sweep
under World.move). The World is the crossing's, given to the window as engine.hd2d.runtime would (no renderer: no GL
needed). The floor rules' every case: tests/test_patrol_hd2d.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

CROSSING = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "stone_crossing.glb"


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Any]:
    from tests._b01_arena import Arena, close_window, make_window

    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _guard(eid: str, start: tuple[float, float], end: tuple[float, float]) -> dict[str, Any]:
    from tests._b01_arena import PIC

    points = [{"x": x * 32, "y": y * 32 + 8} for x, y in (start, end)]  # (32 px tall: its feet box, the bottom
    # quarter, centred 8 px below its centre)
    return {"id": eid, "name": eid, "x": points[0]["x"], "y": points[0]["y"], "sprite": PIC, "scale": 0.5,
            "layer": "entities", "elevation": 0, "components": {"collider": {"kind": "box", "auto": True}},
            "behaviours": ["Patrol"], "behaviour_config": {"Patrol": {"patrol_points": points, "patrol_speed": 120}}}


def test_a_patrol_walks_up_the_stairs_and_is_stopped_by_a_solid_on_its_level(arena: Any) -> None:
    from engine.hd2d.glb import load_glb
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import World
    from tests._b01_arena import PIC

    hero = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 40, "sprite": PIC, "scale": 0.25}
    rock = {"id": "rock", "name": "Rock", "x": 16 * 32, "y": 14 * 32, "sprite": PIC, "scale": 0.5, "solid": True,
            "layer": "entities", "elevation": 0}
    arena.write_room(hero, _guard("climber", (10, 3), (10, 12)), _guard("blocked", (16, 10.5), (16, 15)), rock)
    arena.enter()
    arena.window.hd2d_world = World(parse_hd2d({"structures": [{"id": "crossing", "model": "c.glb", "x": 512,
                                                                 "y": 384}], "ground": {"to": [1024, 768]}}),
                                    {"c.glb": load_glb(CROSSING)})
    climber, blocked = arena.by_id("climber"), arena.by_id("blocked")
    top, furthest = 0.0, 0.0
    for _ in range(60):  # 3 s at 0.05 s: the platform is 9 m away, up the stairs (a 2.4 s walk)
        arena.window.on_update(0.05)
        top = max(top, climber.mesh_entity_data["elevation"])
        furthest = max(furthest, blocked.center_y)
    assert top == pytest.approx(64.0) and climber.mesh_hd2d_floor == "crossing/col_platform_west", "up the stairs"
    assert furthest < arena.by_id("rock").center_y, "the rock on its floor stopped it (else it reaches 488 px)"
    assert blocked.mesh_entity_data["elevation"] == 0.0
