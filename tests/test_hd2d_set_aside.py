"""#393: one wrong ``settings.hd2d`` setting, or one a newer Mesh wrote, costs a room only that setting, said by name:
the room stays 3D (``load_hd2d``). Checking stays strict, and no edit writes a default over what was set aside."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.hd2d.settings import Hd2dSettings, Hd2dSettingsError, load_hd2d, parse_hd2d

pytestmark = pytest.mark.fast

GOOD: dict[str, Any] = {
    "structures": [{"model": "a.glb", "x": 64, "y": 64}, {"id": "mill", "model": "b.glb", "x": 200, "y": 90, "cutaway": True}],
    "ground": {"texture": "grass.png", "from": [0, 0], "to": [640, 480], "elevation": 8},
    "camera": {"pitch": 40, "fov": 12, "distance": 53, "height": 1.0, "bounds": [0, 0, 640, 480]},
    "sun": {"direction": [0, -1, 1], "color": "#ffeecc", "intensity": 0.7}, "ambient": 0.3, "sky": "#102030",
    "shadows": False, "shadow_resolution": 1024, "water_reflections": "half", "body_scale": 1.5,
}


def broken(path: str, value: Any) -> dict[str, Any]:
    """GOOD with ``value`` at ``path`` ("camera.pitch", "structures.1.scale")."""
    raw = copy.deepcopy(GOOD)
    *parents, last = path.split(".")
    block: Any = raw
    for part in parents:
        block = block[int(part)] if part.isdigit() else block[part]
    block[int(last) if last.isdigit() else last] = value
    return raw


WRONG = [  # (where, a wrong value, what the room reads there instead)
    ("sky", "blue-ish", lambda s: s.sky == Hd2dSettings().sky),
    ("water_reflections", "ful", lambda s: s.water_reflections == "full"),
    ("ambient", 3, lambda s: s.ambient == 0.55),
    ("shadows", "yes", lambda s: s.shadows is True),
    ("shadow_resolution", 999, lambda s: s.shadow_resolution == 2048),
    ("sun", [0, 0, 0], lambda s: s.sun == Hd2dSettings().sun),
    ("sun.direction", [1, 2], lambda s: s.sun == Hd2dSettings().sun and s.sun_intensity == 0.7),
    ("sun.color", "gold", lambda s: s.sun_color == (1.0, 1.0, 1.0) and s.sun == (0.0, -1.0, 1.0)),
    ("sun.intensity", -1, lambda s: s.sun_intensity == 1.0),
    ("camera", "close", lambda s: s.camera.pitch == 32.0),
    ("camera.pitch", 95, lambda s: s.camera.pitch == 32.0 and s.camera.fov == 12.0 and s.camera.bounds is not None),
    ("camera.fov", "wide", lambda s: s.camera.fov == 30.0 and s.camera.pitch == 40.0),
    ("camera.bounds", [0, 0], lambda s: s.camera.bounds is None and s.camera.pitch == 40.0),
    ("camera.view_scale", "zoom", lambda s: s.camera.view_scale == "fixed" and s.camera.pitch == 40.0),
    ("ground", "grass", lambda s: s.ground is not None and s.ground.hi == (640.0, 480.0)),
    ("ground.texture", "../grass.png", lambda s: s.ground.texture is None and s.ground.elevation == 8.0),
    ("ground.elevation", "high", lambda s: s.ground.elevation == 0.0 and s.ground.texture == "grass.png"),
    ("structures", {"mill": 1}, lambda s: s.structures == ()),
    ("structures.0", "a.glb", lambda s: [st.id for st in s.structures] == ["mill"]),
    ("structures.0.model", "a.obj", lambda s: [st.id for st in s.structures] == ["mill"]),
    ("structures.0.x", "east", lambda s: [st.id for st in s.structures] == ["mill"]),
    ("structures.1.scale", 0, lambda s: s.structures[1].scale == 1.0 and s.structures[1].cutaway),
    ("structures.1.cutaway", "yes", lambda s: s.structures[1].x == 200.0 and not s.structures[1].cutaway),
    ("structures.1.show_when", {"require_flags": "a"}, lambda s: s.structures[1].show_when == ((), ())),
    # what this Mesh doesn't know
    ("fireflies", {"count": 9}, lambda s: s.camera.pitch == 40.0),
    ("sun.halo", 1, lambda s: s.sun_intensity == 0.7),
    ("structures.1.glow", 1, lambda s: s.structures[1].cutaway),
]


@pytest.mark.parametrize(("path", "value", "reads"), WRONG, ids=[w[0] for w in WRONG])
def test_a_wrong_setting_costs_the_room_only_that_setting_and_is_named(path: str, value: Any, reads: Any) -> None:
    raw = broken(path, value)
    before = copy.deepcopy(raw)
    with pytest.raises(Hd2dSettingsError):
        parse_hd2d(raw)  # (validating refuses it as ever)
    loaded = load_hd2d(raw, map_size_px=(640.0, 480.0))
    assert reads(loaded)
    assert raw == before, "the room's own settings aren't touched"
    assert path.split(".")[-1] in loaded.said_aside() or path == "structures.0"
    assert loaded.body_scale == 1.5 and (path.startswith("structures") or len(loaded.structures) == 2), "all else stands"


@pytest.mark.parametrize("name", ["warm, soft", "a, b, c", "x.color", "[0]", "3", "", " "])
def test_an_unknown_key_of_any_name_is_set_aside_alone_and_refused_by_name(name: str, tmp_path: Any) -> None:
    from mesh_net.scene_room import Unsupported, hd2d_world

    for path in ("sun", "structures.1", "structures.1.show_when"):
        raw = broken("structures.1.show_when", {"forbid_flags": ["burnt"]})
        block: Any = raw
        for part in path.split("."):
            block = block[int(part)] if part.isdigit() else block[part]
        block[name] = block["other"] = 1
        loaded = load_hd2d(raw)
        assert len(loaded.set_aside) == 2 and name in loaded.said_aside()
        assert loaded.sun_intensity == 0.7 and loaded.structures[1].show_when == ((), ("burnt",)), "nothing else goes"
        assert ops.hd2d_camera_of(room(raw))["pitch"] == 40.0
        if path == "sun":
            with pytest.raises(Unsupported, match="unknown keys"):
                hd2d_world(room({**raw, "structures": []}), tmp_path)
            with pytest.raises(ops.OpError, match="unknown keys"):
                ops.set_hd2d_sun(room(raw), preset="noon")
    assert load_hd2d({**GOOD, name: 1}).set_aside[0][0] == (name,)


def test_a_good_room_loads_exactly_as_it_is_checked_and_only_an_object_is_a_room() -> None:
    assert load_hd2d(GOOD) == parse_hd2d(GOOD) and load_hd2d(GOOD).set_aside == ()
    with pytest.raises(Hd2dSettingsError, match="must be an object"):
        load_hd2d(["structures"])


def test_several_at_once_are_each_set_aside_and_named() -> None:
    raw = {**broken("camera.pitch", 95), "sky": 7, "fireflies": 1, "motes": 2}
    raw["structures"][1]["scale"] = "big"
    raw["structures"][1]["cutaway"] = 1
    loaded = load_hd2d(raw)
    assert {at for at, _why in loaded.set_aside} == {("camera", "pitch"), ("sky",), ("fireflies",), ("motes",),
                                                      ("structures", 1, "scale"), ("structures", 1, "cutaway")}
    assert len(loaded.structures) == 2 and loaded.camera.fov == 12.0


def test_a_repeated_id_keeps_both_structures_drawn_and_removing_one_keeps_the_other_in_the_file() -> None:
    raw = copy.deepcopy(GOOD)
    raw["structures"][0]["id"] = "mill"
    assert [st.id for st in load_hd2d(raw).structures] == ["mill", "structure1"]
    left = ops.remove_structure(room(raw), "mill")["settings"]["hd2d"]["structures"]
    assert left == [raw["structures"][1]]


# ---- edits in such a room


def room(hd2d: dict[str, Any]) -> dict[str, Any]:
    return {"name": "R", "entities": [], "settings": {"hd2d": hd2d, "world_width": 640, "world_height": 480}}


def test_a_structure_or_the_ground_can_be_edited_and_what_was_set_aside_stays_in_the_file() -> None:
    raw = {**copy.deepcopy(GOOD), "sky": "blue-ish", "fireflies": {"count": 9}}
    raw["camera"]["pitch"] = 95
    after = ops.set_structure(room(raw), "mill", x=300)
    after = ops.sculpt_terrain(after, "raise", 320, 240)
    after = ops.add_river(after, "brook", [[50, 50, 32, 0], [300, 50, 32, 0]])
    hd2d = after["settings"]["hd2d"]
    assert (hd2d["sky"], hd2d["fireflies"], hd2d["camera"]["pitch"]) == ("blue-ish", {"count": 9}, 95)
    assert hd2d["structures"][1]["x"] == 300 and hd2d["ground"]["terrain"] and hd2d["rivers"]


def test_a_structure_edit_still_refuses_a_wrong_structure() -> None:
    with pytest.raises(ops.OpError, match=r"structures\[0\].scale"):
        ops.set_structure(room(broken("structures.0.scale", 0)), "mill", x=300)
    with pytest.raises(ops.OpError, match="must be a list"):
        ops.place_structure(room(broken("structures", {"mill": 1})), "a.glb", 64, 64)


def test_a_camera_or_sun_edit_never_writes_a_default_over_a_setting_its_author_must_correct() -> None:
    camera = room(broken("camera.pitch", 95))
    with pytest.raises(ops.OpError, match="camera.pitch must be between"):
        ops.set_hd2d_camera(camera, fov=20)
    assert ops.set_hd2d_camera(camera, pitch=50)["settings"]["hd2d"]["camera"]["pitch"] == 50, "setting it is the repair"
    edges = room(broken("camera.bounds", [0, 0]))
    with pytest.raises(ops.OpError, match="camera.bounds"):
        ops.set_hd2d_camera(edges, pitch=50)
    assert ops.set_hd2d_camera(edges, bounded=True)["settings"]["hd2d"]["camera"]["bounds"] == [0.0, 0.0, 640.0, 480.0]
    for path, value, repair in (("sky", "blue-ish", {"sky": "#334455"}), ("sun.color", "gold", {"color": "#ffcc00"}),
                                ("sun", [0, 0, 0], {"azimuth": 90})):
        scene = room(broken(path, value))
        with pytest.raises(ops.OpError, match=f"hd2d.{path} must be"):
            ops.set_hd2d_sun(scene, ambient=0.5)
        assert load_hd2d(ops.set_hd2d_sun(scene, **repair)["settings"]["hd2d"]).set_aside == ()
        assert load_hd2d(ops.set_hd2d_sun(scene, preset="noon")["settings"]["hd2d"]).set_aside == ()
    with pytest.raises(ops.OpError, match="unknown keys: halo"):  # (a newer Mesh's)
        ops.set_hd2d_sun(room(broken("sun.halo", 1)), preset="noon")


@pytest.mark.parametrize("path", ["ground.to", "ground.from"])
@pytest.mark.parametrize("value", ["wide", "96", [{"a": 1}, 2], ["a", 0], None, 5])
def test_stay_inside_the_room_is_refused_by_name_when_the_grounds_size_is_wrong(path: str, value: Any) -> None:
    """It ended Studio (ValueError), or, for "96", took it for 9 and 6."""
    raw = broken(path, value)
    del raw["camera"]["bounds"]
    with pytest.raises(ops.OpError, match=f"settings.hd2d.{path} must be"):
        ops.set_hd2d_camera(room(raw), bounded=True)
    assert ops.set_hd2d_camera(room(raw), pitch=50)["settings"]["hd2d"]["ground"] == raw["ground"], "others don't mind"
    right = copy.deepcopy(GOOD)
    del right["camera"]["bounds"]
    assert ops.set_hd2d_camera(room(right), bounded=True)["settings"]["hd2d"]["camera"]["bounds"] == [0, 0, 640, 480]


NONSENSE = ["wide", "96", {"a": 1}, ["a", 0], [{"a": 1}, 2], float("nan")]


@pytest.mark.parametrize("key", ["id", "model", "x", "y", "elevation", "rotation", "scale"])
@pytest.mark.parametrize("value", NONSENSE, ids=[str(v) for v in NONSENSE])
def test_other_edits_beside_a_wrong_structure_never_fail_on_it(key: str, value: Any) -> None:
    """Each read the raw value: placing another, scattering, what sculpting leaves out of place, settling, and the
    words an AI's proposal is told in."""
    from engine import authoring

    before = room(broken(f"structures.0.{key}", value))
    ops.scatter_context(before)
    ops.terrain_anchoring(before)
    ops.scatter_stroke(before, "Rocks", [[320, 240]])
    for edit in (lambda s: ops.place_structure(s, "a.glb", 64, 64)[0], lambda s: ops.settle_on_ground(s, [], ["mill"]),
                 lambda s: ops.remove_structure(s, "mill"), lambda s: ops.set_hd2d_shadows(s, True)):
        try:
            after = edit(before)
        except ops.OpError as err:
            assert "structures[0]" in str(err) or "structure's" in str(err), err
            continue
        authoring.summarize({"rooms": {"r": before}}, {"rooms": {"r": after}})
        authoring.summarize({"rooms": {"r": after}}, {"rooms": {"r": before}})
        authoring.summarize({"rooms": {}}, {"rooms": {"r": after}})


@pytest.mark.parametrize("ground", ["grass", [1], {"terrain": "hills"}])
def test_studios_clear_paint_says_there_is_none_when_the_ground_is_no_object(ground: Any) -> None:
    from engine.studio_brush import TerrainBrush

    said: list[str] = []
    brush: Any = SimpleNamespace(cancel_stroke=lambda: None, studio=SimpleNamespace(
        project=SimpleNamespace(scene=lambda: room({"ground": ground})), _say=said.append))
    TerrainBrush.clear_paint(brush)
    assert said == ["Nothing is painted here."]


def test_what_studios_panels_read_of_such_a_room_never_fails() -> None:
    for path, value, _reads in WRONG:
        scene = room(broken(path, value))
        ops.hd2d_camera_of(scene), ops.hd2d_sun_of(scene), ops.hd2d_room_size(scene), ops.body_scale_of(scene)
    assert ops.hd2d_room_size(room(broken("ground.to", ["a", 1])))["width"] is None


# ---- who else reads a room


def test_validating_reports_it_and_an_export_refuses_it_by_name() -> None:
    from engine.scene_loader import environment_problems
    from engine.tooling.export_bundle import _GameContent

    scene = room({**broken("sky", "blue-ish"), "structures": [], "ground": {}})
    assert any("settings.hd2d.sky" in p for p in environment_problems(scene))
    export: Any = SimpleNamespace(errors=[], locate=lambda *_a: None, roots=[])
    _GameContent.hd2d(export, scene, "scenes/r.json")
    assert len(export.errors) == 1 and "settings.hd2d.sky" in export.errors[0]


def test_the_online_server_refuses_it_by_name(tmp_path: Any) -> None:
    from mesh_net.scene_room import Unsupported, hd2d_world

    with pytest.raises(Unsupported, match="settings.hd2d.sky"):
        hd2d_world(room({**broken("sky", "blue-ish"), "structures": []}), tmp_path)
