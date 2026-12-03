"""Floating damage numbers: the model (layout, stagger, rise, fade, expiry) and the overlay's hookup to combat events."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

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
    sprites = {"Hero": player, "Crab": crab}
    return SimpleNamespace(
        engine_config=SimpleNamespace(damage_numbers=enabled, damage_number_colors={}),
        event_bus=MeshEventBus(), paused=False,
        scene_controller=SimpleNamespace(current_scene_path="a.json", _find_player_sprite=lambda: player),
        find_sprite_by_name=sprites.get,
    )


@pytest.fixture(autouse=True)
def _rect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("engine.ui_overlays.damage_numbers.screen_rect", lambda _w, _s: RECT)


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
    w.scene_controller.current_scene_path = "b.json"
    o.update(0.0)
    assert o.model.items == []
