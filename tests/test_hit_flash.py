"""Hit flash: the timing model, and the overlay's hookup to combat events (2D tint, HD-2D ``mesh_flash``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.events import MeshEventBus
from engine.hit_flash_model import DEFAULT_COLOR, HOLD, SECONDS, HitFlashes, amount, parse_color
from engine.ui_overlays.hit_flash import HitFlashOverlay

pytestmark = [pytest.mark.integration]


def test_amount_holds_then_fades_to_nothing() -> None:
    assert amount(0.0) == 1.0 and amount(SECONDS * HOLD) == 1.0
    assert 0.0 < amount(SECONDS * 0.7) < 1.0
    assert amount(SECONDS) == 0.0


def test_model_expires_and_a_second_hit_restarts() -> None:
    m = HitFlashes()
    m.start("a")
    assert m.advance(SECONDS * 0.6) == []
    m.start("a")
    assert m.advance(SECONDS * 0.6) == [] and m.live == {"a": pytest.approx(SECONDS * 0.6)}
    assert m.advance(SECONDS) == ["a"] and m.live == {}


def test_color_from_config_ignores_bad_values() -> None:
    assert parse_color([1, 2, 3]) == (1, 2, 3)
    assert parse_color([1, 2]) == DEFAULT_COLOR and parse_color([1, 2, 300]) == DEFAULT_COLOR and parse_color(None) == DEFAULT_COLOR


class _Sprite:
    def __init__(self, mesh_id: str) -> None:
        self.mesh_id, self.color = mesh_id, (255, 255, 255, 255)


def _window(enabled: bool) -> SimpleNamespace:
    crab, twin = _Sprite("c1"), _Sprite("c2")
    return SimpleNamespace(
        engine_config=SimpleNamespace(hit_flash=enabled, hit_flash_color=[255, 0, 0]),
        event_bus=MeshEventBus(), paused=False,
        scene_controller=SimpleNamespace(_scene_index=object(), all_sprites=[crab, twin]),
        find_sprite_by_name={"Crab": crab}.get,
    )


def test_a_hit_flashes_that_sprite_only_then_restores_it() -> None:
    w = _window(True)
    crab, twin = w.scene_controller.all_sprites
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="Crab", amount=3, target_id="c2")
    assert crab.__dict__.get("mesh_flash") is None
    o.update(0.0)
    assert twin.mesh_flash == (255, 0, 0, 1.0) and twin.color == (255, 0, 0, 255)
    o.update(SECONDS)
    assert twin.mesh_flash is None and twin.color == (255, 255, 255, 255)


def test_off_by_default_does_nothing() -> None:
    w = _window(False)
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="Crab", amount=3)
    o.update(0.0)
    assert w.event_bus.get_subscriber_snapshot()["types"] == {} and "mesh_flash" not in w.scene_controller.all_sprites[0].__dict__


def test_pause_freezes_and_room_change_restores() -> None:
    w = _window(True)
    crab = w.scene_controller.all_sprites[0]
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="Crab", amount=3)
    w.paused = True
    o.update(5.0)
    assert crab.mesh_flash == (255, 0, 0, 1.0)
    w.paused = False
    w.scene_controller._scene_index = object()  # (any load, a reload too)
    o.update(0.0)
    assert crab.mesh_flash is None and crab.color == (255, 255, 255, 255)


def test_turning_it_off_midflash_restores() -> None:
    w = _window(True)
    crab = w.scene_controller.all_sprites[0]
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="Crab", amount=3)
    o.update(0.0)
    w.engine_config.hit_flash = False
    o.update(0.0)
    assert crab.mesh_flash is None and crab.color == (255, 255, 255, 255) and w.event_bus.get_subscriber_snapshot()["types"] == {}
