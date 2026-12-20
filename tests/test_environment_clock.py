"""TD3-T3b: one presentation clock (engine.environment) instead of seven, and the day/night hour kept apart.

- Only two clocks are written, and each loop advances the presentation clock once a frame: the AST scans are in
  tests/test_environment_clock_scan.py.
- ``enter_room`` restarts the room's reading, never the window's; each reader reads the reading it always read:
  the water, the weather and the footprints the room's; the decoration's motion, the 2D flicker and the wind heard
  the window's.
- The window's old names (``water_time``, ``motion_time``) pin those readings for a still picture, in either order.

The real game loop and Studio are checked in hidden windows by tests/test_environment_clock_gpu.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import environment, scene_particles, surface_fx, water
from engine.environment import EnvironmentState, environment_of

pytestmark = pytest.mark.fast

def test_the_clock_never_steps_back_and_a_room_restarts_only_its_own_reading() -> None:
    window = SimpleNamespace()
    environment.advance(window, 2.5)
    environment.advance(window, -1.0)  # (a bad step: nothing)
    env = environment_of(window)
    assert (env.time, env.room_time) == (2.5, 2.5)
    environment.enter_room(window)
    assert (env.time, env.room_time) == (2.5, 0.0), "the window's clock runs on; the room's starts at 0"
    environment.advance(window, 0.75)
    assert (env.time, env.room_time) == (3.25, 0.75)
    assert environment_of(window) is env, "one per window"


@pytest.mark.parametrize("motion_first", [True, False])
def test_the_window_s_old_names_pin_each_reading_in_either_order(motion_first: bool) -> None:
    from engine.game import GameWindow

    window = SimpleNamespace()
    environment.advance(window, 17.3)
    environment.enter_room(window)
    environment.advance(window, 4.1)
    pins = [(GameWindow.motion_time, 12.5), (GameWindow.water_time, 3.0)]
    for prop, value in pins if motion_first else pins[::-1]:
        prop.fset(window, value)
    assert (GameWindow.motion_time.fget(window), GameWindow.water_time.fget(window)) == (12.5, 3.0)
    environment.advance(window, 0.5)
    assert (GameWindow.motion_time.fget(window), GameWindow.water_time.fget(window)) == (13.0, 3.5)


# ---------------------------------------------------------------------------- each reader, on its reading
def _room_at(time: float, room_epoch: float, **attributes: Any) -> Any:
    return SimpleNamespace(environment=EnvironmentState(time=time, room_epoch=room_epoch), **attributes)


def test_the_water_stamps_and_draws_at_the_room_s_clock() -> None:
    from engine.hd2d.renderer import Hd2dRenderer

    window = _room_at(10.0, 7.0)
    water.add_step(window, 1.0, 2.0)
    assert environment_of(window).room.water_steps == [(1.0, 2.0, 3.0)]
    drawn: dict[str, Any] = {}
    sprayed: list[float] = []
    layer = SimpleNamespace(set_bodies=lambda b: None, set_rivers=lambda r: None, set_terrain=lambda t, v: None,
                            draw_calls=0, feet=[(0, 0, 0, 0, 0, 0, 0, 1.0)],
                            draw_3d=lambda *a, **k: drawn.update(k))
    renderer = SimpleNamespace(
        window=window, water=layer, last_vp=None, particles=None, terrain=None, terrain_version=0, draw_calls=0,
        settings=SimpleNamespace(rivers=(), sky=(0.5, 0.6, 0.7), water_reflections=False), lighting=None,
        sun_light=lambda: (1.0, 1.0, 1.0), wind=SimpleNamespace(vector=(0.0, 0.0), gust=0.0),
        spray_particles=SimpleNamespace(draw_calls=0, draw_spray=lambda vp, cam, feet, t, *a: sprayed.append(t)))
    renderer._draw_spray = lambda *a: Hd2dRenderer._draw_spray(renderer, *a)
    Hd2dRenderer._draw_water_now(renderer, water, [], (), SimpleNamespace(eye=lambda: (0.0, 0.0, 0.0)), None, False, [])
    assert drawn["time"] == 3.0 and sprayed == [3.0], (drawn.get("time"), sprayed)


def test_the_weather_follows_the_room_s_clock_in_2d_and_hd2d_rooms() -> None:
    flat = _room_at(10.0, 7.5, hd2d_renderer=None)
    environment_of(flat).room.particles = SimpleNamespace(time=0.0)  # (a 2D room's layer: the room's own)
    scene_particles.follow_clock(flat)
    assert environment_of(flat).room.particles.time == 2.5
    layer = SimpleNamespace(time=0.0)
    hd2d = _room_at(10.0, 6.0, hd2d_renderer=SimpleNamespace(particles=layer))
    scene_particles.follow_clock(hd2d)
    assert layer.time == 4.0


def test_footprints_are_made_and_fade_by_the_room_s_clock() -> None:
    window = _room_at(30.0, 29.0)
    corners = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0))
    surface_fx.add_print(window, corners, (0.1, 0.2, 0.3), 0.5, 2.0)
    marks = surface_fx.marks_of(window)
    assert marks.prints[0][0] == 1.0, "born at the room's clock"
    window.environment.time = 31.5  # 1.5 s of its 2 s
    surface_fx.follow_clock(window)
    assert marks.time == 2.5 and len(marks.prints) == 1
    window.environment.time = 32.0
    surface_fx.follow_clock(window)
    assert not marks.prints, "faded: dropped"


def test_the_decoration_the_2d_flicker_and_the_wind_heard_read_the_window_s_clock() -> None:
    import engine.lighting as lighting
    from engine.hd2d.renderer import Hd2dRenderer

    window = _room_at(40.0, 39.0)
    assert Hd2dRenderer.motion_time.fget(SimpleNamespace(window=window)) == 40.0
    manager = object.__new__(lighting.LightManager)
    manager.enabled, manager._layer, manager._dynamic_handles, manager._flicker_lights = True, object(), [], []
    manager._flicker_time = 0.0
    manager.update(1 / 60, 40.0)
    assert manager._flicker_time == 40.0
    manager.enabled = False
    manager.update(1 / 60, 41.0)
    assert manager._flicker_time == 40.0, "lights off: not touched"


def test_the_online_client_moves_the_clock_once_a_frame_and_its_weather_footprints_and_lights_follow(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner Q4: the online client animates the room's weather and fades its footprints as single-player does, on the
    room's clock (here 5 s into the session, the room just entered), and its lights flicker on the window's."""
    from mesh_net.scene_client import SceneView

    advanced: list[float] = []
    real = environment.advance
    monkeypatch.setattr(environment, "advance", lambda window, dt: (advanced.append(dt), real(window, dt)))
    flicker: list[float] = []
    weather = SimpleNamespace(time=0.0)
    window = _room_at(5.0, 5.0, hd2d_renderer=None, on_draw=lambda: None,
                      lighting=SimpleNamespace(update=lambda dt, now: flicker.append(now)))
    environment_of(window).room.particles = weather
    corners = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0))
    surface_fx.add_print(window, corners, (0.1, 0.2, 0.3), 0.5, 0.6)  # (made at the room's 0 s, fades by 0.6 s)
    marks = surface_fx.marks_of(window)
    view = SimpleNamespace(window=window, scene=SimpleNamespace(
        entities=SimpleNamespace(apply_pending_ops=lambda scene: None), update=lambda dt: None))
    seen = []
    for _ in range(3):
        SceneView.draw(view, 0.25)  # type: ignore[arg-type]
        seen.append((weather.time, marks.time, len(marks.prints)))
    assert advanced == [0.25, 0.25, 0.25] and flicker == [5.25, 5.5, 5.75]
    assert seen == [(0.25, 0.25, 1), (0.5, 0.5, 1), (0.75, 0.75, 0)], seen  # the room's clock, not the window's 5 s


# ---------------------------------------------------------------------------- the wind heard (owner Q2)
def test_the_wind_heard_holds_while_the_clock_does_and_swells_as_it_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.audio as audio_mod
    from engine import sound_emitters as se
    from engine.audio import AudioManager
    from tests.test_audio_buses_and_scene_music import Backend

    fake = Backend()
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "Sound", fake.sound)
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "stop_sound", fake.stop)
    monkeypatch.setattr(audio_mod, "resolve_path", lambda p: p)
    player = SimpleNamespace(center_x=0.0, center_y=0.0, mesh_entity_data={"id": "", "elevation": 0.0}, sprite_lists=[1])
    window = SimpleNamespace(audio=AudioManager(), hd2d_renderer=None,
                             scene_controller=SimpleNamespace(_find_player_sprite=lambda: player))
    se.reset(window, "room", {"weather_sounds": {"wind": "assets/ambience/wind_loop.wav"},
                              "wind": {"speed": 9.0, "gust": 0.9}})
    environment.advance(window, 3.0)

    def frames(n: int, *, clock: bool) -> list[float]:
        levels = []
        for _ in range(n):
            window.audio.update(1 / 60)
            if clock:
                environment.advance(window, 1 / 60)
            se.update(window, 1 / 60)
            levels.append(window.audio._loops["weather:wind"].volume)
        return levels

    frames(600, clock=False)  # paused (or the game over): the clock holds, the loudness settles and stays
    held = frames(120, clock=False)
    assert max(held) - min(held) < 1e-6, (min(held), max(held))
    running = frames(1200, clock=True)  # playing: the gusts seen are the gusts heard
    assert max(running) - min(running) > 0.05
