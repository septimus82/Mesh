"""Combat prototype C1 on HD-2D floors, without a window: World.line_clear (no melee hit through a wall or across a
floor edge) on the floors demo's crossing, its World built as the game builds it."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def crossing(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The floors demo's crossing (ground, west stairs, a solid platform 2 m up, a bridge deck over an underpass)."""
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


# (start x, y, z m), (end x, y, z m), clear?
LINES = {
    "open ground": ((6.0, 4.0, 0.0), (9.0, 4.0, 0.0), True),
    "up the stairs, foot to half way": ((10.0, 4.0, 0.0), (10.0, 6.5, 1.0), True),
    "ground under the deck to the platform top, through its side": ((16.0, 12.0, 0.0), (11.0, 12.0, 2.0), False),
    "the stairs foot to the platform top, up the stairs": ((10.0, 4.0, 0.0), (11.0, 12.0, 2.0), True),
    "under the deck to the deck above": ((16.0, 12.0, 0.0), (16.0, 12.0, 2.0), False),
    "on the platform": ((11.0, 12.0, 2.0), (11.0, 11.0, 2.0), True),
}


@pytest.mark.integration  # (builds the demo project in a folder)
@pytest.mark.parametrize("case", list(LINES))
def test_line_clear(crossing: Any, case: str) -> None:
    start, end, clear = LINES[case]
    assert crossing.line_clear(start, end) is clear
    assert crossing.line_clear(end, start) is clear  # either way


@pytest.mark.integration  # (builds the demo project in a folder)
def test_a_thin_wall_on_the_same_floor_blocks_the_line(crossing: Any) -> None:
    from engine.hd2d.world import Wall

    line, beside = ((6.0, 4.0, 0.0), (9.0, 4.0, 0.0)), ((6.0, 2.5, 0.0), (9.0, 2.5, 0.0))
    assert crossing.line_clear(*line) and crossing.line_clear(*beside)
    thin = Wall("test/thin", (7.52, 3.0, 0.0), (7.55, 5.0, 1.2))  # 3 cm: between the floor samples (0.25 m)
    crossing.walls.append(thin)
    try:
        assert not crossing.line_clear(*line) and not crossing.line_clear(line[1], line[0])
        assert crossing.line_clear(*beside)  # past its end
    finally:
        crossing.walls.remove(thin)


@pytest.mark.integration  # (builds the demo project in a folder)
def test_a_thin_turned_wall_blocks_the_line(crossing: Any) -> None:
    from engine.hd2d.world import Wall

    line = ((6.0, 4.0, 0.0), (9.0, 4.0, 0.0))
    c, s = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
    # 3 cm thick, 2 m long, turned 30 degrees, centred on the line at x 7.62 (its box round the turned corners)
    turned = Wall("test/thin_turned", (7.1, 3.1, 0.0), (8.1, 4.9, 1.2), (7.62, 4.0, 0.015, 1.0, c, s))  # (between samples)
    crossing.walls.append(turned)
    try:
        assert not crossing.line_clear(*line)
        assert crossing.line_clear((6.0, 2.5, 0.0), (9.0, 2.5, 0.0))  # past its end
    finally:
        crossing.walls.remove(turned)
