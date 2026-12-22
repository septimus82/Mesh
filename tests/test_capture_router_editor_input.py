"""TD4-L-b2: the capture router imports nothing of the legacy editor; the window's EditorModeController takes the input it
wants, and the window's debug palette its own (TD4-L-c). Here real ones (on a stand-in window) get the palette's keys and
text and the mouse's motion through the window's own event path (input_dispatch, then the router), and the editor gets
none of it while it is closed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

import engine.optional_arcade as optional_arcade
from engine.command_palette_controller import CommandPaletteInput
from engine.config import EngineConfig
from engine.editor_controller import EditorModeController
from engine.game_runtime import input_dispatch
from engine.input_controller import InputController
from engine.input_runtime.capture_focus_query import get_capture_focus_snapshot
from engine.input_runtime.capture_key_router_model import build_route_table
from tests._typing import as_any

pytestmark = pytest.mark.fast

KEY = optional_arcade.arcade.key


def _window() -> Any:
    window = SimpleNamespace(
        width=1280, height=720, paused=False, game_over=False, show_debug=True, scene_controller=MagicMock(),
        screen_to_world=lambda x, y: (x, y), engine_config=EngineConfig(), pause_menu=None, settings_overlay=None,
        main_menu_overlay=None, dev_browser_overlay=None, command_palette_enabled=False,
        command_palette_help_enabled=False, command_palette_query="", command_palette_index=0,
        command_palette_prompt_active=False, command_palette_prompt_text="", command_palette_prompt_query="",
        command_palette_prompt_kind="text", command_palette_prompt_index=0, command_palette_prompt_command_id="",
        console_controller=SimpleNamespace(active=False, process_key=lambda _k, _m: False),
        ui_controller=SimpleNamespace(on_key_press=lambda _k, _m: False, input_blocked=False),
        _command_palette_state_loaded=True,  # (no recent commands read from the user's folder)
    )
    window.editor_controller = EditorModeController(as_any(window))
    window.debug_command_palette = CommandPaletteInput(as_any(window))  # (as GameWindow does in a developer launch)
    window.input_controller = InputController(as_any(window))
    return window


def test_ctrl_f1_opens_the_palette_which_then_takes_the_keys_and_the_text() -> None:
    window = _window()
    pressed: list[int] = []
    window.input_controller.manager.press = lambda key, _mods=0: pressed.append(key)

    input_dispatch.on_key_press(window, KEY.F1, KEY.MOD_CTRL)
    assert window.command_palette_enabled is True
    for ch in "go/ 2":
        input_dispatch.on_text(window, ch)
    assert window.command_palette_query == "go 2"
    input_dispatch.on_key_press(window, KEY.DOWN, 0)
    assert window.command_palette_index == 1
    input_dispatch.on_key_press(window, KEY.F1, 0)
    assert window.command_palette_help_enabled is True
    input_dispatch.on_key_press(window, KEY.W, 0)
    assert pressed == []  # (the open palette keeps every key from the game)

    window.command_palette_prompt_active = True
    window.command_palette_prompt_command_id = "x"
    history = window._command_palette_prompt_history
    history.entries_by_command["x"] = ["old"]
    input_dispatch.on_key_press(window, KEY.UP, KEY.MOD_CTRL)
    assert (window.command_palette_prompt_text, history.browse_index) == ("old", 0)
    input_dispatch.on_text(window, "e/\n")
    assert (window.command_palette_prompt_text, history.browse_index) == ("olde/", None)  # (typing leaves the history)
    window.command_palette_prompt_kind = "pick"
    input_dispatch.on_text(window, "b")
    assert (window.command_palette_prompt_query, window.command_palette_prompt_text) == ("b", "olde/")
    window.command_palette_prompt_active = False

    input_dispatch.on_key_press(window, KEY.F1, KEY.MOD_CTRL)
    assert window.command_palette_enabled is False
    input_dispatch.on_key_press(window, KEY.W, 0)
    input_dispatch.on_text(window, "z")
    assert (pressed, window.command_palette_query) == ([KEY.W], "go 2")


def test_the_palette_answers_every_action_the_router_sends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import command_palette_controller as palette

    routed = {r.action_id for r in build_route_table() if r.action_id.startswith("capture.command_palette.")}
    ran: list[tuple[str, Any]] = []
    for name in ("cancel_or_close", "navigate", "history_navigate", "activate", "toggle", "toggle_help"):
        monkeypatch.setattr(palette, f"handle_command_palette_{name}",
                            lambda _w, *a, _n=name, **k: ran.append((_n, k.get("repeat", a[-1] if a else None))) or True)
    handler, snapshot = CommandPaletteInput(as_any(object())), as_any(object())
    assert [a for a in sorted(routed) if not handler.handle_action(a, snapshot)] == []
    assert sorted(ran, key=repr) == sorted(
        [("activate", False), ("activate", True), ("cancel_or_close", None), ("history_navigate", -1),
         ("history_navigate", 1), ("navigate", -1), ("navigate", 1), ("toggle", None), ("toggle_help", None)], key=repr)
    assert handler.handle_action("capture.command_palette.unknown", snapshot) is False


@pytest.mark.parametrize("modal,field", [
    ("confirm_modal", "is_confirm_modal_open"), ("context_menu", "is_context_menu_open"),
    ("project_context_menu", "is_context_menu_open"),
])
def test_an_open_editor_modal_shows_in_the_routers_focus(modal: str, field: str) -> None:
    window = _window()
    panels = window.editor_controller.panels
    assert getattr(get_capture_focus_snapshot(window.input_controller, 0), field) is False
    getattr(panels, f"open_{modal}")()
    assert getattr(get_capture_focus_snapshot(window.input_controller, 0), field) is True
    getattr(panels, f"close_{modal}")()
    assert getattr(get_capture_focus_snapshot(window.input_controller, 0), field) is False


def test_the_mouse_moves_the_editors_hover_and_cursor_only_while_it_is_open(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.editor import editor_cursor_apply
    from engine.editor_runtime import hover_detection
    from engine.editor_runtime import input as editor_input

    window = _window()
    editor = window.editor_controller
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(editor_input, "handle_menu_bar_motion", lambda _e, *a: seen.append(("menu bar", *a)))
    monkeypatch.setattr(editor_input, "handle_context_menu_motion", lambda _e, *a: seen.append(("context menu", *a)))
    monkeypatch.setattr(hover_detection, "update_hover_state", lambda _e, *a: seen.append(("hover", *a)))
    monkeypatch.setattr(editor_cursor_apply, "apply_editor_cursor", lambda _w, kind: seen.append(("cursor", kind)))
    monkeypatch.setattr(editor, "get_cursor_hint_kind", lambda w, h: f"kind {w}x{h}", raising=False)

    input_dispatch.on_mouse_motion(window, 30, 40, 1, 1)
    assert (seen, editor.get_last_mouse_pos(), window._mouse_x) == ([], (0.0, 0.0), 30.0)
    editor.active = True
    input_dispatch.on_mouse_motion(window, 50, 60, 1, 1)
    assert seen == [("menu bar", 50, 60), ("context menu", 50, 60), ("hover", 50, 60, 1280, 720),
                    ("cursor", "kind 1280x720")]
    assert editor.get_last_mouse_pos() == (50, 60)

    def _broken(_w: int, _h: int) -> str:
        raise RuntimeError("no hint")

    monkeypatch.setattr(editor, "get_cursor_hint_kind", _broken, raising=False)
    input_dispatch.on_mouse_motion(window, 70, 80, 1, 1)  # (a failing cursor hint stays inside the editor)
    assert editor.get_last_mouse_pos() == (70, 80)
