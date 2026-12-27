"""The Controls page's rules (Settings, Controls: engine.settings.SavedKeys.choose), without a window: which keys an
action can have, what happens to the action that had the key, and what is kept."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from engine import input_hints
from engine.action_runtime.registry import list_actions
from engine.input import InputManager
from engine.input_runtime.bindings import FIXED_ACTIONS, PLAYER_ACTIONS, key_words, taken_keys
from engine.input_runtime.capture_key_router_model import build_route_table
from engine.input_runtime.capture_runtime_focus_model import SCOPE_GLOBAL
from engine.settings import SavedKeys, SettingsV1, load_settings
from tests._typing import as_any

pytestmark = [pytest.mark.fast]

KEY = optional_arcade.arcade.key
# Actions no player uses: the developers' and the old editor's, and two that need no key of their own (save_game is
# Ctrl+F5, quickload_last_save is Ctrl+F7).
NOT_LISTED = {"toggle_editor", "toggle_dev_browser", "toggle_variant_picker", "toggle_shadowmask", "toggle_shadowcast_debug",
              "editor_dialogue", "editor_animation", "editor_tile", "editor_lights", "save_game", "quickload_last_save"}


@pytest.fixture(autouse=True)
def _nobodys_keys() -> Iterator[None]:
    yield
    input_hints.set_own_keys({})
    input_hints.clear_keyboard_hints()


def _game(path: Path, **extra: int) -> tuple[InputManager, SavedKeys]:
    """The engine's own keys and ``extra`` ones, started on the file at ``path``."""
    manager = InputManager()
    manager.bind_default_actions(optional_arcade.arcade)
    for action, key in extra.items():
        manager.bind(action, key)
    return manager, SavedKeys(manager, None, load_settings(path), path)


def _keys(manager: InputManager, action: str) -> list[int]:
    return manager.get_bindings().get(action, [])


def test_every_action_is_the_players_or_named_here() -> None:
    assert set(PLAYER_ACTIONS) | NOT_LISTED == set(list_actions()) and not set(PLAYER_ACTIONS) & NOT_LISTED
    assert set(FIXED_ACTIONS) <= set(PLAYER_ACTIONS)


def test_no_key_of_the_dispatcher_or_the_router_can_be_chosen() -> None:
    """Both hotkey layers above the bindings, as the collision test reads them."""
    from tests.test_hotkey_layer_collisions_contract import _layer1

    branches = {branch.key for branch in _layer1() if branch.accepts(0)}
    routes = {route.combo.key for route in build_route_table()
              if route.scope == SCOPE_GLOBAL and not route.combo.mods and route.combo.key != KEY.E}  # (E: passed on)
    assert KEY.ESCAPE in branches and KEY.P in routes
    assert not {key_words(key) for key in (branches | routes) - taken_keys()}


def test_the_listed_actions_are_those_the_game_gives_a_key(tmp_path: Path) -> None:
    manager, saved = _game(tmp_path / "keys.json")
    assert [row[0] for row in saved.rows()] == list(PLAYER_ACTIONS)
    manager.unbind("attack", KEY.SPACE)  # (config.json: "attack": [])
    rows = {action: keys for action, _words, keys in saved.rows()}
    assert "attack" not in rows and "toggle_editor" not in rows
    assert (rows["move_up"], rows["interact"], rows["pause_menu"]) == ("W, Up", "E", "Esc")


def test_a_key_is_changed_kept_and_read_at_the_next_start(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    path.write_text(json.dumps({"keybinds": {"move_up": KEY.I}, "music_volume": 0.2, "more": [1]}), encoding="utf-8")
    manager, saved = _game(path)
    assert saved.choose("interact", KEY.F, {}) == (True, "Talk / use is now F.")
    assert _keys(manager, "interact") == [KEY.F] and _keys(manager, "move_up") == [KEY.I], "the old one stays"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "keybinds": {"move_up": KEY.I, "interact": KEY.F}, "music_volume": 0.2, "more": [1]}
    assert load_settings(path).keybinds == {"move_up": KEY.I, "interact": KEY.F}, "in the format old games read"
    input_hints.set_own_keys({})
    again, _saved = _game(path)
    assert again.get_bindings() == manager.get_bindings() and input_hints.key_text("interact", "E") == "F"


def test_the_action_that_had_the_key_gets_the_other_one(tmp_path: Path) -> None:
    manager, saved = _game(tmp_path / "keys.json")
    done, told = saved.choose("attack", KEY.E, {})
    assert done and told == "Attack is now E. Talk / use is now Space."
    assert (_keys(manager, "attack"), _keys(manager, "interact")) == ([KEY.E], [KEY.SPACE])
    done, told = saved.choose("show_inventory", KEY.W, {})
    assert done and told == "Inventory is now W. Walk up is now Up.", "one that has a second key keeps that"
    assert _keys(manager, "move_up") == [KEY.UP]


def test_nothing_changes_when_the_key_is_its_own_already(tmp_path: Path) -> None:
    manager, saved = _game(tmp_path / "keys.json")
    before = manager.get_bindings()
    assert saved.choose("move_up", KEY.UP, {}) == (True, "Walk up is on Up already.")
    assert manager.get_bindings() == before and not saved.differ() and not (tmp_path / "keys.json").exists()


@pytest.mark.parametrize(("key", "why"), [
    (KEY.ESCAPE, "Esc is a key of the game itself."), (KEY.P, "P is a key of the game itself."),
    (KEY.F5, "F5 is a key of the game itself."), (KEY.ENTER, "is a key of the game itself."),
    (KEY.LCTRL, "Left Ctrl is a key of the game itself."), (KEY.K, "K is the key for sing loudly."),
    (KEY.G, "G is the key for Guard."), (1 << 40, "That key can't be used.")])
def test_a_key_that_is_not_free_is_refused_and_named(tmp_path: Path, key: int, why: str) -> None:
    manager, saved = _game(tmp_path / "keys.json", sing_loudly=KEY.K)
    before = manager.get_bindings()
    done, told = saved.choose("attack", key, {KEY.G: "Guard"})
    assert not done and why in told and "another" in told
    assert manager.get_bindings() == before and not (tmp_path / "keys.json").exists()


def test_the_developers_keys_give_way_now_and_at_the_next_start(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    manager, saved = _game(path, toggle_variant_picker=KEY.V)
    assert saved.choose("attack", KEY.V, {})[0]
    again, _saved = _game(path, toggle_variant_picker=KEY.V)
    for keys in (manager, again):
        assert _keys(keys, "attack") == [KEY.V] and _keys(keys, "toggle_variant_picker") == []
    assert saved.forget() and _keys(manager, "toggle_variant_picker") == [KEY.V] and _keys(manager, "attack") == [KEY.SPACE]


def test_whatever_is_chosen_every_action_keeps_a_key_of_its_own(tmp_path: Path) -> None:
    """Every listed action on every key another has, one after the other: nobody loses a way to walk, talk or pause, no
    key does two things, and a new start gives the same keys."""
    path = tmp_path / "keys.json"
    manager, saved = _game(path)
    everything = sorted({key for keys in manager.get_bindings().values() for key in keys} | {KEY.K, KEY.LSHIFT, KEY.KEY_1})
    listed = [action for action in PLAYER_ACTIONS if action not in FIXED_ACTIONS]
    for action in listed:
        for key in everything:
            saved.choose(action, key, {})
            now = manager.get_bindings()
            held = [k for a in listed for k in now.get(a, [])]
            assert all(now.get(a) for a in PLAYER_ACTIONS) and len(held) == len(set(held)), (action, key_words(key))
            assert KEY.ESCAPE in now["pause_menu"] and not set(held) & taken_keys()
    again, _saved = _game(path)
    assert {a: k for a, k in again.get_bindings().items() if a in PLAYER_ACTIONS} == {
        a: k for a, k in manager.get_bindings().items() if a in PLAYER_ACTIONS}
    assert saved.forget() and manager.get_bindings() == _game(tmp_path / "none.json")[0].get_bindings()


def test_a_file_that_cant_be_written_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager, saved = _game(tmp_path / "keys.json")

    def refuse(_path: Path, _payload: dict[str, Any]) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("engine.settings._write_json_atomic", refuse)
    done, told = saved.choose("attack", KEY.F, {})
    assert done and "Not saved" in told and _keys(manager, "attack") == [KEY.F]
    assert saved.differ(), "the row that puts them back is there"


def test_a_damaged_file_is_set_aside_not_written_over(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    for n, damaged in enumerate(('{"keybinds": {"att', "[1, 2]")):
        path.write_text(damaged, encoding="utf-8")
        manager, saved = _game(path)
        assert saved.choose("attack", KEY.F, {})[0] and load_settings(path).keybinds == {"attack": KEY.F}
        assert (tmp_path / f"keys.json.invalid{'.1' if n else ''}").read_text(encoding="utf-8") == damaged


def test_a_key_an_update_gave_something_else_too_is_said_and_still_counts(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    _manager, saved = _game(path)
    saved.choose("attack", KEY.K, {})
    assert saved.clash() == ""
    updated, saved = _game(path, dash=KEY.K, show_quests=KEY.K)
    assert _keys(updated, "attack") == [KEY.K] and _keys(updated, "dash") == [KEY.K], "his choice counts, nothing is dead"
    assert saved.clash().startswith("K is on Attack and Quest Log and dash: ")
    saved.choose("attack", KEY.F, {})
    assert saved.clash() == ""
    _again, saved = _game(path, dash=KEY.F)
    assert saved.clash() and saved.forget() and saved.clash() == ""


def test_the_key_of_a_fixed_action_is_refused(tmp_path: Path) -> None:
    manager, saved = _game(tmp_path / "keys.json", quick_save=KEY.K)  # (a game that saves with K as well)
    done, told = saved.choose("show_inventory", KEY.K, {})
    assert not done and "K is the key for Quick save." in told and KEY.K in _keys(manager, "quick_save")


def test_a_game_without_the_page_has_its_own_keys(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from engine.ui_overlays.pause_menu import PauseMenu

    path = tmp_path / "keys.json"
    _game(path)[1].choose("attack", KEY.F, {})
    kept = path.read_text(encoding="utf-8")
    manager, saved = _game(path)
    menu = PauseMenu.__new__(PauseMenu)
    menu.window, menu._saved_keys = as_any(SimpleNamespace()), None
    menu.saved_keys = saved
    assert _keys(manager, "attack") == [KEY.F]
    menu.saved_keys = None
    assert _keys(manager, "attack") == [KEY.SPACE] and input_hints.key_text("attack", "Space") == "Space"
    assert menu.saved_keys is None and path.read_text(encoding="utf-8") == kept, "the file is left alone"


SKILLS = {"behaviours": ["AutoAttack"], "behaviour_config": {"AutoAttack": {"heavy_key": "G", "guard_key": ""}}}
HERO = {"id": "hero", "display_name": "Hero", "tags": [], "entity": SKILLS}


@pytest.mark.parametrize(("prefabs", "rooms", "keys"), [
    ([], [{"name": "Player"}], {}),
    ([HERO], [], {KEY.G: "Heavy Strike"}),
    ([], [{"name": "Player", "behaviours": ["AutoAttack"]}], {KEY.F: "Heavy Strike", KEY.LSHIFT: "Guard"}),
    ([HERO], [{"prefab_id": "hero", "behaviour_config": {"AutoAttack": {"heavy_key": "T"}}}],
     {KEY.G: "Heavy Strike", KEY.T: "Heavy Strike", KEY.LSHIFT: "Guard"}),  # (the room's config instead of the prefab's)
])
def test_the_skills_keys_are_known_from_the_games_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefabs: list[Any],
                                                        rooms: list[Any], keys: dict[int, str]) -> None:
    """Before the player has learned them, and where no player is (the title screen)."""
    from engine import prefabs as engine_prefabs
    from engine.behaviours import auto_attack
    from engine.paths import reset_path_caches

    (tmp_path / "assets").mkdir()
    (tmp_path / "packs" / "a" / "scenes").mkdir(parents=True)
    (tmp_path / "config.json").write_text(json.dumps({"content_roots": ["."]}), encoding="utf-8")
    (tmp_path / "assets" / "prefabs.json").write_text(json.dumps(prefabs), encoding="utf-8")
    (tmp_path / "packs" / "a" / "scenes" / "room.json").write_text(json.dumps({"entities": rooms}), encoding="utf-8")
    (tmp_path / "packs" / "a" / "scenes" / "broken.json").write_text('{"AutoAttack"', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.setattr(engine_prefabs, "_instance", engine_prefabs.PrefabManager())
    reset_path_caches()
    try:
        assert auto_attack.skill_keys_of_the_game() == keys
    finally:
        reset_path_caches()


def test_an_exported_games_keys_are_in_its_players_own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never in its installation; the file it kept there before counts until the player's own says something of keys."""
    from engine.save_runtime import storage
    from engine.settings import resolve_settings_path

    game, home = tmp_path / "game", tmp_path / "home"
    game.mkdir()
    (game / "config.json").write_text(json.dumps({"title": "Game", "game_id": "game-1"}), encoding="utf-8")
    monkeypatch.chdir(game)
    monkeypatch.setenv("MESH_REPO_ROOT", str(game))
    monkeypatch.setenv("MESH_USER_DATA_HOME", str(home))
    monkeypatch.delenv("MESH_SETTINGS_PATH", raising=False)
    old = game / "artifacts" / "settings.json"
    assert resolve_settings_path().resolve() == old.resolve(), "a project's: as before"
    (game / storage.EXPORT_MARKER).write_text("{}", encoding="utf-8")
    own = home / storage.PUBLISHER_DIR / "game-1" / "keys.json"
    assert resolve_settings_path() == own and load_settings().keybinds == {}
    old.parent.mkdir()
    old.write_text(json.dumps({"keybinds": {"attack": KEY.K}, "music_volume": 0.2}), encoding="utf-8")
    was = old.read_bytes()
    assert load_settings(own).keybinds == {"attack": KEY.K}

    def start() -> tuple[InputManager, SavedKeys]:
        manager = InputManager()
        manager.bind_default_actions(optional_arcade.arcade)
        return manager, SavedKeys(manager, None, load_settings())

    assert start()[1].choose("interact", KEY.F, {})[0]
    assert json.loads(own.read_text(encoding="utf-8")) == {"keybinds": {"attack": KEY.K, "interact": KEY.F}}
    assert start()[1].forget() and _keys(start()[0], "attack") == [KEY.SPACE], "put back: the old file doesn't count again"
    own.write_text("{", encoding="utf-8")
    assert _keys(start()[0], "attack") == [KEY.K], "a damaged one says nothing"
    assert old.read_bytes() == was


def test_keys_in_words() -> None:
    names = {KEY.E: "E", KEY.KEY_1: "1", KEY.SPACE: "Space", KEY.UP: "Up", KEY.LSHIFT: "Left Shift", KEY.ESCAPE: "Esc",
             KEY.TAB: "Tab", KEY.NUM_4: "Num 4", KEY.F5: "F5", KEY.SEMICOLON: ";"}
    assert {key: key_words(key) for key in names} == names


def test_a_text_is_as_written_until_the_key_is_changed(tmp_path: Path) -> None:
    manager, saved = _game(tmp_path / "keys.json")
    assert input_hints.key_text("show_quests", "Q") == "Q" and input_hints.is_key_of("show_quests", KEY.J, KEY.Q, KEY.J)
    saved.choose("show_quests", KEY.L, {})
    assert input_hints.key_text("show_quests", "Q") == "L" and input_hints.get_action_hint("show_quests", "keyboard") == "L"
    assert input_hints.is_key_of("show_quests", KEY.L, KEY.Q) and not input_hints.is_key_of("show_quests", KEY.Q, KEY.Q)
    saved.forget()
    assert input_hints.key_text("show_quests", "Q") == "Q"
    assert SavedKeys(manager, None, SettingsV1()).differ() is False
