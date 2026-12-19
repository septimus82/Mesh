"""The legacy editor's "HD-2D Preset: Soft", then Ctrl+S, saved the scene with ``settings: {}`` (T3a PR2 defect).

The editor actions replace the runtime scene dict (``loaded_scene_data``); a save writes the authored copy
(``_loaded_scene_source_data``), which they never touched. Now an assignment to ``loaded_scene_data`` carries the
changed keys into the authored copy, so the file on disk has what the editor showed. A save with no edit is unchanged.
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

HD2D_KEYS = ("outline_enabled", "shadows_enabled", "depth_tint_enabled")


@pytest.fixture()
def editor_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, Path]]:
    from engine.game import GameWindow

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    room = tmp_path / "room.json"
    room.write_text(json.dumps({"name": "Room", "schema_version": 1, "version": 1, "layers": [], "settings": {},
                                "entities": [{"id": "hero", "name": "Hero", "x": 50, "y": 50,
                                              "sprite": "assets/placeholder.png"}]}), encoding="utf-8")
    cfg = EngineConfig(width=320, height=200, title="preset save", vsync=False, start_scene="", world_file=None,
                       main_menu_scene=None, tour_completed=True)
    setattr(cfg, "_mesh_launch_mode", "editor")
    window = GameWindow(width=320, height=200, title=cfg.title, vsync=False, config=cfg)
    window._allow_dispatch_event = True
    window.load_scene(str(room))
    menu = getattr(window, "main_menu_overlay", None)
    if menu is not None and menu.visible:
        menu.close()
    key = optional_arcade.arcade.key
    window.dispatch_event("on_key_press", key.F4, 0)
    window.dispatch_event("on_key_release", key.F4, 0)
    assert window.editor_controller.active is True
    try:
        yield window, room
    finally:
        from engine.editor.live_bridge_lifecycle import stop_live_bridge

        stop_live_bridge(window.editor_controller)
        dispose_game_window(window)


def _ctrl_s(window: Any) -> None:
    """Ctrl+S (it saves a scene the editor has marked dirty)."""
    key = optional_arcade.arcade.key
    window.dispatch_event("on_key_press", key.S, key.MOD_CTRL)
    window.dispatch_event("on_key_release", key.S, key.MOD_CTRL)


def test_a_preset_applied_in_the_editor_is_in_the_file_after_ctrl_s(editor_window: tuple[Any, Path]) -> None:
    from engine.editor.editor_actions import run_editor_action

    window, room = editor_window
    assert (json.loads(room.read_text(encoding="utf-8")).get("settings") or {}) == {}
    assert run_editor_action("editor.hd2d.preset.soft.apply", window.editor_controller, window) is not False
    runtime = window.scene_controller.loaded_scene_data["settings"]
    assert any(k in runtime for k in HD2D_KEYS), "the preset changed nothing: the test proves nothing"
    _ctrl_s(window)
    saved = json.loads(room.read_text(encoding="utf-8"))["settings"]
    for key in runtime:
        if key.startswith(("outline", "depth_tint", "shadows")):
            assert saved.get(key) == runtime[key], f"{key}: the editor shows {runtime[key]!r}, the file has {saved.get(key)!r}"
    assert window.scene_controller.current_scene_data["settings"].get("outline_enabled") == runtime.get("outline_enabled")


def test_replacing_the_runtime_scene_with_an_equal_one_changes_no_byte_of_a_save(editor_window: tuple[Any, Path]) -> None:
    import copy

    window, room = editor_window
    sc, editor = window.scene_controller, window.editor_controller
    hero = next(s for s in sc.all_sprites if s.mesh_entity_data.get("id") == "hero")
    sc.apply_entity_mutation(hero, x=hero.center_x + 16.0, y=hero.center_y)  # (a plain edit, no preset)
    editor._mark_dirty()
    _ctrl_s(window)
    first = room.read_bytes()
    assert json.loads(first)["entities"][0]["x"] == 66.0
    sc.loaded_scene_data = copy.deepcopy(sc.loaded_scene_data)
    editor._mark_dirty()
    _ctrl_s(window)
    assert room.read_bytes() == first
