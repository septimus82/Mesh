"""The minimap: the bake from collision data (HD-2D World, 2D nav grid), its re-bake when a show_when hides structures,
the overlay's on/off rules, its placement clear of the HUD's boxes, and its marks. Headless; no GL."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import minimap as mm
from engine.hd2d.glb import Collider, Model
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.settings import parse_hd2d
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


def _edged(bounds: list[float]) -> mm.Bake:
    """The minimap of ground -10..10 m whose camera is kept to ``bounds`` (px)."""
    bake = mm.bake_hd2d(World(parse_hd2d({"camera": {"bounds": bounds}, "ground": {"from": [-320, -320], "to": [320, 320]}}), {}))
    assert bake is not None
    return bake


def test_a_room_with_camera_bounds_is_framed_by_them_not_by_the_ground_past_them() -> None:
    bake = _edged([-160, -64, 160, 96])
    assert bake.bounds == (-160.0, -64.0, 160.0, 96.0) and bake.image.size == (20, 10)
    assert bake.to_image(0.0, 16.0) == (0.5, 0.5), "marks go by the same frame"
    assert _edged([-160, -9000, 9000, 96]).bounds == (-160.0, -320.0, 320.0, 96.0), "nothing past the ground"
    assert _edged([5000, 5000, 6000, 6000]).bounds == (-320.0, -320.0, 320.0, 320.0), "edges off the ground: all of it"


def _walls_world(*boxes: tuple[float, float, float]) -> World:
    """Ground -10..10 m and one wall per (x, z low, z high): 1 m wide, at y 0..1."""
    walls = [Collider(f"w{i}", "wall", [], (x, 0.0, lo), (x + 1.0, 1.0, hi)) for i, (x, lo, hi) in enumerate(boxes)]
    settings = parse_hd2d({"structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}],
                           "ground": {"from": [-320, -320], "to": [320, 320]}})
    return World(settings, {"m.glb": Model(Path("m.glb"), [], walls)})


def test_only_a_wall_in_a_characters_way_is_drawn_not_a_lintel_overhead_or_a_kerb() -> None:
    bake = mm.bake_hd2d(_walls_world((-6.0, 0.0, 2.0), (-2.0, 2.5, 3.0), (2.0, 0.0, 0.2)))  # wall, lintel, kerb
    assert bake is not None
    assert _at(bake, -5.5, 0.5) == mm.WALL
    assert _at(bake, -1.5, 0.5) == mm.FLOOR, "a lintel over head height"
    assert _at(bake, 2.5, 0.5) == mm.FLOOR, "a kerb a character steps over"


def test_hd2d_bake_shows_ponds_and_rivers_as_water_and_nothing_where_there_is_no_floor() -> None:
    floor = SimpleNamespace()
    world = SimpleNamespace(
        bounds=(0.0, 0.0, 8.0, 4.0), walls=[], ponds=[(None, (4.0, 0.0, 8.0, 4.0))], rivers=None,
        heights_at=lambda x, y: [(0.0, floor)] if y < 3 else [])
    bake = mm.bake_hd2d(world)
    assert bake is not None
    assert _at(bake, 1, 1) == mm.FLOOR and _at(bake, 6, 1) == mm.WATER and _at(bake, 1, 3.8) == TRANSPARENT
    level = {"high": 0.5, "low": -0.5}
    world = SimpleNamespace(
        bounds=(0.0, 0.0, 8.0, 4.0), walls=[], ponds=[], heights_at=lambda x, y: [(0.0, floor)],
        rivers=SimpleNamespace(level_at=lambda x, y: (level["high" if x > 4 else "low"], "r")))
    bake = mm.bake_hd2d(world)
    assert bake is not None and _at(bake, 6, 2) == mm.WATER and _at(bake, 2, 2) == mm.FLOOR
    assert mm.bake_hd2d(SimpleNamespace(bounds=(0.0, 0.0, 0.0, 0.0))) is None


def test_2d_bake_is_the_collision_layer_rows_from_the_bottom_and_a_big_map_is_sampled_down() -> None:
    grid = NavGrid(width=4, height=3, tile_w=32, tile_h=32, blocked=frozenset({0, 6}))  # (0, 0) and (2, 1)
    bake = mm.bake_grid(grid)
    assert bake is not None and bake.image.size == (4, 3) and bake.bounds == (0.0, 0.0, 128.0, 96.0)
    assert bake.image.getpixel((0, 2)) == mm.WALL and bake.image.getpixel((2, 1)) == mm.WALL
    assert bake.image.getpixel((1, 1)) == mm.FLOOR
    big = NavGrid(width=1500, height=1200, tile_w=32, tile_h=32, blocked=frozenset(range(0, 1500 * 1200, 2)))
    bake = mm.bake_grid(big)
    assert bake is not None and max(bake.image.size) == mm.MAX_GRID_PX and bake.bounds == (0.0, 0.0, 48000.0, 38400.0)
    assert mm.WALL in {bake.image.getpixel((x, 0)) for x in range(8)}
    ring = frozenset(i for i in range(1000 * 600) if i < 1000 or i >= 1000 * 599
                     or i % 1000 in (0, 999))  # (a 1-tile border ring)
    pooled = mm.bake_grid(NavGrid(width=1000, height=600, tile_w=32, tile_h=32, blocked=ring))
    assert pooled is not None and pooled.image.size[0] == mm.MAX_GRID_PX
    w, h = pooled.image.size
    assert all(pooled.image.getpixel(p) == mm.WALL for p in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0),
                                                              (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)])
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
                           height=600, world_controller=world_controller, player_hud=SimpleNamespace(drawn=hud or {}),
                           event_bus=None, main_menu_overlay=None, room_name_card_overlay=None,
                           ui_controller=None, editor_controller=None, get_flag=None)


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


def test_a_door_whose_show_when_is_unmet_is_off_the_map() -> None:
    window = _window()
    window.get_flag = lambda name, default=False: False

    class ConditionalActivator:  # (Studio's "Show when": checked by the behaviour's name, as doors do)
        def __init__(self, met: bool) -> None:
            self.met = met

        def _requirements_met(self) -> bool:
            return self.met

    door = window.scene_controller.all_sprites[1]
    overlay = MinimapOverlay(window)
    overlay.update(0.0)
    door.mesh_behaviours_runtime = [ConditionalActivator(False)]
    assert [kind for kind, *_ in overlay.marks()] == ["player"]
    door.mesh_behaviours_runtime = [ConditionalActivator(True)]
    assert [kind for kind, *_ in overlay.marks()] == ["door", "player"]


def test_it_is_not_drawn_while_the_dialogue_box_the_character_panel_or_the_quest_log_is_up() -> None:
    window = _window()
    box = SimpleNamespace(active=False, is_active=lambda: box.active)
    panel = SimpleNamespace(visible=False)
    log = SimpleNamespace(shown=False, is_visible=lambda: log.shown)
    window.ui_controller = SimpleNamespace(dialogue_box=box, character_panel=panel, quest_log=log)
    overlay = MinimapOverlay(window)
    assert overlay._on()
    box.active = True
    assert not overlay._on()
    box.active = False
    panel.visible = True  # (the panel and the quest log open at the bottom right too, over the map)
    assert not overlay._on()
    panel.visible = False
    log.shown = True
    assert not overlay._on()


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


def test_a_label_stays_in_the_picture_and_one_too_wide_overflows_left() -> None:
    from engine.ui_overlays.minimap import label_x

    assert label_x(50, 20, 0, 100) == 50 and label_x(95, 20, 0, 100) == 90 and label_x(2, 20, 0, 100) == 10
    assert label_x(95, 140, 0, 100) == 30, "wider than the picture: its right edge on the picture's"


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
