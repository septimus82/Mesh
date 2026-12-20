"""SurfaceFX (footstep effects): step timing, what is underfoot, the marks a step leaves, the wet trail out of water,
the caps and the room reset. Pure: no window, no arcade, no files (engine.surface_fx; the behaviour on stand-ins)."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import pytest

from engine import surface_fx as fx
from engine import water as water_mod
from engine.behaviours.surface_fx import SurfaceFX
from engine.environment import EnvironmentState, RoomEnvironment, enter_room, environment_of
from engine.hd2d.terrain import Terrain

pytestmark = [pytest.mark.fast]

DT = 1.0 / 60.0


def _walk(clock: fx.StepClock, step: tuple[float, float], frames: int) -> int:
    return sum(clock.advance(math.hypot(*step), DT) for _ in range(frames))


# --- step timing ------------------------------------------------------------------------------------------------

def test_a_step_every_stride_walked_the_first_half_a_stride_in() -> None:
    clock = fx.StepClock(16.0)
    assert _walk(clock, (2.0, 0.0), 4) == 1  # (8 px: half a stride)
    assert _walk(clock, (2.0, 0.0), 80) == 10  # (160 px more: ten strides)


def test_diagonal_walking_steps_by_distance_like_straight() -> None:
    d = 2.0 / math.sqrt(2.0)
    assert _walk(fx.StepClock(16.0), (d, d), 85) == _walk(fx.StepClock(16.0), (2.0, 0.0), 85) == 11


def test_standing_turning_on_the_spot_and_creeping_make_no_steps_and_keep_the_stride() -> None:
    clock = fx.StepClock(16.0)
    assert _walk(clock, (2.0, 0.0), 3) == 0  # 6 px towards the first step (at 8)
    assert _walk(clock, (0.0, 0.0), 120) == 0  # stopped (or turning where it stands: no movement)
    assert _walk(clock, (0.2, 0.0), 200) == 0  # 12 px/s for 40 px (past the step): slower than walking, none
    assert clock.advance(2.0, DT)  # walking on: the step it was nearly at (the creeping counted for nothing)
    assert _walk(fx.StepClock(16.0), (2.0, 0.0), 20) >= 2  # (the same 40 px walked: steps)


def test_a_jump_is_not_a_step_and_a_slow_frame_is_one_step() -> None:
    clock = fx.StepClock(16.0)
    assert not clock.advance(200.0, DT)  # a door, a respawn
    assert clock.travelled == 8.0
    assert clock.advance(60.0, DT) and not clock.advance(4.0, DT)  # (a hitch: one step, never a burst)


def test_contact_frames_time_the_steps_with_one_forced_after_two_strides_without() -> None:
    clock = fx.StepClock(16.0)
    assert clock.advance(2.0, DT, contact=True)
    assert sum(clock.advance(2.0, DT, contact=False) for _ in range(15)) == 0
    assert clock.advance(2.0, DT, contact=False)  # (32 px with no contact: one forced)
    assert not clock.advance(0.0, DT, contact=True)  # standing: a contact frame is no step


def test_dust_follows_speed_and_ground() -> None:
    assert fx.puff_count(30.0, 1.0, "dirt") == 4
    assert fx.puff_count(400.0, 1.0, "dirt") == 8
    assert fx.puff_count(150.0, 0.5, "dirt") < fx.puff_count(150.0, 1.0, "dirt") < fx.puff_count(150.0, 1.6, "dirt")
    assert fx.puff_count(400.0, 1.0, "sand") < fx.puff_count(400.0, 1.0, "dirt")
    assert fx.puff_count(400.0, 0.0, "dirt") == 0
    assert [fx.puff_count(400.0, 2.0, s) for s in ("grass", "stone", "wood", "snow", None)] == [0] * 5


# --- settings ---------------------------------------------------------------------------------------------------

def test_presets_fill_what_is_left_at_minus_one_and_bad_settings_are_refused() -> None:
    assert fx.parse_settings({}) == fx.Settings(dust=1.0, lifetime=6.0, opacity=0.7)
    s = fx.parse_settings({"preset": "Subtle", "dust": 2, "contact_frames": [3, 1, 3]})
    assert (s.dust, s.lifetime, s.contact_frames) == (2.0, 3.5, (1, 3))
    for bad in ({"preset": "loud"}, {"dust": 3}, {"footprint_lifetime": 0}, {"footprint_opacity": "dark"},
                {"enabled": "yes"}, {"stride": -4}, {"stride": 4}, {"contact_frames": [1.5]}):
        with pytest.raises(fx.SurfaceFxError):
            fx.parse_settings(bad)


# --- what is underfoot ------------------------------------------------------------------------------------------

def _map(**props: dict[str, Any]) -> Any:
    from engine.tilemap import Tileset

    tileset = Tileset("t", 1, 32, 32, 0, 0, 4, 4, "t.png", 128, 32,
                      tile_properties={0: {"surface": "sand"}, 1: {"label": "carpet"}, 2: {"surface": "lava"},
                                       3: {"surface": "stone"}})
    # 3 x 2 cells; ground (z -20) all sand but its top-right carpet; a rug layer (z -10) of stone at its bottom left
    layers = {"ground": [1, 1, 2, 1, 1, 3], "rug": [0, 0, 0, 4, 0, 0], "roof": [4, 4, 4, 4, 4, 4]}
    return SimpleNamespace(layer_dimensions=(3, 2), tile_size=(32, 32), tilesets=[tileset], layer_offsets={},
                           layer_data=layers, draw_layers=[SimpleNamespace(id="ground", z=-20),
                                                           SimpleNamespace(id="rug", z=-10),
                                                           SimpleNamespace(id="roof", z=10)])


def test_a_2d_map_gives_the_topmost_ground_tiles_surface_property() -> None:
    m = _map()
    assert fx.tile_surface(m, 16, 48) == "sand"  # top left (rows count down from the map's top)
    assert fx.tile_surface(m, 16, 16) == "stone"  # bottom left: the rug over the sand (never the roof, z >= 0)
    assert fx.tile_surface(m, 80, 48) is None  # a tile without one (carpet)
    assert fx.tile_surface(m, 48, 16) == "sand"
    assert fx.tile_surface(m, 80, 16) is None  # "lava": not a surface
    assert fx.tile_surface(m, 200, 16) is None and fx.tile_surface(None, 0, 0) is None  # off the map; no map


def test_terrain_paint_is_the_hd2d_grounds_surface_and_unpainted_ground_is_none() -> None:
    t = Terrain((0.0, 0.0), (256.0, 256.0), 0.0)
    assert fx.terrain_surface(t, 64, 64) is None  # never painted
    t.paint_dab("earth", 64, 64, 24, 1.0)
    t.paint_dab("sand", 192, 64, 24, 1.0)
    t.paint_dab("stone", 64, 192, 24, 1.0)
    assert [fx.terrain_surface(t, *p) for p in ((64, 64), (192, 64), (64, 192), (192, 192))] == \
        ["dirt", "sand", "stone", None]  # (the last: grass, the ground's own texture: no effects)


# --- a character walking: marks -----------------------------------------------------------------------------

class _Room(SimpleNamespace):
    """A 2D room: sand on the left half, stone on the right, grass at the top, a puddle in the middle."""

    def __init__(self) -> None:
        super().__init__(hd2d_renderer=None, hd2d_world=None, scene_controller=SimpleNamespace(tilemap_instance=None))

    def surface(self, x: float, y: float) -> str | None:
        return "grass" if y > 400 else ("sand" if x < 320 else "stone")


def _room(puddle: bool = False) -> Any:
    room = _Room()
    if puddle:
        pond = SimpleNamespace(center_x=320.0, center_y=200.0, mesh_entity_data={}, mesh_behaviours_runtime=[])
        environment_of(room).room.water_bodies.append(water_mod.Body(pond, water_mod.parse_water({"preset": "puddle", "width": 96,
                                                                             "height": 96, "shape": "rect"})))
    return room


@pytest.fixture()
def underfoot(monkeypatch: pytest.MonkeyPatch) -> None:
    def tile(instance: Any, x: float, y: float, unknown: Any = None) -> str | None:  # (the stand-in's own map)
        return _ROOM.surface(x, y) if _ROOM is not None else None

    monkeypatch.setattr(fx, "tile_surface", tile)


_ROOM: Any = None


def _walker(room: Any, x: float, y: float, **config: Any) -> tuple[Any, SurfaceFX]:
    global _ROOM
    _ROOM = room
    entity = SimpleNamespace(center_x=x, bottom=y, height=48.0, mesh_entity_data={}, mesh_name="Walker",
                             mesh_behaviours_runtime=[])
    config.setdefault("stride", 16.0)  # (a short stride: many steps in a short walk; the default is its own test)
    return entity, SurfaceFX(entity, room, **config)


def _go(room: Any, entity: Any, behaviour: SurfaceFX, step: tuple[float, float], frames: int) -> None:
    for _ in range(frames):
        entity.center_x += step[0]
        entity.bottom += step[1]
        behaviour.update(DT)
        fx.advance(room, DT)


def test_walking_on_sand_leaves_prints_and_dust_and_standing_leaves_nothing_new(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 100.0, 200.0)
    _go(room, walker, b, (3.0, 0.0), 60)  # 180 px/s over sand: 11 steps
    marks = fx.marks_of(room)
    assert b.steps == 11 and len(marks.prints) == 11 and marks.puffs  # (the newest puffs: the older have settled)
    assert all(p[3] == fx.PRINT_RGB["sand"] for p in marks.prints)
    (x0, y0, _), (x1, y1, _) = marks.prints[0][4][0], marks.prints[0][4][1]  # (its first two corners: along its way)
    assert abs(math.atan2(y1 - y0, x1 - x0)) < 1e-6 and x1 - x0 == pytest.approx(fx.PRINT_SIZE[0])
    sides = [round(sum(c[1] for c in marks.prints[i][4]) / 4 - 200 / 32, 4) for i in (0, 1)]  # (each's middle)
    assert sides[0] == -sides[1] != 0  # left, right
    _go(room, walker, b, (0.0, 0.0), 60)
    assert b.steps == 11 and not marks.puffs  # (standing: no new steps, the dust long settled)


def test_a_diagonal_print_points_the_way_it_walks(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 100.0, 100.0)
    _go(room, walker, b, (2.0, 2.0), 20)
    (x0, y0, _), (x1, y1, _) = fx.marks_of(room).prints[-1][4][:2]
    assert math.degrees(math.atan2(y1 - y0, x1 - x0)) == pytest.approx(45.0)


def test_hard_and_grassy_ground_take_no_dry_prints_or_dust(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 400.0, 200.0)  # stone
    _go(room, walker, b, (3.0, 0.0), 30)
    walker.center_x, walker.bottom = 100.0, 500.0  # (put on grass: a jump, no step)
    _go(room, walker, b, (3.0, 0.0), 30)
    assert b.steps > 8 and not fx.marks_of(room).prints and not fx.marks_of(room).puffs


def test_water_steps_draw_nothing_here_and_out_of_it_the_feet_leave_fading_wet_prints(underfoot: None) -> None:
    room = _room(puddle=True)
    walker, b = _walker(room, 300.0, 200.0)  # in the puddle (on the sand side)
    _go(room, walker, b, (3.0, 0.0), 10)
    marks = fx.marks_of(room)
    assert b.steps >= 1 and not marks.prints and not marks.puffs  # the water's own ripples, never ours
    _go(room, walker, b, (3.0, 0.0), 120)  # out onto the stone
    wet = [p for p in marks.prints if p[3] == fx.WET_RGB]
    assert len(wet) == fx.WET_STEPS == len(marks.prints)
    opacities = [p[2] for p in wet]
    assert opacities == sorted(opacities, reverse=True) and len(set(opacities)) == fx.WET_STEPS
    assert opacities[0] == pytest.approx(0.7) and opacities[-1] == pytest.approx(0.7 * 0.5)


def test_wet_feet_dry_after_a_while_and_wet_prints_can_be_turned_off(underfoot: None) -> None:
    room = _room(puddle=True)
    walker, b = _walker(room, 300.0, 200.0, footprint_lifetime=60.0)
    _go(room, walker, b, (3.0, 0.0), 30)  # through the puddle and just out onto the stone ...
    wet_before = len(fx.marks_of(room).prints)
    _go(room, walker, b, (0.0, 0.0), int(fx.WET_SECONDS * 60) + 5)  # ... stood there until dry ...
    _go(room, walker, b, (3.0, 0.0), 60)  # ... and walked on
    assert 1 <= wet_before < fx.WET_STEPS and len(fx.marks_of(room).prints) == wet_before
    room = _room(puddle=True)
    walker, b = _walker(room, 300.0, 200.0, wet_prints=False)
    _go(room, walker, b, (3.0, 0.0), 120)
    assert not fx.marks_of(room).prints


def test_turned_off_or_misconfigured_it_does_nothing(underfoot: None) -> None:
    for config in ({"enabled": False}, {"preset": "loud"}):
        room = _room()
        walker, b = _walker(room, 100.0, 200.0, **config)
        _go(room, walker, b, (3.0, 0.0), 60)
        assert environment_of(room).room.marks is None


class Animator:  # (matched by its type's name, as the engine matches behaviours)
    def __init__(self) -> None:
        self.current_state, self.frame_index = "walk_right", 0


def test_contact_frames_come_from_its_animator(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 100.0, 200.0, contact_frames=[1, 3])
    anim = Animator()
    walker.mesh_behaviours_runtime.append(anim)
    steps = []
    for frame in range(12):
        anim.frame_index = frame % 4
        _go(room, walker, b, (2.0, 0.0), 1)
        steps.append(b.steps)
    assert steps == [0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6]  # (on frames 1 and 3; never two for one frame)


def test_the_caps_hold_and_faded_marks_are_dropped(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 0.0, 200.0, stride=10.0, dust=2.0)
    for _ in range(40):  # back and forth on sand, running: far more marks than the caps
        _go(room, walker, b, (5.0, 0.0), 60)
        _go(room, walker, b, (-5.0, 0.0), 60)
        if len(fx.marks_of(room).prints) == fx.MAX_PRINTS:
            break
    marks = fx.marks_of(room)
    assert len(marks.prints) <= fx.MAX_PRINTS and len(marks.puffs) <= fx.MAX_PUFFS
    _go(room, walker, b, (0.0, 0.0), int(6.0 * 60) + 2)
    assert not marks.prints and not marks.puffs


def test_a_room_load_empties_the_marks_and_frees_their_layer() -> None:
    room = SimpleNamespace()
    marks = fx.marks_of(room)
    freed = []
    marks.layer = SimpleNamespace(release=lambda: freed.append(1))
    fx.add_print(room, ((0, 0, 0),) * 4, (0, 0, 0), 0.5, 5.0)
    fx.release(room)  # a room load (engine.scene_lifecycle_controller): the layer freed, then the room afresh
    enter_room(room)
    assert environment_of(room).room.marks is None and freed == [1]
    fx.release(room)  # (a second time: nothing)


def test_the_frames_quads_fade_prints_late_and_puffs_throughout() -> None:
    room = SimpleNamespace()
    corners = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0))
    fx.add_print(room, corners, (0.1, 0.2, 0.3), 0.5, 10.0)
    fx.add_puffs(room, 32.0, 32.0, 0.0, (1.0, 0.0), 2, 1.0, (0.5, 0.5, 0.5), 1)
    marks = fx.marks_of(room)

    def alphas() -> list[float]:
        floats, prints, puffs = fx.build(marks, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        assert len(floats) == (prints + puffs) * 4 * 9
        return [floats[i * 36 + 8] for i in range(prints + puffs)]

    assert alphas()[0] == 0.5
    fx.advance(room, 0.1)
    a = alphas()
    assert a[0] == 0.5 and 0.0 < a[1] < 1.0  # (the print not yet fading; the puff on its way out)
    fx.advance(room, 7.1)  # 7.2 s of 10: fading
    assert len(alphas()) == 1 and 0.0 < alphas()[0] < 0.5


def test_a_print_lies_flat_at_the_feet_without_floors() -> None:
    corners = fx.print_corners(None, 64.0, 64.0, 0.0, (0.0, 1.0), 1)
    assert corners is not None and {c[2] for c in corners} == {fx.PRINT_LIFT}
    assert sum(c[0] for c in corners) / 4 == pytest.approx(2.0 + fx.PRINT_SIDE)  # (walking up: the right foot east)


def test_studio_and_ai_add_it_with_its_defaults_and_bad_settings_are_refused() -> None:
    from engine import project_ops as ops

    scene = {"name": "Start", "schema_version": 1, "version": 1,
             "entities": [{"id": "hero", "name": "Hero", "tag": "player", "x": 64.0, "y": 64.0}]}
    scene = ops.add_behaviour(scene, "hero", "SurfaceFX")
    assert ops.find_entity(scene, "hero")["behaviour_config"]["SurfaceFX"]["preset"] == "standard"
    scene = ops.set_behaviour_param(scene, "hero", "SurfaceFX", "preset", "strong")
    scene = ops.set_behaviour_param(scene, "hero", "SurfaceFX", "enabled", False)
    assert ops.find_entity(scene, "hero")["behaviour_config"]["SurfaceFX"]["enabled"] is False
    for param, value in (("preset", "loud"), ("dust", 5), ("footprint_lifetime", 0)):
        with pytest.raises(ops.OpError, match="SurfaceFX"):
            ops.set_behaviour_param(scene, "hero", "SurfaceFX", param, value)


def test_a_structures_ground_type_is_set_and_cleared_by_its_edit_and_offered_to_the_ai() -> None:
    import inspect

    from engine import project_ops as ops

    scene = {"entities": [], "settings": {"hd2d": {"structures": [{"id": "bridge", "model": "assets/models/b.glb"}]}}}
    wood = ops.set_structure(scene, "bridge", surface="wood")
    assert ops.find_structure(wood, "bridge")["surface"] == "wood"
    assert "surface" not in ops.find_structure(ops.set_structure(wood, "bridge", surface=""), "bridge")
    assert "surface" not in ops.find_structure(ops.set_structure(scene, "bridge", x=32), "bridge")
    with pytest.raises(ops.OpError, match="ground type"):
        ops.set_structure(scene, "bridge", surface="lava")
    assert "surface" in inspect.signature(ops.set_structure).parameters  # (authoring.describe: what the AI is offered)


def test_vertical_and_diagonal_walks_step_by_the_distance_walked(underfoot: None) -> None:
    counts = []
    for step in ((3.0, 0.0), (0.0, 3.0), (3.0 / math.sqrt(2.0), 3.0 / math.sqrt(2.0))):
        room = _room()
        walker, b = _walker(room, 100.0, 20.0)  # (all of it on the sand)
        _go(room, walker, b, step, 60)  # 180 px whichever way
        counts.append(b.steps)
    assert counts == [11, 11, 11]


def test_the_default_stride_is_a_believable_cadence_and_prints_fade_before_the_caps_take_any(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 100.0, 200.0, stride=0.0)
    assert b.clock.stride == 36.0  # (a 48 px character: 0.75 of its height)
    _go(room, walker, b, (2.5, 0.0), 120)  # 2 s at the player's 150 px/s
    assert 7 <= b.steps <= 9  # about 4 steps a second
    for preset in ("standard", "strong"):
        room = _room()
        walkers = [_walker(room, 30.0, y, stride=0.0, preset=preset) for y in (100.0, 200.0, 300.0)]
        most = 0
        for frame in range(1200):  # 20 s, the player and two others walking back and forth over the sand
            dx = 2.5 if (frame // 100) % 2 == 0 else -2.5
            for entity, behaviour in walkers:
                entity.center_x += dx
                behaviour.update(DT)
            fx.advance(room, DT)
            most = max(most, len(fx.marks_of(room).prints))
        assert most < fx.MAX_PRINTS, (preset, most)  # (none taken by the cap: each fades out first)


def test_a_turn_on_a_contact_frame_is_not_a_second_step(underfoot: None) -> None:
    room = _room()
    walker, b = _walker(room, 100.0, 200.0, contact_frames=[1, 3])
    anim = Animator()
    walker.mesh_behaviours_runtime.append(anim)
    _go(room, walker, b, (2.0, 0.0), 1)  # (the first update only notes where it is)
    anim.frame_index = 1
    _go(room, walker, b, (2.0, 0.0), 1)
    assert b.steps == 1
    anim.current_state = "walk_up_right"  # (#778: a directional turn keeps the frame)
    _go(room, walker, b, (2.0, 2.0), 1)
    assert b.steps == 1
    anim.frame_index = 2
    _go(room, walker, b, (2.0, 2.0), 1)
    anim.frame_index = 3
    _go(room, walker, b, (2.0, 2.0), 1)
    assert b.steps == 2


def test_an_hd2d_pond_wets_only_feet_at_its_level() -> None:
    def room(level_px: float, shore: str = "", world: Any = None) -> Any:
        pond = SimpleNamespace(center_x=320.0, center_y=320.0, mesh_entity_data={"elevation": level_px},
                               mesh_behaviours_runtime=[])
        settings = {"preset": "natural_pond" if shore else "puddle", "width": 96, "height": 96, "shape": "rect",
                    **({"shore": shore} if shore else {})}
        return SimpleNamespace(hd2d_renderer=SimpleNamespace(), hd2d_world=world, environment=EnvironmentState(
            room=RoomEnvironment(water_bodies=[water_mod.Body(pond, water_mod.parse_water(settings))])))

    raised = room(64.0)  # its water 2 m up (a pool on a platform)
    assert fx.in_water(raised, 320, 320, 2.0) and not fx.in_water(raised, 320, 320, 0.0)  # (dry on the ground below)
    low = room(0.0)  # a pond on the ground, a dock 0.3 m over it
    assert fx.in_water(low, 320, 320, 0.0) and fx.in_water(low, 320, 320, -0.4)  # (waded, on its bed)
    assert not fx.in_water(low, 320, 320, 0.3)  # (on the dock: dry)
    assert not fx.in_water(low, 500, 320, 0.0)  # (beside it)
    sculpted = room(0.0, shore="terrain", world=SimpleNamespace(terrain=object(), water_at=lambda *a: None))
    assert fx.in_water(sculpted, 320, 320, -3.0) and not fx.in_water(sculpted, 320, 320, 0.1)


def test_a_tile_surface_mesh_doesnt_know_is_none_and_said_once_a_room() -> None:
    unknown: set[str] = set()
    m = _map()
    assert fx.tile_surface(m, 80, 16, unknown) is None and unknown == {"lava"}
    assert fx.tile_surface(m, 80, 16, unknown) is None and unknown == {"lava"}  # (logged the first time only)


def test_a_steps_dust_is_several_small_different_puffs_low_and_drifting_back() -> None:
    room = SimpleNamespace()
    fx.add_puffs(room, 320.0, 320.0, 0.0, (1.0, 0.0), 6, 1.0, fx.DUST_RGB["dirt"], 7)
    puffs = list(fx.marks_of(room).puffs)
    assert len(puffs) == 6 and len({round(p[4], 4) for p in puffs}) >= 5 and len({round(p[1], 4) for p in puffs}) >= 5
    assert all(p[4] < 2.2 * fx.PUFF_SIZE and math.hypot(p[2][0] - 10.0, p[2][1] - 10.0) <= fx.PUFF_SPREAD + 1e-9
               for p in puffs)  # (small, about the foot)
    assert sum(p[3][0] for p in puffs) < 0  # (drifting back from the way it walks)
    fx.advance(room, 0.15)
    floats, _prints, count = fx.build(fx.marks_of(room), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    tops = [floats[i * 36 + 9 * 2 + 2] for i in range(count)]  # (each quad's third corner: its top)
    assert max(tops) < 0.35  # (kept low: under a quarter of a 1.5 m character)
    fx.add_puffs(room, 320.0, 320.0, 0.0, (1.0, 0.0), 6, 1.0, fx.DUST_RGB["dirt"], 7)
    assert [p[4] for p in list(fx.marks_of(room).puffs)[-6:]] == [p[4] for p in puffs]  # (the same step: the same dust)


@pytest.mark.parametrize("path", ["hd2d", "2d"])
def test_a_gpu_refusal_turns_the_marks_off_for_the_room_said_once(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.logging_tools as logging_tools

    class Refused(Exception):
        pass

    said: list[str] = []
    monkeypatch.setattr(fx, "_gpu_refused", lambda: (Refused,))  # (the driver's refusal types, stood in for)
    monkeypatch.setattr(logging_tools, "get_logger", lambda name: SimpleNamespace(
        error=lambda msg, *args: said.append(msg % args)))

    class Layer:
        def __init__(self) -> None:
            self.released = 0

        def write(self, *args: Any) -> None:
            raise Refused("the driver says no")

        def render(self, *args: Any) -> int:
            raise Refused("the driver says no")

        def release(self) -> None:
            self.released += 1

    room = SimpleNamespace(hd2d_renderer=None, ctx=None)
    fx.add_print(room, ((0.0, 0.0, 0.0),) * 4, (0.0, 0.0, 0.0), 0.5, 5.0)
    marks = fx.marks_of(room)
    layer = Layer()
    marks.layer = layer  # type: ignore[assignment]
    for _ in range(3):  # (frame after frame)
        if path == "hd2d":
            assert fx.draw_3d(room, (0.0,) * 16, "prints") == 0
            assert fx.draw_3d(room, (0.0,) * 16, "puffs") == 0
        else:
            fx.draw_2d(room)
    assert marks.layer is None and layer.released == 1 and marks.draw_calls == 0  # off, its GPU objects freed
    assert len(said) == 1 and "the driver says no" in said[0]  # said once
    assert marks.prints  # (the room carries on: only the drawing is off)


# --- wet ground (E46): rain, or the room's settings.wet_ground ----------------------------------------------------

def _rain(room: Any, on: bool = True) -> Any:
    environment_of(room).room.particles = SimpleNamespace(effects=(SimpleNamespace(preset="rain", count=3000, speed=1.0),),
                                           enabled=[on])
    return room


def test_in_the_rain_every_step_on_stone_leaves_a_full_wet_print_and_wet_sand_raises_no_dust(underfoot: None) -> None:
    room = _rain(_room())
    walker, b = _walker(room, 400.0, 200.0)  # stone (dry: no prints)
    _go(room, walker, b, (3.0, 0.0), 60)
    marks = fx.marks_of(room)
    assert b.steps == 11 and len(marks.prints) == 11 and all(p[3] == fx.WET_RGB for p in marks.prints)
    assert {round(p[2], 6) for p in marks.prints} == {0.7}  # (as dark as a fresh print: no fading trail)
    room = _rain(_room())
    walker, b = _walker(room, 100.0, 200.0)  # sand
    _go(room, walker, b, (3.0, 0.0), 60)
    assert all(p[3] == fx.WET_RGB for p in fx.marks_of(room).prints) and not fx.marks_of(room).puffs
    walker.center_x, walker.bottom = 100.0, 500.0  # grass: never a wet print
    fx.marks_of(room).prints.clear()
    _go(room, walker, b, (3.0, 0.0), 30)
    assert not fx.marks_of(room).prints


def test_rain_switched_off_wet_prints_off_or_no_rain_leave_stone_unmarked(underfoot: None) -> None:
    for room, config in ((_rain(_room(), on=False), {}), (_rain(_room()), {"wet_prints": False}), (_room(), {})):
        walker, b = _walker(room, 400.0, 200.0, **config)
        _go(room, walker, b, (3.0, 0.0), 60)
        assert b.steps == 11 and not fx.marks_of(room).prints


def test_the_rooms_wet_ground_wets_the_feet_without_rain(underfoot: None) -> None:
    room = _room()
    room.scene_controller.scene_settings = {"wet_ground": True}
    walker, b = _walker(room, 400.0, 200.0)
    _go(room, walker, b, (3.0, 0.0), 60)
    assert len(fx.marks_of(room).prints) == 11 and all(p[3] == fx.WET_RGB for p in fx.marks_of(room).prints)
    room.scene_controller.scene_settings = {"wet_ground": "yes"}  # (only true is wet)
    assert not fx.ground_wet(room, 400.0, 200.0, 0.0)


def test_an_hd2d_floor_over_the_head_keeps_the_ground_under_it_dry() -> None:
    def world(*heights: float) -> Any:
        return SimpleNamespace(heights_at=lambda x, y: [(h, None) for h in heights])

    room = _rain(SimpleNamespace(hd2d_renderer=None, hd2d_world=world(0.0), scene_controller=None))
    assert fx.ground_wet(room, 64.0, 64.0, 0.0)  # (only the ground it stands on)
    room.hd2d_world = world(0.0, 2.0)  # a deck 2 m up
    assert not fx.ground_wet(room, 64.0, 64.0, 0.0) and fx.ground_wet(room, 64.0, 64.0, 2.0)  # (dry under, wet on it)
    room.hd2d_world = world(0.0, 1.0)  # (a step or a low ledge beside: nothing over the head)
    assert fx.ground_wet(room, 64.0, 64.0, 0.0)


def test_wet_ground_is_set_and_cleared_by_its_edit_said_in_words_and_checked() -> None:
    from engine import authoring
    from engine import project_ops as ops
    from engine.scene_loader import environment_problems

    scene: dict[str, Any] = {"entities": [], "settings": {}}
    wet = ops.set_wet_ground(scene, True)
    assert wet["settings"]["wet_ground"] is True and "wet_ground" not in ops.set_wet_ground(wet, False)["settings"]
    with pytest.raises(ops.OpError, match="true or false"):
        ops.set_wet_ground(scene, "yes")
    assert authoring._weather_lines("Yard", {}, {"wet_ground": True}) == ["Yard: ground wet without rain"]
    assert environment_problems(wet) == [] and environment_problems({"settings": {"wet_ground": 1}}) == [
        "settings.wet_ground must be true or false (got 1)"]
