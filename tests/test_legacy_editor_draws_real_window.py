"""Places that called arcade names the installed arcade lacks, in a real (hidden) window.

The key-binding panel: opening it made every frame raise (a five-part colour), almost any key pressed in it raised too
(``arcade.key`` has ``DELETE``, not ``Delete``), and so did the key of a new shortcut (``arcade.key`` has no
``symbol_string``). The hint beside the mouse: its text had no box behind it (``arcade`` has no ``draw_rectangle_filled``;
the error was swallowed). Placing an asset: every frame raised. And the settings screen named keys by number.
``test_engine_arcade_names_exist.py`` keeps such names out of the engine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from tests._game_window_live import dispose_game_window
from tests.test_legacy_editor_gate_real_window import _window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)"),
              pytest.mark.filterwarnings("ignore:.*draw_text is an extremely slow function.*")]  # (as main.py does)


@pytest.fixture()
def editor_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    # (Saving shortcuts writes keymap.json into the engine's own folder: never the real one from a test.)
    monkeypatch.setattr("engine.editor.editor_keybinds_controller.get_repo_root", lambda: tmp_path)
    # (Made at its size: a hidden window resized later keeps its small surface on Linux. The editor's side panels need more
    # than 640 pixels, and CI's desktops may be 1024 by 768. The first-launch tour would take Enter and Escape.)
    window = _window(tmp_path, monkeypatch, "editor", size=(900, 600), tour_completed=True)
    try:
        yield window
    finally:
        dispose_game_window(window)


def _press(window: Any, key: int, modifiers: int = 0) -> None:
    window.dispatch_event("on_key_press", key, modifiers)
    window.dispatch_event("on_key_release", key, modifiers)


def _frame(window: Any) -> bytes:
    window.on_update(1 / 60)
    window.switch_to()
    window.on_draw()
    return bytes(optional_arcade.arcade.get_image(0, 0, window.width, window.height).tobytes())


def test_the_key_binding_panel_draws_and_takes_every_key(editor_window: Any) -> None:
    from engine.editor.editor_commands_registry import run_command

    window, keys = editor_window, optional_arcade.arcade.key
    editor, panels = window.editor_controller, window.editor_controller.panels
    _press(window, keys.F4)
    assert editor.active
    before = _frame(window)
    assert run_command("editor.keybinds.open", window) and panels.is_keybinds_visible()
    assert _frame(window) != before, "the open panel drew nothing"

    codes = {value: name for name, value in vars(keys).items()
             if isinstance(value, int) and not name.startswith(("_", "MOD_"))}
    assert {keys.DELETE, keys.A, keys.F12, keys.UP} <= set(codes)
    for code, name in sorted(codes.items()):
        if not editor.active:  # (F4 closes the editor)
            _press(window, keys.F4)
        assert editor.active
        panels.open_keybinds()  # (Escape closes it, Enter starts recording a key: each key meets the open panel)
        try:
            _press(window, code)
            _frame(window)
        except Exception as exc:
            pytest.fail(f"{name} in the open panel: {type(exc).__name__}: {exc}")
        panels.close_keybinds()
        _frame(window)  # (a frame with it closed: the next opening starts afresh, on the search box)


def test_a_shortcut_rebound_and_saved_in_the_panel_works(editor_window: Any, tmp_path: Path) -> None:
    window, keys = editor_window, optional_arcade.arcade.key
    editor, action = window.editor_controller, ("global", "editor.asset_browser.toggle")
    ctrl_shift = keys.MOD_CTRL | keys.MOD_SHIFT
    _press(window, keys.F4)

    def shown() -> str:
        return next(row.shortcut_effective for row in editor.keybinds.visible_rows if row.action_id == action[1])

    editor.panels.open_keybinds()
    _frame(window)
    window.dispatch_event("on_text", action[1])  # (the search box has the keys first)
    _frame(window)
    assert [row.action_id for row in editor.keybinds.visible_rows] == [action[1]]
    _press(window, keys.TAB)  # to the list, then Enter to record
    _press(window, keys.ENTER)
    assert editor.keybinds.state.recording
    _frame(window)
    _press(window, keys.F8, ctrl_shift)
    _frame(window)
    assert not editor.keybinds.state.recording and shown() == "Ctrl+Shift+F8"
    _press(window, keys.S, keys.MOD_CTRL)  # "Ctrl+S: Apply & Save"
    assert not editor.panels.is_keybinds_visible()

    browser_open = editor.asset_browser_active
    _press(window, keys.F8, ctrl_shift)
    assert editor.asset_browser_active is not browser_open, "the new shortcut does nothing"
    editor.panels.open_keybinds()
    assert shown() == "Ctrl+Shift+F8"
    _press(window, keys.ESCAPE)
    assert not editor.panels.is_keybinds_visible() and editor.active

    assert (tmp_path / "keymap.json").is_file()
    editor._keymap_overrides = {}
    editor.load_keymap_overrides()  # (as the next start does)
    assert editor._keymap_overrides == {action: "Ctrl+Shift+F8"}


def test_a_damaged_keymap_is_shown_when_the_editor_opens(editor_window: Any, tmp_path: Path) -> None:
    """The file is read when the window is made, long before F4: a message shown then would be gone. And all of it has to be
    in its box: it was one line, cut off by the window's edge before it said what was wrong."""
    from pyglet.font import have_font

    from engine.ui_overlays.editor_feedback_overlay import EditorFeedbackOverlay
    window, f4 = editor_window, optional_arcade.arcade.key.F4
    editor, overlay = window.editor_controller, EditorFeedbackOverlay(window)
    (tmp_path / "keymap.json").write_text('{\n  "undo": "Ctrl+Z",\n  "redo": \n}', encoding="utf-8")
    editor.load_keymap_overrides()
    assert editor.feedback.pending() == ()
    _press(window, f4)
    (item,) = overlay.get_visible_draw_items()
    said = item.text.replace("\n", "")
    assert "not used" in said and "keymap.json" in said and "line 4" in said
    shown = _frame(window)
    lines = item.text.split("\n")
    assert len(lines) > 1 and item.right <= window.width and item.top - item.bottom >= 18 * len(lines)
    if have_font("Consolas"):  # (Windows: the font the box is measured for)
        widths = [optional_arcade.arcade.Text(line, 0, 0, font_size=12, font_name="Consolas").content_width for line in lines]
        assert max(widths) <= item.right - item.left
    editor.feedback.clear()
    assert _frame(window) != shown

    (tmp_path / "keymap.json").write_text("{}", encoding="utf-8")  # (mended: nothing to say)
    editor.load_keymap_overrides()
    _press(window, f4)
    _press(window, f4)
    assert editor.active and editor.feedback.pending() == ()


def test_the_hint_beside_the_mouse_has_its_box(editor_window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.editor import editor_cursor_hint_overlay as hint

    window, x, y = editor_window, 450, 300
    _press(window, optional_arcade.arcade.key.F4)
    window.dispatch_event("on_mouse_motion", x, y, 1, 0)
    monkeypatch.setattr(window.editor_controller, "get_cursor_hint_text", lambda _w, _h: "Cursor: Drag Entity")
    _frame(window)
    box = int(x + hint.HINT_OFFSET_X) + 2, window.height - int(y + hint.HINT_OFFSET_Y) - 2  # (its bottom left corner)
    red, green, blue = optional_arcade.arcade.get_image(0, 0, window.width, window.height).convert("RGB").getpixel(box)
    assert min(red, green, blue) >= 20 and max(red, green, blue) <= 40, (red, green, blue)  # (dark grey on black)


@pytest.mark.parametrize("picture", ["assets/ghost.png", "assets/not_there.png"])
def test_an_asset_being_placed_shows_under_the_mouse(editor_window: Any, tmp_path: Path, picture: str) -> None:
    """A half-transparent copy of the picture; a red square when it can't be loaded."""
    from PIL import Image

    window, editor = editor_window, editor_window.editor_controller
    Image.new("RGBA", (64, 64), (0, 255, 0, 255)).save(tmp_path / "assets/ghost.png")
    _press(window, optional_arcade.arcade.key.F4)
    window._mouse_x, window._mouse_y = 450, 300
    before = _frame(window)
    editor.asset_place_active, editor.asset_place_path = True, picture  # (as picking it in the asset browser does)
    after = _frame(window)
    drawn = [after[i:i + 3] for i in range(0, len(after), 4) if after[i:i + 3] != before[i:i + 3]]
    if picture.endswith("ghost.png"):
        # (dark: the room is unlit; on a small desktop a side panel can cover an edge of it)
        assert 64 * 32 <= len(drawn) <= 64 * 64 and all(green > red for red, green, _blue in drawn)
    else:
        assert 0 < len(drawn) < 32 * 32 and all(red > green for red, green, _blue in drawn)  # (an outline)


def test_the_settings_screen_names_its_keys(editor_window: Any) -> None:
    lines = editor_window.settings_overlay.get_lines()
    assert any(line.endswith("move_up: W") for line in lines), lines
