"""A player changes his keys in the pause menu (Settings, Controls): real key presses, clicks and a gamepad's state sent
to a real hidden window, on the page of the pause menu and of the title screen, and what every other screen says of the
keys afterwards. GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1")]

START = "packs/core_regions/scenes/start.json"
KEY = optional_arcade.arcade.key
RESET = "Back to the game's own keys"


@pytest.fixture(scope="module", name="shared")
def _shared(tmp_path_factory: pytest.TempPathFactory) -> Any:
    from engine import input_hints
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from tests._game_window_live import dispose_game_window

    base = tmp_path_factory.mktemp("controls")
    root: Path = base / "game"
    create_project(root, "Game", template_id="starter")
    with pytest.MonkeyPatch.context() as env:
        env.chdir(root)
        env.setenv("MESH_SAVE_DIR", str(base / "saves"))
        env.setenv("MESH_RUNTIME_SETTINGS_PATH", str(base / "user_settings.json"))
        env.setenv("MESH_SETTINGS_PATH", str(base / "keys.json"))
        config = load_config(str(root / "config.json"))
        config.tour_completed = True
        window: Any = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
        window.keys_file = base / "keys.json"
        try:
            window.audio.set_muted(True)
            yield window
        finally:
            dispose_game_window(window)
            input_hints.set_own_keys({})
            input_hints.clear_keyboard_hints()


@pytest.fixture(name="window")
def _window(shared: Any) -> Any:
    """The starter room, just entered in a new game, with the game's own keys."""
    from engine.game_runtime.scene_flow import reset_session

    menu = shared.pause_menu
    if menu.saved_keys.differ():
        menu.saved_keys.forget()
    shared.ui_controller.reset_transient_state()  # (a menu the last test left open)
    menu.toggle()
    menu.toggle()
    shared.input.note_keyboard_mouse_activity()
    reset_session(shared)
    shared.load_scene(START)
    if shared.main_menu_overlay.visible:
        shared.main_menu_overlay.close()
    _frame(shared)
    return shared


def _frame(window: Any) -> None:
    window.on_update(1 / 60)
    window.on_draw()


def _press(window: Any, *keys: int) -> None:
    for key in keys:
        window.on_key_press(key, 0)
        _frame(window)
        window.on_key_release(key, 0)
        _frame(window)


def _open(window: Any) -> Any:
    """Esc, Settings, Controls: with the keys a player has."""
    _press(window, KEY.ESCAPE, KEY.DOWN, KEY.ENTER, KEY.UP, KEY.UP, KEY.ENTER)
    menu = window.pause_menu
    assert (menu.visible, menu.state) == (True, "controls")
    return menu


def _go(window: Any, words: str) -> None:
    menu = window.pause_menu
    for _ in menu._controls:
        if menu._controls[menu._controls_scroll.selected_index][1] == words:
            return
        _press(window, KEY.DOWN)
    raise AssertionError(f"no row {words!r}: {menu._controls}")


def _change(window: Any, words: str, key: int) -> None:
    _go(window, words)
    _press(window, KEY.ENTER, key)


def _rows(menu: Any) -> dict[str, str]:
    return {words: keys for _action, words, keys in menu._controls}


def _bound(window: Any, action: str) -> list[int]:
    keys: list[int] = window.input.get_bindings().get(action, [])
    return keys


def _shown(menu: Any) -> list[str]:
    return [i.payload["text"] for i in menu.layout_current_state().instructions if i.kind == "text"]


def test_a_player_changes_a_key_and_plays_with_it(window: Any) -> None:
    menu = _open(window)
    assert RESET not in _rows(menu) and _rows(menu)["Walk up"] == "W, Up" and _rows(menu)["Pause"] == "Esc"
    _go(window, "Inventory")
    _press(window, KEY.ENTER)
    assert "press a key" in _shown(menu)
    _press(window, KEY.K)
    assert _rows(menu)["Inventory"] == "K" and "Inventory is now K." in _shown(menu)
    assert json.loads(window.keys_file.read_text(encoding="utf-8"))["keybinds"] == {"show_inventory": KEY.K}, "at once"
    _press(window, KEY.ESCAPE)
    assert (menu.visible, menu.state) == (True, "settings")
    _press(window, KEY.ESCAPE, KEY.ESCAPE)
    assert not menu.visible and not window.paused
    bag = window.ui_controller.inventory_overlay
    _press(window, KEY.TAB)
    assert not bag.visible, "the old key is free"
    _press(window, KEY.K)
    assert bag.visible
    _press(window, KEY.K)
    assert not bag.visible


def test_esc_takes_the_question_back(window: Any) -> None:
    menu = _open(window)
    _go(window, "Attack")
    _press(window, KEY.ENTER, KEY.ESCAPE)
    assert (menu.visible, menu.state) == (True, "controls") and "press a key" not in _shown(menu)
    _press(window, KEY.F)  # (nothing waits for it)
    assert _bound(window, "attack") == [KEY.SPACE] and not menu.saved_keys.differ()


def test_a_refused_key_says_why_and_the_page_waits_for_another(window: Any) -> None:
    menu = _open(window)
    _change(window, "Attack", KEY.P)
    assert any("P is a key of the game itself" in text for text in _shown(menu)) and "press a key" in _shown(menu)
    _press(window, KEY.F)
    assert _bound(window, "attack") == [KEY.F]
    _go(window, "Pause")
    _press(window, KEY.ENTER, KEY.J)
    assert KEY.ESCAPE in _bound(window, "pause_menu") and KEY.J not in _bound(window, "pause_menu")


def test_a_fights_own_keys_are_refused_by_name(window: Any) -> None:
    from types import SimpleNamespace

    window.player.mesh_behaviours_runtime.append(SimpleNamespace(heavy_key=KEY.F, guard_key=None, update=lambda _dt: None))
    menu = _open(window)
    _change(window, "Attack", KEY.F)
    assert any("F is the key for Heavy Strike" in text for text in _shown(menu)) and _bound(window, "attack") == [KEY.SPACE]


def test_walking_and_talking_stay_possible_after_a_swap(window: Any) -> None:
    menu = _open(window)
    _change(window, "Attack", KEY.E)
    assert _rows(menu)["Talk / use"] == "Space" and "Attack is now E. Talk / use is now Space." in " ".join(_shown(menu))
    _change(window, "Walk right", KEY.L)
    _press(window, KEY.ESCAPE, KEY.ESCAPE, KEY.ESCAPE)
    assert not menu.visible
    x = window.player.center_x
    window.on_key_press(KEY.L, 0)
    for _ in range(10):
        _frame(window)
    window.on_key_release(KEY.L, 0)
    assert window.player.center_x > x


def test_the_mouse_does_it_too(window: Any) -> None:
    menu = _open(window)

    def click(action: str) -> None:
        menu.on_mouse_scroll(640, 360, 0, 1)
        target = next(t for t in menu.layout_current_state().hit_targets if t.action_id == f"pause.controls.{action}")
        window.on_mouse_press(target.rect.center_x, target.rect.center_y, optional_arcade.arcade.MOUSE_BUTTON_LEFT, 0)
        _frame(window)

    click("attack")
    window.on_mouse_press(3, 3, optional_arcade.arcade.MOUSE_BUTTON_LEFT, 0)
    assert "press a key" not in _shown(menu), "a click beside the list takes it back"
    click("attack")
    _press(window, KEY.G)
    assert _bound(window, "attack") == [KEY.G]
    window.player_hud.clear_toasts()
    click("own_keys")
    assert not window.player_hud.active_toasts(), "the page says it itself"
    assert _bound(window, "attack") == [KEY.SPACE] and RESET not in _rows(menu)
    assert json.loads(window.keys_file.read_text(encoding="utf-8"))["keybinds"] == {}
    click("back")
    assert menu.state == "settings"


def _pad(window: Any, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    """One press and release of a gamepad's button, by the action it stands for."""
    for down in ((action,), ()):
        monkeypatch.setattr(window.input_controller, "_poll_gamepad_state", lambda down=down: window.input.set_gamepad_state(
            actions_down=down, axis_values={}, supported_actions=("move_up", "move_down", "interact", "toggle_help", "pause_menu"),
            source_active=True))
        _frame(window)


def test_a_gamepad_walks_through_the_page(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    menu = _open(window)
    _pad(window, monkeypatch, "move_down")
    assert menu._controls_scroll.selected_index == 1
    _pad(window, monkeypatch, "interact")
    assert "press a key" in _shown(menu)
    _pad(window, monkeypatch, "move_down")
    assert menu._controls_scroll.selected_index == 1 and "press a key" in _shown(menu), "it waits for a key"
    _pad(window, monkeypatch, "toggle_help")
    assert menu.state == "controls" and "press a key" not in _shown(menu)
    _pad(window, monkeypatch, "toggle_help")
    assert menu.state == "settings"


def test_every_text_names_the_players_own_key(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.interaction import get_interact_prompt
    from engine.session_state import session_state_of
    from engine.ui_overlays.hud import PlayerHUD

    menu = _open(window)
    for words, key in (("Talk / use", KEY.F), ("Quest Log", KEY.L), ("Inventory", KEY.B), ("Character", KEY.N),
                       ("Help", KEY.U), ("Walk left", KEY.Z), ("Attack", KEY.LSHIFT)):
        _change(window, words, key)
    _press(window, KEY.ESCAPE, KEY.ESCAPE, KEY.ESCAPE)
    assert not menu.visible

    monkeypatch.setattr(window, "current_interactable_label", "Guide", raising=False)
    monkeypatch.setattr("engine.interaction.resolve_interaction_candidate", lambda _window: None)
    assert str(get_interact_prompt(window)).startswith("F: ")

    help_screen, log = window.help_overlay, window.ui_controller.quest_log
    _press(window, KEY.U)
    body = help_screen._body_text
    assert help_screen.visible and all(line in body for line in (
        "Movement: W Z S D", "Interact: F", "Attack: Left Shift", "L: Quest Log", "B: Inventory", "N: Character", "U: Help"))
    _press(window, KEY.H)
    assert help_screen.visible, "H is no key of it any more"
    _press(window, KEY.U)
    assert not help_screen.visible

    _press(window, KEY.L)
    assert log.is_visible() and log._hint_text.text == "Press L to close"
    _press(window, KEY.Q)
    assert log.is_visible()
    _press(window, KEY.L)
    assert not log.is_visible()

    panel = window.ui_controller.character_panel
    _press(window, KEY.N)
    assert panel.visible and panel._hint.text == "Press ESC or N to close"
    _press(window, KEY.N)
    assert not panel.visible

    bag = window.ui_controller.inventory_overlay
    _press(window, KEY.B)
    assert bag.visible and "F: Equip / take off" in bag._text.text
    _press(window, KEY.B)
    assert not bag.visible

    session_state_of(window).shown.controls_hint = False
    window.set_flag("hint_shown_controls", False)
    assert PlayerHUD.maybe_show_controls_hint(window, scene_id=START) == (
        "L: Quest Log  B: Inventory  I: Inspector  N: Character  U: Help")

    menu.saved_keys.forget()
    assert str(get_interact_prompt(window)).startswith("E: ")
    _press(window, KEY.H)
    assert "Movement: W A S D" in help_screen._body_text and "Attack: Space" in help_screen._body_text, "as it was"
    _press(window, KEY.H)


def test_the_bag_can_be_closed_with_a_key_it_uses_itself(window: Any) -> None:
    from engine.inventory import get_or_create_inventory

    assert get_or_create_inventory(window.game_state_controller.state.values).add_item("healing_potion", 2)
    _open(window)
    _change(window, "Inventory", KEY.W)
    _press(window, KEY.ESCAPE, KEY.ESCAPE, KEY.ESCAPE, KEY.W)
    bag = window.ui_controller.inventory_overlay
    assert bag.visible and "Healing Potion x2" in bag._text.text
    _press(window, KEY.W)
    assert not bag.visible


def test_the_title_screens_settings_have_the_page(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    title, menu = window.main_menu_overlay, window.pause_menu
    title.open()
    title.state, title._settings_index = "settings", 0
    paused = window.paused
    _press(window, KEY.UP, KEY.UP, KEY.ENTER)
    assert (title.state, menu.state, menu.visible) == ("controls", "controls", True)
    _change(window, "Attack", KEY.G)
    assert _bound(window, "attack") == [KEY.G]
    _go(window, RESET)
    _press(window, KEY.ENTER)
    assert _bound(window, "attack") == [KEY.SPACE] and menu.visible
    _press(window, KEY.ESCAPE)
    assert (title.visible, title.state, menu.visible, window.paused) == (True, "settings", False, paused)
    _press(window, KEY.ENTER)
    assert menu.visible, "still on Controls"
    _pad(window, monkeypatch, "toggle_help")
    assert (title.visible, title.state, menu.visible) == (True, "settings", False), "one B, one page back"
    title.close()
    _press(window, KEY.ESCAPE)
    assert (menu.visible, menu.state) == (True, "main"), "the pause menu is as always"
    _press(window, KEY.ESCAPE)


def test_the_page_over_the_game_over_screen(window: Any) -> None:
    from engine.game_runtime.defeat import show_game_over

    menu = window.pause_menu
    show_game_over(window)
    _press(window, KEY.ESCAPE, KEY.UP, KEY.UP, KEY.SPACE)
    assert menu.state == "controls" and window.game_over, "SPACE in the menu is not a retry"
    _change(window, "Attack", KEY.G)
    _press(window, KEY.G)
    assert window.game_over and menu.visible, "nor is the new attack key"
    _press(window, KEY.ESCAPE)
    assert menu.state == "settings"
    _press(window, KEY.ESCAPE)
    assert not menu.visible and window.game_over


def test_a_key_with_two_uses_is_said_until_one_moves(window: Any) -> None:
    menu = _open(window)
    _change(window, "Attack", KEY.K)
    _press(window, KEY.ESCAPE)
    window.input.bind("dash", KEY.K)  # (as an update of the game would)
    try:
        _press(window, KEY.ENTER, KEY.DOWN)
        assert "K is on Attack and dash" in " ".join(_shown(menu)), "not only until the choice moves"
        _change(window, "Attack", KEY.F)
        _press(window, KEY.DOWN)
        assert "dash" not in " ".join(_shown(menu))
    finally:
        window.input.unbind("dash", KEY.K)


def test_a_game_can_leave_the_page_out(window: Any) -> None:
    menu = _open(window)
    _change(window, "Attack", KEY.K)
    _press(window, KEY.ESCAPE, KEY.ESCAPE)
    keys = menu.saved_keys
    try:
        menu.saved_keys = None
        assert _bound(window, "attack") == [KEY.SPACE], "a key saved earlier doesn't count: nobody could put it back"
        menu._activate_action("pause.main.settings")
        assert "controls" not in [row[0] for row in (*menu._SETTINGS_ROWS, *window.main_menu_overlay._settings_rows())]
    finally:
        menu.saved_keys = keys


def test_a_menu_hidden_while_it_waits_is_an_ordinary_menu_the_next_time(window: Any) -> None:
    menu = _open(window)
    _go(window, "Attack")
    _press(window, KEY.ENTER)
    window.ui_controller.reset_transient_state()  # (a room load)
    _press(window, KEY.ESCAPE, KEY.DOWN)
    assert (menu.state, menu.selected_index) == ("main", 1) and _bound(window, "attack") == [KEY.SPACE]
    _press(window, KEY.ESCAPE)


@pytest.mark.parametrize("size", [(1280, 720), (640, 360)])
@pytest.mark.parametrize("text_size", [1.0, 1.5, 2.0])
@pytest.mark.parametrize("font", [("calibri", "arial"), ("verdana", "dejavu sans")])  # (the default one, and a wide one)
def test_everything_stays_inside_the_panel(window: Any, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int],
                                           text_size: float, font: tuple[str, ...]) -> None:
    """The texts as the font draws them: inside the panel, the two of a row apart, no line on another, and the chosen
    row always among those shown."""
    from engine.text_draw import set_text_scale

    menu = _open(window)
    _change(window, "Attack", KEY.E)
    note = menu._controls_note = "Next in reach is now Left Shift. Walk right is now Right. Not saved: only until you close the game."
    monkeypatch.setattr(menu, "_window_size", lambda: size)
    monkeypatch.setattr("engine.ui_overlays.pause_menu._DEFAULT_FONT_NAME", font)
    set_text_scale(text_size)
    try:
        for index in range(len(menu._controls)):
            menu._controls_scroll.selected_index = index
            menu._invalidate_layout()
            layout = menu.layout_current_state()
            assert index in [t.index for t in layout.hit_targets]
            panel = next(i.payload["rect"] for i in layout.instructions if i.kind == "panel_bg")
            assert 0 <= panel.bottom and panel.top <= size[1] and 0 <= panel.left and panel.right <= size[0]
            boxes = []
            for text in (i.payload for i in layout.instructions if i.kind == "text"):
                drawn = optional_arcade.arcade.Text(text["text"], text["x"], text["y"], font_size=text["font_size"] * text_size,
                                                    font_name=font, anchor_x=text["anchor_x"],
                                                    anchor_y=text["anchor_y"])
                boxes.append((drawn.left, drawn.right, text["y"], text["text"]))
                assert panel.left <= drawn.left and drawn.right <= panel.right, (text["text"], size, text_size)
            assert note in " ".join(words for _left, _right, _y, words in boxes), "all of it"
            for left, right, y, words in boxes:
                assert not [b for b in boxes if b[2] == y and b[3] != words and b[0] < right and left < b[1]], words
    finally:
        set_text_scale(1.0)


def test_a_game_that_draws_the_menu_itself_gets_what_it_knows(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays.pause_menu import PauseMenu

    kinds: set[str] = set()
    monkeypatch.setattr(PauseMenu, "_draw_widget_instructions", lambda _menu, items: kinds.update(i.kind for i in items))
    menu = _open(window)
    kinds.clear()
    window.on_draw()
    assert kinds == {"panel_bg", "scroll_row_bg", "text"} and menu.visible, "no new kind of instruction"
