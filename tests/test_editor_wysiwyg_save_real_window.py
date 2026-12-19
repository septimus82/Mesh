"""What the legacy editor shows is what Ctrl+S saves (T3a stale-source redesign).

Every routed editor action and its undo/redo, run through the registered action and the real key presses on a hidden
window, then the file on disk is read. The authored copy a save starts from changes only through
``SceneController.apply_authored_edit``; a room load or a failed room entry never writes it, and runtime-only values
(an injected theme light, an ``encounter_budget`` written into the runtime settings) never reach the file.
"""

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


def _room(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "schema_version": 1, "version": 1, "layers": [], "settings": {"music_volume": 0.5},
            "entities": [dict(HERO)], **extra}


class Ed:
    def __init__(self, window: Any, room: Path, tmp: Path) -> None:
        self.window, self.room, self.tmp = window, room, tmp
        self.editor, self.sc = window.editor_controller, window.scene_controller

    def key(self, k: int, mod: int = 0) -> None:
        self.window.dispatch_event("on_key_press", k, mod)
        self.window.dispatch_event("on_key_release", k, mod)

    def save(self) -> dict[str, Any]:
        """Ctrl+S (it saves a scene the editor has marked dirty) and read the file."""
        self.editor._mark_dirty()
        self.key(optional_arcade.arcade.key.S, optional_arcade.arcade.key.MOD_CTRL)
        return json.loads(self.room.read_text(encoding="utf-8"))

    def undo(self) -> None:
        self.key(optional_arcade.arcade.key.Z, optional_arcade.arcade.key.MOD_CTRL)

    def redo(self) -> None:
        self.key(optional_arcade.arcade.key.Y, optional_arcade.arcade.key.MOD_CTRL)

    def action(self, action_id: str) -> None:
        from engine.editor.editor_actions import run_editor_action

        assert run_editor_action(action_id, self.editor, self.window) is not False, action_id


def _same(a: Any, b: Any) -> bool:
    """Equal in value AND type (1, 1.0 and True are different values in a saved file)."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


@pytest.fixture()
def ed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Ed]:
    from engine.game import GameWindow

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    room = tmp_path / "room.json"
    room.write_text(json.dumps(_room("A")), encoding="utf-8")
    cfg = EngineConfig(width=320, height=200, title="wysiwyg", vsync=False, start_scene="", world_file=None,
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


# (id, the registered editor action, what it changes in the file: "settings" or "background_planes")
ROUTED = [
    ("preset", "editor.hd2d.preset.soft.apply", "settings"),
    ("toggle", "editor.hd2d.toggle.outline", "settings"),
    ("slider", "editor.hd2d.tint_strength.increase", "settings"),
    ("upgrade", "editor.hd2d.defaults.upgrade_scene", "settings"),
    ("plane_add", "editor.background_planes.add", "background_planes"),
]


@pytest.mark.parametrize(("name", "action_id", "section"), ROUTED, ids=[r[0] for r in ROUTED])
def test_what_the_editor_shows_is_what_ctrl_s_saves_after_the_action_its_undo_and_its_redo(
        ed: Ed, name: str, action_id: str, section: str) -> None:
    ed.editor._hd2d_default_preset_id = "soft"  # (the upgrade action fills missing keys from the configured default)
    start = ed.save()
    shown_before = json.loads(json.dumps(ed.sc.loaded_scene_data.get(section)))
    ed.action(action_id)
    shown = ed.sc.loaded_scene_data.get(section)
    edited = ed.save()
    assert not _same(edited.get(section), start.get(section)), f"{name}: the action changed nothing: nothing proved"
    if section == "settings":  # (the file also has the snapshot's camera/state; compare what the action changed)
        changed = {k: v for k, v in shown.items() if not _same(v, shown_before.get(k))}
        assert changed, f"{name}: the runtime settings did not change"
        assert all(_same(edited["settings"].get(k), v) for k, v in changed.items()), (
            f"{name}: shown {changed!r}, saved { {k: edited['settings'].get(k) for k in changed} !r}")
    else:
        assert _same(edited.get(section), shown), f"{name}: shown {shown!r}, saved {edited.get(section)!r}"
    ed.undo()
    after_undo = ed.save()
    assert _same(after_undo, start), f"{name}: after undo the editor shows the start, the file differs"
    ed.redo()
    after_redo = ed.save()
    assert _same(after_redo, edited), f"{name}: after redo the file differs from the edited one"
    if section != "settings":
        assert _same(after_redo.get(section), ed.sc.loaded_scene_data.get(section))


def test_a_failed_entry_into_another_room_leaves_the_saved_room_alone(ed: Ed, monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-1: a room load is not an edit. Entering B fails while it is built; A is still the room, and Ctrl+S writes A."""
    from engine.scene_controller_core import SceneController

    b = ed.tmp / "b.json"
    b.write_text(json.dumps(_room("B", lights=[{"type": "ambient", "color": [9, 9, 9], "intensity": 1.0}])
                            | {"settings": {"from_b": True}, "entities": [dict(HERO, id="boom", name="Boom")]}), encoding="utf-8")
    baseline = ed.save()
    real = SceneController._create_sprite

    def faulty(self: Any, entity: dict[str, Any]) -> Any:
        raise RuntimeError("injected: every room fails while it is built (B, and A again when it is re-entered)")

    monkeypatch.setattr(SceneController, "_create_sprite", faulty)
    try:
        ed.sc.load_scene(str(b), strict=False)
    except Exception:  # noqa: BLE001  # (the entry reports the failure; the room that was left is not re-entered either)
        pass
    monkeypatch.setattr(SceneController, "_create_sprite", real)
    authored = ed.sc._loaded_scene_source_data
    assert authored.get("name") == "A" and "lights" not in authored and "from_b" not in authored.get("settings", {}), authored
    saved = ed.save()  # (the room failed twice and is left empty, so the file may lose its entities: its other keys must stay A's)
    assert saved["name"] == "A" and "lights" not in saved and "from_b" not in saved["settings"], (
        "saving the room that was left wrote the failed room's content into its file")
    assert _same(saved["settings"].get("music_volume"), baseline["settings"]["music_volume"])


def test_runtime_settings_written_in_place_do_not_ride_along_with_a_later_edit(ed: Ed) -> None:
    """P3: ``scene_settings`` IS the runtime settings dict; the console writes encounter_budget into it."""
    start = ed.save()
    ed.sc.scene_settings["encounter_budget"] = 99
    ed.action("editor.hd2d.preset.soft.apply")
    saved = ed.save()
    assert "encounter_budget" not in saved["settings"], "a runtime-only value was saved with the preset"
    assert any(k not in start["settings"] for k in saved["settings"]), "the preset was not saved: nothing proved"


def test_a_themed_rooms_injected_light_is_not_saved_by_a_settings_edit(ed: Ed) -> None:
    data = ed.tmp / "assets" / "data"
    data.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parents[1]
    (data / "themes.json").write_bytes((repo / "assets" / "data" / "themes.json").read_bytes())
    sets = ed.tmp / "packs" / "core_regions" / "data"
    sets.mkdir(parents=True, exist_ok=True)
    (sets / "encounter_sets.json").write_bytes((repo / "packs" / "core_regions" / "data" / "encounter_sets.json").read_bytes())
    themed = _room("Themed")
    themed["settings"] = {"region_theme": "void", "encounter_set_id": "void_encounters", "music_volume": 0.5}
    ed.room.write_text(json.dumps(themed), encoding="utf-8")
    ed.window.load_scene(str(ed.room))
    assert ed.sc.loaded_scene_data.get("lights"), "the theme injected no light: this scene proves nothing"
    assert "lights" not in ed.sc._loaded_scene_source_data
    ed.action("editor.hd2d.preset.soft.apply")
    saved = ed.save()
    assert "lights" not in saved, "the theme's injected ambient light was saved into the room"
    assert saved["settings"].get("depth_tint_enabled") is True, "the preset itself was not saved: nothing proved"


def test_the_preset_preview_is_never_saved(ed: Ed) -> None:
    start = ed.save()
    assert ed.editor.hd2d.preview_preset("soft") is True
    assert ed.sc.loaded_scene_data["settings"] != start["settings"], "the preview changed nothing: nothing proved"
    assert _same(ed.save(), start)
    ed.editor.hd2d.cancel_preview()
    assert _same(ed.save(), start)


def test_undo_restores_the_authored_copy_from_an_authored_snapshot_with_a_workspace_default_preset(ed: Ed) -> None:
    """#945 r2 P3-1: the workspace's default preset fills the runtime scene only (never the file). Preset, undo, save
    must leave the file as it was: undo may not copy the runtime-only default keys into the authored copy."""
    ed.editor._hd2d_default_preset_id = "soft"
    assert ed.editor.hd2d.maybe_auto_apply_defaults() is True
    assert ed.sc.loaded_scene_data["settings"].get("depth_tint_enabled") is True, "the default did not apply: no proof"
    start = ed.save()
    assert "depth_tint_enabled" not in start["settings"], "the default reached the file by itself"
    before = ed.room.read_bytes()
    ed.action("editor.hd2d.preset.crisp.apply")
    assert ed.save()["settings"] != start["settings"], "the preset changed nothing: no proof"
    ed.undo()
    ed.save()
    assert ed.room.read_bytes() == before, "undo wrote the workspace default's keys into the file"
    ed.redo()
    redone = ed.save()
    ed.undo()
    ed.save()
    assert ed.room.read_bytes() == before
    assert redone["settings"] != start["settings"]
