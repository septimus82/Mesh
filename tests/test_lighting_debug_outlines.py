"""The lighting debug view draws its red outlines of the shadow-casting rectangles, with the arcade that is installed."""

from __future__ import annotations

from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.lighting.debug import draw_occluder_rects
from engine.lighting.occluders import Rect

pytestmark = [pytest.mark.fast,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs the real arcade module")]


def test_occluder_rectangles_are_outlined_in_red(monkeypatch: pytest.MonkeyPatch) -> None:
    arcade = optional_arcade.arcade
    drawn: list[tuple[Any, ...]] = []
    assert callable(getattr(arcade, "draw_lrbt_rectangle_outline", None))  # (the function this arcade has)
    monkeypatch.setattr(arcade, "draw_lrbt_rectangle_outline", lambda *args: drawn.append(args))
    draw_occluder_rects(None, [Rect(10.0, 20.0, 30.0, 40.0)])
    assert drawn == [(10.0, 40.0, 20.0, 60.0, (255, 0, 0), 2)]  # left, right, bottom, top, colour, width
