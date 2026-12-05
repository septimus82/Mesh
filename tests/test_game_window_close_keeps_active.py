"""Closing one GameWindow never takes the active window away from another (Milestone 13).

Arcade forgets the active window whenever any window closes, and pyglet closes a window when it is garbage-
collected: a leftover window collected at an unpredictable moment left the window in use without a context
("No window is active"), the intermittent failure of the viewport and editor-launch tests. The windows here are
real but hidden (tests/conftest.py).
"""

from __future__ import annotations

import pytest

import engine.optional_arcade as optional_arcade
from engine.config import EngineConfig
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


def _window():
    from engine.game import GameWindow

    cfg = EngineConfig(width=320, height=200, title="close contract", vsync=False, start_scene="", world_file=None,
                       main_menu_scene=None)
    return GameWindow(width=320, height=200, title=cfg.title, vsync=False, config=cfg)


def test_closing_a_window_that_isnt_active_keeps_the_active_one() -> None:
    first = _window()
    second = _window()  # the active window now
    try:
        first.close()
        assert optional_arcade.arcade.get_window() is second
    finally:
        dispose_game_window(second)


def test_closing_a_closed_window_again_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """pyglet closes a window again when it is garbage-collected, at any moment. That second close handed arcade's
    active window to whatever ``arcade.get_window()`` returned: inside a test that patches it (a mock window), the
    mock became the active window for every test after it (found in F7, #422)."""
    first = _window()
    first.close()
    second = _window()  # the active window now
    try:
        monkeypatch.setattr(optional_arcade.arcade, "get_window", lambda: "a stand-in window")
        first.close()  # (as pyglet's __del__ does)
        monkeypatch.undo()
        assert optional_arcade.arcade.get_window() is second
    finally:
        dispose_game_window(second)


def test_first_close_inside_a_patched_get_window_keeps_the_active_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """A leftover window collected (so closed for the first time) while a test patches ``get_window`` to a stand-in
    made the stand-in arcade's window: a SpriteList in a later test then failed on ``get_window().ctx``."""
    first = _window()
    second = _window()  # the active window now
    try:
        monkeypatch.setattr(optional_arcade.arcade, "get_window", lambda: object())
        first.close()  # (as pyglet's __del__ does for a window never closed)
        monkeypatch.undo()
        assert optional_arcade.arcade.get_window() is second
    finally:
        dispose_game_window(second)


def _no_active_window() -> bool:
    try:
        optional_arcade.arcade.get_window()
    except RuntimeError:
        return True
    return False


def test_closing_the_only_window_leaves_none_active() -> None:
    """Nothing to keep: no stand-in, no closed window brought back."""
    only = _window()
    try:
        only.close()
        assert _no_active_window()
    finally:
        dispose_game_window(only)


def test_closing_the_active_window_inside_a_patched_get_window_leaves_none(monkeypatch: pytest.MonkeyPatch) -> None:
    other = _window()
    active = _window()
    try:
        monkeypatch.setattr(optional_arcade.arcade, "get_window", lambda: object())
        active.close()
        monkeypatch.undo()
        assert _no_active_window()  # (the window being closed was the active one: arcade's own rule)
    finally:
        other.close()
        dispose_game_window(active)


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (1, 2, 0), (0, 2, 1)])
def test_closing_several_windows_in_any_order_keeps_only_a_live_active_one(order: tuple[int, int, int]) -> None:
    windows = [_window(), _window(), _window()]  # the last one made is the active one
    active = windows[2]
    try:
        for index in order:
            windows[index].close()
            if active is not None and windows[index] is active:
                active = None
            if active is None:
                assert _no_active_window(), (order, index)
            else:
                assert optional_arcade.arcade.get_window() is active, (order, index)
    finally:
        for window in windows:
            window.close()  # (a closed window again: nothing)
        assert _no_active_window()
