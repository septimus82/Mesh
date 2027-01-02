"""A room's character size (``settings.hd2d.body_scale``): STEP, BODY and DEEP become the World's own ``step``,
``body`` and ``deep``, so a game drawn bigger than the engine's base has characters that climb, wade and fit under
decks in proportion; the talk reach follows; the room edit ``set_body_scale`` and the room check refuse bad values.

Headless. Every case runs at 1 (the engine's metres: nothing changes) and at 1.65 (0.5775 m step, 0.825 m ford,
2.475 m deck, terraces 2.475 m apart, talk at 118.8 px). Real model files store 2.475 as 2.4749999 (a float32): the
decks are built from float32 numbers, at many elevations, as the saved room has them."""

from __future__ import annotations

import json
import logging
import math
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.behaviours.player_controller import PlayerController
from engine.hd2d import river
from engine.hd2d.glb import Collider, Model
from engine.hd2d.runtime import settle_loaded_player
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.hd2d.world import BODY, DEEP, STEP, World, body_sizes, same_level
from engine.interaction import DEFAULT_INTERACT_MAX_DIST, reach
from engine.physics_model import entity_aabb
from engine.project_scaffold import create_project
from engine.scene_loader import environment_problems
from engine.studio_project import Project

P = 32.0
FEET = (0.3, 0.19)  # half a character's feet box (m)
BIG = 1.65
# elevations (px) a platform stands at: none, a few off any tidy number, and some high ones
ELEVATIONS = [0.0, 3.2, 17.0, 33.333, 64.0, 100.1, 255.777, 480.0]
# (the first two heights of each family in the fast lane, the others in CI's shards)
_HEIGHTS = [pytest.param(e, marks=pytest.mark.fast if i < 2 else pytest.mark.integration) for i, e in enumerate(ELEVATIONS)]


def f32(value: float) -> float:
    """What a model file keeps of ``value`` (a float32): 2.475 comes back as 2.4749999."""
    return float(struct.unpack("<f", struct.pack("<f", value))[0])


def square(z: float, x0: float = 0.0, x1: float = 4.0) -> list[Any]:
    """The top of a slab (x0..x1 m by 0..4 m) at model height ``z``, two triangles."""
    return [((x0, 0.0, z), (x1, 0.0, z), (x1, 4.0, z)), ((x0, 0.0, z), (x1, 4.0, z), (x0, 4.0, z))]


def room(scale: float, *structures: tuple[str, str, float, float, float]) -> World:
    """A room 20 m square with a flat ground, and (id, kind, model height m, x px, elevation px) structures: a 4 m
    square slab of ``kind`` ("floor" is open underneath, "solid" a block), its top at the model height (a float32)."""
    models: dict[str, Model] = {}
    rows = []
    for ident, kind, z, x, elevation in structures:
        collider = Collider("c", kind, square(f32(z)), (0.0, 0.0, 0.0), (4.0, 4.0, 0.0))
        models[f"{ident}.glb"] = Model(Path(f"{ident}.glb"), [], [collider])
        rows.append({"id": ident, "model": f"{ident}.glb", "x": x, "y": 0, "elevation": elevation})
    block: dict[str, Any] = {"structures": rows, "ground": {"from": [0, 0], "to": [640, 640]}}
    if scale != 1.0:
        block["body_scale"] = scale
    return World(parse_hd2d(block), models)


def stands(world: World, x: float, y: float, z: float) -> tuple[float, str] | None:
    return world.stand(x, y, z, *FEET)


# ---------------------------------------------------------------------------------------------- the setting


@pytest.mark.fast
def test_the_size_is_one_by_default_and_a_world_asks_its_own() -> None:
    plain = World(parse_hd2d({"ground": {"from": [0, 0], "to": [64, 64]}}), {})
    assert (plain.scale, plain.step, plain.body, plain.deep) == (1.0, STEP, BODY, DEEP)
    big = World(parse_hd2d({"body_scale": BIG, "ground": {"from": [0, 0], "to": [64, 64]}}), {})
    assert big.scale == BIG
    assert big.step == pytest.approx(0.5775 + 1e-4) and big.body == pytest.approx(2.475 - 1e-4)
    assert big.deep == pytest.approx(0.825)
    assert body_sizes(1.0) == (STEP, BODY, DEEP), "the base exactly: the pinned fingerprint is unchanged"
    assert plain.collision_digest() != big.collision_digest(), "a client and a server of another size never match"


@pytest.mark.fast
@pytest.mark.parametrize("bad", [0.4999, 3.0001, 0, -1, "2", True, None, float("nan"), float("inf"), [1.0]])
def test_a_bad_size_is_refused_by_the_room_check_and_plays_as_one_with_its_reason(bad: Any) -> None:
    with pytest.raises(Hd2dSettingsError, match="body_scale"):
        parse_hd2d({"body_scale": bad})
    played = parse_hd2d({"body_scale": bad}, lenient=True)  # (how a room is loaded to play)
    assert played.body_scale == 1.0 and "body_scale" in (played.body_scale_error or "")
    scene = {"name": "r", "entities": [], "settings": {"world_width": 64, "world_height": 64, "hd2d": {"body_scale": bad}}}
    assert any("body_scale" in e for e in environment_problems(scene)), "validation (mesh validate, AI checks) says so"
    assert not environment_problems({**scene, "settings": {**scene["settings"], "hd2d": {"body_scale": 1.65}}})


@pytest.mark.fast
@pytest.mark.parametrize("good", [0.5, 1, 1.65, 3, 3.0])
def test_a_size_from_half_to_three_is_read(good: float) -> None:
    parsed = parse_hd2d({"body_scale": good})
    assert parsed.body_scale == good and parsed.body_scale_error is None


# ---------------------------------------------------------------------------------------------- the metres


@pytest.mark.parametrize("e", _HEIGHTS)
def test_a_step_of_0_5775_is_climbed_at_1_65_and_a_ledge_a_hair_over_it_is_not(e: float) -> None:
    """0.5775 m from the platform a character stands on to the next, at many elevations."""
    up = round(e + 0.5775 * P, 3)
    world = room(BIG, ("a", "solid", 0.0, 0, e), ("b", "solid", 0.0, 128, up))
    z = e / P
    here = stands(world, 2.0, 2.0, z)
    assert here is not None and here[0] == pytest.approx(z), "it stands on the first"
    there = stands(world, 6.0, 2.0, z)
    assert there is not None and there[0] == pytest.approx(up / P), f"it steps up 0.5775 m ({there})"
    over = room(BIG, ("a", "solid", 0.0, 0, e), ("b", "solid", 0.0, 128, round(e + 0.5778 * P, 3)))
    assert stands(over, 6.0, 2.0, z) is None, "3/10 mm more is a ledge"
    down = room(BIG, ("a", "solid", 0.0, 0, up), ("b", "solid", 0.0, 128, e))
    assert stands(down, 6.0, 2.0, up / P) is not None, "and 0.5775 m down"


@pytest.mark.fast
def test_at_one_the_same_step_is_a_ledge_as_before() -> None:
    world = room(1.0, ("a", "solid", 0.0, 0, 0.0), ("b", "solid", 0.0, 128, 0.5775 * P))
    assert stands(world, 6.0, 2.0, 0.0) is None
    ok = room(1.0, ("a", "solid", 0.0, 0, 0.0), ("b", "solid", 0.0, 128, 0.3 * P))
    assert stands(ok, 6.0, 2.0, 0.0) is not None


@pytest.mark.parametrize("e", _HEIGHTS)
def test_a_deck_exactly_a_body_up_fits_at_1_65_and_one_a_millimetre_lower_does_not(e: float) -> None:
    """A deck 2.475 m over the floor (float32: 2.4749999) is high enough to walk under; one 2.474 m up is not."""
    deck = room(BIG, ("a", "solid", 0.0, 0, e), ("d", "floor", 0.0, 0, round(e + 2.475 * P, 3)))
    assert stands(deck, 2.0, 2.0, e / P) is not None, f"fits under a deck exactly 2.475 m up (platform at {e} px)"
    low = room(BIG, ("a", "solid", 0.0, 0, e), ("d", "floor", 0.0, 0, round(e + 2.474 * P, 3)))
    assert stands(low, 2.0, 2.0, e / P) is None, "a millimetre too low"


@pytest.mark.fast
def test_the_rounding_is_what_lets_the_exact_deck_fit() -> None:
    """Without it (a body of exactly 1.65 x 1.5) the same float32 decks are refused by the last digit."""
    refused = 0
    for e in ELEVATIONS:
        deck = room(BIG, ("a", "solid", 0.0, 0, e), ("d", "floor", 2.475, 0, e))  # (the deck's own height 2.4749999)
        assert stands(deck, 2.0, 2.0, e / P) is not None
        deck.body = BODY * BIG  # (no rounding)
        refused += stands(deck, 2.0, 2.0, e / P) is None
    assert refused >= 1, "a float32's 2.4749999 is under 2.475: the 0.1 mm is needed"


def sprite_at(elevation_px: float) -> Any:
    return SimpleNamespace(center_x=100.0, center_y=100.0, width=32.0, height=48.0, scale_x=1.0,
                           mesh_entity_data={"elevation": elevation_px,
                                             "components": {"collider": {"kind": "box", "w": 32, "h": 32}}})


@pytest.mark.parametrize("e", _HEIGHTS)
def test_terraces_exactly_a_body_apart_stay_two_levels_and_one_a_hair_nearer_is_one(e: float) -> None:
    world = room(BIG)
    assert same_level(world, sprite_at(e), sprite_at(round(e + 2.475 * P, 3))) is False, "exactly a body: two levels"
    assert same_level(world, sprite_at(round(e + 2.475 * P, 3)), sprite_at(e)) is False
    assert same_level(world, sprite_at(e), sprite_at(round(e + 2.47 * P, 3))) is True, "5 mm nearer: one"
    assert same_level(room(1.0), sprite_at(e), sprite_at(round(e + 1.5 * P, 3))) is False, "as before at 1"
    assert same_level(room(1.0), sprite_at(e), sprite_at(round(e + 1.49 * P, 3))) is True
    assert same_level(None, sprite_at(e), sprite_at(e + 9999.0)) is True, "a 2D room: always"


def ford(scale: float, depth: float) -> World:
    """A stream, edge to edge, its bed carved ``depth`` m deep along its length."""
    scene: Any = {"entities": [], "settings": {"world_width": 1600, "world_height": 1200, "hd2d": {
        "ground": {"texture": "assets/textures/grass.png", "from": [0, 0], "to": [1600, 1200]}}}}
    if scale != 1.0:
        scene["settings"]["hd2d"]["body_scale"] = scale
    scene = ops.add_river(scene, "stream", [[4.0, 600.0, 96.0, -16.0], [800.0, 610.0, 96.0, -16.0],
                                            [1596.0, 600.0, 96.0, -16.0]])
    scene = ops.carve_river_bed(scene, "stream", depths=[depth] * 3)
    return World(parse_hd2d(scene["settings"]["hd2d"]), {}, river.ponds_of(scene["entities"]))


def wades(world: World) -> bool:
    x, y = 800.0 / P, 605.0 / P
    floor = min(h for h, _s in world.heights_at(x, y))
    water = world.water_at(x, y, floor)
    assert water is not None and water[0] > 0.2, "there is water over the bed"
    return stands(world, x, y, floor) is not None


@pytest.mark.fast
def test_a_ford_0_8_m_deep_is_waded_at_1_65_and_not_at_one_and_deeper_than_0_825_still_stops_them() -> None:
    assert wades(ford(BIG, 0.8)) and not wades(ford(1.0, 0.8))
    assert not wades(ford(BIG, 0.95)), "0.95 m is over a third of 2.475 m"
    assert wades(ford(1.0, 0.45)) and ford(1.0, 0.45).deep == DEEP


@pytest.mark.fast
def test_line_of_sight_uses_the_rooms_step() -> None:
    world = room(BIG, ("a", "solid", 0.0, 0, 0.0), ("b", "solid", 0.0, 128, 0.5775 * P))
    assert world.line_clear((2.0, 2.0, 0.0), (6.0, 2.0, 0.5775)), "a line over a 0.5775 m step"
    base = room(1.0, ("a", "solid", 0.0, 0, 0.0), ("b", "solid", 0.0, 128, 0.5775 * P))
    assert not base.line_clear((2.0, 2.0, 0.0), (6.0, 2.0, 0.5775))


@pytest.mark.fast
def test_a_wall_a_sound_cant_pass_is_a_bodys_height_in_the_room() -> None:
    from engine import sound_occlusion

    low = SimpleNamespace(hi=(2.0, 5.0, 2.0), lo=(0.0, 0.0, 0.0), turned=None)
    tall = SimpleNamespace(hi=(2.0, 5.0, 2.5), lo=(0.0, 0.0, 0.0), turned=None)
    assert sound_occlusion.acoustic_walls(("3d", room(1.0), [low, tall])) == [low, tall]
    assert sound_occlusion.acoustic_walls(("3d", room(BIG), [low, tall])) == [tall], "2.475 m"
    assert sound_occlusion.acoustic_walls(("3d", None, [low, tall])) == [low, tall], "no World: as before"


@pytest.mark.fast
def test_the_minimap_draws_the_walls_in_the_way_of_the_rooms_characters() -> None:
    from engine import minimap

    wall = Collider("w", "wall", [], (4.0, 0.0, 2.0), (6.0, 2.0, 2.4))  # (a lintel-high wall, 2 to 2.4 m up)
    model = Model(Path("m.glb"), [], [wall])
    for scale, drawn in ((1.0, False), (BIG, True)):
        block: dict[str, Any] = {"structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}],
                                 "ground": {"from": [0, 0], "to": [320, 320]}}
        if scale != 1.0:
            block["body_scale"] = scale
        bake = minimap.bake_hd2d(World(parse_hd2d(block), {"m.glb": model}))
        assert bake is not None
        u, v = bake.to_image(5 * P, 1 * P)
        pixel = bake.image.getpixel((int(u * bake.image.width), int(v * bake.image.height)))
        assert (pixel == minimap.WALL) is drawn, f"scale {scale}"


@pytest.mark.fast
def test_surface_effects_follow_the_rooms_body_and_step() -> None:
    from engine import surface_fx

    for scale, over_head in ((1.0, True), (BIG, False)):  # a deck 2 m up: over a 1.5 m head, not a 2.475 m one
        world = room(scale, ("d", "floor", 0.0, 0, 2.0 * P))
        window = SimpleNamespace(hd2d_world=world, scene_controller=SimpleNamespace(scene_settings={"wet_ground": True}))
        assert surface_fx.ground_wet(window, 2.0 * P, 2.0 * P, 0.0) is (not over_head), f"scale {scale}"
    for scale, printed in ((1.0, False), (BIG, True)):  # a footprint on a platform 0.5 m up from where it stood
        world = room(scale, ("b", "solid", 0.0, 128, 0.5 * P))
        corners = surface_fx.print_corners(world, 6.0 * P, 2.0 * P, 0.0, (1.0, 0.0), 1)
        assert (corners is not None) is printed, f"scale {scale}"


def solid_at(x_m: float, y_m: float, elevation_m: float, size: float = 32.0) -> Any:
    return SimpleNamespace(center_x=x_m * P, center_y=y_m * P, width=size, height=size, scale_x=1.0,
                           mesh_entity_data={"elevation": elevation_m * P,
                                             "components": {"collider": {"kind": "box", "w": size, "h": size}}})


@pytest.mark.fast
def test_melee_line_of_sight_skips_only_the_solids_of_another_level_by_the_rooms_body() -> None:
    from engine.behaviours.auto_attack import line_clear

    for scale, clear in ((1.0, True), (BIG, False)):  # a solid 2 m up: another level for 1.5 m bodies, in the way of 2.475 m
        world = room(scale)
        window = SimpleNamespace(hd2d_world=world, scene_controller=SimpleNamespace(solid_sprites=[solid_at(4.0, 2.0, 2.0)]))
        a, b = solid_at(2.0, 2.0, 0.0, 8.0), solid_at(6.0, 2.0, 0.0, 8.0)
        assert line_clear(window, a, b) is clear, f"scale {scale}"


@pytest.mark.fast
def test_coins_land_clear_of_the_solids_on_the_rooms_level_by_its_body() -> None:
    import random

    import engine.optional_arcade as optional_arcade
    from engine.behaviours.coin_pickup import land

    arcade = optional_arcade.arcade
    for scale, caught in ((1.0, True), (BIG, False)):  # a slab 2 m up east of the spot: over a 1.5 m head, a 2.475 m one's way
        world = room(scale)
        high = arcade.SpriteSolidColor(200, 400, 315, 100)  # (its west edge 215 px: the spot at 200 is clear of it)
        high.mesh_entity_data = {"elevation": 2.0 * P}
        window = SimpleNamespace(hd2d_world=world, scene_controller=SimpleNamespace(solid_sprites=[high]))
        rng, inside = random.Random(5), 0
        for _ in range(40):
            coin = arcade.SpriteSolidColor(18, 18)
            coin.mesh_entity_data = {"elevation": 0.0}
            land(window, coin, {"x": 200.0, "y": 100.0, "elevation": 0.0}, rng)
            inside += bool(arcade.check_for_collision(coin, high))
        assert (inside > 0) is caught, f"scale {scale}: {inside} of 40 landed in it"


# ---------------------------------------------------------------------------------------------- the talk reach


@pytest.mark.fast
def test_the_talk_reach_follows_the_rooms_size_in_one_place() -> None:
    assert reach(None) == 72.0 == DEFAULT_INTERACT_MAX_DIST
    assert reach(room(1.0)) == 72.0
    assert reach(room(BIG)) == pytest.approx(118.8)
    assert reach(room(0.5)) == 36.0
    assert reach(SimpleNamespace(scale=3.0)) == 72.0, "what is not a World is not asked"
    assert reach(room(BIG), 100.0) == 100.0 and reach(room(BIG), "90") == 90.0, "a number asked for is kept as it is"


@pytest.mark.fast
def test_a_game_that_set_the_controllers_radius_keeps_it_and_is_never_multiplied() -> None:
    controller = PlayerController.__new__(PlayerController)
    assert controller._interact_reach() is None, "the engine's own: the room's reach"
    controller.INTERACT_RADIUS = 118.8  # (what a game sets on the live controller)
    assert controller._interact_reach() == 118.8
    assert reach(room(BIG), controller._interact_reach()) == 118.8, "not 196"
    controller.INTERACT_RADIUS = 200.0
    assert reach(room(BIG), controller._interact_reach()) == 200.0


# ---------------------------------------------------------------------------------------------- the room edit


def hd2d_room(**extra: Any) -> dict[str, Any]:
    return {"name": "r", "entities": [], "settings": {"world_width": 640, "world_height": 640,
                                                      "hd2d": {"ground": {"from": [0, 0], "to": [640, 640]}, **extra}}}


@pytest.mark.fast
def test_set_body_scale_writes_the_key_one_clears_it_and_bad_values_change_nothing() -> None:
    scene = hd2d_room()
    big = ops.set_body_scale(scene, BIG)
    assert big["settings"]["hd2d"]["body_scale"] == BIG and "body_scale" not in scene["settings"]["hd2d"]
    assert "body_scale" not in ops.set_body_scale(big, 1)["settings"]["hd2d"], "1 is the default: no key"
    assert ops.set_body_scale(scene, 1.234567)["settings"]["hd2d"]["body_scale"] == 1.2346
    for bad in (0.4, 3.5, "big", True, None, float("nan")):
        with pytest.raises(ops.OpError, match="character size is a number from 0.5 to 3"):
            ops.set_body_scale(scene, bad)
    with pytest.raises(ops.OpError, match="isn't an HD-2D room"):
        ops.set_body_scale({"name": "2d", "entities": [], "settings": {}}, 2)


@pytest.mark.fast
def test_what_a_size_comes_to_in_metres_is_what_the_world_says() -> None:
    info = ops.body_scale_of(hd2d_room(body_scale=BIG))
    assert (info["hd2d"], info["scale"], info["error"]) == (True, BIG, None)
    assert (info["body_m"], info["step_m"], info["wade_m"]) == (2.475, 0.5775, 0.825)
    base = ops.body_scale_of(hd2d_room())
    assert (base["body_m"], base["step_m"], base["wade_m"]) == (BODY, STEP, DEEP)
    bad = ops.body_scale_of(hd2d_room(body_scale=7))
    assert bad["error"] and bad["scale"] == 1.0
    assert ops.body_scale_of({"entities": [], "settings": {}})["hd2d"] is False


@pytest.mark.fast
def test_the_ai_sets_many_rooms_in_one_transaction_one_undo_step(tmp_path: Path) -> None:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    start = project.current
    keys = [project.add_hd2d_room(label, 16, 12)[0] for label in ("Harbour", "Tower")]
    changes = [{"op": "set_body_scale", "room": key, "scale": BIG} for key in keys]
    with pytest.raises(authoring.ChangeError, match="isn't an HD-2D room"):  # (the start room is 2D: nothing changes)
        authoring.apply(project, [*changes, {"op": "set_body_scale", "room": start, "scale": BIG}])
    assert [ops.body_scale_of(project.scene(k))["scale"] for k in keys] == [1.0, 1.0]
    result = authoring.apply(project, changes)
    assert result["applied"] == 2
    assert [ops.body_scale_of(project.scene(k))["scale"] for k in keys] == [BIG, BIG]
    assert project.undo(), "one step"
    assert [ops.body_scale_of(project.scene(k))["scale"] for k in keys] == [1.0, 1.0]
    listed = {d["op"]: d for d in authoring.describe()}["set_body_scale"]
    assert listed["scope"] == "room" and [p["name"] for p in listed["params"]] == ["room", "scale"]


# ---------------------------------------------------------------------------------------------- old saves


def player_at(x_m: float, y_m: float, elevation_m: float = 0.0) -> Any:
    """A 32 x 48 px player, its feet box the bottom quarter, standing at (x, y) m."""
    hero = SimpleNamespace(center_x=x_m * P, center_y=y_m * P + 18, width=32.0, height=48.0, scale_x=1.0,
                           mesh_tag="player", mesh_name="player",
                           mesh_entity_data={"elevation": round(elevation_m * P, 3),
                                             "components": {"collider": {"kind": "box", "auto": True}}})
    return hero


def fits(world: World, hero: Any) -> bool:
    box = entity_aabb(hero)
    return world.stand(box.x / P, box.y / P, hero.mesh_entity_data["elevation"] / P, box.w / 2 / P, box.h / 2 / P) is not None


def under_a_low_deck(scale: float) -> World:
    """A 4 m square deck (x 4..8 m, y 0..4 m) 2 m up over open ground."""
    return room(scale, ("d", "floor", 0.0, 128, 2.0 * P))


@pytest.fixture
def runtime_log(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    """caplog on ``engine.hd2d.runtime`` (engine loggers don't propagate: caplog would miss them)."""
    logger = logging.getLogger("engine.hd2d.runtime")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger=logger.name):
            yield caplog
    finally:
        logger.removeHandler(caplog.handler)


@pytest.mark.fast
def test_a_saved_player_under_a_deck_now_too_low_is_put_on_free_ground_they_can_walk_away_from() -> None:
    world = under_a_low_deck(BIG)
    hero = player_at(6.0, 2.0)  # under the deck's middle
    assert not fits(world, hero), "stuck: the deck is under 2.475 m"
    assert world.unstick(hero) == "moved"
    assert fits(world, hero) and hero.mesh_hd2d_floor == "ground"
    moved = math.hypot(hero.center_x - 6.0 * P, hero.center_y - (2.0 * P + 18)) / P
    assert 2.0 <= moved <= 3.5, f"the nearest free ground ({moved:.2f} m)"
    box = entity_aabb(hero)
    assert not (3.5 < box.x / P < 8.5 and -0.2 < box.y / P < 4.2), "out from under the deck"
    assert world.unstick(hero) == "fits", "and it stays there"


@pytest.mark.fast
def test_a_player_who_fits_is_not_touched_and_neither_is_one_at_size_one() -> None:
    world = under_a_low_deck(BIG)
    hero = player_at(12.0, 2.0, 0.0004)  # beside the deck, a hair off the ground
    before = (hero.center_x, hero.center_y, dict(hero.mesh_entity_data))
    assert world.unstick(hero) == "fits"
    assert (hero.center_x, hero.center_y, hero.mesh_entity_data) == before, "not even settled on the floor"
    one = player_at(6.0, 2.0)
    assert under_a_low_deck(1.0).unstick(one) == "fits", "a 2 m deck is high enough for 1.5 m"
    assert (one.center_x, one.center_y) == (6.0 * P, 2.0 * P + 18)


@pytest.mark.fast
def test_the_loaded_save_rule_logs_once_moves_only_the_stuck_and_never_at_size_one(runtime_log: pytest.LogCaptureFixture) -> None:
    caplog = runtime_log
    hero = player_at(6.0, 2.0)
    settle_loaded_player(under_a_low_deck(BIG), hero)
    assert fits(under_a_low_deck(BIG), hero)
    says = [r.getMessage() for r in caplog.records if "no longer fits" in r.getMessage()]
    assert len(says) == 1 and "1.65" in says[0]
    caplog.clear()
    fine = player_at(12.0, 2.0)
    settle_loaded_player(under_a_low_deck(BIG), fine)
    assert (fine.center_x, fine.center_y) == (12.0 * P, 2.0 * P + 18) and not caplog.records
    block = room(1.0, ("b", "solid", 3.0, 128, 0.0))  # a block 3 m tall: the player inside it, at size 1
    inside = player_at(6.0, 2.0)
    assert not fits(block, inside)
    settle_loaded_player(block, inside)
    assert (inside.center_x, inside.center_y) == (6.0 * P, 2.0 * P + 18) and not caplog.records, "as today"


@pytest.mark.fast
def test_no_free_spot_leaves_the_player_where_they_are_with_a_warning(runtime_log: pytest.LogCaptureFixture) -> None:
    """A ground 3 m square, all of it walled in: nowhere to stand."""
    wall = Collider("w", "wall", [], (0.0, 0.0, 0.0), (3.0, 3.0, 4.0))
    world = World(parse_hd2d({"body_scale": BIG, "structures": [{"id": "w", "model": "w.glb", "x": 0, "y": 0}],
                              "ground": {"from": [0, 0], "to": [96, 96]}}), {"w.glb": Model(Path("w.glb"), [], [wall])})
    hero = player_at(1.5, 1.5)
    assert not fits(world, hero)
    settle_loaded_player(world, hero)
    assert (hero.center_x, hero.center_y) == (1.5 * P, 1.5 * P + 18)
    warned = [r for r in runtime_log.records if r.levelno == logging.WARNING and "left where they are" in r.getMessage()]
    assert len(warned) == 1


def kerb(scale: float, length: float = 4.0) -> World:
    """A kerb 0.2 m high and 0.7 m wide, x 6 to 6.7 m, along the ground from y 0."""
    top = [((6.0, 0.0, 0.2), (6.7, 0.0, 0.2), (6.7, length, 0.2)), ((6.0, 0.0, 0.2), (6.7, length, 0.2), (6.0, length, 0.2))]
    model = Model(Path("k.glb"), [], [Collider("k", "solid", top, (6.0, 0.0, 0.0), (6.7, length, 0.2))])
    return World(parse_hd2d({"body_scale": scale, "ground": {"from": [0, 0], "to": [640, 640]},
                             "structures": [{"id": "k", "model": "k.glb", "x": 0, "y": 0}]}), {"k.glb": model})


@pytest.mark.fast
@pytest.mark.parametrize("length", [2.0, 15.0])
def test_at_a_size_under_one_a_player_saved_on_a_kerb_is_put_beside_it(length: float) -> None:
    road, hero = kerb(0.5, length), player_at(6.35, 1.0, 0.2)
    for dx, dy in ((9.0, 0.0), (-9.0, 0.0), (0.0, -9.0)):
        for _ in range(20):
            road.move(hero, (dx, dy), [])
    assert hero.mesh_entity_data["elevation"] == pytest.approx(6.4), "0.2 m is a ledge to them: they can't walk off"
    hero = player_at(6.35, 1.0, 0.2)
    settle_loaded_player(road, hero)
    x, y = hero.center_x / P, (hero.center_y - 18) / P
    assert hero.mesh_entity_data["elevation"] == 0.0 and fits(road, hero), "on the ground"
    assert abs(x - 6.35) <= 1.6 and abs(y - 1.0) <= 1.6, (x, y)


@pytest.mark.fast
@pytest.mark.parametrize("scale", [0.6, 1.0, BIG])
def test_a_kerb_they_can_step_off_leaves_them_on_it(scale: float) -> None:
    hero = player_at(6.35, 1.0, 0.2)
    before = (hero.center_x, hero.center_y, dict(hero.mesh_entity_data))
    assert kerb(scale).unstick(hero) == "fits"
    assert (hero.center_x, hero.center_y, hero.mesh_entity_data) == before


@pytest.mark.fast
def test_at_a_size_under_one_a_rail_they_cant_step_over_keeps_a_loaded_player_in() -> None:
    """0.3 m high round 2.4 x 2.8 m: over their own step (0.175 m), under size 1's."""
    pen = level(0.5, walls=((0.3, 9.8, 10.0, 0.0, 3.0), (0.3, 12.0, 12.2, 0.0, 3.0), (0.3, 9.8, 12.2, 0.0, 0.2),
                            (0.3, 9.8, 12.2, 3.0, 3.2)))
    hero = player_at(11.0, 1.5)
    settle_loaded_player(pen, hero)
    assert (hero.center_x, hero.center_y) == (11.0 * P, 1.5 * P + 18)


@pytest.mark.fast
def test_off_a_kerb_goes_by_the_step_of_size_one_and_over_a_rail_by_their_own() -> None:
    """(Both ways a rail is met: standing in it, and stepping over one thinner than the steps between two spots.)"""
    walker = level(0.5, walls=((0.3, 10.0, 10.05, 0.0, 20.0),))
    walker.step = STEP
    assert walker.stand(10.0, 5.0, 0.0, 0.02, 0.02) is None
    assert walker._walk_clear((9.9, 5.0, 0.0), (10.15, 5.0, 0.0), 0.01, 0.01, []) is False
    walker.over = STEP
    assert walker.stand(10.0, 5.0, 0.0, 0.02, 0.02) is not None
    assert walker._walk_clear((9.9, 5.0, 0.0), (10.15, 5.0, 0.0), 0.01, 0.01, []) is True


@pytest.mark.fast
def test_at_a_size_under_one_open_ground_and_a_little_walled_yard_are_no_kerb(runtime_log: pytest.LogCaptureFixture) -> None:
    hero = player_at(12.0, 8.0)
    assert kerb(0.5).unstick(hero) == "fits"
    yard = level(0.5, walls=((4.0, 9.8, 10.0, 0.0, 3.0), (4.0, 12.0, 12.2, 0.0, 3.0), (4.0, 9.8, 12.2, 0.0, 0.2),
                             (4.0, 9.8, 12.2, 3.0, 3.2)))
    hero = player_at(11.0, 1.5)
    yard._walk_clear = lambda *_a: pytest.fail("nothing is wrong with it: no spot is looked for")  # type: ignore[method-assign]
    settle_loaded_player(yard, hero)
    assert (hero.center_x, hero.center_y) == (11.0 * P, 1.5 * P + 18), "nowhere they could have walked to: they stay"
    assert not runtime_log.records, "and nothing is said: they stand"


# ---------------------------------------------------------------------------------------------- Studio


@pytest.mark.fast
def test_studios_character_size_field_shows_the_metres_names_other_rooms_and_is_one_edit(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_hd2d
    from engine.studio_hd2d import Hd2dView

    class Rows(list):
        def add(self, widget: Any) -> Any:
            self.append(widget)
            return widget

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    here, there = (project.add_hd2d_room(label, 16, 12)[0] for label in ("Harbour", "Tower"))
    project.current = here
    project.scenes[there] = ops.set_body_scale(project.scene(there), 2)
    said: list[str] = []
    edits: list[str] = []

    def edit(change: Any, ok: str = "") -> bool:
        project.scenes[project.current] = change(project.scene())
        edits.append(ok)
        return True

    labels: list[str] = []
    fields: dict[str, Any] = {}
    studio = SimpleNamespace(project=project, _edit=edit, _label=lambda text, **_kw: labels.append(text) or text)
    view = SimpleNamespace(studio=studio, sizes_read={})
    view._other_sizes = lambda mine: Hd2dView._other_sizes(view, mine)
    view.set_body_scale = lambda said_, scale: Hd2dView.set_body_scale(view, said_, scale)
    monkeypatch.setattr(studio_hd2d, "gui", SimpleNamespace(UIBoxLayout=Rows, UISpace=lambda height: height))

    def field(label: str, key: str, value: str, commit: Any) -> None:
        fields[key] = (label, value, commit)

    number = lambda commit, *_a: commit  # noqa: E731  (the clamped parse is Studio's own: the value is passed on)
    Hd2dView._size_section(view, Rows(), 330, field, number)
    assert fields["body_scale"][1] == "1" and "Size (0.5-3, 1 = base)" in fields["body_scale"][0]
    assert any("1.5 m tall, steps up to 0.35 m, wades up to 0.5 m, talks within 72 px" in t for t in labels), labels
    assert any("Tower (2)" in t and "another size" in t for t in labels), labels
    fields["body_scale"][2](BIG)
    assert edits == ["Character size 1.65."] and ops.body_scale_of(project.scene())["scale"] == BIG
    labels.clear()
    Hd2dView._size_section(view, Rows(), 330, field, number)
    assert any("2.475 m tall, steps up to 0.5775 m, wades up to 0.825 m, talks within 118.8 px" in t for t in labels), labels
    assert fields["body_scale"][1] == "1.65" and said == []


@pytest.mark.fast
def test_the_new_place_is_one_they_can_walk_away_from_not_a_closed_alcove_beside_them() -> None:
    """An alcove, 1 m wide, open to the underside of the deck: the nearest free spot (walkable to) is in it, a pocket they
    would sit in again; the player is put on the open ground a little farther instead."""
    world = level(BIG, decks=DECK, walls=((4.0, 1.8, 3.7, 1.3, 1.5), (4.0, 1.8, 3.7, 2.5, 2.7), (4.0, 1.8, 2.0, 1.3, 2.7)))
    hero = player_at(5.0, 2.0)
    assert not fits(world, hero)
    got = rescued(world, hero)
    assert got[0] == "moved" and fits(world, hero)
    assert not (1.8 < got[1] < 3.7 and 1.3 < got[2] < 2.7), f"inside the alcove at ({got[1]:.2f}, {got[2]:.2f})"


def slab(z: float, x0: float, x1: float, y0: float, y1: float) -> list[Any]:
    return [((x0, y0, z), (x1, y0, z), (x1, y1, z)), ((x0, y0, z), (x1, y1, z), (x0, y1, z))]


def level(scale: float, *, decks: tuple[tuple[float, float, float, float, float], ...] = (),
          walls: tuple[tuple[float, float, float, float, float], ...] = (), ground: tuple[int, int] = (640, 640),
          extra: dict[str, Model] | None = None, ponds: tuple[Any, ...] = ()) -> World:
    """A ground (px), decks (model height, x0, x1, y0, y1 m: open underneath) and walls (4 m tall unless the first number
    says: top height, x0, x1, y0, y1 m), all in one model placed at the origin."""
    colliders = [Collider(f"d{i}", "floor", slab(f32(z), a, b, c, d), (a, c, z), (b, d, z)) for i, (z, a, b, c, d) in enumerate(decks)]
    colliders += [Collider(f"w{i}", "wall", [], (a, c, 0.0), (b, d, z)) for i, (z, a, b, c, d) in enumerate(walls)]
    models = {"m.glb": Model(Path("m.glb"), [], colliders), **(extra or {})}
    block: dict[str, Any] = {"ground": {"from": [0, 0], "to": list(ground)},
                             "structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}]}
    if scale != 1.0:
        block["body_scale"] = scale
    return World(parse_hd2d(block), models, ponds)


def bar(x0: float, y0: float, x1: float, y1: float, elevation_m: float = 0.0) -> Any:
    """A 2D solid (a locked door, bars, a person standing in a corridor), its box x0..x1 by y0..y1 m."""
    w, h = (x1 - x0) * P, (y1 - y0) * P
    return SimpleNamespace(center_x=(x0 + x1) / 2 * P, center_y=(y0 + y1) / 2 * P, width=w, height=h, scale_x=1.0,
                           mesh_entity_data={"elevation": elevation_m * P, "components": {"collider": {"kind": "box", "w": w, "h": h}}})


def rescued(world: World, hero: Any, *solids: Any) -> tuple[str, float, float, float]:
    """What ``unstick`` says, and where the feet end (x, y, elevation m)."""
    answer = world.unstick(hero, solids)
    box = entity_aabb(hero)
    return answer, box.x / P, box.y / P, hero.mesh_entity_data["elevation"] / P


DECK = ((2.0, 4.0, 8.0, 0.0, 4.0),)  # a 2 m deck, x 4..8 m, y 0..4 m


@pytest.mark.fast
def test_the_rescue_never_crosses_a_wall_beside_the_deck() -> None:
    """The reviewer's case: a 4 m wall along y 4.0 to 4.2; the open ground out from under the deck on the player's own side
    is 2.3 m away, the far side of the wall under 1 m."""
    world = level(BIG, decks=DECK, walls=((4.0, 0.0, 20.0, 4.0, 4.2),))
    for y in (3.2, 3.4, 3.5):
        hero = player_at(6.0, y)
        assert not fits(world, hero) and fits(level(1.0, decks=DECK, walls=((4.0, 0.0, 20.0, 4.0, 4.2),)), hero)
        answer, _x, fy, fz = rescued(world, hero)
        assert (answer, fz) == ("moved", 0.0) and fy < 4.0, f"y {y}: {answer} at y {fy:.2f}"
        assert fits(world, hero)
    walled = level(BIG, decks=DECK, walls=((4.0, 0.0, 20.0, 4.0, 4.2), (4.0, 0.0, 20.0, -0.2, 0.0),
                                           (4.0, 3.2, 3.4, -0.2, 4.2), (4.0, 8.6, 8.8, -0.2, 4.2)))
    hero = player_at(6.0, 2.0)
    assert rescued(walled, hero)[0] == "none", "a closed cell the story put the player in: stays"
    assert (hero.center_x, hero.center_y) == (6.0 * P, 2.0 * P + 18)


@pytest.mark.fast
def test_a_hall_under_one_deck_leaves_the_player_where_they_are_not_up_on_the_deck() -> None:
    """60 m under one 2 m deck (a roof or an upper floor): the nearest edge is 30 m away; nothing within 10 m."""
    world = level(BIG, decks=((2.0, 0.0, 60.0, 0.0, 20.0),), ground=(2048, 800))
    hero = player_at(30.0, 10.0)
    assert not fits(world, hero)
    assert rescued(world, hero) == ("none", 30.0, pytest.approx(10.0, abs=0.01), 0.0)
    assert (hero.center_x, hero.center_y) == (30.0 * P, 10.0 * P + 18)


def corridor(**kw: Any) -> World:
    return level(BIG, decks=((2.0, 4.0, 8.0, 0.0, 4.0),), ground=(1024, 128), **kw)  # a 4 m wide strip, 32 m long


@pytest.mark.fast
@pytest.mark.parametrize(("barriers", "answer", "side"), [
    ((), "moved", "west"),
    ((bar(3.0, -1.0, 3.6, 5.0),), "moved", "east"),  # a locked door / bars / a person in the way west: the east side
    ((bar(8.3, -1.0, 8.9, 5.0),), "moved", "west"),
    ((bar(3.0, -1.0, 3.6, 5.0), bar(8.3, -1.0, 8.9, 5.0)), "none", None),  # a door on each side: the player stays
    ((bar(3.0, -1.0, 3.6, 5.0, elevation_m=3.0),), "moved", "west"),  # a barrier on another level (3 m up) is no barrier
])
def test_the_rescue_never_crosses_a_locked_door_bars_or_a_person_in_a_corridor(barriers: Any, answer: str, side: Any) -> None:
    world = corridor()
    hero = player_at(6.0, 2.0)
    got = rescued(world, hero, *barriers)
    assert got[0] == answer, got
    if side == "west":
        assert got[1] < 3.6
    elif side == "east":
        assert got[1] > 8.0
    else:
        assert (hero.center_x, hero.center_y) == (6.0 * P, 2.0 * P + 18)


@pytest.mark.fast
def test_a_person_the_player_already_overlaps_is_no_barrier() -> None:
    hero = player_at(6.0, 2.0)
    assert rescued(corridor(), hero, bar(5.5, 1.0, 6.5, 3.0))[0] == "moved"


@pytest.mark.fast
def test_a_low_bridge_beside_them_is_not_stepped_up_onto() -> None:
    """A block 0.5 m high west of the deck is within the 1.65 step (0.5775) of the ground but not within the 0.35 step the
    player had: the player is never put up on it."""
    block = Collider("b", "solid", slab(0.5, 0.0, 3.4, 0.0, 4.0), (0.0, 0.0, 0.5), (3.4, 4.0, 0.5))
    world = level(BIG, decks=DECK, extra={"b.glb": Model(Path("b.glb"), [], [block])})
    world = World(parse_hd2d({"body_scale": BIG, "ground": {"from": [0, 0], "to": [640, 640]},
                              "structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0},
                                             {"id": "b", "model": "b.glb", "x": 0, "y": 0}]}), {
        "m.glb": Model(Path("m.glb"), [], [Collider("d", "floor", slab(f32(2.0), 4.0, 8.0, 0.0, 4.0), (4.0, 0.0, 2.0), (8.0, 4.0, 2.0))]),
        "b.glb": Model(Path("b.glb"), [], [block])})
    hero = player_at(5.0, 2.0)
    got = rescued(world, hero)
    assert got[0] == "moved" and got[3] == 0.0 and not (got[1] < 3.5 and got[2] < 4.2), got


@pytest.mark.fast
def test_a_slope_they_could_walk_is_a_way_out() -> None:
    ramp = Collider("r", "floor", [((0.0, 0.0, 0.0), (3.8, 0.0, 0.3), (3.8, 4.0, 0.3)), ((0.0, 0.0, 0.0), (3.8, 4.0, 0.3), (0.0, 4.0, 0.0))],
                    (0.0, 0.0, 0.0), (3.8, 4.0, 0.3))
    world = World(parse_hd2d({"body_scale": BIG, "ground": {"from": [0, 0], "to": [1024, 128]},
                              "structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}, {"id": "r", "model": "r.glb", "x": 0, "y": 0}]}), {
        "m.glb": Model(Path("m.glb"), [], [Collider("d", "floor", slab(f32(2.0), 4.0, 8.0, 0.0, 4.0), (4.0, 0.0, 2.0), (8.0, 4.0, 2.0))]),
        "r.glb": Model(Path("r.glb"), [], [ramp])})
    hero = player_at(5.0, 2.0)
    got = rescued(world, hero)
    assert got[0] == "moved" and got[1] < 3.8 and 0.0 <= got[3] <= 0.31 and fits(world, hero), got


@pytest.mark.fast
def test_the_walk_check_wades_only_what_the_size_it_runs_at_could() -> None:
    """The rescue judges the walk with size 1 (what the player could do when saved): a 0.8 m ford is crossed at 1.65, not at 1."""
    across = ((25.0, 17.0, 0.0), (25.0, 20.6, 0.0))
    assert ford(BIG, 0.8)._walk_clear(*across, 0.3, 0.19, []) is True
    assert ford(1.0, 0.8)._walk_clear(*across, 0.3, 0.19, []) is False


@pytest.mark.fast
def test_the_rescue_walks_with_the_smaller_of_size_one_and_the_rooms_size(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[float, float]] = []
    walk = World._walk_clear
    monkeypatch.setattr(World, "_walk_clear", lambda self, *a: seen.append((self.step, self.body)) or walk(self, *a))
    level(BIG, decks=DECK).unstick(player_at(5.0, 2.0))
    level(0.8, decks=((1.0, 4.0, 8.0, 0.0, 4.0),)).unstick(player_at(5.0, 2.0))
    assert seen[0] == (STEP, BODY) and seen[-1] == body_sizes(0.8)[:2]


# ---------------------------------------------------------------------------------------------- every reader of the size


def wall_room(scale: float, z0: float, z1: float, x1: float = 2.4) -> World:
    """A flat room and a wall box from model height ``z0`` to ``z1``, x 2 to ``x1`` m, y 0 to 20 m."""
    return level(scale, walls=((z1, 2.0, x1, 0.0, 20.0),)) if z0 == 0.0 else World(
        parse_hd2d({**({"body_scale": scale} if scale != 1.0 else {}), "ground": {"from": [0, 0], "to": [640, 640]},
                    "structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}]}),
        {"m.glb": Model(Path("m.glb"), [], [Collider("w", "wall", [], (2.0, 0.0, z0), (x1, 20.0, z1))])})


@pytest.mark.fast
def test_a_low_wall_box_is_stepped_over_and_a_high_one_walked_under_by_the_rooms_size() -> None:
    """A box up to 0.5 m is over the 0.5775 m step at 1.65, not over the 0.35 m one at 1; one from 2 m up is over a 1.5 m
    head, not a 2.475 m one."""
    for z0, z1, blocks_at_one, blocks_at_big in ((0.0, 0.5, True, False), (2.0, 3.0, False, True)):
        for scale, blocks in ((1.0, blocks_at_one), (BIG, blocks_at_big)):
            assert (wall_room(scale, z0, z1).stand(2.2, 5.0, 0.0, 0.3, 0.19) is None) is blocks, (z0, z1, scale)


@pytest.mark.fast
def test_the_npcs_route_climbs_a_step_of_the_rooms_size_and_the_walk_planner_follows() -> None:
    block = Collider("b", "solid", slab(0.5, 4.0, 8.0, 0.0, 4.0), (4.0, 0.0, 0.5), (8.0, 4.0, 0.5))
    for scale, route in ((1.0, False), (BIG, True)):
        world = World(parse_hd2d({**({"body_scale": scale} if scale != 1.0 else {}), "ground": {"from": [0, 0], "to": [320, 128]},
                                  "structures": [{"id": "b", "model": "b.glb", "x": 0, "y": 0}]}), {"b.glb": Model(Path("b.glb"), [], [block])})
        assert bool(world.path((2.0, 2.0, 0.0), (6.0, 2.0, 0.5))) is route, scale
        assert bool(world.path((2.0, 2.0, 0.0), (6.0, 2.0, 0.0))) is route, "a goal 0.5 m under its floor is that floor"
        assert bool(world.path((6.0, 2.0, 0.0), (2.0, 2.0, 0.0))) is route, "and a start 0.5 m under it"
        assert (world.walkable() > 0) and (world._nav_grid().get(world._cell(6.0, 2.0)) == [0.5] or not route)


@pytest.mark.fast
def test_walking_past_a_2d_solid_two_metres_up_depends_on_the_rooms_body() -> None:
    """A solid at elevation 2 m is another level for a 1.5 m body, in the way of a 2.475 m one (World.move's level)."""
    from engine.hd2d.world import _on_level

    for scale, on_level in ((1.0, False), (BIG, True)):
        world = room(scale)
        seen: list[list[Any]] = []

        def sweep(sprite: Any, delta: tuple[float, float], solids: list[Any], /, *, push_out: bool = True) -> None:
            seen.append(list(solids))
            sprite.center_x += delta[0]
            sprite.center_y += delta[1]

        up = bar(8.0, 0.0, 9.0, 4.0, elevation_m=2.0)
        hero = player_at(3.0, 2.0)
        world.move(hero, (3.0, 0.0), [up], sweep)
        assert (up in seen[0]) is on_level, scale
        water = SimpleNamespace(mesh_behaviours=("WaterSurface",), mesh_entity_data={"elevation": 2.4 * P})
        assert _on_level(water, 0.0, world.body, world.step) is on_level, "a water surface is its level only: 2.4 m up"
        assert _on_level(SimpleNamespace(mesh_behaviours=("WaterSurface",), mesh_entity_data={"elevation": -0.5 * P}), 0.0,
                         world.body, world.step) is (scale != 1.0), "and a step over it"


@pytest.mark.fast
def test_same_level_looks_for_a_floor_between_over_the_rooms_step() -> None:
    """A deck 0.45 m over the lower one's place is no floor between at 1.65 (a step is 0.5775 m), is at 1."""
    for scale, apart in ((1.0, False), (BIG, True)):
        world = level(scale, decks=((0.45, 0.0, 8.0, 0.0, 8.0),))
        assert same_level(world, sprite_at(0.0), sprite_at(1.4 * P)) is apart, scale  # (1.4 m: within a 1.5 m body at 1 too)


def pond_room(scale: float) -> World:
    from engine import water
    from engine.hd2d.river import Pond

    sea = Pond("sea", (160.0, 160.0), 64.0, water.parse_water({"preset": "pond", "shape": "rect", "width": 400, "height": 400,
                                                              "passable": "wade", "wade_depth": 0.5}))
    return World(parse_hd2d({**({"body_scale": scale} if scale != 1.0 else {}), "ground": {"from": [0, 0], "to": [320, 320]}}), {}, (sea,))


@pytest.mark.fast
def test_a_pond_sheet_two_metres_over_the_ground_is_water_to_a_tall_body_only() -> None:
    """The sheet's depth window is the body: 2 m over the floor is too far up to wet a 1.5 m character, not a 2.475 m one."""
    assert pond_room(1.0).stand(5.0, 5.0, 0.0, 0.3, 0.19) is not None
    assert pond_room(BIG).stand(5.0, 5.0, 0.0, 0.3, 0.19) is None


@pytest.mark.fast
def test_the_ponds_in_water_test_uses_the_rooms_body() -> None:
    from engine import surface_fx as fx
    from engine import water as water_mod
    from engine.environment import EnvironmentState, RoomEnvironment

    def window(scale: float) -> Any:
        pond = SimpleNamespace(center_x=320.0, center_y=320.0, mesh_entity_data={"elevation": 2.0 * P}, mesh_behaviours_runtime=[])
        body = water_mod.Body(pond, water_mod.parse_water({"preset": "puddle", "width": 96, "height": 96, "shape": "rect"}))
        return SimpleNamespace(hd2d_renderer=SimpleNamespace(), hd2d_world=room(scale),
                               environment=EnvironmentState(room=RoomEnvironment(water_bodies=[body])))

    assert fx.in_water(window(1.0), 320, 320, 0.0) is False and fx.in_water(window(BIG), 320, 320, 0.0) is True


@pytest.mark.fast
def test_export_says_a_room_whose_character_size_the_game_cant_read() -> None:
    from engine.tooling.export_bundle import _GameContent

    errors: list[str] = []
    fake: Any = SimpleNamespace(errors=errors, roots=[], locate=lambda *a, **k: None)
    scene = {"settings": {"world_width": 640, "world_height": 640, "hd2d": {"body_scale": 9}}}
    _GameContent.hd2d(fake, scene, "scenes/a.json")
    assert len(errors) == 1 and "character size" in errors[0] and "body_scale" in errors[0], errors
    errors.clear()
    scene["settings"]["hd2d"]["body_scale"] = BIG
    _GameContent.hd2d(fake, scene, "scenes/a.json")
    assert errors == []


@pytest.mark.fast
def test_a_melee_line_of_sight_follows_the_rooms_step_and_body() -> None:
    """A wall box up to 0.5 m is stepped over at 1.65 (not at 1); one from 2 m up is over a 1.5 m head, not a 2.475 m one;
    a target 0.5 m up on level ground is within a 1.65 step of the line's floor."""
    low, high = (0.0, 0.5), (2.0, 3.0)
    for (z0, z1), at_one in ((low, False), (high, True)):
        for scale, clear in ((1.0, at_one), (BIG, not at_one)):
            assert wall_room(scale, z0, z1).line_clear((1.0, 5.0, 0.0), (4.0, 5.0, 0.0)) is clear, (z0, scale)
    assert room(1.0).line_clear((1.0, 5.0, 0.0), (4.0, 5.0, 0.5)) is False
    assert room(BIG).line_clear((1.0, 5.0, 0.0), (4.0, 5.0, 0.5)) is True


@pytest.mark.fast
def test_a_railing_thinner_than_the_samples_is_met_by_the_line_of_sight_with_the_rooms_sizes() -> None:
    """A 1 cm railing between two samples of the line: 0.5 m high stops a melee at 1, not at 1.65; 2 to 3 m up the other way."""
    for (z0, z1), at_one in (((0.0, 0.5), False), ((2.0, 3.0), True)):
        for scale, clear in ((1.0, at_one), (BIG, not at_one)):
            assert wall_room(scale, z0, z1, 2.01).line_clear((1.1, 5.0, 0.0), (4.1, 5.0, 0.0)) is clear, (z0, scale)


@pytest.mark.fast
def test_reseat_puts_a_character_a_structure_appeared_over_on_the_nearest_spot_it_fits() -> None:
    """The base's own rescue (a structure shown over a character), at the rooms size: the deck 2 m up is too low for 2.475 m."""
    world = level(BIG, decks=DECK)
    hero = player_at(5.0, 2.0)
    assert not fits(world, hero)
    assert world.reseat(hero) is True and fits(world, hero)
    assert world.reseat(hero) is False, "and settled there"


FEET_BOXES = [(32, 6), (6, 6), (4, 4)]  # px: a wide flat box, a small square one, a tiny one (under 0.23 m a side)


def small_hero(w_px: int, h_px: int, x_m: float = 5.0, y_m: float = 2.0) -> Any:
    """A player whose feet box is ``w_px`` x ``h_px`` (an explicit collider), standing at (x, y) m."""
    return SimpleNamespace(center_x=x_m * P, center_y=y_m * P, width=32.0, height=48.0, scale_x=1.0,
                           mesh_entity_data={"elevation": 0.0, "components": {"collider": {"kind": "box", "w": w_px, "h": h_px}}})


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
@pytest.mark.parametrize("diagonal", [False, True])
def test_a_2_cm_railing_stops_the_rescues_walk_whatever_the_size_of_the_feet(w: int, h: int, diagonal: bool) -> None:
    """A 2 cm railing between two samples of the walk: a feet box shorter than the 0.25 m spacing must not slip through."""
    hw, hh = w / 2 / P, h / 2 / P
    start, end = (5.0, 1.0, 0.0), ((2.4, 3.0, 0.0) if diagonal else (2.4, 1.0, 0.0))
    fenced = level(BIG, walls=((4.0, 3.0, 3.02, -1.0, 6.0),))
    assert fenced._walk_clear(start, end, hw, hh, []) is False
    assert level(BIG)._walk_clear(start, end, hw, hh, []) is True, "the control: no railing"


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
def test_a_turned_2_cm_railing_stops_it_too(w: int, h: int) -> None:
    from engine.hd2d.world import Wall, _swept_hits

    c = s = math.sqrt(0.5)  # a railing turned 45 degrees, 2 cm thick, 4 m long, centred at (3, 2)
    rail = Wall("r", (0.0, 0.0, 0.0), (6.0, 4.0, 4.0), (3.0, 2.0, 2.0, 0.01, c, s))
    hw, hh = w / 2 / P, h / 2 / P
    assert _swept_hits(rail, 4.0, 1.0, 2.0, 3.0, hw, hh) is True and _swept_hits(rail, 5.0, 1.0, 5.5, 1.5, hw, hh) is False


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
@pytest.mark.parametrize("what", ["wall", "solid"])
def test_the_rescue_leaves_a_small_footed_player_when_a_thin_railing_or_solid_is_the_only_way(w: int, h: int, what: str) -> None:
    """A strip with a deck over the player; a 2 cm railing (or a 2 cm 2D solid) shuts each edge of it: they stay."""
    walls = ((4.0, 3.95, 3.97, -1.0, 5.0), (4.0, 8.03, 8.05, -1.0, 5.0)) if what == "wall" else ()
    world = level(BIG, decks=DECK, walls=walls, ground=(1024, 128))
    solids = (bar(3.95, -1.0, 3.97, 5.0), bar(8.03, -1.0, 8.05, 5.0)) if what == "solid" else ()
    hero = small_hero(w, h)
    assert not fits(world, hero)
    assert world.unstick(hero, solids) == "none"
    assert (hero.center_x, hero.center_y) == (5.0 * P, 2.0 * P)
    open_world = level(BIG, decks=DECK, ground=(1024, 128))
    assert open_world.unstick(small_hero(w, h), ()) == "moved", "the control: with no railing they get out"


def touching(kind: str, w: int, h: int, side: str) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """(walls, solids) of one obstacle exactly against the player's feet box (at (5, 2) m): ``side`` west, east, or south
    (a long face to walk along); a wall, or a 2D solid (a door, a crate, a person: the same box)."""
    hw, hh = w / 2 / P, h / 2 / P
    x0, x1, y0, y1 = {"west": (3.0, 5.0 - hw, -1.0, 5.0), "east": (5.0 + hw, 9.0, -1.0, 5.0),
                      "south": (0.0, 20.0, 2.0 + hh, 5.0)}[side]
    if kind == "wall":
        return ((4.0, x0, x1, y0, y1),), ()
    return (), (bar(x0, y0, x1, y1),)


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
@pytest.mark.parametrize("kind", ["wall", "door", "crate", "npc"])
def test_a_player_exactly_against_something_can_walk_straight_away_or_along_it(w: int, h: int, kind: str) -> None:
    for side, want in (("west", lambda x: x > 8.0), ("south", lambda x: x < 3.9 or x > 8.0)):
        walls, solids = touching("wall" if kind == "wall" else "solid", w, h, side)
        world = level(BIG, decks=DECK, walls=walls, ground=(1024, 128))
        hero = small_hero(w, h)
        assert not fits(world, hero)
        answer = world.unstick(hero, solids)
        assert answer == "moved", (kind, side, answer)
        assert want(hero.center_x / P), (kind, side, hero.center_x / P)


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
@pytest.mark.parametrize("kind", ["wall", "solid"])
def test_a_player_boxed_in_by_what_they_touch_is_not_moved_through_it(w: int, h: int, kind: str) -> None:
    west, east = touching(kind, w, h, "west"), touching(kind, w, h, "east")
    world = level(BIG, decks=DECK, walls=west[0] + east[0], ground=(1024, 128))
    hero = small_hero(w, h)
    assert world.unstick(hero, west[1] + east[1]) == "none"
    assert (hero.center_x, hero.center_y) == (5.0 * P, 2.0 * P)


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
@pytest.mark.parametrize("turn", [30.0, 45.0, 160.0])
def test_a_player_exactly_against_a_turned_wall_can_walk_away_or_along_it_but_not_into_it(w: int, h: int, turn: float) -> None:
    from engine.hd2d.world import Wall, _swept_hits

    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    fence = Wall("f", (-9.0, -9.0, 0.0), (9.0, 9.0, 4.0), (3.0, 2.0, 2.0, 0.01, c, s))  # 4 m long, 2 cm thick
    hw, hh = w / 2 / P, h / 2 / P
    away = 0.01 + hw * abs(s) + hh * abs(c)  # (the feet box's centre when it touches the long face)
    for side in (1.0, -1.0):
        nx, ny = -s * side, c * side
        x, y = 3.0 + nx * away, 2.0 + ny * away
        assert not _swept_hits(fence, x, y, x + nx, y + ny, hw, hh), "straight away"
        assert not _swept_hits(fence, x, y, x + c, y + s, hw, hh) and not _swept_hits(fence, x, y, x - c, y - s, hw, hh)
        assert _swept_hits(fence, x, y, x - nx * 0.001, y - ny * 0.001, hw, hh), "a millimetre into it"


@pytest.mark.fast
@pytest.mark.parametrize(("w", "h"), FEET_BOXES)
def test_a_gap_a_millimetre_narrower_than_the_feet_is_no_way_out(w: int, h: int) -> None:
    """A 2 cm wall between two samples of the walk with a gap in it: as wide as the feet it lets them by, 1 mm less not."""
    hw, hh = w / 2 / P, h / 2 / P
    start, end = (5.0, 1.0, 0.0), (2.4, 1.0, 0.0)

    def gap(half: float) -> World:
        return level(BIG, walls=((4.0, 2.981, 3.001, -1.0, 1.0 - half), (4.0, 2.981, 3.001, 1.0 + half, 6.0)))

    assert gap(hh)._walk_clear(start, end, hw, hh, []) is True
    assert gap(hh - 0.0005)._walk_clear(start, end, hw, hh, []) is False
