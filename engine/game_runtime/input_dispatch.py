from __future__ import annotations

from typing import TYPE_CHECKING

import engine.optional_arcade as optional_arcade
from engine.window_pause import set_paused

if TYPE_CHECKING:
    from engine.game import GameWindow


def _normalized_function_modifiers(modifiers: int) -> int:
    key_ns = getattr(optional_arcade.arcade, "key", None)
    ignored = 0
    for name in ("MOD_CAPSLOCK", "MOD_NUMLOCK", "MOD_SCROLLLOCK"):
        ignored |= int(getattr(key_ns, name, 0) or 0)
    return int(modifiers or 0) & ~ignored


def _is_plain_function_key(key: int, modifiers: int, expected_key: int | None) -> bool:
    return expected_key is not None and key == expected_key and _normalized_function_modifiers(modifiers) == 0


def _is_shift_function_key(key: int, modifiers: int, expected_key: int | None) -> bool:
    key_ns = getattr(optional_arcade.arcade, "key", None)
    shift = int(getattr(key_ns, "MOD_SHIFT", 0) or 0)
    return bool(
        expected_key is not None
        and shift
        and key == expected_key
        and _normalized_function_modifiers(modifiers) == shift
    )


def _debug_keys_on(window: "GameWindow") -> bool:
    """F3's state-changing keys (debug battles, breeding, the Ctrl+Shift+F9 batching toggle) need debug mode and a
    developer launch (S1 D4). In a game as players run it F3 shows only the read-only debug HUD, and these keys do what they do
    without debug mode; the same holds when an export's config.json sets debug_mode."""
    from engine.action_runtime.registry import dev_tools_allowed  # noqa: PLC0415  # registry imports UI modules

    return bool(getattr(window.engine_config, "debug_mode", False)) and dev_tools_allowed(window)


def _developer_tool_open(window: "GameWindow") -> bool:
    """The console, the debug palette or capture mode is open: Esc closes it (capture_key_router) before it pauses."""
    console = window.console_controller
    return bool(getattr(console, "active", False) is True or window.command_palette_enabled is True
                or window.capture_state.enabled is True)


def on_key_press(window: "GameWindow", key: int, modifiers: int) -> None:  # noqa: ARG001
    editor = window.editor_controller
    editor_active = editor is not None and getattr(editor, "active", False)
    arcade_key = getattr(optional_arcade.arcade, "key", None)

    if _is_plain_function_key(key, modifiers, getattr(arcade_key, "F4", None)):
        toggle = getattr(editor, "toggle", None) if editor is not None else None
        if callable(toggle):
            toggle()
        return

    if editor_active and _is_shift_function_key(key, modifiers, getattr(arcade_key, "F5", None)):
        toggle_creator = getattr(editor, "toggle_creator_mode", None)
        if callable(toggle_creator):
            toggle_creator()
        return

    # Console toggle should work even when menus/UI are capturing input.
    if key in (optional_arcade.arcade.key.GRAVE, optional_arcade.arcade.key.INSERT):
        console = window.console_controller
        toggle = getattr(console, "toggle", None) if console is not None else None
        if callable(toggle):
            toggle()
        return

    # When the console is active, it should have first chance at Enter/Backspace/etc
    # even if UI overlays are visible (so commands can be submitted reliably).
    console = window.console_controller
    active = getattr(console, "active", False) if console is not None else False
    if isinstance(active, bool) and active:
        process_key = getattr(console, "process_key", None)
        if callable(process_key) and process_key(int(key), int(modifiers)):
            return

    # Block all input while an editor build is in progress.
    if editor is not None and getattr(getattr(editor, "build_session", None), "is_running", False):
        return

    session = getattr(editor, "play_session", None) if editor is not None else None
    if key == optional_arcade.arcade.key.ESCAPE and session is not None and getattr(session, "is_playing", False):
        stopper = getattr(editor, "stop_playing", None)
        if callable(stopper):
            stopper()
        return

    # First-launch tour: intercept Enter (advance) and Esc (skip) when the tour is active.
    # Guard with editor.active so keys are not swallowed during main-menu / project-browser.
    tour = getattr(editor, "tour", None) if editor_active else None
    # A focused Creator field owns Enter/Esc (Esc unfocuses it). Creator Mode can open over a
    # still-active tour, which would otherwise swallow these keys while the user types.
    creator = getattr(editor, "creator_mode", None) if editor_active else None
    typing_in_creator = bool(getattr(creator, "text_field_focused", False))
    # So does a file being renamed in the Project panel (F2): they end the rename (#672).
    explorer = getattr(editor, "project_explorer", None) if editor_active else None
    renaming = getattr(explorer, "inline_rename_active", False) is True
    if tour is not None and getattr(tour, "is_active", False) and not typing_in_creator and not renaming:
        if key in (optional_arcade.arcade.key.RETURN, optional_arcade.arcade.key.ENTER,
                   optional_arcade.arcade.key.NUM_ENTER):
            advance = getattr(tour, "advance", None)
            if callable(advance):
                advance()
            return
        elif key == optional_arcade.arcade.key.ESCAPE:
            skip = getattr(tour, "skip", None)
            if callable(skip):
                skip()
            return

    # Find-everything: Ctrl+K (tracked-key modifier) or F1 (function-key, no MOD_CTRL dependency)
    if editor_active:
        _build = getattr(editor, "build_session", None)
        _play = getattr(editor, "play_session", None)
        if not getattr(_build, "is_running", False) and not getattr(_play, "is_playing", False):
            _toggle_fe = getattr(editor, "toggle_find_everything", None)
            if callable(_toggle_fe):
                _input_ctrl = window.input_controller
                _keys_down: set[int] = getattr(_input_ctrl, "get_keys_down", set)() if _input_ctrl is not None else set()
                _is_ctrl_k = key == optional_arcade.arcade.key.K and optional_arcade.arcade.key.LCTRL in _keys_down
                _is_f1 = key == optional_arcade.arcade.key.F1
                if _is_ctrl_k or _is_f1:
                    _toggle_fe()
                    return

    if key == optional_arcade.arcade.key.F6:
        if editor_active:
            play_from_here = getattr(editor, "play_from_here", None)
            if callable(play_from_here):
                play_from_here()
            return

    # When the editor is active, give it first chance at general key input.
    _editor_handle = getattr(editor, "handle_input", None) if editor_active else None
    if callable(_editor_handle):
        if _editor_handle(key, modifiers):
            return
    if editor_active:
        if key == optional_arcade.arcade.key.ESCAPE:
            return

    # UI has priority outside editor mode.
    if not editor_active and window.ui_controller.on_key_press(key, modifiers):
        return

    if (
        not editor_active
        and key == optional_arcade.arcade.key.M
        and (modifiers & optional_arcade.arcade.key.MOD_CTRL)
    ):
        opener = window.open_monster_party_view
        if callable(opener):
            opener()
        return

    if key == optional_arcade.arcade.key.ESCAPE and not _developer_tool_open(window):
        # Esc pauses: Resume / Settings / Save Game / Load Game / Quit. (While the menu
        # is open the UI handles Esc above, which backs out and resumes.) An open console, debug palette or capture
        # mode gets its Esc first: the router closes it below, and the next Esc pauses.
        menu = window.pause_menu
        if menu is not None and window.game_over:  # (only its settings: there is no game to resume or save)
            menu.open_settings()
            return
        if menu is not None:
            set_paused(window, menu.toggle(), "Esc pause menu toggle")
            return
        overlay = window.settings_overlay
        toggle = getattr(overlay, "toggle", None) if overlay is not None else None
        if callable(toggle):
            toggle()
            return

    if _is_plain_function_key(key, modifiers, getattr(arcade_key, "F12", None)):  # (Ctrl+F12: selection lock)
        if _debug_keys_on(window):
            starter = window.start_debug_monster_battle
            if callable(starter):
                starter()
        return

    if _is_plain_function_key(key, modifiers, getattr(arcade_key, "F7", None)):  # (Ctrl+F7: quickload last save)
        if _debug_keys_on(window):
            starter = window.start_debug_trainer_monster_battle
            if callable(starter):
                starter()
            return

    if key == optional_arcade.arcade.key.F8:
        if _debug_keys_on(window):
            starter = window.start_debug_companion_monster_battle
            if callable(starter):
                starter()
            return

    window.input_controller.on_key_press(key, modifiers)

    if window.game_over:
        return

    # Plain F3 toggles the debug HUD: read-only, so players keep it (S1 D4); what changes state checks _debug_keys_on.
    # Shift+F3 (debug mode) and Ctrl+F3 (palette mode) are the router's.
    if _is_plain_function_key(key, modifiers, getattr(arcade_key, "F3", None)):
        window.engine_config.debug_mode = not window.engine_config.debug_mode


def on_key_release(window: "GameWindow", key: int, modifiers: int) -> None:  # noqa: ARG001
    window.input_controller.on_key_release(key, modifiers)


def on_mouse_motion(window: "GameWindow", x: float, y: float, dx: float, dy: float) -> None:
    window.input_controller.on_mouse_motion(x, y, dx, dy)


def on_mouse_drag(
    window: "GameWindow",
    x: float,
    y: float,
    dx: float,
    dy: float,
    buttons: int,
    modifiers: int,
) -> None:
    window.input_controller.on_mouse_drag(x, y, dx, dy, buttons, modifiers)


def on_mouse_release(window: "GameWindow", x: float, y: float, button: int, modifiers: int) -> None:
    window.input_controller.on_mouse_release(x, y, button, modifiers)


def on_mouse_press(window: "GameWindow", x: float, y: float, button: int, modifiers: int) -> None:
    _editor = window.editor_controller
    if _editor is not None and getattr(getattr(_editor, "build_session", None), "is_running", False):
        return
    window.input_controller.on_mouse_press(x, y, button, modifiers)


def on_mouse_scroll(window: "GameWindow", x: float, y: float, scroll_x: float, scroll_y: float) -> None:
    handler = getattr(window.input_controller, "on_mouse_scroll", None)
    if callable(handler):
        handler(x, y, scroll_x, scroll_y)


def on_text(window: "GameWindow", text: str) -> None:
    window.input_controller.on_text(text)
