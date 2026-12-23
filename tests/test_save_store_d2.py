"""One save store (owner decision D2, TD2-S6): SaveManager slots are canonical.

- Continue loads the newest slot that loads (by the time saved inside it, then the file's time); a newer slot that
  doesn't load (damaged, from a newer version, its room gone) is passed over and left as it is. With no such slot,
  the newest older save that reads.
- The older saves, ``save_1.json`` (SaveGameV1) and ``quick.json`` (the quick snapshot), are rows of their own in the
  Load lists, loaded by their own loaders. Their files are never written, moved or deleted, and their names are never
  slots. The fixtures in tests/fixtures/older_saves were written by the engine's own writers at 7499a19d
  (``save_savegame`` and ``write_snapshot_file``), with made-up content.
- The ``quick_save``/``quick_load`` actions use the quicksave slot, as F5 and F9 do; a key combination never reaches
  the save and load actions through the input bindings (S8-DEF-1).
- D-8: a Continue that fails says so. S4-D1: New Game drops an older save's pending load. #891 P3: a save whose room
  is gone "can't be loaded" (it isn't missing).

The fresh-process cases are in tests/test_save_store_fresh_process.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import engine.optional_arcade as optional_arcade
from tests._save_store_worker import Window
from tests._typing import as_any

pytestmark = pytest.mark.fast

FIXTURES = Path(__file__).resolve().parent / "fixtures"
OLDER = FIXTURES / "older_saves"
KEY = optional_arcade.arcade.key


@pytest.fixture
def saves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The game's save folder; save_1.json is looked for in it (where a project keeps it)."""
    folder = tmp_path / "saves"
    folder.mkdir()
    monkeypatch.setenv("MESH_SAVEGAME_PATH", str(folder / "save_1.json"))
    return folder


def _save(saves: Path, slot: str, gold: int, *, when: str | None = None) -> Path:
    window = Window(saves)
    window.game_state_controller.state.counters["gold"] = gold
    if when is not None:
        window.save_manager._get_timestamp = lambda: when  # type: ignore[method-assign]
    assert window.save_manager.save_game(slot)
    return saves / f"{slot}.json"


def _set_mtime(path: Path, seconds: int) -> None:
    os.utime(path, (seconds, seconds))


def _digests(*paths: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def _menu(window: Window) -> Any:
    from engine import arcade_fallback

    with patch.object(optional_arcade, "arcade", arcade_fallback):
        from engine.ui import MainMenuOverlay

        menu = MainMenuOverlay(as_any(window))
    menu.open()
    menu.state = "main"  # (a launched game's title menu)
    return menu


# ------------------------------------------------------------------------------------------- Continue: which save
def test_continue_is_the_newest_slot_by_the_time_saved_inside_it(saves: Path) -> None:
    """The file times say the opposite (a copied or restored save gets a new one): the save's own time wins."""
    old = _save(saves, "slot_a", 1, when="2026-12-01T10:00:00")
    new = _save(saves, "slot_b", 2, when="2026-12-02T10:00:00")
    _set_mtime(old, 2_000_000_000)
    _set_mtime(new, 1_000_000_000)
    assert Window(saves).save_manager.continue_save() == "slot_b"


def test_with_the_same_time_inside_the_newer_file_wins(saves: Path) -> None:
    first = _save(saves, "slot_a", 1, when="2026-12-01T10:00:00")
    second = _save(saves, "slot_b", 2, when="2026-12-01T10:00:00")
    _set_mtime(first, 2_000_000_000)
    _set_mtime(second, 1_000_000_000)
    assert Window(saves).save_manager.continue_save() == "slot_a"


def _damaged(path: Path) -> None:
    path.write_text(path.read_text(encoding="utf-8")[:200], encoding="utf-8")


def _from_a_newer_version(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["save_schema_version"] = 999
    path.write_text(json.dumps(data), encoding="utf-8")


def _room_gone(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["meta"]["scene_path"] = "scenes/gone.json"
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("spoil", [_damaged, _from_a_newer_version, _room_gone], ids=["damaged", "newer", "room gone"])
def test_a_newer_slot_that_doesnt_load_is_passed_over_and_left_as_it_is(saves: Path, spoil: Any) -> None:
    _save(saves, "good", 3, when="2026-12-01T10:00:00")
    bad = _save(saves, "quicksave", 4, when="2026-12-09T10:00:00")
    spoil(bad)
    before = bad.read_bytes()
    window = Window(saves)
    menu = _menu(window)
    assert [action for _label, action in menu._items()][0] == "continue"
    menu._handle_continue()
    assert window.scene_changes == [str(saves / "good.json")] and menu.visible is False
    assert window.game_state_controller.state.counters["gold"] == 3
    assert bad.read_bytes() == before


def test_no_saves_no_continue_and_a_load_says_there_is_none(saves: Path) -> None:
    window = Window(saves)
    assert window.save_manager.continue_save() is None
    assert "continue" not in [action for _label, action in _menu(window)._items()]
    assert window.save_manager.load_game("quicksave") is False
    toasts = [c.args[0] for c in window.player_hud.enqueue_toast.call_args_list]
    assert any("No saved game yet" in t for t in toasts), toasts


@pytest.mark.parametrize("fixture", ["saved_world/pre390_2d.json", "saved_world/pre390_hd2d.json",
                                     "saved_world/v2_idless_dupname_dupid.json", "dialogue_once/pre_facts_slot.json",
                                     "entity_facts/pre_facts_slot.json"])
def test_a_slot_from_an_older_engine_is_continued(saves: Path, fixture: str) -> None:
    shutil.copyfile(FIXTURES / fixture, saves / "old.json")
    window = Window(saves)
    window.scene_loader.saved_room.side_effect = lambda room, **_kw: {"entities": []}  # (its room, whichever it is)
    assert window.save_manager.continue_save() == "old"
    assert window.save_manager.load_game("old") is True
    assert window.scene_changes == [str(saves / "old.json")]


# ------------------------------------------------------------------------------------------- the older saves
def _with_older_saves(saves: Path) -> tuple[Path, Path]:
    save_1, quick = saves / "save_1.json", saves / "quick.json"
    shutil.copyfile(OLDER / "save_1.json", save_1)
    shutil.copyfile(OLDER / "quick.json", quick)
    return save_1, quick


def test_older_saves_are_load_rows_of_their_own_not_slots(saves: Path) -> None:
    from engine.save_manager import OLDER_SAVES
    from engine.ui_overlays.pause_menu import slot_label

    _with_older_saves(saves)
    _save(saves, "quicksave", 1)
    manager = Window(saves).save_manager
    assert manager.list_saves() == ["quicksave"]
    assert list(manager.older_saves()) == ["older:save_1", "older:quick"]
    assert [slot_label(s) for s in manager.older_saves()] == ["Older save (save_1)", "Older quick save"]
    assert set(OLDER_SAVES) == {"older:save_1", "older:quick"}


def test_each_older_save_loads_with_its_own_loader(saves: Path) -> None:
    _with_older_saves(saves)
    window = Window(saves)
    assert window.save_manager.load_game("older:save_1") is True
    state = window.game_state_controller.state
    assert state.flags.get("legacy.save1_flag") is True
    assert window.session_state.older_save.scene_path == "scenes/legacy_room.json"  # type: ignore[attr-defined]
    assert window.session_state.older_save.player_pos == (64.0, 96.0)  # type: ignore[attr-defined]

    window = Window(saves)
    assert window.save_manager.load_game("older:quick") is True
    state = window.game_state_controller.state
    assert state.counters.get("gold") == 42 and state.flags.get("legacy.quick_flag") is True
    assert window.scene_changes == ["scenes/legacy_room.json"]


def test_older_save_files_stay_byte_identical(saves: Path) -> None:
    """Listed, looked at by Continue, loaded, then the game saved (and saving over their names refused)."""
    from engine.save_manager import OLDER_SAVES

    save_1, quick = _with_older_saves(saves)
    before = _digests(save_1, quick)
    window = Window(saves)
    menu = _menu(window)
    assert [action for _label, action in menu._items()][0] == "continue"  # (no slot yet: the newest older save)
    menu._handle_continue()
    for name in OLDER_SAVES:
        assert window.save_manager.load_game(name) is True
    assert window.save_manager.save_game("quicksave") is True
    for name in ("quick", "save_1"):
        assert window.save_manager.save_game(name) is False
    assert _digests(save_1, quick) == before
    assert sorted(p.name for p in saves.iterdir()) == ["quick.json", "quicksave.json", "save_1.json"]
    toasts = [c.args[0] for c in window.player_hud.enqueue_toast.call_args_list]
    assert sum("is kept as it is (an older save's name)" in t for t in toasts) == 2, toasts


def test_continue_takes_an_older_save_only_when_no_slot_loads(saves: Path) -> None:
    save_1, quick = _with_older_saves(saves)
    _set_mtime(save_1, 1_000_000_000)
    _set_mtime(quick, 1_500_000_000)
    assert Window(saves).save_manager.continue_save() == "older:quick"
    _set_mtime(save_1, 2_000_000_000)
    assert Window(saves).save_manager.continue_save() == "older:save_1"
    slot = _save(saves, "slot_a", 5)
    _set_mtime(slot, 1)  # (older than both files: a slot still wins)
    assert Window(saves).save_manager.continue_save() == "slot_a"
    _damaged(slot)
    assert Window(saves).save_manager.continue_save() == "older:save_1"


# ------------------------------------------------- a slot saved as save_1 or quick before D2 is a slot (#903 F1)
SLOTS_AT_BASE = OLDER / "slots"  # (written at 7499a19d by SaveManager.save_game("save_1") / ("quick"): gold 12 / 11)
BASE_GOLD = {"save_1": 12, "quick": 11}


@pytest.mark.parametrize("name", ["save_1", "quick"])
def test_a_slot_saved_under_an_older_name_loads_as_a_slot_from_its_load_row(saves: Path, name: str) -> None:
    slot = saves / f"{name}.json"
    shutil.copyfile(SLOTS_AT_BASE / f"{name}.json", slot)
    before = _digests(slot)
    window = Window(saves)
    manager = window.save_manager
    assert [*manager.list_saves(), *manager.older_saves()] == [name]  # (the Load rows: one, the slot's)
    assert manager.load_game(name) is True
    assert window.game_state_controller.state.counters["gold"] == BASE_GOLD[name]
    assert window.scene_changes == [str(slot)]
    assert manager.save_game(name) is False  # (still kept as it is)
    assert _digests(slot) == before


@pytest.mark.parametrize("name", ["save_1", "quick"])
def test_continue_loads_a_slot_saved_under_an_older_name(saves: Path, name: str) -> None:
    slot = saves / f"{name}.json"
    shutil.copyfile(SLOTS_AT_BASE / f"{name}.json", slot)
    before = _digests(slot)
    window = Window(saves)
    assert window.save_manager.continue_save() == name
    menu = _menu(window)
    items = [action for _label, action in menu._items()]
    assert items[0] == "continue"
    menu._selection_index = 0
    menu._activate_current()
    assert window.game_state_controller.state.counters["gold"] == BASE_GOLD[name]
    assert menu.visible is False and window.scene_changes == [str(slot)]
    assert _digests(slot) == before


def test_a_slot_under_an_older_name_takes_part_in_continue_like_any_slot(saves: Path) -> None:
    shutil.copyfile(SLOTS_AT_BASE / "save_1.json", saves / "save_1.json")  # (saved 2026-12-12T11:09:53)
    _save(saves, "slot_a", 5, when="2026-12-12T12:00:00")
    assert Window(saves).save_manager.continue_save() == "slot_a"  # (newer)
    _save(saves, "slot_a", 5, when="2026-12-12T10:00:00")
    assert Window(saves).save_manager.continue_save() == "save_1"  # (older than save_1: the slot save_1 wins)


def test_saving_under_an_older_name_is_refused_in_any_case(saves: Path) -> None:
    """On Windows QUICK.json and Save_1.json are quick.json and save_1.json."""
    window = Window(saves)
    for name in ("QUICK", "Save_1", "quick", "SAVE_1"):
        assert window.save_manager.save_game(name) is False, name
    assert list(saves.iterdir()) == []


# ------------------------------------------------------------------------------------------- quick_save / quick_load
def test_the_quick_save_and_quick_load_actions_use_the_quicksave_slot(saves: Path) -> None:
    from engine.actions import dispatch_action

    window = Window(saves)
    window.game_state_controller.state.counters["gold"] = 11
    assert dispatch_action(as_any(window), "quick_save")
    assert sorted(p.name for p in saves.iterdir()) == ["quicksave.json"]
    window.game_state_controller.state.counters["gold"] = 0
    assert dispatch_action(as_any(window), "quick_load")
    assert window.game_state_controller.state.counters["gold"] == 11
    assert window.scene_changes == [str(saves / "quicksave.json")]


# ------------------------------------------------------------------------------------------- one press, one action
def _keys_window() -> Any:
    from engine.config import load_config
    from engine.input_controller import InputController

    window = types.SimpleNamespace(engine_config=load_config("config.json"), show_debug=False, game_over=False)
    window.engine_config.debug_mode = False
    window.console_controller = types.SimpleNamespace(active=False, process_key=lambda _k, _m: False)
    window.editor_controller = types.SimpleNamespace(active=False, handle_input=lambda _k, _m: False)
    window.ui_controller = types.SimpleNamespace(on_key_press=lambda _key, _mods: False, input_blocked=False)
    window.input_controller = InputController(as_any(window))
    window.console_log = MagicMock()
    window.save_manager = MagicMock()
    return window


def _press_and_update(window: Any, key: int, mods: int) -> list[str]:
    """One press through every key system (layer 1, the router, the input bindings), then the frame's update."""
    from engine.game_runtime import input_dispatch

    ran: list[str] = []
    record = lambda _w, action: ran.append(str(action)) or True  # noqa: E731
    with patch("engine.actions.dispatch_action", side_effect=record), \
            patch("engine.input_controller.dispatch_action", side_effect=record):
        input_dispatch.on_key_press(window, key, mods)
        window.input_controller.update(1 / 60)
        window.input_controller.on_key_release(key, mods)
        window.input_controller.update(1 / 60)
    return ran


SAVE_AND_LOAD = {"quick_save", "quick_load", "quickload_last_save", "save_game"}


@pytest.mark.parametrize("key,mods", [
    ("F5", KEY.MOD_SHIFT), ("F5", KEY.MOD_ALT), ("F5", KEY.MOD_CTRL | KEY.MOD_SHIFT),
    ("F9", KEY.MOD_ALT), ("F9", KEY.MOD_CTRL | KEY.MOD_SHIFT),
    ("F10", KEY.MOD_SHIFT), ("F10", KEY.MOD_CTRL), ("F10", KEY.MOD_ALT), ("F10", KEY.MOD_CTRL | KEY.MOD_SHIFT),
])
def test_a_key_combination_never_saves_or_loads_through_the_bindings(key: str, mods: int) -> None:
    window = _keys_window()
    ran = _press_and_update(window, getattr(KEY, key), mods)
    assert SAVE_AND_LOAD.isdisjoint(ran), ran
    assert not window.save_manager.save_game.called and not window.save_manager.load_game.called


def test_the_plain_keys_and_held_modifier_keys_still_work() -> None:
    window = _keys_window()
    assert _press_and_update(window, KEY.F10, 0) == ["quickload_last_save"]  # (no scene inspector here)
    _press_and_update(window, KEY.F9, 0)
    window.save_manager.load_game.assert_called_once_with("quicksave")
    manager = window.input_controller.manager
    manager.press(KEY.D, KEY.MOD_SHIFT)  # (Shift held while walking: still held, still the move action)
    assert manager.is_key_down(KEY.D) and manager.is_action_down("move_right")


def test_a_chorded_tap_released_before_the_update_still_counts_as_chorded() -> None:
    from engine.input import InputManager

    manager = InputManager()
    manager.bind("quick_load", KEY.F9)
    manager.press(KEY.F9, KEY.MOD_ALT)
    manager.release(KEY.F9)
    manager.update(1 / 60)
    assert not manager.was_action_pressed("quick_load")
    manager.press(KEY.F9, 0)
    manager.release(KEY.F9)
    manager.update(1 / 60)
    assert manager.was_action_pressed("quick_load")


# ------------------------------------------------------------------------------------------- D-8: Continue says so
def test_a_continue_that_cant_look_for_saves_says_so(saves: Path) -> None:
    from engine.ui_overlays import main_menu_overlay

    window = Window(saves)
    window.save_manager.continue_save = MagicMock(side_effect=OSError("disk gone"))  # type: ignore[method-assign]
    with patch("engine.diagnostics.error") as diag, patch.object(main_menu_overlay.logger, "exception") as logged:
        menu = _menu(window)
        items = [action for _label, action in menu._items()]
    assert "continue" not in items
    assert "Error: Couldn't look for a saved game (see the log)" in menu.get_lines()
    assert diag.call_args.args[0] == "main_menu.continue_failed" and "disk gone" in diag.call_args.args[1]
    logged.assert_called_once_with("[Mesh][MainMenu] %s", "Couldn't look for a saved game")  # (with the traceback)


def test_a_continue_whose_save_doesnt_load_keeps_the_menu_and_says_so(saves: Path) -> None:
    _save(saves, "quicksave", 1)
    window = Window(saves)
    menu = _menu(window)
    assert menu._has_continue()
    window.save_manager.load_game = MagicMock(return_value=False)  # type: ignore[method-assign]
    menu._handle_continue()
    assert menu.visible is True
    assert "Error: Couldn't continue: the save didn't load (see the log)" in menu.get_lines()


def test_a_continue_that_raises_keeps_the_menu_and_says_so(saves: Path) -> None:
    from engine.ui_overlays import main_menu_overlay

    _save(saves, "quicksave", 1)
    window = Window(saves)
    menu = _menu(window)
    assert menu._has_continue()
    window.save_manager.load_game = MagicMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]
    with patch("engine.diagnostics.error") as diag, patch.object(main_menu_overlay.logger, "exception") as logged:
        menu._handle_continue()
    assert menu.visible is True and "Error: Couldn't continue (see the log)" in menu.get_lines()
    assert diag.call_args.args[0] == "main_menu.continue_failed" and "boom" in diag.call_args.args[1]
    logged.assert_called_once_with("[Mesh][MainMenu] %s", "Couldn't continue")


# ------------------------------------------------------------------------------------------- S4-D1, #891 P3
def test_new_game_drops_an_older_saves_pending_load(saves: Path) -> None:
    from engine.game_state_controller import reset_session
    from engine.savegame import SaveGameV1, apply_savegame_to_window

    window = Window(saves)
    apply_savegame_to_window(window, SaveGameV1(scene_path="scenes/legacy_room.json", player_x=1.0, player_y=2.0,
                                                 flags={}))
    assert window.session_state.older_save.scene_path  # type: ignore[attr-defined]  # (what an older save's load leaves)
    reset_session(window)
    assert window.session_state.older_save.scene_path is None  # type: ignore[attr-defined]
    assert window.session_state.older_save.player_pos is None  # type: ignore[attr-defined]


def test_a_save_whose_room_is_gone_cant_be_loaded_rather_than_doesnt_exist(saves: Path) -> None:
    from engine.scene_loader import SceneLoader
    from engine.scene_runtime import reload_check

    slot = _save(saves, "slot1", 1)
    _room_gone(slot)
    controller = types.SimpleNamespace(window=types.SimpleNamespace(scene_loader=SceneLoader()))
    _scene, (reason, detail, _errors) = reload_check.read(controller, str(slot))  # type: ignore[misc]
    assert reason == "scene_missing"
    assert detail.startswith("slot1.json can't be loaded (The room 'scenes/gone.json' this save was made in is missing")
    _scene, (reason, detail, _errors) = reload_check.read(controller, str(saves / "nope.json"))  # type: ignore[misc]
    assert (reason, detail.split(" (")[0]) == ("scene_missing", "nope.json doesn't exist")
