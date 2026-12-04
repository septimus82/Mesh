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
    free = _emit(angle_deg=None, count=1, speed_min=0.0, speed_max=0.0, gravity=0.05)[0]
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
