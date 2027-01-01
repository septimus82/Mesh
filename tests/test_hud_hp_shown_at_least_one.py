"""Whoever is alive shows at least 1 health: with 0.4 left the bar and the character panel said "0 / 30" (REVIEW_1112_r1).
The two displays print ``hud_model.health_line``, the one place; the debugger's overlay still shows the exact number."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.hud_model import build_hud_view_model, health_line

pytestmark = pytest.mark.fast


def _shown(hp: float, max_hp: float) -> str:
    player: Any = SimpleNamespace(mesh_behaviours_runtime=[SimpleNamespace(hp=hp, max_hp=max_hp)], mesh_name="Hero")
    return health_line(build_hud_view_model(player, (), 0.0).health_state)


@pytest.mark.parametrize(("hp", "max_hp", "shown"), [
    (0.4, 30, "1 / 30"), (0.0001, 30, "1 / 30"), (1, 30, "1 / 30"), (1.0001, 30, "2 / 30"), (29.5, 30, "30 / 30"),
    (0, 30, "0 / 30"),  # (dead: nothing to round up)
    (30, 30, "30 / 30"), (12, 30, "12 / 30"), (7, 100, "7 / 100"),  # (whole numbers as they were)
    (30, 30.5, "30 / 30"), (15.25, 30.9, "16 / 30"),  # (the maximum is cut, as it always was)
    (30.5, 30.5, "30 / 30"), (30.2, 30.5, "30 / 30"),  # (never above the maximum shown)
])
def test_the_bar_and_the_panel_print_whole_numbers_and_the_living_show_at_least_one(hp: float, max_hp: float, shown: str) -> None:
    assert _shown(hp, max_hp) == shown


def test_both_displays_print_it_from_that_one_place() -> None:
    from pathlib import Path

    for name in ("hud.py", "character_panel.py"):
        source = (Path(__file__).resolve().parents[1] / "engine" / "ui_overlays" / name).read_text(encoding="utf-8")
        assert "health_line(" in source and "int(health" not in source, name  # (no display cuts the number by itself)
