"""``feet_up``: how many rows of a picture lie below the feet, on an object and on an Animator's clip. What is refused where
the files are checked, where a marked object stands (one spot, whichever clip plays), its feet box, its 2D order, what the
World answers for the part laid on the floor. The pictures: tests/test_feet_up_gpu.py."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d.glb import Collider, Model
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World
from engine.physics_model import Aabb, entity_aabb, feet_line, feet_y, footprint
from engine.render_sort_model import compute_sprite_render_sort_key, sprite_feet_y
from engine.schema_validation import SchemaValidationError, schema_errors, validate

pytestmark = pytest.mark.fast

CLIP = {"sheet": "a.png", "frame_width": 48, "frame_height": 64, "frames": 4}
BLOW = {"sheet": "b.png", "frame_width": 64, "frame_height": 88, "frames": 4, "feet_up": 24}


def _object(clips: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    return {"id": "hero", "name": "Hero", "x": 100, "y": 100, "behaviours": ["Animator"],
            "behaviour_config": {"Animator": {"animations": clips or {"idle": CLIP, "attack": BLOW}}}, **fields}


# ------------------------------------------------------------------------------------------- the files
def test_a_line_on_the_object_and_on_a_clip_is_part_of_the_format() -> None:
    for entity in (_object(feet_up=0), _object(feet_up=3.5), _object({"idle": CLIP}, feet_up=64), _object({"idle": CLIP}),
                   _object(prefab_id="hero", behaviours=[]), {"x": 1, "y": 2, "feet_up": 12, "sprite": "a.png"},
                   _object({"idle": ["a.png", "b.png"]}, feet_up=4)):
        assert schema_errors(entity, "entity.schema.json") == [], entity
    feetless = dict(BLOW, feet_up=None)
    assert schema_errors(_object({"idle": CLIP, "attack": feetless}), "entity.schema.json") == []


@pytest.mark.parametrize(("entity", "where", "why"), [
    (_object(feet_up=-1), "/feet_up", "less than the minimum"),
    (_object(feet_up="24"), "/feet_up", "'24'"),
    (_object(feet_up=True), "/feet_up", "True"),
    (_object({"idle": CLIP}, feet_up=65), "/behaviour_config/Animator/animations/idle", "65, but the frame is only 64 rows high"),
    (_object({"idle": CLIP, "attack": {**BLOW, "feet_up": 89}}, feet_up=0),
     "/behaviour_config/Animator/animations/attack/feet_up", "89, but the frame is only 88"),
    (_object({"idle": CLIP, "attack": {**BLOW, "feet_up": "low"}}, feet_up=0),
     "/behaviour_config/Animator/animations/attack/feet_up", "'low'"),
    (_object({"idle": CLIP, "attack": BLOW}), "/behaviour_config/Animator/animations/attack", "the object none"),
    ({"x": 1, "y": 2, "feet_up": 0, "behaviours": [{"type": "Animator", "params": {"animations": {"a": {**BLOW, "feet_up": -2}}}}]},
     "/behaviours/0/params/animations/a/feet_up", "0 or more"),
    ({"x": 1, "y": 2, "feet_up": 40, "sprite_sheet": {"frame_width": 32, "frame_height": 32}}, "/feet_up", "only 32 rows"),
])
def test_a_wrong_line_is_refused_by_name_in_rooms_and_prefabs(entity: dict[str, Any], where: str, why: str) -> None:
    room = {"name": "R", "schema_version": 1, "version": 1, "entities": [entity]}
    prefab = [{"id": "p", "display_name": "P", "tags": ["npc"], "entity": {k: v for k, v in entity.items() if k not in ("x", "y")}}]
    for data, schema, at in ((room, "scene.schema.json", "/entities/0"), (prefab, "prefab.schema.json", "/0/entity")):
        found = schema_errors(data, schema)
        assert any(line.startswith(f"at '{at}{where}'") and why in line for line in found), found
        with pytest.raises(SchemaValidationError, match="feet_up"):
            validate(data, schema, "room.json")


def test_the_editing_operations_refuse_it_too_and_keep_a_good_one() -> None:
    from engine import project_ops as ops

    room = {"name": "R", "schema_version": 1, "version": 1, "layers": [], "entities": [_object({"idle": CLIP})]}
    assert ops.find_entity(ops.set_entity_fields(room, "hero", feet_up=6), "hero")["feet_up"] == 6
    with pytest.raises(ops.OpError, match="feet_up"):
        ops.set_entity_fields(room, "hero", feet_up=-6)


# ------------------------------------------------------------------------------------------- where it stands
def _sprite(rows: float = 88.0, width: float = 64.0, scale: float = 1.0, clip: Any = None, **data: Any) -> Any:
    sprite = SimpleNamespace(center_x=100.0, center_y=200.0, width=width * scale, height=rows * scale, bottom=200.0 - rows * scale / 2 + 3,
                             scale_x=scale, scale_y=scale, mesh_entity_data=data)
    if clip is not None:
        sprite.mesh_clip_feet = clip
    return sprite


def test_every_clip_has_its_feet_on_the_resting_pictures_spot() -> None:
    for scale in (1.0, 1.65):
        spots = set()
        for rows, line in ((64.0, None), (88.0, 24.0), (120.0, 40.0), (40.0, 0.0)):
            found = feet_line(_sprite(rows, clip=(48.0, 64.0, line), scale=scale, feet_up=4))
            assert found is not None
            spots.add((found.stands, found.rest, found.rest_below))
            assert found.below == pytest.approx((4.0 if line is None else line) * scale)
        assert spots == {(200.0 - 32.0 * scale + 4.0 * scale, (48.0 * scale, 64.0 * scale), 4.0 * scale)}


def test_without_the_key_nothing_is_asked_of_the_picture() -> None:
    rng = random.Random(4)
    for _ in range(200):
        data: dict[str, Any] = {"feet": rng.choice(("frame", "pixels"))} if rng.random() < 0.6 else {}
        if rng.random() < 0.7:
            data["components"] = {"collider": {"kind": "box", "auto": True}}
        s = _sprite(rng.uniform(8, 200), rng.uniform(8, 200), rng.uniform(0.3, 3), **data)
        assert feet_line(s) is None and sprite_feet_y(s, data) == s.bottom
        assert feet_y(s) == (s.center_y - s.height / 2 if data.get("feet") == "frame" else s.bottom)
        box = footprint(s.width, s.height)
        assert entity_aabb(s) == (Aabb(s.center_x, s.center_y + box["offset_y"], box["w"], box["h"]) if "components" in data
                                  else Aabb(s.center_x, s.center_y, s.width, s.height))
    assert feet_line(SimpleNamespace(center_y=1.0, bottom=0.0)) is None and feet_line(_sprite(feet_up=None)) is None


@pytest.mark.parametrize("wrong", ["24", -5, True, math.nan, math.inf, [], 10_000])
def test_a_wrong_value_from_a_games_code_never_breaks_the_drawing(wrong: Any) -> None:
    for sprite in (_sprite(feet_up=wrong), _sprite(clip=(48.0, 64.0, wrong), feet_up=2)):
        line = feet_line(sprite)
        assert math.isfinite(feet_y(sprite)) and (line is None or 0.0 <= line.below <= sprite.height)


def test_the_automatic_feet_box_keeps_its_resting_size_on_the_line() -> None:
    auto = {"components": {"collider": {"kind": "box", "auto": True}}}
    rest = entity_aabb(_sprite(64.0, 48.0, **auto))
    for line, up in ((None, 0), (24.0, 0), (24.0, 10)):
        blow = _sprite(88.0, 64.0, clip=(48.0, 64.0, line), feet_up=up, **auto)
        box = entity_aabb(blow)
        assert box == Aabb(rest.x, rest.y + up, rest.w, rest.h)
        assert box.bottom == pytest.approx(feet_y(blow), abs=0.5)
    whole = entity_aabb(_sprite(88.0, 64.0, clip=(48.0, 64.0, 24.0), feet_up=0))
    assert (whole.w, whole.h) == (48.0, 64.0), "an object without a collider: its resting picture"


def test_the_net_servers_record_stands_as_the_games_sprite_does() -> None:
    from mesh_net.scene_room import Body

    data = {"feet_up": 6, "scale": 1.5, "components": {"collider": {"kind": "box", "auto": True}}}
    game = _sprite(64.0, 48.0, 1.5, clip=(48.0, 64.0, None))
    game.mesh_entity_data = data
    server = Body(100.0, 200.0, 72.0, 96.0, data)
    assert feet_y(server) == feet_y(game) and entity_aabb(server) == entity_aabb(game)


def test_a_2d_room_sorts_it_by_its_line_not_by_the_clubs_tip() -> None:
    blow = _sprite(88.0, clip=(48.0, 64.0, 24.0), feet_up=0, id="hero")
    front = _sprite(20.0, id="front")
    front.bottom = 160.0  # (lower on the map than the feet at 168, higher than the club's tip)
    blow.bottom = 156.0
    assert compute_sprite_render_sort_key(blow) < compute_sprite_render_sort_key(front)


def test_it_is_kept_by_a_save() -> None:
    from engine.scene_runtime import persistence

    target: dict[str, Any] = {}
    persistence._merge_authored_entity_fields(target, {"feet_up": 6, "junk": 1})
    persistence._remove_runtime_only_entity_fields(target)
    assert target == {"feet_up": 6}


# ------------------------------------------------------------------------------------------- the World's answer
def _world(*colliders: Collider) -> World:
    settings = parse_hd2d({"structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}],
                           "ground": {"from": [-320, -320], "to": [320, 320]}})
    return World(settings, {"m.glb": Model(Path("m.glb"), [], list(colliders))})


def _box(name: str, kind: str, x0: float, y0: float, x1: float, y1: float, top: float) -> Collider:
    faces = [((x0, y0, top), (x1, y0, top), (x1, y1, top)), ((x0, y0, top), (x1, y1, top), (x0, y1, top))]
    return Collider(name, kind, [] if kind == "wall" else faces, (x0, y0, 0.0), (x1, y1, top))


def test_it_ends_at_the_first_wall_and_never_jumps_on_the_way_there() -> None:
    world = _world(_box("near", "wall", -2, -1.05, 2, -1.0, 1.0), _box("far", "wall", -2, -1.5, 2, -1.4, 1.0),
                   _box("kerb", "wall", -2, -0.4, 2, -0.3, 0.2))
    for y in (1.0, 0.3, 0.0, -0.5, -0.9, -1.0):
        rise, wall = world.ahead(0.0, y, 0.0, 0.0, -1.0, 1.5)
        assert rise == 0.0 and wall == pytest.approx(min(1.5, y + 1.0), abs=0.002), y
    assert world.ahead(5.0, 0.0, 0.0, 0.0, -1.0, 1.5) == (0.0, 1.5), "beside it"
    assert world.ahead(0.0, 0.0, 2.0, 0.0, -1.0, 1.5) == (0.0, 1.5), "over it"
    world.set_hidden({"s"})  # (its flags hide it: nothing in the way)
    assert world.ahead(0.0, 0.0, 0.0, 0.0, -1.0, 1.5) == (0.0, 1.5)


def test_a_moving_gate_counts_where_it_is_now() -> None:
    world = _world(_box("gate", "wall", -2, -1.05, 2, -1.0, 1.0))
    reach = []
    for off in ((0.0, 0.0, 0.0), (0.0, 0.3, 0.0), (0.0, -0.2, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, 2.0), (5.0, 0.0, 0.0), (0.0, 0.0, 0.0)):
        assert world.set_pose("s", off) == []
        reach.append(world.ahead(0.0, 0.0, 0.0, 0.0, -1.0, 1.5)[1])
    assert reach == pytest.approx([1.0, 0.7, 1.2, 1.0, 1.5, 1.5, 1.0], abs=0.002)  # (raised over a body's height: open)


def test_it_rises_over_a_step_and_stays_level_over_a_drop_or_a_terrace() -> None:
    world = _world(_box("step", "solid", -2, -3, 2, -0.5, 0.3), _box("terrace", "solid", 3, -3, 5, -0.5, 2.0))
    rise, wall = world.ahead(0.0, 0.0, 0.0, 0.0, -1.0, 1.0)
    assert wall == 1.0 and all(rise * far >= 0.3 - 1e-6 for far in (0.5, 0.75, 1.0)) and rise < 1.0
    assert world.ahead(4.0, 0.0, 0.0, 0.0, -1.0, 1.0) == (0.0, pytest.approx(0.5, abs=0.002)), "higher than a step: it ends there"
    assert world.ahead(4.0, -0.7, 2.0, 0.0, 1.0, 1.0)[0] == 0.0, "out over the edge"
    assert world.ahead(50.0, 0.0, 3.0, 0.0, -1.0, 1.0) == (0.0, 1.0), "no floor anywhere under it"


KIT = Path(__file__).resolve().parents[1] / "assets" / "hd2d_starter" / "models"


@pytest.mark.parametrize(("model", "edge"), [("crate", 0.5), ("barrel", 0.38), ("fence_2m", 0.06), ("platform_4m", 2.0)])
def test_the_kits_blocks_stop_it_like_its_walls(model: str, edge: float) -> None:
    from engine.hd2d.glb import load_glb

    settings = parse_hd2d({"structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}], "ground": {"from": [-320, -320], "to": [320, 320]}})
    world = World(settings, {"m.glb": load_glb(KIT / f"{model}.glb")})
    for gap in (0.02, 0.3, 0.77):
        assert world.ahead(0.0, edge + gap, 0.0, 0.0, -1.0, 1.5) == (0.0, pytest.approx(gap, abs=0.003))
    top = max(h for h, _s in world.heights_at(0.0, 0.0))
    if top > 0.5:
        assert world.ahead(0.0, 0.0, top, 0.0, -1.0, 3.0) == (0.0, 3.0), "on top of it: out over its edge"


def test_the_kits_stairs_rise_under_it_and_do_not_stop_it() -> None:
    from engine.hd2d.glb import load_glb

    settings = parse_hd2d({"structures": [{"id": "s", "model": "m.glb", "x": 0, "y": 0}], "ground": {"from": [-320, -320], "to": [320, 320]}})
    world = World(settings, {"m.glb": load_glb(KIT / "stairs.glb")})  # (they rise north from y = -2.5 to 2 m at 1.5)
    for y in (-3.0, -2.4, -1.0, 0.5):
        z = max(h for h, _s in world.heights_at(0.0, y))
        rise, wall = world.ahead(0.0, y, z, 0.0, 1.0, 1.5)
        assert wall == 1.5 and 0.2 < rise < 1.0, y
        assert all(max(h for h, _s in world.heights_at(0.0, y + 1.5 * i / 6)) <= z + rise * 1.5 * i / 6 + 1e-6 for i in range(1, 7))
    assert world.ahead(0.0, 1.0, 1.75, 0.0, -1.0, 1.5) == (0.0, 1.5), "down them: level"


# ------------------------------------------------------------------------------------------- who else asks where it is
def test_it_rests_in_its_idle_clip_wherever_that_stands_in_the_list() -> None:
    from engine.behaviours.animator import resting_clip

    assert resting_clip({"attack": 1, "idle": 2}) == "idle"
    assert resting_clip({"attack_down": 1, "idle_down": 2, "idle_up": 3}) == "idle_down"
    assert resting_clip({"attack": 1, "stand": 2}, "stand") == "stand" and resting_clip({"attack": 1, "walk": 2}) == "attack"


def test_studio_and_the_editing_operations_place_it_by_the_same_picture() -> None:
    from engine import project_ops as ops
    from engine.studio_hd2d import Hd2dView

    auto = {"components": {"collider": {"kind": "box", "auto": True}}}
    entity = _object({"attack_down": BLOW, "idle_down": CLIP}, feet_up=6, tag="player", **auto)
    game = _sprite(64.0, 48.0, clip=(48.0, 64.0, None), feet_up=6, **auto)
    below = Hd2dView._feet_below_centre(SimpleNamespace(studio=None), entity)
    assert below == pytest.approx(game.center_y - entity_aabb(game).y)
    size = (48.0, 64.0)
    box, now = ops.collider_of(entity, size), entity_aabb(game)
    assert (box["w"], box["h"], box["offset_y"]) == (now.w, now.h, now.y - game.center_y)
    plain = ops.collider_of(_object({"idle": CLIP}, **auto), size)
    assert box["offset_y"] == plain["offset_y"] + 6


def _screen(sprite: Any) -> Any:
    from engine import screen_pick
    from engine.hd2d.camera import Camera

    cam = Camera(30.0, 12.0, 53.5, False)
    cam.target = (3.0, 5.0, 0.0)
    window = SimpleNamespace(width=960, height=540, hd2d_renderer=SimpleNamespace(camera=cam, last_vp=cam.view_projection(16 / 9)))
    return screen_pick.screen_rect(window, sprite)


def test_names_and_clicks_go_by_the_whole_picture_and_the_bounded_camera_by_the_resting_one() -> None:
    from engine.hd2d.camera import Camera
    from engine.hd2d.renderer import Hd2dRenderer

    rest = _sprite(64.0, 48.0, clip=(48.0, 64.0, None), feet_up=0)
    blow = _sprite(88.0, 64.0, clip=(48.0, 64.0, 24.0), feet_up=0)
    (_l0, low0, _r0, high0), (_l1, low1, _r1, high1) = _screen(rest), _screen(blow)
    a_row = (high0 - low0) / 64
    assert high1 == pytest.approx(high0, abs=0.01), "64 rows above the feet, both"
    assert low1 == pytest.approx(low0 - 24 * a_row, rel=0.02), "and 24 below them"
    renderer = SimpleNamespace(camera=Camera(30.0, 12.0, 53.5, False), elevation_of=Hd2dRenderer.elevation_of)
    assert Hd2dRenderer._body(renderer, blow) == Hd2dRenderer._body(renderer, rest), "no blow moves the camera"


def test_a_prefabs_object_with_a_line_on_its_clip_alone_is_refused_when_its_room_is_read(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import scene_loader
    from engine.prefabs import PrefabManager

    manager = PrefabManager()
    manager._loaded = True
    manager._prefabs = {"with": {"id": "with", "entity": {"name": "A", "feet_up": 0}}, "none": {"id": "none", "entity": {"name": "B"}}}
    monkeypatch.setattr(scene_loader, "get_prefab_manager", lambda: manager)
    entity = {k: v for k, v in _object().items() if k != "name"}
    room = tmp_path / "room.json"
    for prefab, refused in (("with", False), ("none", True), ("unknown", False)):
        room.write_text(json.dumps({"name": "R", "schema_version": 1, "version": 1, "layers": [],
                                    "entities": [{**entity, "prefab_id": prefab}]}), encoding="utf-8")
        if not refused:
            assert len(scene_loader.SceneLoader().load_scene(str(room))["entities"]) == 1
            continue
        with pytest.raises(SchemaValidationError, match="the object none") as caught:
            scene_loader.SceneLoader().load_scene(str(room))
        assert caught.value.json_pointer == "/entities/0/behaviour_config/Animator/animations/attack"


@pytest.mark.parametrize(("damaged", "says"), [
    ("{ broken", "prefabs.json isn't valid JSON"), ('[{"id": "p", "display_name": "P", "tags": [], "entity": {"wrong": 1}}]',
                                                    "prefabs.json doesn't match the scene format at '/0/entity'")])
def test_a_damaged_prefabs_file_is_named_not_the_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damaged: str, says: str) -> None:
    from engine import scene_loader
    from engine.prefabs import PrefabManager
    from engine.scene_runtime import reload_check

    prefabs, room = tmp_path / "prefabs.json", tmp_path / "start.json"
    prefabs.write_text(damaged, encoding="utf-8")
    room.write_text(json.dumps({"name": "R", "schema_version": 1, "version": 1, "layers": [],
                                "entities": [{"x": 1, "y": 2, "prefab_id": "p"}]}), encoding="utf-8")
    manager = PrefabManager()
    monkeypatch.setattr(manager, "get_prefab_sources", lambda: [prefabs])
    monkeypatch.setattr(scene_loader, "get_prefab_manager", lambda: manager)
    controller = SimpleNamespace(window=SimpleNamespace(scene_loader=scene_loader.SceneLoader()))
    scene, refused = reload_check.read(controller, str(room), strict=False)
    assert scene is None and refused is not None and refused[1].startswith(says), refused


def test_the_picture_is_picked_where_it_is_drawn() -> None:
    """A ray at a spot of the part below the feet meets the floor in front of them; without the key it misses."""
    from engine.hd2d.picking import _billboard_hit

    marked, plain = _sprite(88.0, clip=(64.0, 88.0, None), feet_up=24), _sprite(88.0, feet="frame")
    plain.center_y = marked.center_y + 24
    eye, foot = (100 / 32, feet_y(marked) / 32 - 20.0, 12.0), (100 / 32, feet_y(marked) / 32 - 0.6, 0.0)
    ray = tuple(f - e for f, e in zip(foot, eye))
    hit = _billboard_hit(eye, ray, marked, (1.0, 0.0, 0.0), 1.2)
    assert hit == pytest.approx(1.0) and _billboard_hit(eye, ray, plain, (1.0, 0.0, 0.0), 1.2) is None


def test_the_docs_tell_of_it() -> None:
    text = (Path(__file__).resolve().parents[1] / "docs" / "capabilities.md").read_text(encoding="utf-8")
    assert '"feet_up"' in text and "clip" in text[text.index('"feet_up"'):][:900]
