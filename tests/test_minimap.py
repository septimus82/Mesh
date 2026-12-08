"""The minimap: the bake from collision data (HD-2D World, 2D nav grid), its re-bake when a show_when hides structures,
the overlay's on/off rules, its placement clear of the HUD's boxes, and its marks. Headless; no GL."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import minimap as mm
from engine.hd2d.glb import Collider, Model
from engine.hd2d.settings import PIXELS_PER_METRE, parse_hd2d
from engine.hd2d.world import World
from engine.pathfinding import NavGrid
from engine.ui_overlays.minimap import MinimapOverlay

pytestmark = pytest.mark.fast

TRANSPARENT = (0, 0, 0, 0)


def _world() -> World:
    """Ground -10..10 m, and a structure "s" (at the origin) with a wall box over 2..4, 2..3 m."""
    wall = Collider("w", "wall", [], (2.0, 2.0, 0.0), (4.0, 3.0, 2.0))
    settings = parse_hd2d({"structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}],
                           "ground": {"from": [-320, -320], "to": [320, 320]}})
    return World(settings, {"m.glb": Model(Path("m.glb"), [], [wall])})


def _at(bake: mm.Bake, x_m: float, y_m: float) -> tuple[int, ...]:
    u, v = bake.to_image(x_m * PIXELS_PER_METRE, y_m * PIXELS_PER_METRE)
    return bake.image.getpixel((int(u * bake.image.width), int(v * bake.image.height)))


def test_hd2d_bake_shows_floor_and_walls_and_a_hidden_structure_goes() -> None:
    world = _world()
    bake = mm.bake_hd2d(world)
    assert bake is not None and max(bake.image.size) <= mm.MAX_PX
    assert _at(bake, -5, -5) == mm.FLOOR and _at(bake, 3, 2.5) == mm.WALL
    world.set_hidden(frozenset({"s"}))  # (what a show_when does: refresh_structures)
    again = mm.bake_hd2d(world)
    assert again is not None and _at(again, 3, 2.5) == mm.FLOOR


def test_hd2d_bake_shows_water_and_nothing_where_there_is_no_floor() -> None:
    floor = SimpleNamespace()
    world = SimpleNamespace(
        bounds=(0.0, 0.0, 8.0, 4.0), walls=[], ponds=[(None, (4.0, 0.0, 8.0, 4.0))], rivers=None,
        heights_at=lambda x, y: [(0.0, floor)] if y < 3 else [])
    bake = mm.bake_hd2d(world)
    assert bake is not None
    assert _at(bake, 1, 1) == mm.FLOOR and _at(bake, 6, 1) == mm.WATER and _at(bake, 1, 3.8) == TRANSPARENT
    assert mm.bake_hd2d(SimpleNamespace(bounds=(0.0, 0.0, 0.0, 0.0))) is None


def test_2d_bake_is_the_collision_layer_with_rows_counted_from_the_bottom() -> None:
    grid = NavGrid(width=4, height=3, tile_w=32, tile_h=32, blocked=frozenset({0, 6}))  # (0, 0) and (2, 1)
    bake = mm.bake_grid(grid)
    assert bake is not None and bake.image.size == (4, 3) and bake.bounds == (0.0, 0.0, 128.0, 96.0)
    assert bake.image.getpixel((0, 2)) == mm.WALL and bake.image.getpixel((2, 1)) == mm.WALL
    assert bake.image.getpixel((1, 1)) == mm.FLOOR
    assert mm.bake_grid(None) is None


# --- the overlay -----------------------------------------------------------------------------------------------------

def _window(*, minimap: bool = True, settings: Any = None, hud: Any = None) -> SimpleNamespace:
    tiles = SimpleNamespace(map_size=(4, 3), tile_size=(32, 32), collision_sprites=[SimpleNamespace(center_x=16, center_y=16)])
    player = SimpleNamespace(center_x=48.0, center_y=48.0, mesh_behaviours=[], mesh_entity_data={})
    door = SimpleNamespace(center_x=112.0, center_y=80.0, mesh_behaviours=["SceneTransition"],
                           mesh_entity_data={"behaviour_config": {"SceneTransition": {"target_scene": "scenes/mill.json"}}})
    controller = SimpleNamespace(scene_settings=settings, _scene_index=object(), tilemap_instance=tiles,
                                 all_sprites=[player, door], _find_player_sprite=lambda: player)
    world_controller = SimpleNamespace(
        export_metadata=lambda: {"scene_keys": ["mill"]}, get_scene_path=lambda key: "scenes/mill.json",
        get_scene_label=lambda key: "Old Mill")
    return SimpleNamespace(engine_config=SimpleNamespace(minimap=minimap), scene_controller=controller, width=800,
                           height=600, world_controller=world_controller, player_hud=SimpleNamespace(drawn=hud or {}))


def test_it_is_off_by_default_and_a_room_can_turn_it_off() -> None:
    off, no_room = MinimapOverlay(_window(minimap=False)), MinimapOverlay(_window(settings={"minimap": False}))
    on = MinimapOverlay(_window())
    for overlay in (off, no_room, on):
        overlay.update(0.0)
    assert off.bake is None and no_room.bake is None and on.bake is not None


def test_marks_put_the_player_and_the_labelled_doors_on_the_picture() -> None:
    overlay = MinimapOverlay(_window())
    overlay.update(0.0)
    door, player = overlay.marks()
    assert door == ("door", pytest.approx(112 / 128), pytest.approx(1 - 80 / 96), "Old Mill")
    assert player == ("player", pytest.approx(48 / 128), pytest.approx(1 - 48 / 96), "")


def test_a_gated_door_is_off_the_map() -> None:
    window = _window()
    window.scene_controller.all_sprites[1].mesh_entity_data["require_flags"] = ["door_open"]
    window.get_flag = lambda name, default=False: False
    overlay = MinimapOverlay(window)
    overlay.update(0.0)
    assert [kind for kind, *_ in overlay.marks()] == ["player"]


def test_it_bakes_again_when_a_show_when_changes_the_hidden_structures() -> None:
    window = _window()
    world = _world()
    window.hd2d_world = world
    overlay = MinimapOverlay(window)
    overlay.update(0.0)
    first = overlay.bake
    overlay.update(0.0)
    assert overlay.bake is first, "baked once"
    world.set_hidden(frozenset({"s"}))
    overlay.update(0.0)
    assert overlay.bake is not first and overlay.bake is not None and _at(overlay.bake, 3, 2.5) == mm.FLOOR


def test_it_keeps_clear_of_the_boxes_the_hud_drew() -> None:
    window = _window()
    overlay = MinimapOverlay(window)
    free = overlay.place(100.0, 80.0)
    assert free is not None and free[2] == 800 - 12 and free[1] == 12
    window.player_hud.drawn = {"counter": ("3", 600.0, 0.0, 790.0, 40.0)}  # (text, left, bottom, right, top)
    window.room_name_card_overlay = SimpleNamespace(drawn=None)
    raised = overlay.place(100.0, 80.0)
    assert raised is not None and raised[1] >= 40.0 and raised[0] == free[0]
    window.player_hud.drawn = {"wall": ("x", 0.0, 0.0, 800.0, 590.0)}
    assert overlay.place(100.0, 80.0) is None, "no room: not drawn"
