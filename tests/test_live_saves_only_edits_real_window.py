"""The legacy editor's Ctrl+S and the console's ``scene save`` write the room and what was edited in it, nothing else.

Until TD4-PS both wrote the scene that was running: every object filled in from its prefab, the whole map frozen into the
room, the camera's zoom, where play had left things, and the game's state, which reset the player's flags, level and
quests on entering the room. An object deleted in the legacy editor was back in the file. Real (hidden) windows, real
keys, new projects from the 2D and the HD-2D template."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from tests._game_window_live import dispose_game_window
from tests.test_room_save_only_edits_real_window import (
    OWN,
    PLAIN,
    ROOM,
    Play,
    _change_the_prefabs_and_check_the_room_follows,
    _entity,
    play,  # noqa: F401  # (a fixture)
    project,  # noqa: F401  # (a fixture)
    pytestmark,  # noqa: F401  # (integration, the gpu lane)
)


class Editor(Play):
    """The legacy editor (``mesh edit`` on a project without a world), open on the room."""

    MODE = "editor"

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.press(self.key.F3, self.key.MOD_SHIFT)  # (debug mode off: it has a Ctrl+S of its own)
        self.editor = self.window.editor_controller
        self.open()

    def open(self) -> None:
        self.press(self.key.F4)
        assert self.editor.active is True

    def save(self) -> dict[str, Any]:
        self.editor._mark_dirty()
        self.press(self.key.S, self.key.MOD_CTRL)
        assert self.editor.scene_dirty is False, "the editor said it did not save"
        return self.read()

    def enter(self) -> None:
        """The room as its file has it, in a new game (room memory would leave out what was removed before)."""
        controller = self.window.game_state_controller
        controller.replace_state(type(controller.state)())
        self.sc.load_scene(ROOM)

    def select(self, entity_id: str) -> Any:
        self.editor.selected_entity = self.sc.debug_find_sprite_by_entity_id(entity_id) or self.editor._find_entity_by_id(entity_id)
        assert self.editor.selected_entity is not None
        return self.editor.selected_entity

    def undo(self) -> None:
        self.press(self.key.Z, self.key.MOD_CTRL)


@pytest.fixture()
def editor(project: Path) -> Iterator[Editor]:  # noqa: F811
    from engine.editor.live_bridge_lifecycle import stop_live_bridge

    opened = Editor(project)
    try:
        yield opened
    finally:
        stop_live_bridge(opened.editor)
        dispose_game_window(opened.window)


def test_opening_the_editor_and_saving_leaves_the_file_byte_for_byte(editor: Editor) -> None:
    before = editor.room.read_bytes()
    editor.window.camera_controller.zoom_state.current = 2.0
    editor.window.set_flag("met_the_guide", True)
    editor.save()
    assert editor.room.read_bytes() == before
    _change_the_prefabs_and_check_the_room_follows(editor.root)


def test_what_play_did_before_the_editor_opened_and_in_a_play_test_is_not_an_edit(editor: Editor) -> None:
    before = editor.room.read_bytes()

    def play_on() -> None:
        editor.sc.apply_entity_mutation(editor.sc.debug_find_sprite_by_entity_id("plain"), x=300.0, y=200.0)
        editor.sc.debug_find_sprite_by_entity_id("own").remove_from_sprite_lists()
        arrow = editor.sc.create_sprite({"id": "arrow", "sprite": "assets/placeholder.png", "x": 1.0, "y": 1.0})
        editor.sc.add_sprite_to_layer(arrow, "entities")
        editor.window.on_update(1 / 60)

    editor.press(editor.key.F4)
    assert editor.editor.active is False
    play_on()
    editor.open()
    editor.save()
    assert editor.room.read_bytes() == before, "played, then opened the editor"
    editor.enter()
    editor.editor.play_from_here()
    play_on()
    editor.press(editor.key.F4)
    assert editor.editor.active is True
    editor.save()
    assert editor.room.read_bytes() == before, "a play-test in the editor"


def test_each_edit_in_the_editor_changes_only_its_own_data_and_undo_takes_it_out_again(editor: Editor) -> None:
    from engine.editor_runtime import ops
    from engine.json_io import write_json_atomic

    start = editor.read()

    def tile() -> None:
        name = start["tilemap"]["tile_layers"][0]["id"]
        assert editor.sc.set_tile(name, 3, 2, 3) is not None

    edits: list[tuple[str, Callable[[], Any], Callable[[dict[str, Any]], Any], tuple[str, ...], bool]] = [
        ("moved", lambda: (editor.select("plain"), ops.nudge_selected(editor.editor, 32, -32)),
         lambda s: _entity(s, "plain").update(x=128.0, y=64.0), ("plain",), True),
        ("deleted", lambda: (editor.select("plain"), ops.delete_selected(editor.editor)),
         lambda s: s["entities"].remove(_entity(s, "plain")), (), True),
        ("deleted, with the room's own values", lambda: (editor.select("own"), ops.delete_selected(editor.editor)),
         lambda s: s["entities"].remove(_entity(s, "own")), ("plain",), True),
        ("painted", tile, lambda s: s["tilemap"]["tile_layers"][0]["tiles"].__setitem__(
            2 * s["tilemap"]["width"] + 3, 3), ("plain",), False),
    ]
    for name, change, expect, follows, undoes in edits:
        editor.enter()
        change()
        expected = copy.deepcopy(start)
        expect(expected)
        assert editor.save() == expected, name
        if "own" in {e.get("id") for e in expected["entities"]}:
            _change_the_prefabs_and_check_the_room_follows(editor.root, crabs=follows)
        saved = editor.room.read_bytes()
        editor.save()
        assert editor.room.read_bytes() == saved, f"{name}: saved twice"
        editor.enter()
        editor.save()
        assert editor.room.read_bytes() == saved, f"{name}: saved, loaded, saved"
        write_json_atomic(editor.room, start)
        if undoes:  # (of a saved edit: a new start, the edit, a save, an undo, a save)
            editor.enter()
            change()
            editor.save()
            ops.undo_last(editor.editor)
            assert editor.save() == start, f"{name}: undone"


def test_an_object_deleted_in_the_editor_is_gone_from_the_file(editor: Editor) -> None:
    from engine.editor_runtime import ops

    for entity_id in ("plain", "own"):
        editor.select(entity_id)
        ops.delete_selected(editor.editor)
        assert entity_id not in [e.get("id") for e in editor.save()["entities"]]


def test_a_play_test_in_the_editor_does_not_move_the_rooms_player(editor: Editor) -> None:
    """It starts at the camera: the next Ctrl+S wrote that as the player's place in the room."""
    player = next(e for e in editor.read()["entities"] if e.get("prefab_id") == "player")
    assert editor.editor.play_from_here() is True
    editor.window.on_update(1 / 60)
    live = editor.sc._find_player_sprite()
    assert (live.center_x, live.center_y) != (player["x"], player["y"]), "the play-test moved nobody: nothing proved"
    editor.press(editor.key.F4)
    assert editor.editor.active is True
    saved = _entity(editor.save(), player["id"])
    assert (saved["x"], saved["y"]) == (player["x"], player["y"])
    assert saved == player


def test_the_editor_in_a_launch_without_a_hold_does_not_lock_its_own_window_out(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """MESH_LEGACY_EDITOR=1 with ``mesh play``: the launch holds no lock, F4's live bridge takes the project's, and the
    window's room saves were refused as another editor's."""
    from engine import project_ownership
    from engine.editor.live_bridge_lifecycle import stop_live_bridge

    monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")
    game = Play(project)
    try:
        assert project_ownership.held_by(game.window) is None
        game.press(game.key.F3, game.key.MOD_SHIFT)
        game.press(game.key.F4)
        assert game.window.editor_controller.active is True and project_ownership.owned(project) is not None
        said: list[str] = []
        monkeypatch.setattr(game.window.console_controller, "log", said.append)
        plain = next(i for i, s in enumerate(game.sc.all_sprites) if getattr(s, "mesh_id", None) == "plain")
        _console(game, "entity", "set", str(plain), "x", "64")
        _console(game, "scene save")
        assert not [line for line in said if "Another Mesh editor has this project open" in line]
        assert _entity(game.read(), "plain")["x"] == 64.0
        stop_live_bridge(game.window.editor_controller)
        assert project_ownership.owned(project) is None and project_ownership.held_by(game.window) is None
        _console(game, "entity", "set", str(plain), "x", "32")
        _console(game, "scene save")  # (under a lock of its own again)
        assert _entity(game.read(), "plain")["x"] == 32.0
    finally:
        stop_live_bridge(game.window.editor_controller)
        dispose_game_window(game.window)


def test_a_room_the_game_cannot_open_is_saved_and_the_message_names_the_fields(editor: Editor) -> None:
    """The editor's lights and background planes have fields the room format lacks. It has always saved such rooms: the
    work isn't lost, and now it says what to take out."""
    from engine.editor.editor_actions import run_editor_action

    said: list[str] = []
    editor.window.player_hud.enqueue_toast = lambda text, **_kw: said.append(text)
    run_editor_action("editor.background_planes.add", editor.editor, editor.window)
    editor.editor._toggle_lights_mode(True)
    editor.editor.lights.handle_lights_mouse_press(120.0, 90.0)
    saved = editor.save()
    assert saved["background_planes"] and "color_rgba" in saved["lights"][-1]
    message = next(text for text in said if text.startswith("Room saved, but"))
    assert "won't open in the game until these are removed" in message
    assert "background_planes" in message and "color_rgba, cookie_id" in message and "(in lights)" in message


def test_an_edit_is_kept_when_the_editor_closes_and_a_play_test_starts_before_the_save(editor: Editor) -> None:
    from engine.editor_runtime import ops

    expected = editor.read()
    editor.select("plain")
    ops.nudge_selected(editor.editor, 32, 0)
    editor.editor._mark_clean()  # (no question about the unsaved room)
    editor.press(editor.key.F4)
    assert editor.editor.active is False
    editor.sc.apply_entity_mutation(editor.sc.debug_find_sprite_by_entity_id("own"), x=5.0, y=5.0)
    editor.open()
    _entity(expected, "plain").update(x=128.0)
    assert editor.save() == expected


# ------------------------------------------------------------------------------------------------ the game's console


def _console(game: Play, *command: str) -> None:
    from engine.console_runtime import handlers_entity, handlers_scene

    name, args = command[0], list(command[1:])
    handler = {"entity": handlers_entity.handle_entity, "spawn": handlers_entity.handle_spawn,
               "spawn_like": handlers_entity.handle_spawn_like, "scene save": handlers_scene.handle_save_scene}[name]
    handler(game.window.console_controller, args)


def _plays_on(game: Play) -> None:
    game.sc.apply_entity_mutation(game.sc.debug_find_sprite_by_entity_id("own"), x=222.0, y=77.0)
    game.window.set_flag("met_the_guide", True)
    game.window.camera_controller.zoom_state.current = 2.0
    game.sc.add_sprite_to_layer(game.sc.create_sprite(
        {"id": "arrow", "name": "Arrow", "sprite": "assets/placeholder.png", "x": 1.0, "y": 1.0}), "entities")
    game.window.on_update(1 / 60)


def test_the_consoles_scene_save_writes_what_was_typed_and_nothing_play_did(play: Play) -> None:  # noqa: F811
    start, before = play.read(), play.room.read_bytes()
    _plays_on(play)
    _console(play, "scene save")
    assert play.room.read_bytes() == before
    plain = play.sc.debug_find_sprite_by_entity_id("plain")
    index = str(list(play.sc.all_sprites).index(plain))
    _console(play, "entity", "set", index, "pos", "64", "32")
    _console(play, "entity", "set", index, "scale", "2")
    _console(play, "entity", "set", index, "tag", "friend")
    _console(play, "spawn", "assets/placeholder.png", "200", "60")
    _console(play, "spawn_like", index, "230", "60")
    _console(play, "entity", "set", "Arrow", "x", "9")  # (play made it: not the room's)
    play.window.on_update(1 / 60)
    _console(play, "scene save", str(play.room))
    expected = copy.deepcopy(start)
    _entity(expected, "plain").update(x=64.0, y=32.0, scale=2.0, tag="friend")
    saved = play.read()
    spawned = saved["entities"].pop(-2)
    assert (spawned.pop("name")[:8], spawned) == ("spawned_", {"sprite": "assets/placeholder.png", "x": 200.0, "y": 60.0})
    expected["entities"].append({**_entity(expected, "plain"), "id": "plain__dup1", "x": 230.0, "y": 60.0})
    assert saved == expected
    play.window.reload_scene_from_disk()
    _console(play, "scene save")
    assert play.read()["entities"][-1] == expected["entities"][-1]


def test_the_consoles_scene_save_after_loading_a_save_writes_the_room(play: Play) -> None:  # noqa: F811
    before = play.room.read_bytes()
    _plays_on(play)
    play.slot("slot_1")
    assert play.window.save_manager.load_game("slot_1") is True
    play.window.on_update(1 / 60)
    _console(play, "scene save")
    assert play.room.read_bytes() == before
    index = str(list(play.sc.all_sprites).index(play.sc.debug_find_sprite_by_entity_id("own")))
    _console(play, "entity", "set", index, "x", "50")
    _console(play, "scene save")
    expected = {**OWN, "x": 50.0}
    assert _entity(play.read(), "own") == expected and _entity(play.read(), "plain") == PLAIN


def test_the_consoles_scene_save_to_another_path_is_still_a_copy_of_the_running_scene(play: Play) -> None:  # noqa: F811
    import json

    before = play.room.read_bytes()
    _plays_on(play)
    copy_ = play.root / "copy.json"
    _console(play, "scene save", str(copy_))
    running = json.loads(copy_.read_text(encoding="utf-8"))
    assert _entity(running, "own")["x"] == 222.0 and running["state"]["flags"]["met_the_guide"] is True
    assert play.room.read_bytes() == before
