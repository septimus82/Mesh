"""TD3-T3b: one presentation clock (engine.environment) instead of seven, and the day/night hour kept apart.

- Only two clocks are written in engine/ and mesh_net/: ``EnvironmentState.time`` (engine/environment.py, its only
  writer ``advance``) and the gameplay hour (engine/day_night.py). An AST scan finds every accumulation of the old
  clocks' names; at the T3b base it found eight files (water, motion, the weather layer, the footprints, the 2D
  flicker, the dead LightSource routine, day/night and the wind heard).
- Each loop advances it once a frame: the game's tick, Studio's edit view, the online client's frame.
- ``enter_room`` restarts the room's reading, never the window's; each reader reads the reading it always read:
  the water, the weather and the footprints the room's; the decoration's motion, the 2D flicker and the wind heard
  the window's.
- The window's old names (``water_time``, ``motion_time``) pin those readings for a still picture, in either order.

The real game loop and Studio are checked in hidden windows by tests/test_environment_clock_gpu.py."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import environment, scene_particles, surface_fx, water
from engine.environment import EnvironmentState, environment_of

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
CLOCK_NAMES = {"time", "water_time", "motion_time", "_flicker_time", "_legacy_flicker_time", "_flicker_phase", "_hour"}


def _sources() -> list[tuple[str, ast.AST]]:
    out = []
    for root in ("engine", "mesh_net"):
        for path in sorted((REPO / root).rglob("*.py")):
            out.append((path.relative_to(REPO).as_posix(), ast.parse(path.read_text(encoding="utf-8-sig"))))
    return out


def _accumulations(tree: ast.AST) -> list[str]:
    """Each write of a clock's name that adds to it (``x.time += dt``, ``w.water_time = w.water_time + dt``)."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AugAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        adds = (isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add)) or any(
            isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) for n in ast.walk(node.value))
        for target in targets:
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", None)
            if name in CLOCK_NAMES and adds:
                found.append(f"{name}:{node.lineno}")
    return found


def test_two_clocks_are_kept_the_presentation_clock_and_the_day_night_hour() -> None:
    clocks = {rel: found for rel, tree in _sources() if (found := _accumulations(tree))}
    assert sorted(clocks) == ["engine/day_night.py", "engine/environment.py"], clocks
    assert [c.split(":")[0] for c in clocks["engine/environment.py"]] == ["time"], "one writer: advance"


def _advance_calls(tree: ast.AST) -> list[str]:
    """The functions (qualified names) that call ``engine.environment.advance``, once per call."""
    aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
               and n.module == "engine.environment" for a in n.names if a.name == "advance"}
    modules = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "engine"
               for a in n.names if a.name == "environment"}
    calls: list[str] = []

    def walk(node: ast.AST, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk(child, f"{scope}.{child.name}".lstrip("."))
                continue
            if isinstance(child, ast.Call):
                f = child.func
                if (isinstance(f, ast.Name) and f.id in aliases) or (
                        isinstance(f, ast.Attribute) and f.attr == "advance" and isinstance(f.value, ast.Name)
                        and f.value.id in modules):
                    calls.append(scope)
            walk(child, scope)

    walk(tree, "")
    return calls


def test_each_loop_advances_the_clock_once_a_frame_and_nothing_else_does() -> None:
    calls = sorted(f"{rel}::{scope}" for rel, tree in _sources() for scope in _advance_calls(tree))
    assert calls == ["engine/game_runtime/tick.py::on_update",
                     "engine/studio.py::Studio.on_update",
                     "engine/surface_fx.py::advance",  # (the old name's compatibility shim, until TD4; no engine caller)
                     "mesh_net/scene_client.py::SceneView.draw"], calls
    shim_callers = [rel for rel, tree in _sources() for n in ast.walk(tree)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "advance"
                    and isinstance(n.func.value, ast.Name) and n.func.value.id in {"surface_fx", "fx"}]
    assert not shim_callers, shim_callers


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

    window = _room_at(10.0, 7.0, water_steps=[])
    water.add_step(window, 1.0, 2.0)
    assert window.water_steps == [(1.0, 2.0, 3.0)]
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
    flat = _room_at(10.0, 7.5, hd2d_renderer=None, scene_particles=SimpleNamespace(time=0.0))
    scene_particles.follow_clock(flat)
    assert flat.scene_particles.time == 2.5
    layer = SimpleNamespace(time=0.0)
    hd2d = _room_at(10.0, 6.0, hd2d_renderer=SimpleNamespace(particles=layer), scene_particles=None)
    scene_particles.follow_clock(hd2d)
    assert layer.time == 4.0


def test_footprints_are_made_and_fade_by_the_room_s_clock() -> None:
    window = _room_at(30.0, 29.0, surface_marks=None)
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


def test_the_online_client_moves_the_clock_once_a_frame_and_its_lights_flicker_at_it(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from mesh_net.scene_client import SceneView

    advanced: list[float] = []
    real = environment.advance
    monkeypatch.setattr(environment, "advance", lambda window, dt: (advanced.append(dt), real(window, dt)))
    flicker: list[float] = []
    window = SimpleNamespace(hd2d_renderer=None, scene_particles=None, surface_marks=None, on_draw=lambda: None,
                             lighting=SimpleNamespace(update=lambda dt, now: flicker.append(now)))
    view = SimpleNamespace(window=window, scene=SimpleNamespace(
        entities=SimpleNamespace(apply_pending_ops=lambda scene: None), update=lambda dt: None))
    for _ in range(3):
        SceneView.draw(view, 0.25)  # type: ignore[arg-type]
    assert advanced == [0.25, 0.25, 0.25] and flicker == [0.25, 0.5, 0.75]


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
    window = SimpleNamespace(audio=AudioManager(), hd2d_renderer=None, scene_particles=None,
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
