"""E33 (#806): a game changes the shown HD-2D room's light, eased over time (engine.hd2d.runtime.set_hd2d_light).

The light is the renderer's own (its settings and its Lighting, which binds them as the lit shaders' uniforms), eased
on the game clock (not while paused), never saved, and gone with the room: the next room's renderer is its own."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest

from engine.game_runtime import tick
from engine.hd2d import runtime
from engine.hd2d.lighting import Lighting, _unit, sun_matrix
from engine.hd2d.settings import Hd2dSettings, Hd2dSettingsError, PointLight

pytestmark = pytest.mark.fast

BOX = ((0.0, 0.0, 0.0), (20.0, 20.0, 5.0))


def _lighting(settings: Hd2dSettings) -> Lighting:
    """A real Lighting without a GL context: what bind and set_world_box read (shadows off, so no maps)."""
    lighting = object.__new__(Lighting)
    lighting.settings, lighting.enabled, lighting.pcf = settings, False, 0
    lighting.sun = _unit(settings.sun)
    lighting.sun_vp = sun_matrix(lighting.sun, *BOX)
    lighting.lamps, lighting.extra_lamps, lighting.lamp_slots = list(settings.lights), [], [-1] * len(settings.lights)
    lighting.face_vps, lighting.point_rows, lighting.lamp_scale = [], 0, 1.0
    return lighting


def _window() -> Any:
    lamp = PointLight(64.0, 64.0, 48.0, 128.0, (1.0, 0.5, 0.25), 2.0)
    settings = Hd2dSettings(lights=(lamp,))
    renderer = SimpleNamespace(settings=settings, room_settings=settings, lighting=_lighting(settings), light_ease={},
                               world_box=lambda: BOX,
                               release=lambda: None)
    return SimpleNamespace(hd2d_renderer=renderer)


def _uniforms(window: Any) -> dict[str, Any]:
    program: dict[str, Any] = {}
    window.hd2d_renderer.lighting.bind(program)
    return program


def test_a_light_eases_from_start_through_the_midpoint_to_the_end_then_stops() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    assert runtime.set_hd2d_light(window, seconds=2.0, sun_intensity=3.0, ambient=0.15, sky="#000000") is True
    assert (renderer.settings.sun_intensity, renderer.settings.ambient) == (1.0, 0.55)  # (start: nothing moved yet)
    runtime.advance_light(renderer, 1.0)
    assert renderer.settings.sun_intensity == pytest.approx(2.0)  # (smoothstep's middle is the middle)
    assert renderer.settings.ambient == pytest.approx(0.35)
    assert renderer.settings.sky == pytest.approx((59 / 255, 80 / 255, 107 / 255))
    runtime.advance_light(renderer, 1.5)
    assert (renderer.settings.sun_intensity, renderer.settings.ambient, renderer.settings.sky) == (3.0, 0.15, (0.0, 0.0, 0.0))
    assert renderer.light_ease == {}
    assert renderer.lighting.settings is renderer.settings  # (what the lit shaders are given)
    assert _uniforms(window)["u_sun_color"] == pytest.approx((3.0 * 0.85,) * 3)


def test_an_ease_is_smooth_not_linear_at_its_quarter() -> None:
    window = _window()
    runtime.set_hd2d_light(window, seconds=4.0, ambient=0.95)
    runtime.advance_light(window.hd2d_renderer, 1.0)
    assert window.hd2d_renderer.settings.ambient == pytest.approx(0.55 + 0.4 * 0.15625)


def test_a_second_call_mid_ease_starts_from_the_light_now_and_leaves_other_keys_easing() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    runtime.set_hd2d_light(window, seconds=2.0, ambient=0.15, sun_intensity=2.0)
    runtime.advance_light(renderer, 0.5)
    now = renderer.settings.ambient
    assert now == pytest.approx(0.55 - 0.4 * 0.15625)
    runtime.set_hd2d_light(window, seconds=1.0, ambient=0.95)
    assert renderer.settings.ambient == pytest.approx(now)  # (no jump)
    runtime.advance_light(renderer, 0.5)
    assert renderer.settings.ambient == pytest.approx(now + (0.95 - now) * 0.5)
    assert renderer.settings.sun_intensity == pytest.approx(1.5)  # (the first call's, still on its own 2 s)
    runtime.advance_light(renderer, 1.0)
    assert (renderer.settings.ambient, renderer.settings.sun_intensity) == (0.95, 2.0)


def test_seconds_zero_is_at_once_and_lamps_scale_only_the_rooms_own() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    renderer.lighting.extra_lamps = [PointLight(0.0, 0.0, 0.0, 64.0, (1.0, 1.0, 1.0), 1.0)]  # (a campfire's)
    runtime.set_hd2d_light(window, ambient_color="#ff0000", lamps=0.5, sun_color=[0, 0, 255])
    assert renderer.light_ease == {}
    assert renderer.lighting.lamp_scale == 0.5
    program = _uniforms(window)
    assert program["u_ambient"] == pytest.approx((0.55, 0.0, 0.0))
    assert program["u_sun_color"] == pytest.approx((0.0, 0.0, 0.45))
    assert program["u_light_col"][:3] == pytest.approx((1.0, 0.5, 0.25))  # (2.0 x 0.5)
    assert program["u_light_col"][4:7] == pytest.approx((1.0, 1.0, 1.0))  # (the campfire's: as it was)


def test_the_sun_turns_and_its_shadow_map_with_it() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    before = renderer.lighting.sun_vp
    runtime.set_hd2d_light(window, sun=[0.0, 0.0, 2.0])
    assert renderer.settings.sun == (0.0, 0.0, 2.0)
    assert renderer.lighting.sun == (0.0, 0.0, 1.0)
    assert renderer.lighting.sun_vp == sun_matrix((0.0, 0.0, 1.0), *BOX) != before


def test_post_and_haze_switch_at_once() -> None:
    window = _window()
    runtime.set_hd2d_light(window, seconds=5.0, post={"preset": "moonlight"}, haze={"preset": "evening"})
    assert window.hd2d_renderer.settings.post.preset == "moonlight"
    assert window.hd2d_renderer.settings.haze.preset == "evening"


@pytest.mark.parametrize("bad", [{"ambient": 2.0}, {"sky": "blue-ish"}, {"ambient_color": "nope"}, {"lamps": -1},
                                 {"sun": [0, 0, 0]}, {"seconds": -1.0}, {"seconds": float("nan")},
                                 {"post": {"preset": "nope"}, "ambient": 0.1}])
def test_a_bad_value_raises_and_changes_nothing(bad: dict[str, Any]) -> None:
    window = _window()
    settings = window.hd2d_renderer.settings
    with pytest.raises(Hd2dSettingsError):
        runtime.set_hd2d_light(window, **bad)
    assert window.hd2d_renderer.settings is settings and window.hd2d_renderer.light_ease == {}


def test_reset_after_a_change_eases_back_to_the_light_the_room_was_built_with() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    room = renderer.room_settings
    runtime.set_hd2d_light(window, sun=[1, 0, 1], sun_color="#ff8000", sun_intensity=4.0, ambient=0.1,
                           ambient_color="#0000ff", sky="#101010", lamps=3.0)
    renderer.settings = dataclasses.replace(renderer.settings, ambient=0.9)  # (the live settings overwritten, as a game may)
    runtime.set_hd2d_light(window, reset=True, seconds=2.0)
    runtime.advance_light(renderer, 1.0)
    assert renderer.settings.ambient == pytest.approx(0.725)  # (halfway from 0.9 to the room's 0.55)
    assert renderer.lighting.lamp_scale == pytest.approx(2.0)
    runtime.advance_light(renderer, 1.0)
    assert {key: getattr(renderer.settings, key) for key in runtime.LIGHT_KEYS} ==         {key: getattr(room, key) for key in runtime.LIGHT_KEYS}
    assert renderer.lighting.lamp_scale == 1.0 and renderer.lighting.sun == _unit(room.sun)
    assert renderer.light_ease == {}


def test_reset_mid_ease_starts_from_the_light_now() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    runtime.set_hd2d_light(window, seconds=2.0, ambient=0.15)
    runtime.advance_light(renderer, 1.0)
    assert renderer.settings.ambient == pytest.approx(0.35)
    runtime.set_hd2d_light(window, reset=True, seconds=1.0)
    assert renderer.settings.ambient == pytest.approx(0.35)  # (no jump)
    runtime.advance_light(renderer, 0.5)
    assert renderer.settings.ambient == pytest.approx(0.45)
    runtime.advance_light(renderer, 0.5)
    assert renderer.settings.ambient == 0.55 and renderer.light_ease == {}


def test_reset_with_a_named_key_takes_that_key_as_its_target() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    runtime.set_hd2d_light(window, ambient=0.1, sun_intensity=5.0, lamps=0.0)
    runtime.set_hd2d_light(window, reset=True, ambient=0.8, lamps=2.0)
    assert (renderer.settings.ambient, renderer.lighting.lamp_scale) == (0.8, 2.0)
    assert renderer.settings.sun_intensity == 1.0  # (the room's own)


def test_a_room_without_hd2d_has_no_light_to_change() -> None:
    assert runtime.set_hd2d_light(SimpleNamespace(hd2d_renderer=None), ambient=0.1) is False


def test_the_next_room_shows_its_own_light() -> None:
    window = _window()
    runtime.set_hd2d_light(window, seconds=3.0, ambient=0.1, lamps=0.0)
    runtime.advance_light(window.hd2d_renderer, 1.0)
    runtime.configure_scene(window, {})  # (a room loads: the last one's renderer, and its light, are let go)
    assert window.hd2d_renderer is None
    nxt = _window().hd2d_renderer
    window.hd2d_renderer = nxt  # (the next HD-2D room's own)
    runtime.advance_light(nxt, 3.0)
    assert (nxt.settings.ambient, nxt.lighting.lamp_scale) == (0.55, 1.0)


def _ticking(paused: bool) -> Any:
    window = mock.MagicMock()
    window.paused, window.game_over = paused, False
    fresh = _window().hd2d_renderer
    window.hd2d_renderer = fresh
    return window


@pytest.mark.parametrize("paused", [True, False])
def test_the_game_loop_eases_the_light_only_while_not_paused(paused: bool) -> None:
    window = _ticking(paused)
    renderer = window.hd2d_renderer
    renderer.update = lambda dt: None
    runtime.set_hd2d_light(window, seconds=1.0, ambient=0.15)
    with mock.patch.object(runtime, "refresh_structures"), mock.patch.object(tick, "shake_hd2d_camera"), \
            mock.patch.object(tick, "defeat"), mock.patch.object(tick, "scene_particles"), \
            mock.patch.object(tick, "water"), mock.patch.object(tick, "surface_fx"):
        tick.on_update(window, 0.5)
    assert renderer.settings.ambient == pytest.approx(0.55 if paused else 0.35)


def test_a_sun_eased_to_its_opposite_never_points_nowhere() -> None:
    window = _window()
    renderer = window.hd2d_renderer
    sun = renderer.settings.sun
    runtime.set_hd2d_light(window, sun=[-c for c in sun], seconds=2.0)
    runtime.advance_light(renderer, 1.0)  # (the midpoint: the straight mix is (0, 0, 0))
    assert sum(c * c for c in renderer.lighting.sun) == pytest.approx(1.0)
    runtime.advance_light(renderer, 1.0)
    assert renderer.settings.sun == pytest.approx(tuple(-c for c in sun))
