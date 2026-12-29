"""Milestone 23B: a campfire's settings, its light (deterministic flicker), its checked operation, and its sprites
kept out of the scatter brushes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import fire
from engine import project_ops as ops
from engine.environment import EnvironmentState, RoomEnvironment, enter_room, environment_of

pytestmark = pytest.mark.fast


def _scene() -> dict:
    return {"entities": [{"id": "f1", "name": "Campfire", "x": 320, "y": 96}]}


def test_settings_default_and_refuse_what_the_game_cannot_use() -> None:
    assert fire.parse_fire({}) == fire.Fire()
    assert fire.parse_fire({"size": 1.5, "light": 0, "smoke": False}).size == 1.5
    for bad in ({"size": 2.0}, {"light": -1}, {"light_radius": 4}, {"enabled": "yes"}, {"heat": 3}, []):
        with pytest.raises(fire.FireError):
            fire.parse_fire(bad)


def test_flicker_is_the_same_at_the_same_time_and_stays_subtle() -> None:
    values = [fire.flicker(t / 10, 320, 96) for t in range(600)]
    assert values == [fire.flicker(t / 10, 320, 96) for t in range(600)]
    assert 0.84 <= min(values) and max(values) <= 1.06 and max(values) - min(values) > 0.1
    assert fire.flicker(3.0, 320, 96) != fire.flicker(3.0, 900, 96)  # (fires out of step)


def test_only_burning_fires_light_and_none_casts_a_shadow_map() -> None:
    def hearth(**settings: object) -> fire.Hearth:
        entity = SimpleNamespace(center_x=320.0, center_y=96.0, mesh_entity_data={})
        return fire.Hearth(entity, fire.parse_fire(settings))

    lamps = fire.lamps([hearth(), hearth(enabled=False), hearth(light=0.0)], 2.0)
    assert len(lamps) == 1 and not lamps[0].shadows
    assert lamps[0].radius == pytest.approx(192.0, rel=0.04) and lamps[0].elevation == pytest.approx(19.2)
    assert fire.lamps([hearth()], 2.0, ground=lambda x, y: 64.0)[0].elevation == pytest.approx(83.2)


def _hearth(x: float = 320.0, elevation: float | None = None, **settings: object) -> fire.Hearth:
    data = {} if elevation is None else {"elevation": elevation}
    return fire.Hearth(SimpleNamespace(center_x=x, center_y=96.0, mesh_entity_data=data), fire.parse_fire(settings))


def test_a_fire_stands_at_its_elevation_on_a_floor_else_on_the_ground() -> None:
    ground = lambda x, y: -17.0  # noqa: E731  # (a valley under a bridge)
    assert fire.base(_hearth(elevation=64.0), ground) == 64.0  # (on the bridge's deck: Studio gives its height)
    assert fire.base(_hearth(), ground) == -17.0 and fire.base(_hearth(elevation=0.0), ground) == -17.0
    assert fire.base(_hearth()) == 0.0
    assert fire.lamps([_hearth(elevation=64.0)], 1.0, ground)[0].elevation == pytest.approx(64.0 + 19.2)


def test_every_fire_there_is_kept_however_many_and_however_many_are_out() -> None:
    window = SimpleNamespace()
    enter_room(window)  # (a room loading: none yet)
    for k in range(17):
        fire.register(window, SimpleNamespace(center_x=32.0 * k, center_y=0.0), fire.Fire(enabled=k == 16))
    hearths = fire.fires_of(window)
    assert len(hearths) == 17 and hearths[16].fire.enabled  # (the seventeenth, the only one lit, is drawn)
    assert len(fire.lamps(hearths, 1.0)) == 1


def test_registration_replaces_an_objects_old_fire() -> None:
    window = SimpleNamespace()
    entity = SimpleNamespace(center_x=0.0, center_y=0.0)
    enter_room(window)  # (a room loading: none yet)
    fire.register(window, entity, fire.Fire())
    fire.register(window, entity, fire.Fire(size=1.2))
    assert [h.fire.size for h in environment_of(window).room.campfires] == [1.2]
    assert len(fire.fires_of(window)) == 1


def test_set_campfire_is_one_checked_edit_and_its_crackle_follows_the_fire() -> None:
    scene = ops.set_campfire(_scene(), "f1")
    entity = scene["entities"][0]
    assert ops.entity_behaviours(entity) == ["Campfire"] and ops.campfire_of(entity)["sound"] == ""
    scene = ops.set_campfire(scene, "f1", sound="assets/ambience/fire.wav", size=1.25)
    scene = ops.set_campfire(scene, "f1", enabled=False)
    entity = scene["entities"][0]
    assert entity["behaviour_config"]["SoundEmitter"]["enabled"] is False  # (put out: silent)
    assert ops.campfire_of(entity) == {"enabled": False, "size": 1.25, "flame": True, "logs": True, "smoke": True, "light": 1.0,
                                       "light_radius": 192.0, "sparks": True, "offset_x": 0.0, "offset_y": 0.0, "offset_up": 0.0, "smoke_amount": 1.0,
                                           "sound": "assets/ambience/fire.wav"}
    assert ops.entity_behaviours(ops.set_campfire(scene, "f1", sound="")["entities"][0]) == ["Campfire"]
    with pytest.raises(ops.OpError):
        ops.set_campfire(scene, "f1", size=3)
    assert ops.campfire_of(_scene()["entities"][0]) is None


def test_the_campfire_sprites_are_not_a_brushes() -> None:
    from engine.hd2d.scatter import ASSETS, COLLECTIONS

    hidden = {a.name for a in ASSETS.values() if a.hidden}
    assert hidden == {"Campfire", "Campfire flames"}
    assert not hidden & set(COLLECTIONS)
    assert not any({"campfire", "campfire_flame"} & set(weights) for weights in COLLECTIONS.values())


def test_an_older_copy_of_the_animated_sheet_is_updated_and_a_changed_one_kept(tmp_path: Path) -> None:
    from PIL import Image

    from engine.hd2d.scatter import MOTION_SHEET
    from engine.repo_root import bundled_file
    from engine.studio_project import _older_sheet

    source = bundled_file(MOTION_SHEET)
    assert source is not None
    with Image.open(source) as new:
        old = new.crop((0, 0, new.width - 480, new.height))
    old.save(tmp_path / "old.png")
    assert _older_sheet(tmp_path / "old.png", Path(source))
    old.putpixel((5, 40), (1, 2, 3, 255))  # (a creator's own change)
    old.save(tmp_path / "changed.png")
    assert not _older_sheet(tmp_path / "changed.png", Path(source))
    assert not _older_sheet(Path(source), Path(source))


def test_flame_false_keeps_embers_smoke_and_light_but_draws_no_logs_or_flames() -> None:
    from engine.hd2d.renderer import Hd2dRenderer

    assert fire.parse_fire({}).flame is True
    with pytest.raises(fire.FireError):
        fire.parse_fire({"flame": "no"})
    scene = ops.set_campfire(_scene(), "f1", flame=False)
    assert ops.campfire_of(scene["entities"][0])["flame"] is False

    def rows(**settings: object) -> tuple[dict, list]:
        seen: dict = {}
        entity = SimpleNamespace(center_x=320.0, center_y=96.0, mesh_entity_data={})
        window = SimpleNamespace(environment=EnvironmentState(room=RoomEnvironment(
            campfires=[fire.Hearth(entity, fire.parse_fire(settings))])))
        layer = SimpleNamespace(wind=None, motion=None, set_instances=seen.update, set_motion=lambda *_a: None)
        renderer = SimpleNamespace(window=window, fire_error=None, fire_sprites=layer, wind=None, _fire_z={},
                                   _fire_rows=None, motion_time=1.0, lighting=SimpleNamespace(extra_lamps=[]),
                                   ground_height=lambda x, y: 0.0)
        layer.wind = renderer.wind
        fires: Any = Hd2dRenderer._fires
        fires(renderer)
        return seen, renderer.lighting.extra_lamps

    lit, lamps = rows()
    assert lit["campfire"] and lit["campfire_flame"] and len(lamps) == 1
    hidden, lamps = rows(flame=False)
    assert not hidden.get("campfire") and not hidden.get("campfire_flame")
    assert len(lamps) == 1  # (its light stays; its embers and smoke are drawn from the hearth, not the sprites)
    bowl, lamps = rows(logs=False)  # (a brazier: the fire sits in its bowl)
    assert not bowl.get("campfire") and bowl["campfire_flame"] and len(lamps) == 1
    assert ops.campfire_of(ops.set_campfire(_scene(), "f1", logs=False)["entities"][0])["logs"] is False
    with pytest.raises(fire.FireError):
        fire.parse_fire({"logs": 0})


def test_a_chimney_is_smoke_only_and_its_light_and_smoke_start_where_the_offset_says() -> None:
    from engine.hd2d.renderer import Hd2dRenderer
    from engine.scene_particles import FireParticles

    chimney = {"flame": False, "sparks": False, "light": 0.0, "offset_up": 6.0, "offset_x": 1.0, "offset_y": -2.0}
    assert fire.parse_fire({}) == fire.Fire() and fire.Fire().sparks and fire.Fire().offset_up == 0.0
    assert fire.parse_fire(chimney).sparks is False
    for bad in ({"sparks": 1}, {"offset_up": 101}, {"offset_up": -11}, {"offset_x": 51}, {"offset_y": "up"}, {"offset_x": True}):
        with pytest.raises(fire.FireError, match="sparks|offset"):
            fire.parse_fire(bad)
    # its light starts offset metres from the logs (the flicker is the fire's own: the same as without)
    plain, moved = fire.lamps([_hearth()], 2.0)[0], fire.lamps([_hearth(light=1.0, offset_up=6.0, offset_x=1.0, offset_y=-2.0)], 2.0)[0]
    assert (moved.x, moved.y, moved.elevation) == (plain.x + 32.0, plain.y - 64.0, plain.elevation + 192.0)
    assert moved.intensity == plain.intensity
    # the particles' anchors: smoke starts offset metres up and across; a fire with no sparks takes no ember
    seen: list[Any] = []
    renderer = SimpleNamespace(fire_error=None, fire_particles=SimpleNamespace(draw=lambda *a: seen.append(a[2]), draw_calls=0),
                               wind=SimpleNamespace(vector=(0, 0), gust=0), motion_time=1.0, draw_calls=0,
                               sun_light=lambda: (1, 1, 1), ground_height=lambda x, y: 0.0)
    draw: Any = Hd2dRenderer._draw_fire_particles
    draw(renderer, [_hearth(**chimney)], (), SimpleNamespace(target=(0, 0)), None)
    assert seen[0] == [(11.0, 1.0, 6.0, 1.0, False, 1.0)]  # (x 10 + 1 m, y 3 - 2 m: smoke and sparks start there)
    # the draws: embers only for fires with sparks, smoke only for fires that smoke; all on is as it was
    for anchors, drawn in (([(1, 1, 0, 1.0, True), (2, 2, 0, -1.0, True)], [3, 4]), ([(1, 1, 0, 1.0, False)], [4]),
                           ([(1, 1, 0, -1.0, False)], []), ([(1, 1, 0, 1.0)], [3, 4]),
                           ([(1, 1, 0, 1.0, True, 0.0)], [3])  # (an amount of 0 takes none of the smoke's places)
                           ):
        kinds: list[int] = []
        prog: dict[str, Any] = {}
        particles: Any = object.__new__(FireParticles)
        particles.max_fires, particles.draw_calls = 16, 0
        particles.program = type("P", (), {"__setitem__": lambda s, k, v: prog.__setitem__(k, v)})()
        particles.texture = SimpleNamespace(use=lambda _n: None)
        particles.geometry = SimpleNamespace(render=lambda _p, instances: kinds.append(prog["u_kind"]))
        particles.ctx = SimpleNamespace(enabled=lambda _b: __import__("contextlib").nullcontext(), BLEND=1)
        camera = SimpleNamespace(eye=lambda: (0.0, -5.0, 5.0), target=(0.0, 0.0, 0.0))
        fbo = SimpleNamespace(depth_mask=True)
        particles.draw((), camera, anchors, 1.0, (0.0, 0.0), 0.0, (1.0, 1.0, 1.0), fbo)
        assert kinds == drawn, anchors
    assert ops.campfire_of(ops.set_campfire(_scene(), "f1", sparks=False, offset_up=6, flame=False)["entities"][0])["offset_up"] == 6.0
    with pytest.raises(ops.OpError, match="offset_up"):
        ops.set_campfire(_scene(), "f1", offset_up=500)


def test_mesh_validate_names_a_chimney_offset_it_cannot_use() -> None:
    from engine.scene_loader import environment_problems

    room = {"entities": [{"id": "c", "name": "Flue", "x": 0, "y": 0, "behaviours": ["Campfire"],
                          "behaviour_config": {"Campfire": {"offset_up": 500, "sparks": "no"}}}]}
    assert any("offset_up" in p or "sparks" in p for p in environment_problems(room))
    room["entities"][0]["behaviour_config"]["Campfire"] = {"offset_up": 6, "sparks": False}
    assert environment_problems(room) == []
    from engine.scene_loader import SceneLoader

    for config in ({"smoke": True}, {"smoke": False}, {"smoke_amount": 0.5}, {"smoke_amount": 3}):  # (the room's own check agrees)
        room["entities"][0]["behaviour_config"]["Campfire"] = config
        assert not SceneLoader().validate_scene(room).errors, config


def test_smoke_has_an_amount_and_a_bigger_amount_asks_for_more_puffs() -> None:
    from engine.scene_particles import SMOKE_PER_FIRE, FireParticles

    assert fire.parse_fire({}).smoke_amount == 1.0 and fire.parse_fire({"smoke_amount": 3}).smoke_amount == 3.0
    for bad in ({"smoke_amount": "thick"}, {"smoke_amount": 4.5}, {"smoke_amount": -1}, {"smoke_amount": True}):
        with pytest.raises(fire.FireError, match="smoke_amount"):
            fire.parse_fire(bad)
    assert ops.campfire_of(ops.set_campfire(_scene(), "f1", smoke_amount=3)["entities"][0])["smoke_amount"] == 3.0
    with pytest.raises(ops.OpError, match="smoke_amount"):
        ops.set_campfire(_scene(), "f1", smoke_amount=9)
    for anchors, per, amounts in (([(1, 1, 0, 1.0, True, 1.0)], 1, [1.0]), ([(1, 1, 0, 1.0, True, 3.0), (2, 2, 0, 1.0, True, 0.5)], 3, [3.0, 0.5]),
                                  ([(1, 1, 0, 1.0)], 1, [1.0])):
        prog: dict[str, Any] = {}
        particles: Any = object.__new__(FireParticles)
        particles.max_fires, particles.draw_calls = 16, 0
        particles.program = type("P", (), {"__setitem__": lambda s, k, v: prog.__setitem__(k, v)})()
        particles.texture = SimpleNamespace(use=lambda _n: None)
        used: list[tuple[Any, Any]] = []
        particles.geometry = SimpleNamespace(render=lambda _p, instances: used.append((prog["u_kind"], (prog["u_per"], instances, prog.get("u_aim")))))
        particles.ctx = SimpleNamespace(enabled=lambda _b: __import__("contextlib").nullcontext(), BLEND=1)
        particles.draw((), SimpleNamespace(eye=lambda: (0.0, -5.0, 5.0), target=(0.0, 0.0, 0.0)), anchors, 1.0, (0.0, 0.0), 0.0,
                       (1.0, 1.0, 1.0), SimpleNamespace(depth_mask=True))
        smoke_per, instances, aim = next(v for k, v in used if k == 4)
        assert smoke_per == SMOKE_PER_FIRE * per and instances == len(amounts) * smoke_per and aim[0::4][:len(amounts)] == tuple(amounts)
