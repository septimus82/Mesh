"""The minimap in a hidden GameWindow: registered with the game's overlays, switched by config and by a room's
``settings.minimap``, and a bad room value reported by the room check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade, scene_loader
from engine.ui_contract import PERSISTENT_UI_ATTRS
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _room(path: Path, settings: dict[str, Any]) -> str:
    path.write_text(json.dumps({"name": "R", "schema_version": 1, "version": 1, "layers": [], "entities": [HERO],
                                "settings": settings}), encoding="utf-8")
    return str(path)


def test_it_is_a_game_overlay_that_follows_config_and_the_rooms_setting(arena: Arena) -> None:
    window = arena.window
    overlay = window.minimap_overlay
    assert "minimap_overlay" in PERSISTENT_UI_ATTRS and overlay in window.ui_controller.ui_elements
    assert not overlay._on(), "off by default"
    window.engine_config.minimap = True
    window.main_menu_overlay.visible = False  # (the main menu hides it: this window starts on it)
    arena.controller.load_scene(_room(arena.room, {}))
    assert overlay._on()
    overlay.update(1 / 60)
    overlay.draw()  # (a room without a tile map or HD-2D: nothing to draw, and nothing breaks)
    assert overlay.bake is None and overlay.drawn is None
    arena.controller.load_scene(_room(arena.root / "other.json", {"minimap": False}))
    assert not overlay._on()


def test_a_room_setting_that_is_not_true_or_false_is_reported() -> None:
    assert scene_loader.environment_problems({"settings": {"minimap": False}}) == []
    problems = scene_loader.environment_problems({"settings": {"minimap": "no"}})
    assert problems and "settings.minimap" in problems[0]


def test_it_draws_its_box_at_the_bottom_right(arena: Arena) -> None:
    from engine import minimap
    from engine.pathfinding import NavGrid

    window = arena.window
    arena.controller.load_scene(_room(arena.room, {}))
    overlay = window.minimap_overlay
    bake = minimap.bake_grid(NavGrid(width=6, height=4, tile_w=32, tile_h=32, blocked=frozenset({7})))
    assert bake is not None
    overlay.draw_minimap(bake, [("door", 0.5, 0.5, "Mill"), ("player", 0.2, 0.8, "")])
    assert overlay.drawn is not None
    left, bottom, right, top = overlay.drawn
    assert right == window.width - 12 and bottom >= 12 and top <= window.height and left > 0
