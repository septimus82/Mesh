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
        event_bus=MeshEventBus(), paused=False, editor_controller=None,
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


def _arcade_sprite(mesh_id: str) -> object:
    arcade = pytest.importorskip("arcade")
    sprite = arcade.Sprite()
    sprite.mesh_id = mesh_id
    return sprite


def test_a_real_sprite_keeps_the_games_alpha_and_tint_through_a_flash() -> None:
    w = _window(True)
    sprite = _arcade_sprite("c1")
    w.scene_controller.all_sprites = [sprite]
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="x", amount=3, target_id="c1")
    sprite.color = (200, 200, 200, 100)  # (the game ghosts it before the flash starts)
    o.update(0.0)
    assert tuple(sprite.color) == (255, 0, 0, 100)  # flashed, alpha untouched
    sprite.color = (0, 0, 255, 60)  # (the game recolours and fades it mid-flash)
    o.update(SECONDS * 0.5)
    assert tuple(sprite.color)[3] == 60
    o.update(SECONDS)  # (the flash ends)
    assert tuple(sprite.color) == (0, 0, 255, 60) and sprite.mesh_flash is None


def test_a_real_sprite_is_restored_when_nothing_else_touched_it() -> None:
    w = _window(True)
    sprite = _arcade_sprite("c1")
    sprite.color = (10, 20, 30, 90)
    w.scene_controller.all_sprites = [sprite]
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="x", amount=3, target_id="c1")
    o.update(0.0)
    o.update(SECONDS)
    assert tuple(sprite.color) == (10, 20, 30, 90)


def test_a_flash_the_game_set_itself_survives_ours_ending() -> None:
    w = _window(True)
    crab = w.scene_controller.all_sprites[0]
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="Crab", amount=3)
    o.update(0.0)
    crab.mesh_flash = (0, 255, 0, 0.5)  # (the game's own)
    o.update(SECONDS)
    assert crab.mesh_flash == (0, 255, 0, 0.5)


def test_a_recolour_right_after_the_hit_is_the_colour_the_flash_ends_on() -> None:
    w = _window(True)
    sprite = _arcade_sprite("c1")
    w.scene_controller.all_sprites = [sprite]
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="x", amount=3, target_id="c1")
    sprite.color = (0, 200, 0, 255)  # (the game's on-hit poison tint, in the same tick as the hit)
    o.update(0.0)
    o.update(SECONDS)
    assert tuple(sprite.color) == (0, 200, 0, 255)


def test_a_glow_the_game_had_before_the_hit_comes_back() -> None:
    w = _window(True)
    crab = w.scene_controller.all_sprites[0]
    crab.mesh_flash = (0, 0, 255, 0.3)  # (a steady glow of the game's)
    o = HitFlashOverlay(w)
    o.update(0.0)
    w.event_bus.emit("combat_damage", target="Crab", amount=3)
    o.update(0.0)
    assert crab.mesh_flash != (0, 0, 255, 0.3)  # (flashing)
    o.update(SECONDS)
    assert crab.mesh_flash == (0, 0, 255, 0.3)
