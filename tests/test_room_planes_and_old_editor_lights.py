"""A room's ``background_planes`` and the old editor's light keys (``color_rgba``, ``cookie_*``): the game opens them (the
scene schema knows them), a wrong value is refused like any other field, saves and room edits keep them, ``mesh validate``
says the same, export ships the pictures and the online server loads the room."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.lighting import LightManager
from engine.scene_loader import SceneLoader, setting_warnings
from engine.schema_validation import not_in_the_format

pytestmark = [pytest.mark.fast]

# exactly what the old editor writes for a new light, and for a new plane (nothing chosen: nulls, a tuple, an empty path)
OLD_LIGHT = {"x": 10, "y": 20, "radius": 90, "color": "Warm", "color_rgba": None, "mode": "soft", "flicker_enabled": False,
             "cookie_id": None, "cookie_scale": 1.0, "cookie_rotation_deg": 0.0, "cookie_offset_px": (0.0, 0.0)}
OLD_PLANE = {"id": "plane_1", "asset_path": "", "parallax": 0.5, "render_layer": 0, "alpha": 1.0, "offset_x": 0.0,
             "offset_y": 0.0, "repeat_x": True, "repeat_y": False}


def _room(**extra: Any) -> dict[str, Any]:
    return {"name": "R", "schema_version": 1, "version": 1, "layers": [], "entities": [], **extra}


def test_the_old_editors_own_payloads_are_in_the_format() -> None:
    room = json.loads(json.dumps(_room(lights=[OLD_LIGHT], background_planes=[OLD_PLANE])))  # (a tuple is a list on disk)
    assert not_in_the_format(room, "scene.schema.json") == ""
    coloured = dict(OLD_LIGHT, color_rgba=[255, 0, 0, 255], cookie_id="assets/cookie.png", cookie_offset_px=[3, -4])
    plane = dict(OLD_PLANE, asset_path="assets/sky.png", tint=[200, 200, 255])
    assert not_in_the_format(_room(lights=[coloured], background_planes=[plane]), "scene.schema.json") == ""


@pytest.mark.parametrize("room", [
    _room(background_planes=[{"asset_path": 5}]),
    _room(background_planes=[{"asset_path": "a.png", "parallax": 9}]),
    _room(background_planes=[{"asset_path": "a.png", "mystery": 1}]),
    _room(background_planes="sky.png"),
    _room(lights=[dict(OLD_LIGHT, cookie_scale="big")]),
    _room(lights=[dict(OLD_LIGHT, color_rgba="red")]),
    _room(lights=[dict(OLD_LIGHT, cookie_offset_px=[1])]),
])
def test_a_wrong_value_is_refused_and_told_by_validate_never_a_crash(room: dict[str, Any], tmp_path: Path) -> None:
    assert not_in_the_format(room, "scene.schema.json") != ""
    assert any("the game refuses this room" in w for w in setting_warnings(room, SceneLoader()))


def test_the_old_editors_new_light_is_in_the_format_as_it_is_held_in_memory() -> None:
    """Held in memory, before it is written: a tuple is no array to the room format."""
    from engine.editor_light_occluder_ops import new_light_payload

    assert not_in_the_format(_room(lights=[new_light_payload(10.0, 20.0)]), "scene.schema.json") == ""


def test_a_good_room_loads_whole_and_validate_has_nothing_to_say(tmp_path: Path) -> None:
    room = _room(lights=[json.loads(json.dumps(OLD_LIGHT))], background_planes=[OLD_PLANE])
    path = tmp_path / "r.json"
    path.write_text(json.dumps(room), encoding="utf-8")
    loaded = SceneLoader().load_scene(str(path))
    assert loaded["background_planes"] == [OLD_PLANE] and loaded["lights"][0]["cookie_scale"] == 1.0
    assert setting_warnings(room, SceneLoader()) == []


def test_a_null_color_rgba_leaves_the_named_colour_alone() -> None:
    manager = object.__new__(LightManager)
    plain = manager._resolve_light_color({"color": "#00ff00"})
    assert manager._resolve_light_color({"color": "#00ff00", "color_rgba": None}) == plain
    assert manager._resolve_light_color({"color": "#00ff00", "color_rgba": [255, 0, 0, 255]})[0] == 255


def test_a_save_keeps_planes_and_light_keys() -> None:
    from engine.scene_runtime import saved_world

    assert "background_planes" in saved_world.AUTHORED


def test_room_edits_keep_the_old_editors_keys() -> None:
    from engine.project_ops_environment import set_light

    room = json.loads(json.dumps(_room(lights=[OLD_LIGHT], background_planes=[OLD_PLANE])))
    out = set_light(room, 0, radius=120)
    assert out["lights"][0]["radius"] == 120 and out["lights"][0]["cookie_scale"] == 1.0
    assert out["lights"][0]["cookie_offset_px"] == [0.0, 0.0] and out["background_planes"] == [OLD_PLANE]


def test_export_ships_the_planes_and_cookies_pictures() -> None:
    from engine.tooling.asset_manifest import _extract_refs_from_scene

    room = _room(background_planes=[{"asset_path": "assets/sky.png"}, OLD_PLANE],
                 lights=[dict(OLD_LIGHT, cookie_id="assets/cookie.png"), OLD_LIGHT])
    found = {r.asset_id for r in _extract_refs_from_scene(room, "scenes/r.json")}
    assert {"assets/sky.png", "assets/cookie.png"} <= found and "" not in found
    old_editor = _room(lights=[dict(OLD_LIGHT, cookie_id=name) for name in ("torch", "window", "water")])
    assert not {r.asset_id for r in _extract_refs_from_scene(old_editor, "scenes/r.json")}  # (the engine's own cookies)


def test_the_online_server_loads_such_a_room(tmp_path: Path) -> None:
    from mesh_net import scene_room

    path = tmp_path / "r.json"
    path.write_text(json.dumps(_room(lights=[OLD_LIGHT], background_planes=[OLD_PLANE])), encoding="utf-8")
    assert scene_room.load_scene(path)


def test_the_guides_own_example_of_background_planes_is_a_room_the_game_opens() -> None:
    import re

    from engine.parallax_model import parse_background_planes

    guide = (Path(__file__).resolve().parents[1] / "docs" / "mesh_scene_spec.md").read_text(encoding="utf-8")
    section = guide[guide.index("## Background Planes (2D parallax)"):guide.index("## Background Layers (Legacy)")]
    example = re.search(r"```json\s*(\"background_planes\".*?)```", section, re.S)
    assert example, "the guide shows an example"
    room = _room(**json.loads("{" + example.group(1) + "}"))
    assert not_in_the_format(room, "scene.schema.json") == ""
    assert [p.id for p in parse_background_planes(room)] == ["Sky", "Mountains", "Trees"]
    assert parse_background_planes(_room(background_planes=[{"asset_path": "a.png"}]))[0].parallax == 0.5  # the guide's default


def test_the_old_editors_message_names_a_field_the_game_still_refuses() -> None:
    odd = dict(OLD_LIGHT, mystery_key=1)
    said = not_in_the_format(_room(lights=[odd]), "scene.schema.json")
    assert "mystery_key" in said and "cookie_id" not in said and "color_rgba" not in said


def test_one_lights_bad_cookie_value_skips_only_that_cookie() -> None:
    manager = object.__new__(LightManager)
    manager._dynamic_handles = []
    base = {"x": 10.0, "y": 20.0, "radius": 30.0, "cookie_id": "a.png"}
    manager._static_configs = [dict(base, cookie_scale="big"), dict(base, cookie_id="b.png")]
    assert [s["cookie_id"] for s in manager._collect_cookie_draw_specs((0.0, 0.0))] == ["b.png"]


def test_a_cookie_is_placed_by_the_screen_corner_and_the_zoom() -> None:
    from types import SimpleNamespace

    from engine.lighting.cookies import _screen_origin

    window = SimpleNamespace(width=320, height=200, camera=SimpleNamespace(zoom=2.0))
    manager = SimpleNamespace(window=window)
    assert _screen_origin(manager, (500.0, 300.0)) == ((420.0, 250.0), 2.0)  # (the camera's middle less half the view)


def test_an_export_check_names_a_missing_picture_a_typo_and_one_without_an_ending_not_the_old_editors_cookies(
        tmp_path: Path) -> None:
    from engine.tooling.asset_manifest import audit_dependencies

    (tmp_path / "assets").mkdir()
    (tmp_path / "scenes").mkdir()
    names = ("torch", "window", "water", "torhc", "assets/cookie", "assets/gone.png")
    room = _room(background_planes=[{"asset_path": "assets/gone_plane.png"}],
                 lights=[dict(OLD_LIGHT, cookie_id=name) for name in names])
    (tmp_path / "scenes" / "r.json").write_text(json.dumps(room), encoding="utf-8")
    report = audit_dependencies(tmp_path)
    assert sorted(m.asset_id for m in report.missing) == ["assets/cookie", "assets/gone.png", "assets/gone_plane.png", "torhc"]


def test_validate_names_a_cookie_that_is_no_picture_but_not_the_old_editors_own(tmp_path: Path,
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.paths import reset_path_caches

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "real.png").write_bytes(b"x")
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    reset_path_caches()
    try:
        names = ("torch", "water", "assets/real.png", "torhc")
        room = json.loads(json.dumps(_room(lights=[dict(OLD_LIGHT, cookie_id=name) for name in names])))
        said = [w for w in setting_warnings(room, SceneLoader()) if "cookie" in w]
    finally:
        monkeypatch.undo()
        reset_path_caches()
    assert len(said) == 1 and "light 3" in said[0] and "torhc" in said[0]
