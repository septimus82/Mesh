"""Floating damage numbers: the model (layout, stagger, rise, fade, expiry) and the overlay's hookup to combat events."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.scene_controller_core as scene_controller_module
import engine.ui_overlays.damage_numbers as overlay_module
from engine.damage_numbers_model import CRIT_SIZE, RISE, SECONDS, SIZE, DamageNumbers, parse_colors
from engine.events import MeshEventBus
from engine.ui_overlays.damage_numbers import DamageNumbersOverlay

pytestmark = [pytest.mark.integration]

RECT = (100.0, 50.0, 140.0, 110.0)


def test_spawn_above_rect_staggered_crit_and_taken() -> None:
    m = DamageNumbers()
    a, b, c, d = (m.spawn(RECT, 7) for _ in range(4))
    assert (a.text, a.y, a.size, a.color) == ("7", 104.0, SIZE, (255, 255, 255))
    assert [n.x for n in (a, b, c, d)] == [108.0, 120.0, 132.0, 108.0]  # 12 px apart, three slots
    crit, taken = m.spawn(RECT, 9, crit=True), m.spawn(RECT, 3, taken=True)
    assert crit.size == CRIT_SIZE and crit.color == (255, 214, 92)
    assert taken.color == (255, 96, 80)


def test_rise_fade_and_expiry() -> None:
    m = DamageNumbers()
    n = m.spawn(RECT, 5)
    m.advance(SECONDS * 0.5)
    _x, y, _size, alpha = n.pose()
    assert n.y < y < n.y + RISE and alpha == 255
    m.advance(SECONDS * 0.45)
    assert n.pose()[3] < 255
    m.advance(0.1)
    assert m.items == []


def test_colors_from_config_ignore_bad_entries() -> None:
    colors = parse_colors({"crit": [1, 2, 3], "taken": [1, 2], "other": [0, 0, 0]})
    assert colors["crit"] == (1, 2, 3) and colors["taken"] == (255, 96, 80) and "other" not in colors


class _Sprite:
    pass


def _window(enabled: bool) -> SimpleNamespace:
    player, crab = _Sprite(), _Sprite()
    player.mesh_id, crab.mesh_id = "p", "c1"
    twin = _Sprite()  # (a second Crab: the name alone would find the first)
    twin.mesh_id = "c2"
    sprites = {"Hero": player, "Crab": crab}
    return SimpleNamespace(
        engine_config=SimpleNamespace(damage_numbers=enabled, damage_number_colors={}),
        event_bus=MeshEventBus(), paused=False, editor_controller=None,
        scene_controller=SimpleNamespace(current_scene_path="a.json", _scene_index=object(), all_sprites=[crab, twin, player],
                                         _find_player_sprite=lambda: player),
        find_sprite_by_name=sprites.get,
    )


@pytest.fixture(autouse=True)
def _rect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(overlay_module, "screen_rect", lambda _w, _s: RECT)


def _hit(window: SimpleNamespace, target: str, amount: float = 4, **extra: object) -> None:
    window.event_bus.emit("combat_damage", target=target, amount=amount, **extra)


def test_events_spawn_numbers_hero_taken_and_miss() -> None:
    w = _window(True)
    o = DamageNumbersOverlay(w)
    o.update(0.0)
    _hit(w, "Crab", 6, was_crit=True)
    _hit(w, "Hero", 2)
    w.event_bus.emit("combat_miss", target="Crab", amount=0)
    crit, taken, miss = o.model.items
    assert (crit.text, crit.size) == ("6", CRIT_SIZE)
    assert taken.color == (255, 96, 80)
    assert miss.text == "Miss"


def test_off_by_default_emits_nothing() -> None:
    w = _window(False)
    o = DamageNumbersOverlay(w)
    o.update(0.0)
    _hit(w, "Crab")
    assert o.model.items == [] and w.event_bus.get_subscriber_snapshot()["types"] == {}


def test_pause_freezes_and_room_change_clears() -> None:
    w = _window(True)
    o = DamageNumbersOverlay(w)
    o.update(0.0)
    _hit(w, "Crab")
    w.paused = True
    o.update(5.0)
    assert len(o.model.items) == 1 and o.model.items[0].age == 0.0
    w.paused = False
    w.scene_controller._scene_index = object()  # (any load, a reload too)
    o.update(0.0)
    assert o.model.items == []


def test_target_by_id_picks_the_second_of_two_same_named(monkeypatch: pytest.MonkeyPatch) -> None:
    w = _window(True)
    seen = []
    o = DamageNumbersOverlay(w)
    o.update(0.0)
    monkeypatch.setattr(overlay_module, "screen_rect", lambda _w, s: seen.append(s.mesh_id) or RECT)
    _hit(w, "Crab", target_id="c2")
    assert seen == ["c2"]


def test_hd2d_first_frame_and_game_over_and_subscribe_once() -> None:
    w = _window(True)
    w.hd2d_renderer = SimpleNamespace(last_vp=None)
    o = DamageNumbersOverlay(w)
    o.update(0.0)
    o.update(0.0)
    assert w.event_bus.get_subscriber_snapshot()["types"] == {"combat_damage": 1, "combat_miss": 1}
    _hit(w, "Crab")
    assert o.model.items == []
    w.engine_config.damage_numbers = False
    o.update(0.0)
    assert w.event_bus.get_subscriber_snapshot()["types"] == {}


def test_overlay_survives_the_scene_ui_rebuild_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.scene_controller_core import SceneController
    from engine.ui import PERSISTENT_UI_ATTRS
    from engine.ui_controller import UIController

    assert PERSISTENT_UI_ATTRS.index("damage_numbers_overlay") < PERSISTENT_UI_ATTRS.index("pause_menu")
    loads: list[int] = []
    monkeypatch.setattr(scene_controller_module, "get_prefab_manager", lambda: SimpleNamespace(load=lambda: loads.append(1)))
    w: Any = SimpleNamespace(width=800, height=600, show_debug=False, engine_config=SimpleNamespace())
    w.ui_controller = UIController(w)
    w.clear_ui_elements = w.ui_controller.clear_ui_elements
    w.register_ui_element = lambda e, **k: w.ui_controller.register_ui_element(e, **k)
    overlay = DamageNumbersOverlay(w)
    w.damage_numbers_overlay = overlay
    w.register_ui_element(overlay)
    controller: Any = SceneController(w)
    assert loads == [1]  # (the stub was used: the checkout's own prefabs weren't loaded)
    w.scene_controller = controller
    controller._rebuild_ui_for_scene()
    assert w.ui_controller.ui_elements.count(overlay) == 1
