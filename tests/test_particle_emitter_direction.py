"""E39 (#806): a ParticleEmitter can aim (angle_deg, spread_deg), pull (gravity: negative rises) and be carried by the
room's wind; with none of those keys it is the same radial emitter, drawing the same random numbers."""

from __future__ import annotations

import math
import random
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.particle_emitter import ParticleEmitter, validate_particle_emitter_config
from engine.particles_core import ParticleSystem, spawn_radial_particles
from engine.wind import Wind

pytestmark = pytest.mark.fast


def _emit(window: Any = None, entity: Any = None, **config: Any) -> list[Any]:
    window = window or SimpleNamespace(particle_system=ParticleSystem())
    entity = entity or SimpleNamespace(center_x=100.0, center_y=50.0, bottom=40.0, mesh_entity_data={})
    config = {"mode": "burst", "count": 200, "speed_min": 1.0, "speed_max": 3.0, "life_min": 5.0, "life_max": 6.0,
              "seed": "7", **config}
    ParticleEmitter(entity, window, **config).update(1 / 60)
    return window.particle_system.particles


def test_default_is_the_old_radial_emitter_with_the_same_random_stream() -> None:
    new = _emit()
    rng = random.Random(7)
    old = spawn_radial_particles(rng, count=200, x=100.0, y=50.0, speed_min=1.0, speed_max=3.0, life_min=5.0,
                                 life_max=6.0, size=4.0, color=(255, 255, 255))
    assert [(p.vx, p.vy, p.life) for p in new] == [(p.vx, p.vy, p.life) for p in old]
    assert all(p.gravity_y == 0.0 and p.floor is None for p in new)
    golden = [(-0.582436787, 1.164124554), (1.860865935, 0.910705264), (1.882557578, 0.718111406),
              (-1.042085428, 0.461517904)]  # (seed 7, as the engine drew them before the aim keys)
    got = [v for p in _emit(count=4) for v in (p.vx, p.vy)]
    assert got == pytest.approx([v for pair in golden for v in pair], abs=1e-8)
    assert any(p.vy < 0 for p in new) and any(p.vy > 0 for p in new)


def test_angle_and_spread_aim_the_cone() -> None:
    ps = _emit(angle_deg=90.0, spread_deg=40.0)
    angles = [math.degrees(math.atan2(p.vy, p.vx)) for p in ps]
    assert all(70.0 - 1e-6 <= a <= 110.0 + 1e-6 for a in angles) and max(angles) - min(angles) > 30.0
    east = _emit(angle_deg=0.0, spread_deg=0.0)
    assert all(p.vx > 0 and abs(p.vy) < 1e-9 for p in east)


def test_negative_gravity_rises_and_positive_falls_and_an_aimed_one_rests_on_its_floor() -> None:
    system = ParticleSystem()
    window = SimpleNamespace(particle_system=system)
    _emit(window, count=1, angle_deg=90.0, speed_min=0.0, speed_max=0.0, gravity=-0.05)
    _emit(window, count=1, angle_deg=90.0, speed_min=0.0, speed_max=0.0, gravity=0.05, offset=[0.0, 30.0])
    rising, falling = system.particles
    for _ in range(120):
        system.update(1 / 60)
    assert rising.y > 50.0 + 100.0  # climbs, faster as it goes
    assert falling.y == 40.0 == falling.floor and falling.vy == 0.0  # lands on the feet line, never below it
    free = _emit(count=1, speed_min=0.0, speed_max=0.0, gravity=0.05)[0]
    assert free.floor is None  # (an unaimed emitter has no floor: as before)


def test_the_rooms_wind_carries_a_particle_only_when_asked() -> None:
    calm = SimpleNamespace(particle_system=ParticleSystem(), hd2d_renderer=SimpleNamespace(wind=Wind(3.0, 0.0, 0.0)))
    plain = _emit(calm, count=1, angle_deg=90.0, speed_min=0.0, speed_max=0.0)[0]
    assert plain.vx == pytest.approx(0.0, abs=1e-9)
    windy = SimpleNamespace(particle_system=ParticleSystem(), hd2d_renderer=SimpleNamespace(wind=Wind(3.0, 0.0, 0.0)))
    blown = _emit(windy, count=1, angle_deg=90.0, speed_min=0.0, speed_max=0.0, wind=1.0)[0]
    assert blown.vx == pytest.approx(3.0 * 32.0 / 60.0)  # 3 m/s east, as px a frame
    none = SimpleNamespace(particle_system=ParticleSystem())  # (a 2D room: no wind to read)
    assert _emit(none, count=1, speed_min=0.0, speed_max=0.0, wind=1.0)[0].vx == 0.0


def test_bad_values_are_refused() -> None:
    assert validate_particle_emitter_config({"angle_deg": 90, "gravity": -0.1, "wind": 0.5}) == []
    for key in ("angle_deg", "spread_deg", "gravity", "wind"):
        assert validate_particle_emitter_config({key: "up"})


def test_only_the_winds_east_part_moves_a_particle_so_ash_still_falls_in_a_north_east_wind() -> None:
    window = SimpleNamespace(particle_system=ParticleSystem(), hd2d_renderer=SimpleNamespace(wind=Wind(3.0, 25.0, 0.0)))
    ash = _emit(window, count=1, angle_deg=270.0, speed_min=0.0, speed_max=0.0, gravity=0.004, wind=1.0, offset=[0.0, 80.0])[0]
    assert ash.vx > 0.0 and ash.vy == 0.0  # (north is height in HD-2D: left out)
    start = ash.y
    for _ in range(300):
        window.particle_system.update(1 / 60)
    assert ash.y < start and ash.y >= 40.0


def test_a_horizontal_jet_flies_on_past_the_feet_line_and_one_born_below_it_is_not_frozen() -> None:
    system = ParticleSystem()
    window = SimpleNamespace(particle_system=system)
    _emit(window, count=1, angle_deg=0.0, speed_min=2.0, speed_max=2.0, offset=[0.0, -10.0])  # born below (y 40)
    _emit(window, count=1, angle_deg=0.0, speed_min=2.0, speed_max=2.0)  # jet at y 50, above its floor
    _emit(window, count=1, angle_deg=90.0, speed_min=1.0, speed_max=1.0, offset=[0.0, -20.0])  # below, moving up
    _emit(window, count=1, angle_deg=180.0, speed_min=2.0, speed_max=2.0, gravity=0.01)  # thrown, then pulled down
    jet_low, jet, below_up, arc = system.particles
    for _ in range(10):
        system.update(1 / 60)
    assert jet.x == pytest.approx(100.0 - 0.0 + 20.0) and jet_low.x == pytest.approx(120.0) and jet.y == 50.0
    assert below_up.y == pytest.approx(30.0 + 10.0) and below_up.vy == 1.0
    for _ in range(300):
        system.update(1 / 60)
    assert arc.y == 40.0 and arc.vx == 0.0  # (pulled down: it landed and settled)


def test_wind_outside_zero_to_one_is_refused() -> None:
    assert validate_particle_emitter_config({"wind": 1.0}) == [] and validate_particle_emitter_config({"wind": 0}) == []
    assert validate_particle_emitter_config({"wind": 1.5}) and validate_particle_emitter_config({"wind": -0.1})


def test_a_plain_emitter_validates_with_no_warnings_and_is_radial() -> None:
    from engine.scene_loader import SceneLoader

    for entity in ({"behaviours": ["ParticleEmitter"]},
                   {"behaviours": ["ParticleEmitter"], "behaviour_config": {"ParticleEmitter": {"rate": 5}}}):
        report = SceneLoader().validate_entity({"name": "e", "x": 0, "y": 0, **entity})
        assert not report.errors and not report.warnings, report.warnings
    window = SimpleNamespace(particle_system=ParticleSystem())
    plain = SimpleNamespace(center_x=0.0, center_y=0.0, bottom=0.0, mesh_entity_data={})
    ParticleEmitter(plain, window, mode="burst", count=50).update(1 / 60)
    assert all(p.floor is None for p in window.particle_system.particles)


def test_an_emitter_added_by_the_authoring_ops_sprays_every_way() -> None:
    from engine import project_ops as ops

    scene = {"entities": [{"id": "e1", "name": "Sparks", "x": 0, "y": 0}]}
    config = ops.find_entity(ops.add_behaviour(scene, "e1", "ParticleEmitter"), "e1")["behaviour_config"]["ParticleEmitter"]
    assert "angle_deg" not in config  # (Studio, MCP and the AI write no angle: it would aim it east)
    assert all(p.floor is None for p in _emit(**{**config, "mode": "burst", "count": 20}))
    assert all(p.floor is None for p in _emit(angle_deg=None))  # (an explicit null is not aimed either)


def test_glow_marks_its_particles_and_is_off_by_default() -> None:
    assert all(p.glow for p in _emit(count=3, glow=True)) and not any(p.glow for p in _emit(count=3))
