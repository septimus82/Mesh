"""What a player set in the pause menu counts at the next start, whatever the file of the settings window games once had
says: that file only gives its keys, and the menu can put the game's own back. Real hidden windows, one per start, on the
two files. GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,  # (real hidden windows: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

START = "packs/core_regions/scenes/start.json"
MENU = {"version": 1, "music_volume": 0.8, "sfx_volume": 0.6}
ROW = "Back to the game's own keys"


@pytest.fixture(name="start")
def _start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """``start()``: the game started on the files as they are; every window is closed at the end."""
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="starter")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "menu.json"))
    monkeypatch.setenv("MESH_SETTINGS_PATH", str(tmp_path / "old.json"))
    windows: list[Any] = []

    def start() -> Any:
        while windows:
            dispose_game_window(windows.pop())
        config = load_config(str(root / "config.json"))
        config.tour_completed = True
        window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
        windows.append(window)
        window.load_scene(START)
        if window.main_menu_overlay is not None and window.main_menu_overlay.visible:
            window.main_menu_overlay.close()
        return window

    yield start
    while windows:
        dispose_game_window(windows.pop())


def _keys(window: Any, action: str = "interact") -> list[int]:
    keys: list[int] = window.input_controller.manager.get_bindings().get(action, [])
    return keys


def _settings_page(window: Any, page: str = "controls") -> Any:
    """Esc, Settings, and there Controls (where the row for saved keys is): the page as drawn."""
    menu = window.pause_menu
    if not menu.visible:
        window.on_key_press(optional_arcade.arcade.key.ESCAPE, 0)
    menu.state = "main"
    menu._activate_action("pause.main.settings")
    if page == "controls":
        menu._activate_action("pause.settings.controls")
    window.on_draw()
    return menu


def _labels(menu: Any) -> list[str]:
    return [label for _key, label, _kind in (menu._controls if menu.state == "controls" else menu._SETTINGS_ROWS)]


@pytest.mark.parametrize("old", [None, {"keybinds": {}, "music_volume": 0.2, "sfx_volume": 0.1}])
def test_the_pause_menus_volumes_are_the_ones_heard_after_a_start(start: Any, tmp_path: Path, old: dict[str, Any] | None) -> None:
    (tmp_path / "menu.json").write_text(json.dumps(MENU), encoding="utf-8")
    if old is not None:
        (tmp_path / "old.json").write_text(json.dumps(old), encoding="utf-8")
    window = start()
    assert (window.audio.music_volume, window.audio.sfx_volume) == (0.8, 0.6), "heard"
    menu = _settings_page(window, "settings")
    assert [round(menu._settings_widgets[key].value, 3) for key in ("music_volume", "sfx_volume")] == [0.8, 0.6], "shown"
    assert _labels(menu)[-2:] == ["Controls", "Back"]
    assert ROW not in _labels(_settings_page(window)), "no saved keys: nothing to put back"
    if old is not None:
        assert json.loads((tmp_path / "old.json").read_text(encoding="utf-8")) == old, "the old file is left alone"


def test_saved_keys_count_until_the_player_puts_the_games_own_back(start: Any, tmp_path: Path) -> None:
    key = optional_arcade.arcade.key
    fresh = start()
    own, own_next = _keys(fresh), _keys(fresh, "interact_next")
    assert key.E in own and own_next == [key.R]
    old = {"keybinds": {"interact": key.R, "move_up": key.I}, "music_volume": 0.2, "sfx_volume": 0.1, "more": [1]}
    (tmp_path / "old.json").write_text(json.dumps(old), encoding="utf-8")
    window = start()
    assert _keys(window) == [key.R] and _keys(window, "interact_next") == [] and _keys(window, "move_up") == [key.I]
    menu = _settings_page(window)
    assert _labels(menu)[-2:] == [ROW, "Back"]
    window.on_key_press(key.UP, 0)
    window.on_key_press(key.UP, 0)
    window.on_key_press(key.ENTER, 0)
    window.on_draw()
    assert _keys(window) == own and _keys(window, "interact_next") == own_next and key.W in _keys(window, "move_up"), "at once"
    assert ROW not in _labels(menu) and menu.visible and menu.state == "controls", "nothing left to put back"
    assert json.loads((tmp_path / "old.json").read_text(encoding="utf-8")) == {**old, "keybinds": {}}
    again = start()
    assert _keys(again) == own and ROW not in _labels(_settings_page(again)), "and at the next start"


def test_a_saved_key_that_is_the_games_own_needs_no_row(start: Any, tmp_path: Path) -> None:
    from engine.settings import SavedKeys, SettingsV1

    manager = start().input_controller.manager
    action, keys = next((a, k) for a, k in sorted(manager.get_bindings().items()) if len(k) == 1)
    assert not SavedKeys(manager, None, SettingsV1(keybinds={action: keys[0]})).differ()


def test_keys_that_cant_be_removed_from_the_file_keep_their_row(start: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = optional_arcade.arcade.key
    (tmp_path / "old.json").write_text(json.dumps({"keybinds": {"interact": key.F}}), encoding="utf-8")
    window = start()

    def refuse(_path: Path, _payload: dict[str, Any]) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("engine.settings._write_json_atomic", refuse)
    menu = _settings_page(window)
    menu._activate_action("pause.controls.own_keys")
    assert key.E in _keys(window), "the game's own for now"
    assert ROW in _labels(menu) and any("not" in text.lower() for text in window.player_hud.active_toasts()), "and said"
