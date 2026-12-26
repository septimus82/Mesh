"""The player's screens as a new project's game draws them, in a real hidden window with the real fonts: the bag and the
developer console one line under the other, the answers of a conversation clear of what was said, the health on the
character page, Esc on the game-over screen. GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function")]

START, ITEMS = "packs/core_regions/scenes/start.json", "assets/data/items.json"


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from tests._game_window_live import dispose_game_window

    base = tmp_path_factory.mktemp("screens")
    root: Path = base / "game"
    create_project(root, "Game", template_id="starter")
    items = json.loads((root / ITEMS).read_text(encoding="utf-8"))
    items["items"] += [{"id": f"item_{n:02}", "name": f"Item {n:02}", "description": ""} for n in range(40)]
    items["items"].append({"id": "ring", "name": "Ring", "description": "", "slot": "accessory", "tags": ["equipment"],
                           "stackable": True, "max_stack": 9, "effects": {"defense": 1}})
    items["items"].append({"id": "helm", "name": "Helm", "description": "", "slot": "armor", "tags": ["equipment"],
                           "effects": {"max_hp": 10}})
    items["items"].append({"id": "amulet", "name": "Amulet", "description": "", "slot": "accessory", "tags": ["equipment"]})
    (root / ITEMS).write_text(json.dumps(items), encoding="utf-8")
    with pytest.MonkeyPatch.context() as env:
        env.chdir(root)
        env.setenv("MESH_SAVE_DIR", str(base / "saves"))
        env.setenv("MESH_RUNTIME_SETTINGS_PATH", str(base / "user_settings.json"))
        env.setenv("MESH_SETTINGS_PATH", str(base / "old_settings.json"))
        config = load_config(str(root / "config.json"))
        config.tour_completed = True
        window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
        try:
            window.audio.set_muted(True)
            yield window
        finally:
            dispose_game_window(window)


@pytest.fixture(name="window")
def _window(shared: Any) -> Any:
    """The starter room, just entered in a new game."""
    from engine.game_runtime.scene_flow import reset_session

    reset_session(shared)
    shared.load_scene(START)
    if shared.main_menu_overlay is not None and shared.main_menu_overlay.visible:
        shared.main_menu_overlay.close()
    _frame(shared)
    return shared


def _frame(window: Any) -> None:
    window.on_update(1 / 60)
    window.on_draw()


def _press(window: Any, key: int) -> None:
    window.on_key_press(key, 0)
    _frame(window)
    window.on_key_release(key, 0)
    _frame(window)


def _give(window: Any, **items: int) -> None:
    from engine.inventory import get_or_create_inventory

    bag = get_or_create_inventory(window.game_state_controller.state.values)
    for name, count in items.items():
        assert bag.add_item(name, count)


def _open_bag(window: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[tuple[float, ...]]]:
    import engine.ui as ui

    boxes: list[tuple[float, ...]] = []  # the bag's box each time it is drawn: left, bottom, right, top
    real = ui._draw_rectangle_filled

    def draw(x: float, y: float, width: float, height: float, color: Any) -> None:
        boxes.append((x - width / 2, y - height / 2, x + width / 2, y + height / 2))
        real(x, y, width, height, color)

    monkeypatch.setattr(ui, "_draw_rectangle_filled", draw)
    window.toggle_inventory_overlay()
    _frame(window)
    return window.ui_controller.inventory_overlay, boxes


def test_the_bag_has_a_line_for_each_item_and_leaves_the_health_bar_free(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _give(window, healing_potion=3, rusty_sword=1)
    bag, boxes = _open_bag(window, monkeypatch)
    text = bag._text
    lines = text.text.split("\n")
    assert [line.strip(" ➤") for line in lines] == ["Inventory", "Enter: Use  E: Equip / take off  [E]: worn",
                                                       "Healing Potion x3", "Rusty Sword x1"]
    assert text.content_height >= 4 * 18, "drawn one under the other, not in one line"
    left, bottom, right, top = boxes[-1]
    assert left <= text.x and text.x + text.content_width <= right and bottom <= text.y - text.content_height, "in its box"
    assert top < window.player_hud.drawn["hp"][2] - 20, "below the health and experience bars"


@pytest.mark.parametrize("text_size", [1.0, 1.5])
def test_the_bag_starts_below_the_messages(window: Any, monkeypatch: pytest.MonkeyPatch, text_size: float) -> None:
    from engine.text_draw import set_text_scale

    _give(window, healing_potion=1)
    hud = window.player_hud
    hud.clear_toasts()
    set_text_scale(text_size)
    try:
        for message in ("Q: Quest Log  Tab: Inventory  I: Inspector  C: Character  H: Help", "Equipped Ring", "Took off Ring"):
            hud.enqueue_toast(message, seconds=5.0)
        _bag, boxes = _open_bag(window, monkeypatch)
        _frame(window)
        bottoms = [box[2] for kind, box in hud.drawn.items() if kind.startswith("toast:")]
        assert len(bottoms) == 3 and boxes[-1][3] < min(bottoms), "no message is under the bag"
    finally:
        set_text_scale(1.0)
        hud.clear_toasts()


def test_a_bag_too_full_for_the_window_shows_the_chosen_item_and_says_where_it_is(window: Any,
                                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    _give(window, **{f"item_{n:02}": 1 for n in range(40)})
    bag, boxes = _open_bag(window, monkeypatch)
    for chosen in (0, 1, 20, 39):
        bag.selected_index = chosen
        _frame(window)
        assert boxes[-1][1] >= 0 and boxes[-1][3] <= 720 - 180
        shown = [line for line in bag._text.text.split("\n") if "Item " in line]
        assert [line for line in shown if "➤" in line] == [f"➤ Item {chosen:02} x1"] and len(shown) > 10
    assert bag._text.text.startswith(f"Inventory ({40 - len(shown) + 1}-40 of 40)\n")


def test_the_developer_console_shows_every_line_above_its_prompt(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui import DevConsole

    monkeypatch.setattr(window.engine_config, "_mesh_launch_mode", "play", raising=False)  # (`mesh play` has the console)
    console = window.console_controller
    console.toggle()
    try:
        for n in range(12):
            console.log(f"answer {n}")
        _frame(window)
        panel = next(e for e in window.ui_controller.ui_elements if isinstance(e, DevConsole))
        out, prompt = panel._output_text, panel._prompt_text
        assert out.text.split("\n")[-1] == "answer 11" and out.text.count("\n") == 7
        assert out.content_height >= 8 * 14, "eight lines, one under the other"
        assert out.bottom >= prompt.top - 6, "the last answer is above the prompt"
        assert out.top <= panel._status_text.y + 4, "and the first below the status line"
    finally:
        console.toggle()


def test_the_inspectors_lines_end_at_the_windows_right_edge(window: Any) -> None:
    window.inspector_overlay.set_visible(True)
    try:
        _frame(window)
        text = window.inspector_overlay._text
        assert text.content_height >= 14 * (text.text.count("\n") + 1) > 14
        assert text.x > 0 and text.x + text.content_width <= window.width - 10
    finally:
        window.inspector_overlay.set_visible(False)


def test_e_in_the_bag_takes_a_worn_item_off_again(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    keys, gs = optional_arcade.arcade.key, window.game_state_controller
    _give(window, healing_potion=1, rusty_sword=1)
    bare = gs.get_player_stats()["attack"]
    bag, _boxes = _open_bag(window, monkeypatch)
    _press(window, keys.DOWN)
    assert "E: Equip / take off" in bag._text.text, "the bag says how"
    _press(window, keys.E)
    assert gs.get_equipment()["weapon"] == "rusty_sword" and "Rusty Sword x1 [E]" in bag._text.text
    assert gs.get_player_stats()["attack"] > bare
    _press(window, keys.E)
    assert gs.get_equipment()["weapon"] is None and "[E]" not in bag._text.text.split("worn", 1)[1]
    assert gs.get_player_stats()["attack"] == bare
    assert "Took off Rusty Sword" in window.player_hud.active_toasts()
    assert bag.visible and bag.selected_index == 1, "the bag stays open at the item, which is still in it"
    _press(window, keys.E)
    assert gs.get_equipment()["weapon"] == "rusty_sword", "and on again"


def test_two_rings_go_on_one_by_one_and_come_off_together(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    gs = window.game_state_controller
    monkeypatch.setattr(window.engine_config, "equipment_slots", ["weapon", "accessory_1", "accessory_2"])
    _give(window, ring=2)
    bag, _boxes = _open_bag(window, monkeypatch)
    seen = []
    for _ in range(4):
        _press(window, optional_arcade.arcade.key.E)
        equipment = gs.get_equipment()
        seen.append((equipment["accessory_1"], equipment["accessory_2"]))
    assert seen == [("ring", None), ("ring", "ring"), (None, None), ("ring", None)]


@pytest.mark.parametrize("amulet_first", [True, False])
def test_taking_a_ring_off_never_takes_the_amulet_off(window: Any, monkeypatch: pytest.MonkeyPatch, amulet_first: bool) -> None:
    gs = window.game_state_controller
    monkeypatch.setattr(window.engine_config, "equipment_slots", ["weapon", "accessory_1", "accessory_2"])
    _give(window, ring=2, amulet=1)
    for item in ("amulet", "ring") if amulet_first else ("ring", "amulet"):
        assert gs.equip_item(item)["ok"]
    worn = gs.get_equipment()
    bag, _boxes = _open_bag(window, monkeypatch)
    _press(window, optional_arcade.arcade.key.DOWN)  # (amulet, ring)
    assert "➤ Ring x2 [E]" in bag._text.text
    _press(window, optional_arcade.arcade.key.E)
    assert gs.get_equipment() == {slot: item if item != "ring" else None for slot, item in worn.items()}, "only the ring"


def test_the_character_page_shows_the_health_left_as_the_health_bar_does(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays import character_panel

    texts: list[str] = []
    real = character_panel.draw_text_cached
    monkeypatch.setattr(character_panel, "draw_text_cached", lambda text, *a, **k: (texts.append(text), real(text, *a, **k))[1])
    health = next(b for b in window.player.mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(7)
    assert 0 < health.hp < health.max_hp == 30
    window.toggle_character_panel()
    _frame(window)
    assert f"HP: {int(health.hp)} / 30" in texts and window.player_hud.drawn["hp"][0] == f"{int(health.hp)} / 30"
    texts.clear()
    window.player.mesh_behaviours_runtime.remove(health)  # (a player who can't be hurt: only what the stats say)
    _frame(window)
    assert "Max HP: 30" in texts


@pytest.mark.parametrize(("answers", "text_size"), [(1, 1.0), (2, 1.0), (3, 1.0), (8, 1.0), (3, 1.5)])
def test_the_answers_never_cover_what_was_said(window: Any, monkeypatch: pytest.MonkeyPatch, answers: int, text_size: float) -> None:
    from engine.text_draw import set_text_scale
    from engine.ui_overlays import dialogue_box

    rows: list[tuple[float, float]] = []  # each answer's bottom and font size
    panels: list[tuple[float, float]] = []  # the filled boxes' bottoms and tops: the panel, then the chosen answer
    real_text, real_fill = dialogue_box.draw_text_cached, dialogue_box._draw_rectangle_filled
    monkeypatch.setattr(dialogue_box, "draw_text_cached",
                        lambda text, x, y, **k: (rows.append((y, k["font_size"])), real_text(text, x, y, **k))[1])
    monkeypatch.setattr(dialogue_box, "_draw_rectangle_filled", lambda **k: (
        panels.append((k["center_y"] - k["height"] / 2, k["center_y"] + k["height"] / 2)), real_fill(**k))[1])
    body, bottoms = window.ui_controller.dialogue_box._body_text, []  # the bottom of what is said, as drawn
    monkeypatch.setattr(body, "draw", lambda d=body.draw: (bottoms.append(body.y - body.content_height), d())[1])
    said = "Hi! Welcome to your new Mesh game.\nWalk with WASD, talk with E."
    set_text_scale(text_size)
    try:
        window.show_dialogue([{"speaker": "Guide", "text": said, "choices": [f"Answer {n}" for n in range(answers)]}], owner="test")
        window.on_draw()
    finally:
        set_text_scale(1.0)
        window.close_dialogue()
    panel, chosen = panels
    assert len(rows) == answers and chosen[1] <= bottoms[0] + 4, "the first answer starts below the last line said"
    assert panel[0] < rows[-1][0] and panel[1] < 720
    pitch = {round(a[0] - b[0], 3) for a, b in zip(rows, rows[1:])}
    assert pitch <= {20.0 * text_size}, "the answers' rows are as tall as their text"


def test_esc_on_the_game_over_screen_opens_the_pause_menus_settings(window: Any) -> None:
    from engine.game_runtime.defeat import show_game_over

    keys, menu, settings = optional_arcade.arcade.key, window.pause_menu, window.runtime_settings
    show_game_over(window)
    _press(window, keys.ESCAPE)
    assert (menu.visible, menu.state) == (True, "settings") and not window.settings_overlay.visible
    volume = settings.music_volume
    _press(window, keys.LEFT)
    assert settings.music_volume < volume, "the settings the game keeps"
    _press(window, keys.DOWN)
    _press(window, keys.SPACE)
    assert menu.visible and window.game_over, "SPACE in the menu is not a retry"
    for leave in ("escape", "back", "start button"):
        if not menu.visible:
            _press(window, keys.ESCAPE)
        if leave == "escape":
            _press(window, keys.ESCAPE)
        elif leave == "start button":
            menu.toggle()
            _frame(window)
        else:
            _press(window, keys.UP)
            _press(window, keys.SPACE)  # (on Back, the last row)
        assert not menu.visible and window.game_over and window.game_over_screen.visible, "back to the game-over screen"
    _press(window, keys.SPACE)
    assert not window.game_over, "and SPACE retries there"
    _press(window, keys.ESCAPE)
    assert (menu.visible, menu.state) == (True, "main"), "in the game Esc opens the whole menu, as ever"
    _press(window, keys.ESCAPE)


def test_armour_put_on_in_the_bag_shows_its_health_on_the_bar_and_the_page_alike(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays import character_panel

    texts: list[str] = []
    real = character_panel.draw_text_cached
    monkeypatch.setattr(character_panel, "draw_text_cached", lambda text, *a, **k: (texts.append(text), real(text, *a, **k))[1])
    _give(window, helm=1)
    for want in ("30 / 40", "30 / 30"):  # put on, taken off
        window.toggle_inventory_overlay()
        _press(window, optional_arcade.arcade.key.E)
        window.toggle_inventory_overlay()
        _frame(window)
        window.toggle_character_panel()
        texts.clear()
        _frame(window)
        assert f"HP: {want}" in texts and window.player_hud.drawn["hp"][0] == want
        window.toggle_character_panel()
