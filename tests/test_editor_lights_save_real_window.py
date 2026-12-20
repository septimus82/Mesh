"""The legacy editor's lights, occluders and lighting presets, and their undo/redo, reach the saved file (#947).

"What you see is what is saved", as #945 did for the HD-2D settings: each routed edit, its undo and its redo run on a
hidden window through the editor's own handlers, then the file Ctrl+S wrote is read. Undo leaves the file exactly as it
was before the edit; redo gives the edited file again. The themed-room cases pin the injected-light rule (see
engine/scene_controller_parts/authored_lights_edit.py)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from engine.config import EngineConfig
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

HERO = {"id": "hero", "name": "Hero", "x": 50, "y": 50, "sprite": "assets/placeholder.png"}
# (LIGHT_A/LIGHT_B carry the fields the editor's keys edit; LIGHT_BARE lacks them: undo of an edit of a field the file
# never had must take it away again, not write the editor's default)
LIGHT_A = {"x": 40.0, "y": 40.0, "radius": 100.0, "color": "#ffffff", "intensity": 1.0, "mode": "soft",
           "flicker_enabled": False}
LIGHT_B = {"x": 200.0, "y": 120.0, "radius": 80.0, "color": "#ffffff", "intensity": 0.8, "mode": "soft",
           "flicker_enabled": False}
LIGHT_BARE = {"x": 40.0, "y": 40.0, "radius": 100.0, "color": "#ffffff"}
SQUARE = [[10.0, 10.0], [60.0, 10.0], [60.0, 60.0], [10.0, 60.0]]
OCC = {"id": "occ_1", "type": "poly", "points": SQUARE}


def _room(**extra: Any) -> dict[str, Any]:
    return {"name": "A", "schema_version": 1, "version": 1, "layers": [], "settings": {"music_volume": 0.5},
            "entities": [dict(HERO)], **extra}


class Ed:
    def __init__(self, window: Any, room: Path, tmp: Path) -> None:
        self.window, self.room, self.tmp = window, room, tmp
        self.editor, self.sc = window.editor_controller, window.scene_controller
        self.key_ = optional_arcade.arcade.key

    def open(self, data: dict[str, Any]) -> None:
        self.room.write_text(json.dumps(data), encoding="utf-8")
        self.window.load_scene(str(self.room))

    def key(self, k: int, mod: int = 0) -> None:
        self.window.dispatch_event("on_key_press", k, mod)
        self.window.dispatch_event("on_key_release", k, mod)

    def save(self) -> dict[str, Any]:
        self.editor._mark_dirty()
        self.key(self.key_.S, self.key_.MOD_CTRL)
        return json.loads(self.room.read_text(encoding="utf-8"))

    def undo(self) -> None:
        self.key(self.key_.Z, self.key_.MOD_CTRL)

    def redo(self) -> None:
        self.key(self.key_.Y, self.key_.MOD_CTRL)

    def lights_tool(self) -> None:
        self.editor._toggle_lights_mode(True)

    def occluder_tool(self) -> None:
        self.editor.lights.toggle_occluder_mode(True)

    def select_light(self, index: int) -> None:
        lights = self.editor._get_scene_lights()
        self.editor.lights_selection = index
        assert 0 <= index < len(lights)

    def drag_light(self, index: int, dx: float, dy: float) -> None:
        """Press on the light, drag it by (dx, dy) world units, release: the editor's own mouse handlers."""
        from engine.editor_runtime.editor_input_drag_handlers import handle_mouse_drag, handle_mouse_release

        light = self.editor._get_scene_lights()[index]
        self.editor.lights.handle_lights_mouse_press(float(light["x"]), float(light["y"]))
        assert self.editor.lights_selection == index and self.editor.lights_dragging
        left = optional_arcade.arcade.MOUSE_BUTTON_LEFT
        handle_mouse_drag(self.editor, light["x"] + dx, light["y"] + dy, dx, dy, left, 0)
        handle_mouse_release(self.editor, light["x"], light["y"], left, 0)


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


@pytest.fixture()
def ed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Ed]:
    from engine.game import GameWindow

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    room = tmp_path / "room.json"
    room.write_text(json.dumps(_room()), encoding="utf-8")
    cfg = EngineConfig(width=320, height=200, title="lights", vsync=False, start_scene="", world_file=None,
                       main_menu_scene=None, tour_completed=True)
    setattr(cfg, "_mesh_launch_mode", "editor")
    window = GameWindow(width=320, height=200, title=cfg.title, vsync=False, config=cfg)
    window._allow_dispatch_event = True
    window.load_scene(str(room))
    menu = getattr(window, "main_menu_overlay", None)
    if menu is not None and menu.visible:
        menu.close()
    window.dispatch_event("on_key_press", optional_arcade.arcade.key.F4, 0)
    window.dispatch_event("on_key_release", optional_arcade.arcade.key.F4, 0)
    assert window.editor_controller.active is True
    try:
        yield Ed(window, room, tmp_path)
    finally:
        from engine.editor.live_bridge_lifecycle import stop_live_bridge

        stop_live_bridge(window.editor_controller)
        dispose_game_window(window)


def _wysiwyg(ed: Ed, edit: Any, section: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """start file, run ``edit``, edited file, undo, file back to the start exactly, redo, the edited file again."""
    start = ed.save()
    edit()
    edited = ed.save()
    assert not _same(edited.get(section), start.get(section)), "the edit changed nothing in the file: no proof"
    ed.undo()
    assert _same(ed.save(), start), "after undo the file is not as it was before the edit"
    ed.redo()
    assert _same(ed.save(), edited), "after redo the file is not the edited one"
    return start, edited


# ------------------------------------------------------------------------------------------------ lights

def test_add_light_undo_redo_reach_the_file(ed: Ed) -> None:
    ed.open(_room())
    ed.lights_tool()
    start, edited = _wysiwyg(ed, lambda: ed.editor.lights.handle_lights_mouse_press(120.0, 90.0), "lights")
    assert "lights" not in start and len(edited["lights"]) == 1
    assert _same(edited["lights"], ed.sc.loaded_scene_data["lights"])


def test_delete_light_undo_redo_reach_the_file(ed: Ed) -> None:
    ed.open(_room(lights=[dict(LIGHT_A), dict(LIGHT_B)]))
    ed.lights_tool()

    def edit() -> None:
        ed.select_light(0)
        ed.key(ed.key_.DELETE)

    start, edited = _wysiwyg(ed, edit, "lights")
    assert [x["x"] for x in edited["lights"]] == [200.0]


@pytest.mark.parametrize("key_name", ["RIGHT", "M", "C", "F"])
def test_edit_light_property_undo_redo_reach_the_file(ed: Ed, key_name: str) -> None:
    ed.open(_room(lights=[dict(LIGHT_A), dict(LIGHT_B)]))
    ed.lights_tool()

    def edit() -> None:
        ed.select_light(1)
        ed.key(getattr(ed.key_, key_name))

    start, edited = _wysiwyg(ed, edit, "lights")
    assert edited["lights"][0] == start["lights"][0], "the other light changed"
    runtime = ed.sc.loaded_scene_data["lights"][1]
    assert all(_same(edited["lights"][1].get(k), v) for k, v in runtime.items() if k not in start["lights"][1]
               or not _same(start["lights"][1][k], v)), "the file does not hold what the editor shows"


def test_drag_a_light_undo_redo_reach_the_file(ed: Ed) -> None:
    ed.open(_room(lights=[dict(LIGHT_A), dict(LIGHT_B)]))
    ed.lights_tool()
    start, edited = _wysiwyg(ed, lambda: ed.drag_light(1, 32.0, 16.0), "lights")
    shown = ed.sc.loaded_scene_data["lights"][1]
    assert (edited["lights"][1]["x"], edited["lights"][1]["y"]) == (shown["x"], shown["y"]) != (200.0, 120.0)


# ------------------------------------------------------------------------------------------------ presets

def test_applying_a_lighting_preset_and_capturing_one_reach_the_file(ed: Ed) -> None:
    ed.open(_room())
    start = ed.save()
    assert ed.editor.apply_lighting_preset_hotkey(1) is True
    applied = ed.save()
    shown = ed.sc.loaded_scene_data["settings"]
    assert applied["settings"].get("ambient_light_rgba") == shown["ambient_light_rgba"], "the preset is not in the file"
    assert applied["settings"] != start["settings"]
    assert ed.editor.capture_lighting_preset("custom_1") is True
    captured = ed.save()
    assert captured["settings"]["custom_lighting_presets"]["custom_1"], "the captured preset is not in the file"
    assert _same(captured["settings"]["custom_lighting_presets"], shown["custom_lighting_presets"])


# ------------------------------------------------------------------------------------------------ occluders

def _commit_square(ed: Ed) -> None:
    ed.occluder_tool()
    ed.editor.occluder_points = [(10.0, 10.0), (60.0, 10.0), (60.0, 60.0), (10.0, 60.0)]
    assert ed.editor.lights.commit_occluder_polygon() is True


def test_commit_occluder_undo_redo_reach_the_file(ed: Ed) -> None:
    ed.open(_room())
    start, edited = _wysiwyg(ed, lambda: _commit_square(ed), "occluders")
    assert "occluders" not in start and len(edited["occluders"]) == 1


def _with_occluder(ed: Ed) -> None:
    ed.open(_room(occluders=[json.loads(json.dumps(OCC))]))
    ed.occluder_tool()


def test_delete_occluder_undo_redo_reach_the_file(ed: Ed) -> None:
    _with_occluder(ed)

    def edit() -> None:
        ed.editor.occluder_selection = 0
        assert ed.editor.lights.delete_selected_occluder() is True

    start, edited = _wysiwyg(ed, edit, "occluders")
    assert edited["occluders"] == []


def test_remove_and_insert_an_occluder_vertex_undo_redo_reach_the_file(ed: Ed) -> None:
    _with_occluder(ed)

    def remove() -> None:
        ed.editor.occluder_selection, ed.editor.occluder_vertex_selection = 0, 1
        assert ed.editor.lights.remove_selected_occluder_vertex() is True

    _wysiwyg(ed, remove, "occluders")

    def insert() -> None:
        ed.editor.occluder_selection = 0
        assert ed.editor.lights.insert_occluder_point(35.0, 10.0) is True

    start, edited = _wysiwyg(ed, insert, "occluders")
    assert len(edited["occluders"][0]["points"]) == len(start["occluders"][0]["points"]) + 1


def test_drag_an_occluder_vertex_undo_redo_reach_the_file(ed: Ed) -> None:
    from engine.editor_runtime.editor_input_drag_handlers import handle_mouse_drag, handle_mouse_release

    _with_occluder(ed)
    left = optional_arcade.arcade.MOUSE_BUTTON_LEFT

    def edit() -> None:
        ed.editor.lights.handle_occluder_mouse_press(10.0, 10.0)
        assert ed.editor.occluder_dragging
        handle_mouse_drag(ed.editor, 20.0, 24.0, 10.0, 14.0, left, 0)
        handle_mouse_release(ed.editor, 20.0, 24.0, left, 0)

    start, edited = _wysiwyg(ed, edit, "occluders")
    assert edited["occluders"][0]["points"][0] == ed.sc.loaded_scene_data["occluders"][0]["points"][0]


def _property(ed: Ed, name: str) -> None:
    ed.editor.light_property_index = [p["name"] for p in ed.editor._light_property_defs].index(name)


def test_undo_of_an_edit_of_a_field_the_file_never_had_removes_it_again(ed: Ed) -> None:
    ed.open(_room(lights=[dict(LIGHT_BARE)]))
    ed.lights_tool()
    _property(ed, "flicker_speed")

    def edit() -> None:
        ed.select_light(0)
        ed.key(ed.key_.RIGHT)

    start, edited = _wysiwyg(ed, edit, "lights")
    assert "flicker_speed" not in start["lights"][0] and "flicker_speed" in edited["lights"][0]


def test_undo_of_a_cookie_cycle_on_a_light_without_one_removes_the_field_again(ed: Ed) -> None:
    ed.open(_room(lights=[dict(LIGHT_BARE)]))
    ed.lights_tool()

    def edit() -> None:
        ed.select_light(0)
        ed.key(ed.key_.K)

    start, edited = _wysiwyg(ed, edit, "lights")
    assert "cookie_id" not in start["lights"][0] and "cookie_id" in edited["lights"][0]


@pytest.mark.parametrize("name", ["radius_px", "flicker_speed"])
def test_reset_to_default_with_r_undo_redo_reach_the_file(ed: Ed, name: str) -> None:
    ed.open(_room(lights=[{**LIGHT_BARE, "radius": 150.0, "flicker_speed": 3.0}]))
    ed.lights_tool()
    _property(ed, name)

    def edit() -> None:
        ed.select_light(0)
        ed.key(ed.key_.R)

    start, edited = _wysiwyg(ed, edit, "lights")
    assert edited["lights"][0] != start["lights"][0]


def test_undo_of_a_light_delete_restores_the_authored_light_not_the_runtime_one(ed: Ed) -> None:
    ed.open(_room(lights=[dict(LIGHT_A), dict(LIGHT_B)]))
    ed.lights_tool()
    start = ed.save()
    ed.sc.loaded_scene_data["lights"][0]["enabled"] = False  # a runtime-only change (toggle_scene_lights does this)
    ed.select_light(0)
    ed.key(ed.key_.DELETE)
    deleted = ed.save()
    assert [x["x"] for x in deleted["lights"]] == [200.0]
    ed.undo()
    assert _same(ed.save(), start), "the runtime-only change reached the file through the undo of a delete"
    assert ed.sc.loaded_scene_data["lights"][0].get("enabled") is False, "the editor's own undo changed behaviour"
    ed.redo()
    assert _same(ed.save(), deleted)


def test_undo_of_an_occluder_delete_restores_the_authored_occluder_not_the_runtime_one(ed: Ed) -> None:
    _with_occluder(ed)
    start = ed.save()
    ed.sc.loaded_scene_data["occluders"][0]["runtime_only"] = True
    ed.editor.occluder_selection = 0
    assert ed.editor.lights.delete_selected_occluder() is True
    deleted = ed.save()
    assert deleted["occluders"] == []
    ed.undo()
    assert _same(ed.save(), start), "a runtime-only change reached the file through the undo of an occluder delete"
    ed.redo()
    assert _same(ed.save(), deleted)


def test_undo_of_the_first_add_keeps_a_lights_key_the_room_really_had(ed: Ed) -> None:
    ed.open(_room(lights=[]))
    ed.lights_tool()
    start, edited = _wysiwyg(ed, lambda: ed.editor.lights.handle_lights_mouse_press(120.0, 90.0), "lights")
    assert start["lights"] == [] and len(edited["lights"]) == 1


def test_undo_of_the_first_occluder_keeps_an_occluders_key_the_room_really_had(ed: Ed) -> None:
    ed.open(_room(occluders=[]))
    start, edited = _wysiwyg(ed, lambda: _commit_square(ed), "occluders")
    assert start["occluders"] == [] and len(edited["occluders"]) == 1


# ------------------------------------------------------------------------------------------------ themed room

def _themed(ed: Ed, **extra: Any) -> None:
    repo = Path(__file__).resolve().parents[1]
    data = ed.tmp / "assets" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "themes.json").write_bytes((repo / "assets" / "data" / "themes.json").read_bytes())
    sets = ed.tmp / "packs" / "core_regions" / "data"
    sets.mkdir(parents=True, exist_ok=True)
    (sets / "encounter_sets.json").write_bytes((repo / "packs" / "core_regions" / "data" / "encounter_sets.json").read_bytes())
    room = _room(**extra)
    room["settings"] = {"region_theme": "void", "encounter_set_id": "void_encounters", "music_volume": 0.5}
    ed.open(room)


def test_a_themed_room_adds_after_the_injected_light_and_the_file_gets_only_the_new_one(ed: Ed) -> None:
    _themed(ed)
    runtime = ed.sc.loaded_scene_data["lights"]
    assert len(runtime) == 1 and runtime[0]["type"] == "ambient", "the theme injected no light: no proof"
    assert "lights" not in ed.sc._loaded_scene_source_data
    ed.lights_tool()
    start = ed.save()
    assert "lights" not in start, "the injected theme light was saved by a plain save"
    ed.editor.lights.handle_lights_mouse_press(120.0, 90.0)
    assert ed.sc.loaded_scene_data["lights"][0]["type"] == "ambient"  # (injected first, the new one after)
    edited = ed.save()
    assert len(edited["lights"]) == 1 and edited["lights"][0].get("type") != "ambient"
    ed.undo()
    assert _same(ed.save(), start), "undo of the first added light left a lights key: a reload would lose the theme light"
    ed.redo()
    assert _same(ed.save(), edited)


def test_editing_or_deleting_an_injected_light_never_writes_the_file(ed: Ed) -> None:
    _themed(ed)
    ed.lights_tool()
    start = ed.save()
    ed.select_light(0)
    ed.key(ed.key_.RIGHT)  # a property of the injected ambient light
    after_edit = ed.save()
    assert _same(after_edit, start), "an edit of the injected light reached the file"
    ed.select_light(0)
    ed.key(ed.key_.DELETE)
    assert ed.sc.loaded_scene_data["lights"] == [], "the editor did not delete the injected light: no proof"
    assert _same(ed.save(), start), "deleting the injected light reached the file"
    ed.undo()
    ed.undo()
    assert _same(ed.save(), start)


def test_a_room_with_its_own_lights_gets_no_theme_light_and_edits_map_one_to_one(ed: Ed) -> None:
    """The theme injects only when the room has no ``lights`` key: with its own list the runtime list is the authored one."""
    _themed(ed, lights=[dict(LIGHT_A), dict(LIGHT_B)])
    assert [x["x"] for x in ed.sc.loaded_scene_data["lights"]] == [40.0, 200.0]
    ed.lights_tool()
    start = ed.save()
    ed.select_light(1)
    ed.key(ed.key_.RIGHT)
    edited = ed.save()
    assert edited["lights"][0] == start["lights"][0] and edited["lights"][1] != start["lights"][1]


def test_a_themed_room_maps_runtime_index_minus_one_to_the_authored_light(ed: Ed) -> None:
    """Runtime [injected, L1, L2]: an edit of runtime index 1 is the file's light 0, not light 1."""
    _themed(ed)
    ed.lights_tool()
    ed.editor.lights.handle_lights_mouse_press(120.0, 90.0)
    ed.editor.lights.handle_lights_mouse_press(220.0, 90.0)
    two = ed.save()
    assert len(two["lights"]) == 2 and len(ed.sc.loaded_scene_data["lights"]) == 3

    def edit() -> None:
        ed.select_light(1)
        ed.key(ed.key_.M)

    edit()
    edited = ed.save()
    assert edited["lights"][0].get("mode") != two["lights"][0].get("mode") and edited["lights"][1] == two["lights"][1]
    ed.undo()
    assert _same(ed.save(), two)
    ed.redo()
    assert _same(ed.save(), edited)
