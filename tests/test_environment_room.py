"""TD3-T3b PR3b: the room shown's own environment (``engine.environment.RoomEnvironment``, ``window.environment.room``).

- A room starts with none of the last room's: ``enter_room`` replaces its water surfaces and ripples, its campfires, a 2D
  room's weather and water layers (with their messages) and its footprints, while the window's clock runs on.
- Each effect reads the room's own, never a window attribute of the old names (each stand-in window here also carries
  a decoy under the old name, so a reader that went back to the window would read the decoy).

The room load that frees the last room's GPU layers and then calls ``enter_room`` is engine.scene_lifecycle_controller.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import environment, fire, scene_particles, surface_fx, water
from engine.environment import EnvironmentState, environment_of

pytestmark = pytest.mark.fast

CORNERS = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0))


def _thing(x: float = 0.0) -> Any:
    return SimpleNamespace(center_x=x, center_y=0.0, mesh_entity_data={})


def _rain(time: float = 0.0) -> Any:
    rain = SimpleNamespace(preset="rain", count=3000, speed=1.0)
    return SimpleNamespace(effects=(rain,), enabled=[True], gate_flags=(), time=time, release=lambda: None)


def _decoys() -> dict[str, Any]:
    """The old window names, each holding something no reader of the room's own may see."""
    marks = surface_fx.Marks()
    marks.prints.append((0.0, 99.0, 1.0, (1.0, 1.0, 1.0), CORNERS))
    return {"water_bodies": [water.Body(_thing(-1.0), water.PRESETS["puddle"])], "water_steps": [(9.0, 9.0, 9.0)],
            "campfires": [fire.Hearth(_thing(-1.0), fire.Fire())], "scene_particles": _rain(), "surface_marks": marks,
            "scene_water": SimpleNamespace(release=lambda: None), "scene_water_error": "decoy",
            "scene_particles_error": "decoy", "scene_particles_notice": "decoy"}


def test_a_room_starts_with_none_of_the_last_room_s_environment() -> None:
    window = SimpleNamespace()
    environment.advance(window, 4.0)
    water.register(window, _thing(), water.PRESETS["puddle"])
    water.add_step(window, 1.0, 2.0)
    fire.register(window, _thing(), fire.Fire())
    surface_fx.add_print(window, CORNERS, (0.1, 0.2, 0.3), 0.5, 60.0)
    last = environment_of(window).room
    last.particles, last.particles_error, last.particles_notice = _rain(), "bad", "indoors"
    last.water, last.water_error = SimpleNamespace(), "refused"
    assert water.bodies_of(window) and fire.fires_of(window) and last.water_steps and last.marks.prints

    environment.enter_room(window)
    room = environment_of(window).room
    assert (room.water_bodies, room.water_steps, room.campfires) == ([], [], []), "no water or campfires of the last"
    assert (room.water, room.water_error) == (None, None), "no 2D water layer, nor why it was off"
    assert (room.particles, room.particles_error, room.particles_notice) == (None, None, None), "nor its weather"
    assert room.marks is None, "nor its footprints"
    assert not water.bodies_of(window) and not fire.fires_of(window)
    assert environment_of(window).time == 4.0, "the window's clock runs on"
    assert last.water_bodies and last.campfires and last.marks.prints, "the last room's own is left as it was"


def test_the_water_and_campfires_register_with_the_room_shown() -> None:
    window = SimpleNamespace(**_decoys())
    pond, logs = _thing(1.0), _thing(2.0)
    water.register(window, pond, water.PRESETS["pond"])
    fire.register(window, logs, fire.Fire())
    fire.register(window, logs, fire.Fire(size=1.5))  # (its behaviour again: it replaces its old fire)
    assert [b.entity for b in water.bodies_of(window)] == [pond]
    assert [(h.entity, h.fire.size) for h in fire.fires_of(window)] == [(logs, 1.5)]
    assert len(window.water_bodies) == 1 and len(window.campfires) == 1, "the window's old names untouched"


def test_ripples_and_footprints_are_the_room_s_and_follow_its_clock() -> None:
    window = SimpleNamespace(environment=EnvironmentState(time=12.0, room_epoch=10.0), **_decoys())
    water.add_step(window, 3.0, 4.0)
    assert environment_of(window).room.water_steps == [(3.0, 4.0, 2.0)] and window.water_steps == [(9.0, 9.0, 9.0)]
    surface_fx.add_print(window, CORNERS, (0.1, 0.2, 0.3), 0.5, 1.0)
    marks = surface_fx.marks_of(window)
    assert marks is environment_of(window).room.marks and marks is not window.surface_marks
    environment.advance(window, 1.5)
    surface_fx.follow_clock(window)
    assert marks.time == 3.5 and not marks.prints, "faded on the room's clock"
    assert window.surface_marks.time == 0.0 and window.surface_marks.prints, "the decoy untouched"


def test_a_2d_room_s_weather_is_the_room_s() -> None:
    window = SimpleNamespace(hd2d_renderer=None, ctx=None, environment=EnvironmentState(time=8.0, room_epoch=6.0),
                             **_decoys())
    assert water.room_rain(window) == 0.0, "no weather in this room (the decoy's rain isn't its)"
    layer = environment_of(window).room.particles = _rain()
    assert water.room_rain(window) == 1.0
    scene_particles.follow_clock(window)
    assert layer.time == 2.0 and window.scene_particles.time == 0.0
    scene_particles.configure(window, {"particles": [{"preset": "hail"}]})  # (bad settings: said, not shown)
    room = environment_of(window).room
    assert room.particles is None and "preset must be one of" in room.particles_error
    assert window.scene_particles_error == "decoy"
    scene_particles.configure(window, {"particles": [{"preset": "rain"}], "weather_exposure": "indoor"})
    assert "its rain is not shown" in room.particles_notice and window.scene_particles_notice == "decoy"


class _Matrix:
    def __matmul__(self, other: Any) -> tuple[float, ...]:
        return ()


def test_a_2d_room_draws_its_own_water_and_weather_layers() -> None:
    drawn: dict[str, Any] = {}
    weather: list[Any] = []
    window = SimpleNamespace(hd2d_renderer=None, ctx=SimpleNamespace(projection_matrix=_Matrix(), view_matrix=_Matrix()),
                             width=640, height=320, camera=SimpleNamespace(position=(320.0, 160.0), zoom=1.0),
                             environment=EnvironmentState(time=5.0, room_epoch=4.0), **_decoys())
    room = environment_of(window).room
    room.water = SimpleNamespace(set_bodies=lambda b: drawn.update(bodies=b), draw_2d=lambda vp, **k: drawn.update(k))
    room.particles = SimpleNamespace(effects=(), enabled=[], bounds=(0.0, 0.0, 20.0, 10.0),
                                     draw_2d=lambda *a: weather.append(a))
    pond = _thing(1.0)
    water.register(window, pond, water.PRESETS["puddle"])
    water.add_step(window, 1.0, 1.0)
    water.draw_2d(window)
    assert [b.entity for b in drawn["bodies"]] == [pond] and drawn["steps"] == [(1.0, 1.0, 1.0)]
    assert drawn["time"] == 1.0 and drawn["rain"] == 0.0
    scene_particles.draw_2d(window)
    assert len(weather) == 1, "the room's weather layer drawn"


def test_an_hd2d_room_s_water_draws_the_room_s_ripples() -> None:
    from engine.hd2d.renderer import Hd2dRenderer

    window = SimpleNamespace(environment=EnvironmentState(time=10.0, room_epoch=7.0), **_decoys())
    water.add_step(window, 1.0, 2.0)
    drawn: dict[str, Any] = {}
    layer = SimpleNamespace(set_bodies=lambda b: None, set_rivers=lambda r: None, set_terrain=lambda t, v: None,
                            draw_calls=0, feet=[], draw_3d=lambda *a, **k: drawn.update(k))
    renderer = SimpleNamespace(
        window=window, water=layer, last_vp=None, particles=None, terrain=None, terrain_version=0, draw_calls=0,
        settings=SimpleNamespace(rivers=(), sky=(0.5, 0.6, 0.7), water_reflections=False), lighting=None,
        sun_light=lambda: (1.0, 1.0, 1.0), _draw_spray=lambda *a: None)
    Hd2dRenderer._draw_water_now(renderer, water, [], (), SimpleNamespace(eye=lambda: (0.0, 0.0, 0.0)), None, False, [])
    assert drawn["steps"] == [(1.0, 2.0, 3.0)] and drawn["time"] == 3.0


def test_the_room_s_layers_are_freed_and_forgotten() -> None:
    freed: list[str] = []
    window = SimpleNamespace(**_decoys())
    room = environment_of(window).room
    room.water = SimpleNamespace(release=lambda: freed.append("water"))
    room.particles = SimpleNamespace(release=lambda: freed.append("weather"))
    surface_fx.marks_of(window).layer = SimpleNamespace(release=lambda: freed.append("marks"))
    water.release(window)
    scene_particles.release(window)
    surface_fx.release(window)
    assert freed == ["water", "weather", "marks"]
    assert room.water is None and room.particles is None and room.marks.layer is None
    water.release(window)  # (a second time: nothing)
    scene_particles.release(window)
    surface_fx.release(window)
    assert freed == ["water", "weather", "marks"]


def test_studio_tells_a_2d_room_s_weather_and_water_messages_from_the_room() -> None:
    from engine.studio import Studio

    said: list[str] = []
    window = SimpleNamespace(hd2d_renderer=None, **_decoys())
    room = environment_of(window).room
    room.particles_error, room.particles_notice, room.water_error = "bad preset", "indoors", "water: refused"
    studio = SimpleNamespace(window=window, project=SimpleNamespace(current="start"),
                             _say=lambda text, ok: said.append(text))
    for _ in range(4):  # (one message a call, each once)
        Studio._weather_message(studio)  # type: ignore[arg-type]
    assert said == ["Weather is off in this room: bad preset", "Water is off in this room: water: refused", "indoors"]
