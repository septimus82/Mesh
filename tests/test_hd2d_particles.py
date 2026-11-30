"""#780: an HD-2D room draws the room's effect particles (engine.particles) where their emitters stand. Headless: the
position rule (engine.hd2d.renderer.particle_point) and where each particle gets its emitter's anchor. On the GPU:
tests/test_hd2d_particles_gpu.py."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.behaviours.particle_emitter import ParticleEmitter
from engine.game_runtime import events
from engine.hd2d.renderer import PARTICLE_NUDGE, particle_point
from engine.particles import ParticleManager
from engine.particles_core import ParticleData, ParticleSystem, anchor_of

M = 32.0  # px a metre


def _particle(x: float, y: float, base: tuple[float, float] | None = None) -> ParticleData:
    p = ParticleData(x=x, y=y, vx=0.0, vy=0.0)
    if base is not None:
        p.base_y, p.base_z = base
    return p


def _never(_x: float, _y: float) -> float:
    raise AssertionError("an anchored particle never asks for the floor under it")


def test_a_particle_is_a_pixel_of_its_emitters_billboard() -> None:
    # Above the feet line: it rises from the emitter's floor, stretched as the billboard is; x is the map's.
    assert particle_point(_particle(64.0, 116.0, (100.0, 0.0)), 2.0, 1.5, _never, 0.1) == pytest.approx(
        (2.0, 100.0 / M - PARTICLE_NUDGE, 1.0))
    # The same on a 1 m platform: 1 m higher, nothing else.
    assert particle_point(_particle(64.0, 116.0, (100.0, 32.0)), 2.0, 1.5, _never, 0.1) == pytest.approx(
        (2.0, 100.0 / M - PARTICLE_NUDGE, 2.0))
    # Right at the feet line: its picture rests on the floor (half its height up), never in it.
    assert particle_point(_particle(64.0, 100.0, (100.0, 32.0)), 2.0, 1.5, _never, 0.25)[2] == pytest.approx(1.25)
    # Below the feet line: on the emitter's floor, towards the camera (south), 1 / sin(pitch) as far.
    assert particle_point(_particle(64.0, 90.0, (100.0, 32.0)), 2.0, 1.5, _never, 0.25) == pytest.approx(
        (2.0, (100.0 - 15.0) / M - PARTICLE_NUDGE, 1.25))


def test_a_particle_with_no_emitter_stands_on_the_floor_where_it_is() -> None:
    asked = []

    def floor(x: float, y: float) -> float:
        asked.append((x, y))
        return 64.0

    assert particle_point(_particle(96.0, 160.0), 2.0, 1.5, floor, 0.1) == pytest.approx((3.0, 5.0, 2.1))
    assert asked == [(96.0, 160.0)]


def test_the_effects_bursts_carry_their_anchor_and_draw_the_same_numbers() -> None:
    keeper = SimpleNamespace(bottom=40.0, mesh_entity_data={"elevation": 32})
    assert anchor_of(keeper) == (40.0, 32.0)
    assert anchor_of(SimpleNamespace(mesh_entity_data={})) is None  # (no picture box)
    assert anchor_of(SimpleNamespace(bottom=8.0)) == (8.0, 0.0)
    for emit in ("emit_hit_effect", "emit_collect_effect", "emit_death_effect"):
        plain, anchored = (ParticleManager(SimpleNamespace(particle_seed=7)) for _ in range(2))
        getattr(plain, emit)(10.0, 20.0)
        getattr(anchored, emit)(10.0, 20.0, anchor=keeper)
        assert {(p.base_y, p.base_z) for p in anchored.system.particles} == {(40.0, 32.0)}, emit
        assert {p.base_y for p in plain.system.particles} == {None}, emit
        # the same burst: anchoring changes nothing a 2D room sees
        assert [(p.x, p.y, p.vx, p.vy, p.life) for p in plain.system.particles] == [
            (p.x, p.y, p.vx, p.vy, p.life) for p in anchored.system.particles], emit


def test_an_emitter_anchors_its_particles_where_its_entity_stands() -> None:
    window = SimpleNamespace(particle_system=ParticleSystem())
    entity = SimpleNamespace(center_x=50.0, center_y=34.0, bottom=10.0, mesh_entity_data={"elevation": 64.0})
    ParticleEmitter(entity, window, mode="burst", count=3, offset=[0.0, 20.0], speed_min=0.0, speed_max=0.0).update(1 / 60)
    particles = window.particle_system.particles
    assert len(particles) == 3
    assert {(p.base_y, p.base_z) for p in particles} == {(10.0, 64.0)}
    assert {p.y for p in particles} == {54.0}  # (its offset: higher up its entity's picture, in HD-2D)


def test_hits_and_pickups_are_anchored_to_who_they_happen_to() -> None:
    hero = SimpleNamespace(center_x=100.0, center_y=124.0, bottom=100.0, mesh_entity_data={"elevation": 32.0})
    sprites = {"Hero": hero}
    manager = ParticleManager(SimpleNamespace(particle_seed=3))
    window = SimpleNamespace(particle_manager=manager,
                             scene_controller=SimpleNamespace(find_sprite_by_name=sprites.get))
    events.on_damage_event(window, SimpleNamespace(payload={"target": "Hero"}))
    events.on_collectible_event(window, SimpleNamespace(payload={"position": (110.0, 120.0), "collector": "Hero"}))
    events.on_collectible_event(window, SimpleNamespace(payload={"position": (10.0, 20.0), "collector": "<unnamed>"}))
    hits, picked, unknown = manager.system.particles[:8], manager.system.particles[8:20], manager.system.particles[20:]
    assert {(p.base_y, p.base_z) for p in hits + picked} == {(100.0, 32.0)}
    assert len(unknown) == 12 and {p.base_y for p in unknown} == {None}  # (no collector: on the floor where it is)
