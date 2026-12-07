"""C2: a player's window settings in a game (engine.window_settings, kept with the H9.1 per-player settings): windowed,
fullscreen or borderless, a window size made to fit the screen's work area, and a Text Size row for ``text_scale``.
Mesh Studio and the editor never apply them. Older settings files load, and save again, unchanged."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import window_settings as ws
from engine.runtime_settings import RuntimeSettings
from tests._typing import as_any

# The owner's screen at 125%, as each DPI mode sees it: the work area (no taskbar) and a normal window's frame.
UNAWARE_125 = ((2048, 1104), (16, 39))
NATIVE_125 = ((2560, 1380), (20, 49))


class _Window:
    """Just enough of a game window (pyglet's set_fullscreen, set_size, style), recording what was asked of it."""

    def __init__(self, *, fullscreen: bool = False, style: str | None = None, launch_mode: str | None = None) -> None:
        self.width, self.height, self.fullscreen, self.style = 1280, 720, fullscreen, style
        self.engine_config = SimpleNamespace(_mesh_launch_mode=launch_mode)
        self.calls: list[tuple[Any, ...]] = []

    def set_fullscreen(self, fullscreen: bool = True) -> None:
        self.calls.append(("fullscreen", fullscreen))
        self.fullscreen = fullscreen

    def set_size(self, width: int, height: int) -> None:
        self.calls.append(("size", width, height))
        self.width, self.height = width, height


@pytest.fixture
def screen_125(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws, "work_area_and_frame", lambda: UNAWARE_125)
    monkeypatch.setattr(ws, "screen_size", lambda: (2048, 1152))


@pytest.fixture
def own_settings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """This test's own player settings (the session's file is every later test window's)."""
    path = tmp_path / "user_settings.json"
    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(path))
    return path


# ------------------------------------------------------------------------------------------------ the settings shape
@pytest.mark.fast
def test_older_settings_load_and_save_again_unchanged() -> None:
    older = {"music_volume": 0.3, "sfx_volume": 0.7, "ambience_volume": 1.0, "fog_enabled": True, "text_scale": 1.25,
             "reduced_flicker": True}
    loaded = RuntimeSettings.from_payload(older)
    assert (loaded.window_mode, loaded.window_size) == ("", None), "the game's own window, as before"
    assert loaded.to_payload() == older, "nothing new is written until the player chooses"


@pytest.mark.fast
def test_window_choices_are_kept_and_nonsense_falls_back() -> None:
    chosen = RuntimeSettings(window_mode="borderless", window_size=(1600, 900))
    payload = chosen.to_payload()
    assert (payload["window_mode"], payload["window_size"]) == ("borderless", [1600, 900])
    again = RuntimeSettings.from_payload(json.loads(json.dumps(payload)))
    assert (again.window_mode, again.window_size) == ("borderless", (1600, 900))

    base = RuntimeSettings(window_mode="fullscreen", window_size=(1280, 720))
    for bad in ({"window_mode": "huge"}, {"window_mode": 3}, {"window_size": [100, 100]},
                {"window_size": [1920.5, 1080]}, {"window_size": [True, 900]}, {"window_size": "1920x1080"}):
        loaded = RuntimeSettings.from_payload(bad, base=base)
        assert (loaded.window_mode, loaded.window_size) == ("fullscreen", (1280, 720)), bad
    assert RuntimeSettings.from_payload({"window_size": None}, base=base).window_size is None  # (back to the game's)


@pytest.mark.integration
def test_window_choices_persist_per_player(own_settings_file: Path) -> None:
    from engine.runtime_settings_storage import load_runtime_settings, save_runtime_settings

    assert save_runtime_settings(None, RuntimeSettings(window_mode="windowed", window_size=(1600, 900), text_scale=1.5))
    loaded = load_runtime_settings(None)
    assert (loaded.window_mode, loaded.window_size, loaded.text_scale) == ("windowed", (1600, 900), 1.5)


# ------------------------------------------------------------------------------------------------ sizes and the screen
@pytest.mark.fast
def test_sizes_offered_fit_the_work_area_with_the_frame() -> None:
    """At 125% a DPI-unaware game sees 2048 x 1104 of work area: 1920 x 1080 and its title bar don't fit, 1600 x 900
    does. With native pixels it sees the screen's own 2560 x 1380, and 1920 x 1080 fits."""
    assert ws.size_choices(*UNAWARE_125) == [(1280, 720), (1600, 900)]
    assert ws.size_choices(*NATIVE_125) == [(1280, 720), (1600, 900), (1920, 1080)]
    assert ws.clamp_size((1920, 1080), *UNAWARE_125) == (1893, 1065)  # (shape kept: 1065 + 39 = 1104)
    assert ws.clamp_size((1600, 900), *UNAWARE_125) == (1600, 900)
    assert ws.clamp_size((3840, 2160), (800, 500), (16, 39)) == (784, 441)
    assert ws.clamp_size((1920, 1080), (300, 200), (16, 39)) == ws.MIN_SIZE


@pytest.mark.fast
@pytest.mark.parametrize(("chosen", "expected"), [
    ({}, (1280, 720, False, None)),
    ({"window_mode": "fullscreen"}, (1280, 720, True, None)),
    ({"window_mode": "borderless"}, (2048, 1152, False, "borderless")),
    ({"window_size": [1600, 900]}, (1600, 900, False, None)),
    ({"window_size": [1920, 1080]}, (1893, 1065, False, None)),
    ({"window_mode": "windowed", "window_size": [1600, 900]}, (1600, 900, False, None)),
])
def test_the_game_window_starts_as_the_player_chose(monkeypatch: pytest.MonkeyPatch, screen_125: None,
                                                     chosen: dict[str, Any], expected: tuple[Any, ...]) -> None:
    import engine.runtime_settings_storage as storage

    monkeypatch.setattr(storage, "load_runtime_settings", lambda _path, *, base: RuntimeSettings.from_payload(chosen))
    assert ws.startup_window(1280, 720, False) == expected


@pytest.mark.fast
def test_windowed_beats_the_games_fullscreen_and_no_choice_keeps_it(monkeypatch: pytest.MonkeyPatch,
                                                                    screen_125: None) -> None:
    import engine.runtime_settings_storage as storage

    for chosen, expected in (({}, True), ({"window_mode": "windowed"}, False)):
        monkeypatch.setattr(storage, "load_runtime_settings",
                            lambda _path, *, base, chosen=chosen: RuntimeSettings.from_payload(chosen))
        assert ws.startup_window(1920, 1080, True)[2] is expected


# ------------------------------------------------------------------------------------------------ live
@pytest.mark.fast
def test_live_changes_between_windowed_and_fullscreen_and_the_size(screen_125: None) -> None:
    window = _Window()
    ws.apply_window_settings(window, RuntimeSettings(window_mode="fullscreen"))
    assert window.calls == [("fullscreen", True)]
    ws.apply_window_settings(window, RuntimeSettings(window_mode="windowed", window_size=(1920, 1080)))
    assert window.calls[1:] == [("fullscreen", False), ("size", 1893, 1065)]
    window.width, window.height = 1500, 800  # (the player drags the window bigger, then changes a volume)
    ws.apply_window_settings(window, RuntimeSettings(window_mode="windowed", window_size=(1920, 1080), sfx_volume=0.5))
    assert len(window.calls) == 3, "the window chosen has not changed: the player's own size is kept"
    ws.apply_window_settings(window, RuntimeSettings())  # (no choice: the window is left as it is)
    assert len(window.calls) == 3


@pytest.mark.fast
def test_borderless_waits_for_the_next_start(screen_125: None) -> None:
    window = _Window()
    ws.apply_window_settings(window, RuntimeSettings(window_mode="borderless", window_size=(1600, 900)))
    borderless = _Window(style="borderless")
    ws.apply_window_settings(borderless, RuntimeSettings(window_mode="fullscreen", window_size=(1600, 900)))
    assert window.calls == [] and borderless.calls == []
    assert ws.restart_needed(window, "borderless") and ws.restart_needed(borderless, "windowed")
    assert not ws.restart_needed(window, "fullscreen") and not ws.restart_needed(borderless, "borderless")


@pytest.mark.fast
def test_studio_and_the_editor_keep_their_window(screen_125: None) -> None:
    editor = _Window(launch_mode="editor")
    studio = _Window()
    studio.studio = object()  # type: ignore[attr-defined]  # (a Studio play-test: the game runs inside Studio)
    for window in (editor, studio):
        RuntimeSettings(window_mode="fullscreen", window_size=(1600, 900)).apply(window)
        assert window.calls == []
    assert not ws.is_game_window(editor) and not ws.is_game_window(studio) and ws.is_game_window(_Window())


# ------------------------------------------------------------------------------------------------ the menus
def _pause_menu(window: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from engine import arcade_fallback
    from engine.ui_overlays.pause_menu import PauseMenu

    monkeypatch.setattr(optional_arcade, "arcade", arcade_fallback)
    window.paused, window.audio = True, None
    window.save_manager = SimpleNamespace(list_saves=lambda: [])
    menu = PauseMenu(as_any(window))
    menu._save_runtime_settings = lambda: None  # type: ignore[method-assign]
    menu.visible, menu.state = True, "settings"
    return menu


def _row(menu: Any, key: str) -> int:
    return [row[0] for row in menu._SETTINGS_ROWS].index(key)


def _label(menu: Any, key: str) -> str:
    widget = menu._settings_widgets[key]
    menu._invalidate_layout()
    menu.layout_current_state()
    return str(widget.text)


@pytest.mark.fast
def test_the_pause_menu_window_rows_change_the_window(monkeypatch: pytest.MonkeyPatch, screen_125: None) -> None:
    window = _Window()
    menu = _pause_menu(window, monkeypatch)
    right, left = optional_arcade.arcade.key.RIGHT, optional_arcade.arcade.key.LEFT
    assert _label(menu, "window_mode") == "Window: Windowed"

    menu._settings_index = _row(menu, "window_mode")
    assert menu.on_key_press(right, 0) is True
    assert window.runtime_settings.window_mode == "fullscreen" and window.calls == [("fullscreen", True)]
    assert menu.on_key_press(right, 0) is True
    assert _label(menu, "window_mode") == "Window: Borderless (next start)"
    assert window.calls == [("fullscreen", True)], "borderless waits for the next start"
    assert menu.on_key_press(left, 0) is True and menu.on_key_press(left, 0) is True
    assert window.runtime_settings.window_mode == "windowed" and window.calls[-1] == ("fullscreen", False)

    menu._settings_index = _row(menu, "window_size")
    assert _label(menu, "window_size") == "Window Size: Game Default"
    assert menu.on_key_press(right, 0) is True
    assert window.runtime_settings.window_size == (1280, 720)
    assert menu.on_key_press(right, 0) is True
    assert window.calls[-1] == ("size", 1600, 900) and _label(menu, "window_size") == "Window Size: 1600 x 900"
    assert menu.on_key_press(right, 0) is True  # (1920 x 1080 doesn't fit this screen: back to the game's own)
    assert window.runtime_settings.window_size is None


@pytest.mark.fast
def test_the_text_size_row_sets_the_text_scale(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.text_draw import get_text_scale, set_text_scale

    window = _Window()
    menu = _pause_menu(window, monkeypatch)
    menu._settings_index = _row(menu, "text_scale")
    try:
        assert _label(menu, "text_scale") == "Text Size: 100%"
        assert menu.on_key_press(optional_arcade.arcade.key.RIGHT, 0) is True
        assert window.runtime_settings.text_scale == 1.25 and get_text_scale() == 1.25
        target = next(t for t in menu.layout_current_state().hit_targets if t.action_id == "pause.settings.text_scale")
        assert menu.on_mouse_press(target.rect.center_x, target.rect.center_y,
                                   optional_arcade.arcade.MOUSE_BUTTON_LEFT, 0) is True
        assert window.runtime_settings.text_scale == 1.5 and _label(menu, "text_scale") == "Text Size: 150%"
    finally:
        set_text_scale(1.0)


@pytest.mark.fast
def test_studio_play_tests_show_no_window_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays._settings_data import SETTINGS_ROWS, settings_rows

    menu = _pause_menu(_Window(launch_mode="editor"), monkeypatch)
    keys = [row[0] for row in menu._SETTINGS_ROWS]
    assert "window_mode" not in keys and "window_size" not in keys and "text_scale" in keys
    assert settings_rows(_Window()) == SETTINGS_ROWS


@pytest.mark.fast
def test_the_main_menu_cycles_the_same_rows(monkeypatch: pytest.MonkeyPatch, screen_125: None) -> None:
    from engine.ui_overlays._settings_data import settings_rows
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    window = _Window()
    overlay = MainMenuOverlay.__new__(MainMenuOverlay)
    overlay.window = window
    overlay._settings_index = [row[0] for row in settings_rows(window)].index("window_mode")
    monkeypatch.setattr(overlay, "_save_runtime_settings", lambda: None, raising=False)
    assert overlay._settings_value_text("window_mode", "choice") == "Windowed"
    assert overlay._confirm_setting() is True and window.calls == [("fullscreen", True)]
    assert overlay._adjust_setting(-0.05) is True and window.calls[-1] == ("fullscreen", False)
    assert overlay._settings_value_text("window_mode", "choice") == "Windowed"


@pytest.mark.fast
@pytest.mark.parametrize("size", [(640, 480), (800, 600)])
def test_rows_that_dont_all_fit_follow_the_selection(monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]) -> None:
    """A small window shows a run of the settings around the chosen one: every row can be reached, Back included."""
    from engine.ui_overlays.main_menu_overlay import compute_menu_panel_layout

    window = _Window()
    window.width, window.height = size
    menu = _pause_menu(window, monkeypatch)
    last = len(menu._SETTINGS_ROWS) - 1
    for index in range(last + 1):
        menu._settings_index = index
        menu._invalidate_layout()
        shown = [t.action_id for t in menu.layout_current_state().hit_targets]
        assert f"pause.settings.{menu._SETTINGS_ROWS[index][0]}" in shown, (size, index)
    menu._settings_index = 0
    for _ in range(last):
        menu.on_mouse_scroll(10.0, 10.0, 0.0, -1.0)
    assert menu._settings_index == last, "the wheel walks down to Back"

    for selected in range(last + 1):
        layout = compute_menu_panel_layout(*size, last + 1, selected)
        assert layout.first <= selected < layout.first + len(layout.cards) and layout.selected_card is not None


# ------------------------------------------------------------------------------------------------ GameWindow
class _BaseWindow:
    """Stands in for arcade.Window under GameWindow (headless), keeping what it was made with."""

    made: list[dict[str, Any]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.width, self.height = int(kwargs["width"]), int(kwargs["height"])
        _BaseWindow.made.append(dict(kwargs))
        from unittest.mock import MagicMock

        self._ctx = MagicMock()

    def set_location(self, x: int, y: int) -> None:
        _BaseWindow.made[-1]["location"] = (x, y)


@pytest.fixture
def headless_game_window(monkeypatch: pytest.MonkeyPatch):
    from unittest.mock import patch

    import engine.game
    from engine import arcade_fallback

    original_bases = engine.game.GameWindow.__bases__
    engine.game.GameWindow.__bases__ = (_BaseWindow,)
    monkeypatch.setattr(optional_arcade, "arcade", arcade_fallback)
    _BaseWindow.made = []
    try:
        with patch("engine.camera_controller.ArcadeCamera"):
            yield _BaseWindow.made
    finally:
        engine.game.GameWindow.__bases__ = original_bases


@pytest.mark.integration
@pytest.mark.parametrize("launch_mode", [None, "play", "editor"])
def test_only_a_games_window_is_made_as_the_player_chose(headless_game_window: list[dict[str, Any]],
                                                         own_settings_file: Path, screen_125: None,
                                                         launch_mode: str | None) -> None:
    from engine.config import EngineConfig
    from engine.game import GameWindow

    own_settings_file.write_text(json.dumps({"version": 1, "window_mode": "borderless"}), encoding="utf-8")
    config = EngineConfig(width=1280, height=720, title="t", vsync=False, start_scene="", world_file=None,
                          main_menu_scene=None, master_volume=0.0)
    if launch_mode:
        setattr(config, "_mesh_launch_mode", launch_mode)
    GameWindow(width=1280, height=720, title="t", vsync=False, config=config)
    made = headless_game_window[0]
    if launch_mode == "editor":  # (Mesh Studio or the editor: the project's window, whatever the player chose)
        assert (made["width"], made["height"], made["fullscreen"]) == (1280, 720, False)
        assert "style" not in made and "location" not in made
    else:
        assert (made["width"], made["height"], made["style"], made["location"]) == (2048, 1152, "borderless", (0, 0))
