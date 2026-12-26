"""Esc closes an open console, debug palette or capture mode first; only the next Esc opens the pause menu (it used to
open it behind the tool, which stayed open). Through the window's own key path: input_dispatch, then the router."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

import pytest

import engine.optional_arcade as optional_arcade
from engine.capture_mode import CaptureState
from engine.game_runtime import input_dispatch
from tests.test_capture_router_editor_input import _window as _stand_in_window

KEY = optional_arcade.arcade.key
real_window = pytest.mark.skipif(
    os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
    reason="real-GPU window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")

# name -> (opens it, whether it is open): on whichever window carries the state
TOOLS: dict[str, tuple[Callable[[Any], None], Callable[[Any], bool]]] = {
    "console": (lambda w: setattr(w.console_controller, "active", True), lambda w: bool(w.console_controller.active)),
    "debug palette": (lambda w: setattr(w, "command_palette_enabled", True), lambda w: bool(w.command_palette_enabled)),
    "capture mode": (lambda w: setattr(w.capture_state, "enabled", True), lambda w: bool(w.capture_state.enabled)),
}


class _Menu:
    visible = False

    def toggle(self) -> bool:
        self.visible = not self.visible
        return self.visible


@pytest.mark.fast
@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_esc_closes_the_open_tool_and_only_the_next_esc_pauses(tool: str) -> None:
    window = _stand_in_window()
    window.pause_menu, window.capture_state, window.paused = _Menu(), CaptureState(), False
    window.editor_controller = None
    opens, is_open = TOOLS[tool]
    opens(window)
    assert is_open(window)

    input_dispatch.on_key_press(window, KEY.ESCAPE, 0)
    assert not is_open(window)
    assert window.pause_menu.visible is False and window.paused is False

    input_dispatch.on_key_press(window, KEY.ESCAPE, 0)
    assert window.pause_menu.visible is True and window.paused is True


@real_window
@pytest.mark.integration
@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_a_real_developer_window_closes_the_tool_before_it_pauses(
        tool: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.game_runtime.scene_flow import start_game
    from engine.project_scaffold import create_project
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="adventure")
    monkeypatch.chdir(root)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    config = load_config("config.json")
    config.vsync = False
    setattr(config, "_mesh_launch_mode", "play")  # (mesh play: the console and the debug palette exist)
    window = GameWindow(width=640, height=360, title="Village", vsync=False, config=config)
    try:
        window._allow_dispatch_event = True
        start_game(window, config)
        window.switch_to()
        window.on_update(1 / 60)
        if window.main_menu_overlay.visible:
            window.main_menu_overlay.close()
        window.show_debug = True
        opens, is_open = TOOLS[tool]
        opens(window)
        assert is_open(window)
        window.dispatch_event("on_key_press", KEY.ESCAPE, 0)
        window.dispatch_event("on_key_release", KEY.ESCAPE, 0)
        assert not is_open(window) and window.pause_menu.visible is False and window.paused is False
        window.dispatch_event("on_key_press", KEY.ESCAPE, 0)
        assert window.pause_menu.visible is True and window.paused is True
    finally:
        dispose_game_window(window)
