"""A safe asset rename or move in the legacy editor, then Ctrl+S: the room's file keeps the new paths (T3a, #945 r2 P2-1).

The refactor rewrote the file on disk and replaced only the runtime scene, so the authored copy a save starts from kept
the old paths and the next Ctrl+S wrote them back."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from engine.config import EngineConfig
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

HERO = "assets/sprites/hero.png"


@pytest.fixture()
def ed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.game import GameWindow

    project = tmp_path / "project"
    (project / "assets" / "sprites").mkdir(parents=True)
    (project / "assets" / "other").mkdir()
    (project / "scenes").mkdir()
    (project / "config.json").write_text("{}", encoding="utf-8")
    (project / HERO).write_bytes(b"HERO")
    room = project / "scenes" / "room.json"
    room.write_text(json.dumps({"name": "Room", "schema_version": 1, "version": 1, "layers": [], "settings": {},
                                "entities": [{"id": "h", "name": "H", "x": 5, "y": 5, "sprite": HERO}]}),
                    encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setenv("MESH_REPO_ROOT", str(project))
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    cfg = EngineConfig(width=320, height=200, title="refactor", vsync=False, start_scene="", world_file=None,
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
    editor = window.editor_controller
    assert editor.active is True
    try:
        yield SimpleNamespace(window=window, editor=editor, project=project, room=room)
    finally:
        from engine.editor.live_bridge_lifecycle import stop_live_bridge

        stop_live_bridge(editor)
        dispose_game_window(window)


def _ctrl_s(ed: Any) -> dict[str, Any]:
    ed.editor._mark_dirty()
    key = optional_arcade.arcade.key
    ed.window.dispatch_event("on_key_press", key.S, key.MOD_CTRL)
    ed.window.dispatch_event("on_key_release", key.S, key.MOD_CTRL)
    return json.loads(ed.room.read_text(encoding="utf-8"))


def _sprite(data: dict[str, Any]) -> str:
    return str(data["entities"][0]["sprite"])


def _select(ed: Any, rel: str) -> None:
    assert ed.editor.project_explorer_actions.reveal_path(rel)


def test_a_safe_rename_then_ctrl_s_keeps_the_new_path_in_the_room_file(ed: Any) -> None:
    _select(ed, HERO)
    assert ed.editor.file_ops.safe_rename_selected_asset("hero2.png")
    new = "assets/sprites/hero2.png"
    assert _sprite(ed.window.scene_controller.loaded_scene_data) == new
    assert _sprite(_ctrl_s(ed)) == new, "Ctrl+S wrote the old path back over the refactored file"


def test_a_safe_move_then_ctrl_s_keeps_the_new_path_in_the_room_file(ed: Any) -> None:
    _select(ed, HERO)
    assert ed.editor.file_ops.move_selected_asset("assets/other")
    new = "assets/other/hero.png"
    assert _sprite(ed.window.scene_controller.loaded_scene_data) == new
    assert _sprite(_ctrl_s(ed)) == new, "Ctrl+S wrote the old path back over the refactored file"


def test_a_confirmed_safe_rename_refactor_then_ctrl_s_keeps_the_new_path_in_the_room_file(ed: Any) -> None:
    """The planned refactor rewrites every JSON under the project (the open room's file too) and replaces the runtime scene."""
    _select(ed, HERO)
    assert ed.editor.file_ops.request_safe_rename_refactor("hero3.png")
    ed.editor.confirm_modal.execute_confirm()
    new = "assets/sprites/hero3.png"
    assert _sprite(json.loads(ed.room.read_text(encoding="utf-8"))) == new, "the refactor did not rewrite the file"
    assert _sprite(ed.window.scene_controller.loaded_scene_data) == new
    assert _sprite(_ctrl_s(ed)) == new, "Ctrl+S wrote the old path back over the refactored file"
