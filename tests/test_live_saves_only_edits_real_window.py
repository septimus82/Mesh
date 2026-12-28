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
)
from tests.test_room_save_only_edits_real_window import pytestmark as _gpu_lane

pytestmark = [*_gpu_lane, pytest.mark.filterwarnings("ignore:.*draw_text is an extremely slow function.*")]  # (as main.py does)


class Editor(Play):
    """The legacy editor (``mesh edit`` on a project without a world), open on the room."""

    MODE = "editor"
    SIZE = (900, 600)  # (its panels need more than 640, and CI's desktops may be 1024 by 768)

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.press(self.key.F3, self.key.MOD_SHIFT)  # (debug mode off: it has a Ctrl+S of its own)
        self.editor = self.window.editor_controller
        self.open()

    def open(self) -> None:
        self.press(self.key.F4)
        assert self.editor.active is True

    def save(self, *, all_of_it: bool = True) -> dict[str, Any]:
        self.editor._mark_dirty()
        self.press(self.key.S, self.key.MOD_CTRL)
        assert self.editor.scene_dirty is not all_of_it, f"the editor said: {self.said()}"
        return self.read()

    def said(self) -> str:
        """The messages the editor draws now, as they stand on the screen (a long one on several lines)."""
        from engine.ui_overlays import editor_feedback_overlay as overlay

        drawn: list[str] = []
        real = overlay.draw_text_cached
        try:
            setattr(overlay, "draw_text_cached", lambda text, *a, **kw: (drawn.append(text), real(text, *a, **kw)))
            self.window.dispatch_event("on_draw")
        finally:
            setattr(overlay, "draw_text_cached", real)
        return " ".join(drawn)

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


def test_the_editors_own_planes_and_lights_are_saved_and_the_game_can_open_them(editor: Editor) -> None:
    """The editor's lights and background planes have fields the room format used to lack (it saved such rooms and said
    what to take out). The format has them now: the room is saved with them, and nothing says it won't open."""
    from engine.editor.editor_actions import run_editor_action
    from engine.schema_validation import not_in_the_format

    run_editor_action("editor.background_planes.add", editor.editor, editor.window)
    editor.editor._toggle_lights_mode(True)
    editor.editor.lights.handle_lights_mouse_press(120.0, 90.0)
    saved = editor.save()
    assert saved["background_planes"] and "color_rgba" in saved["lights"][-1]
    assert not_in_the_format(saved, "scene.schema.json") == ""
    message = editor.said()
    assert "won't open in the game" not in message
    assert "Scene saved" in message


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


def _nudge(editor: Editor, entity_id: str, dx: float = 32) -> None:
    from engine.editor_runtime import ops

    editor.select(entity_id)
    ops.nudge_selected(editor.editor, dx, 0)


def _contact_shadow(editor: Editor) -> None:
    from engine.editor.editor_actions_parts import hd2d_actions

    editor.select("own")
    setattr(editor.editor, "_primary_selected_id", "own")
    hd2d_actions._action_toggle_entity_shadow_contact_enabled(editor.window)


def test_edits_are_saved_after_a_tool_that_replaces_the_running_scene(editor: Editor) -> None:
    """A look that was previewed, or one object's: every later save left everything out, and said "Scene saved"."""
    from engine.editor_runtime import ops
    from engine.json_io import write_json_atomic

    start = editor.read()

    def preview() -> None:
        assert editor.editor.hd2d.preview_preset("soft") is True
        editor.editor.hd2d.cancel_preview()

    for tool, all_of_it in ((preview, True), (lambda: _contact_shadow(editor), False)):
        write_json_atomic(editor.room, start)
        editor.enter()
        expected = copy.deepcopy(start)
        _nudge(editor, "plain")
        scene = editor.sc.loaded_scene_data
        tool()
        assert editor.sc.loaded_scene_data is not scene, "the tool replaces nothing: nothing proved"
        _nudge(editor, "plain")
        name = start["tilemap"]["tile_layers"][0]["id"]
        assert editor.sc.set_tile(name, 3, 2, 3) is not None
        _entity(expected, "plain").update(x=160.0)
        expected["tilemap"]["tile_layers"][0]["tiles"][2 * start["tilemap"]["width"] + 3] = 3
        assert editor.save(all_of_it=all_of_it) == expected
        editor.select("plain")
        ops.delete_selected(editor.editor)
        expected["entities"].remove(_entity(expected, "plain"))
        assert editor.save(all_of_it=all_of_it) == expected


def test_a_change_the_editor_cannot_save_is_named_until_the_room_is_loaded_again(editor: Editor) -> None:
    before = editor.room.read_bytes()
    _contact_shadow(editor)

    def names_it() -> None:
        editor.editor.feedback.clear()
        editor.save(all_of_it=False)
        assert "Room saved without these changes: own: shadow_contact_enabled" in editor.said()
        assert "Scene saved" not in editor.said() and editor.room.read_bytes() == before

    names_it()
    names_it()  # (again: it is still not in the file)
    editor.editor._mark_clean()
    editor.editor.play_from_here()
    editor.press(editor.key.F4)
    names_it()
    editor.editor._mark_clean()
    editor.press(editor.key.F4)
    editor.open()
    names_it()
    editor.enter()
    editor.editor.feedback.clear()
    editor.save()
    assert "without these changes" not in editor.said()
    assert "Nothing to save" in editor.said(), "nor does it say that something was saved"


def test_edits_are_saved_after_a_tool_that_rebuilds_the_room_and_never_dropped_in_silence(editor: Editor) -> None:
    expected = editor.read()
    assert editor.sc.debug_apply_authored_scene_payload(copy.deepcopy(editor.sc.get_authored_scene_payload())) is True
    _nudge(editor, "plain")
    _entity(expected, "plain").update(x=128.0)
    assert editor.save() == expected
    # A tool that edits the room's objects themselves (a renamed asset does): the next edit still finds its own.
    def heroes(scene: dict[str, Any]) -> None:
        scene["entities"] = [{**e, "tag": "hero"} for e in scene["entities"]]

    for scene in (editor.sc.loaded_scene_data, editor.sc._loaded_scene_source_data):
        heroes(scene)
    _nudge(editor, "plain")
    _entity(expected, "plain").update(x=160.0)
    for entity in expected["entities"]:
        entity["tag"] = "hero"
    assert editor.save() == expected
    # Something put other objects, or another room, in the place of the ones that were there.
    room = editor.sc._loaded_scene_source_data
    for lost in (lambda: room.update(entities=copy.deepcopy(room["entities"])),
                 lambda: setattr(editor.sc, "_loaded_scene_source_data", copy.deepcopy(room))):
        lost()
        _nudge(editor, "plain")
        _entity(expected, "plain")["x"] += 32.0
        assert editor.save() == expected


def test_a_renamed_object_is_saved_and_an_undone_edit_leaves_the_file_as_it_was(editor: Editor) -> None:
    from engine.editor_runtime import ops
    from engine.json_io import write_json_atomic

    start = editor.read()
    loot = [{"name": "Loot", "sprite": "assets/placeholder.png", "x": x, "y": 40, "scale": 1.0, "tag": tag}
            for x, tag in ((40, "gold"), (72, "silver"))]
    start["entities"] += loot
    write_json_atomic(editor.room, start)
    before = editor.room.read_bytes()
    editor.enter()
    expected = copy.deepcopy(start)
    sprite = next(s for s in editor.sc.all_sprites if s.center_x == 40.0)
    editor.editor.selected_entity = sprite
    editor.editor.hierarchy_active = True
    assert editor.editor.hierarchy.begin_hierarchy_rename() is True
    editor.editor.hierarchy_rename_buffer = "Chest"
    assert editor.editor.hierarchy.commit_hierarchy_rename() is True
    gold = next(e for e in expected["entities"] if e.get("tag") == "gold")
    gold["name"] = "Chest"
    del gold["scale"]  # (a room is written without defaults, where it changes)
    assert editor.save() == expected
    editor.undo()
    editor.save()
    assert editor.room.read_bytes() == before
    # Two deletes, both undone: each is back in its place, with what the room had written out.
    for x, y in ((160.0, 96.0), (40.0, 40.0)):
        editor.editor.selected_entity = next(s for s in editor.sc.all_sprites if (s.center_x, s.center_y) == (x, y))
        ops.delete_selected(editor.editor)
    editor.save()
    assert editor.read()["entities"] == [*start["entities"][:-3], start["entities"][-1]]
    editor.undo()
    editor.undo()
    editor.save()
    assert editor.room.read_bytes() == before


def _prefabs(root: Path, change: Callable[[dict[str, Any]], Any]) -> None:
    import json

    from engine.prefabs import get_prefab_manager

    path = root / "assets/prefabs.json"
    prefabs = json.loads(path.read_text(encoding="utf-8"))
    change(next(p for p in prefabs if p["id"] == "crab")["entity"])
    path.write_text(json.dumps(prefabs), encoding="utf-8")
    get_prefab_manager().load(force=True)


@pytest.mark.parametrize("in_the_list", [False, True])
def test_a_behaviours_setting_is_saved_alone_and_undone_without_a_trace(editor: Editor, in_the_list: bool) -> None:
    """The room got the prefab's whole behaviour list with it, and kept that and the prefab's own value after an undo. It
    needs the list only where the prefab's list sets that very setting (the list wins over ``behaviour_config``)."""
    behaviours: list[Any] = ["Health", "Dialogue"]
    if in_the_list:
        behaviours[0] = {"type": "Health", "params": {"max_hp": 5}}
    _prefabs(editor.root, lambda crab: crab.update(behaviours=behaviours, behaviour_config={
        **({} if in_the_list else {"Health": {"max_hp": 5}}), "Dialogue": {"lines": ["Clack."]}}))
    start, before = editor.read(), editor.room.read_bytes()
    editor.enter()
    editor.select("plain")
    editor.editor.inspector.update_param("Health", "max_hp", 7)
    saved = editor.save()
    plain = _entity(saved, "plain")
    assert plain.pop("behaviour_config") == {"Health": {"max_hp": 7}}, "only this one: the others follow the prefab"
    given = plain.pop("behaviours", None)
    assert (given is not None) is in_the_list and plain == _entity(start, "plain")
    editor.enter()
    crab = editor.sc.debug_find_sprite_by_entity_id("plain")
    assert next(b for b in crab.mesh_behaviours_runtime if type(b).__name__ == "Health").max_hp == 7, "and it takes effect"
    editor.room.write_bytes(before)
    editor.enter()
    editor.select("plain")
    editor.editor.inspector.update_param("Health", "max_hp", 7)
    editor.save()
    editor.undo()
    editor.save()
    assert editor.room.read_bytes() == before


def _by_ai(editor: Editor, **op: Any) -> None:
    done = editor.editor.live_ops.apply_live_op(op)
    assert done["ok"] is True, done


def _inspector(editor: Editor, entity_id: str, field: str, *symbols: int) -> None:
    """Keys pressed on a row of the Inspector."""
    from engine.editor.components_model import build_components
    from engine.editor.entity_panels import get_component_inspector_row_count, resolve_component_inspector_selection

    sprite = editor.select(entity_id)
    setattr(editor.editor, "_primary_entity_id", entity_id)
    editor.editor.panels.right_tab = "Inspector"
    inspector = editor.editor.inspector
    components = build_components(inspector.get_selected_entity_json_for_inspector(), sprite)
    for row in range(get_component_inspector_row_count(components, include_add_row=True)):
        if (resolve_component_inspector_selection(components, row) or {}).get("field_key") == field:
            setattr(editor.editor, "_component_inspector_index", row)
            break
    else:
        raise AssertionError(f"the Inspector has no {field} for {entity_id}")
    for symbol in symbols:
        assert inspector.handle_component_inspector_v1_input(symbol, 0) is True


def _with_a_lamp(editor: Editor) -> dict[str, Any]:
    from engine.json_io import write_json_atomic

    start = editor.read()
    start["entities"].append({"id": "lamp", "name": "Lamp", "sprite": "assets/placeholder.png", "x": 40, "y": 40,
                              "behaviours": ["LightSource"]})
    write_json_atomic(editor.room, start)
    editor.enter()
    return start


def test_a_shape_or_opacity_that_was_undone_or_taken_off_is_not_in_the_file(editor: Editor) -> None:
    """The undone shape stayed in the file: an invisible wall in the game, and "Nothing to save"."""
    from engine.json_io import write_json_atomic

    start, shape = editor.read(), [[0.0, 0.0], [8.0, 0.0], [8.0, 8.0]]

    def draw(field: str, points: list[Any]) -> Callable[[], None]:
        def tool() -> None:
            sprite = editor.select("plain")
            before = sprite.mesh_entity_data.get(field)
            editor.editor.shape.apply_shape_payload(sprite, field, points)
            editor.editor._push_command({"type": "EditShapes", "entity_id": "plain", "entity_name": "Crab",
                                         "before": {field: before}, "after": {field: points}})
        return tool

    before = editor.room.read_bytes()
    edits: list[tuple[str, Any, Callable[[], None]]] = [
        ("collision_poly", shape, draw("collision_poly", shape)), ("occluder_poly", shape, draw("occluder_poly", shape)),
        ("alpha", 0.5, lambda: _by_ai(editor, type="set_entity_alpha", entity_id="plain", alpha=0.5,
                                      expected_current_alpha={"present": False, "effective": 1.0}))]
    for field, value, tool in edits:
        editor.enter()
        tool()
        assert _entity(editor.save(), "plain")[field] == value
        editor.undo()
        editor.save()
        assert editor.room.read_bytes() == before, field
    with_shape = copy.deepcopy(start)
    _entity(with_shape, "plain")["collision_poly"] = shape
    write_json_atomic(editor.room, with_shape)
    editor.enter()
    draw("collision_poly", [])()
    assert editor.save() == start, "a shape the room had"


def test_a_room_is_saved_after_one_of_its_pictures_was_renamed(editor: Editor) -> None:
    """After that no save went through ("Room not saved: 2140236586816"), and the file kept the old path."""
    from engine.json_io import write_json_atomic

    start = editor.read()
    picture = editor.root / "assets/sprites/chest.png"
    picture.write_bytes(next((editor.root / "assets/sprites").rglob("*.png")).read_bytes())
    start["entities"].append({"id": "chest", "name": "Chest", "sprite": "assets/sprites/chest.png", "x": 40, "y": 40})
    write_json_atomic(editor.room, start)
    editor.enter()
    expected = copy.deepcopy(start)
    for x, name in ((72.0, "box.png"), (104.0, "crate.png")):
        _nudge(editor, "chest")
        assert editor.editor.project_explorer_actions.reveal_path(_entity(editor.read(), "chest")["sprite"])
        assert editor.editor.file_ops.safe_rename_selected_asset(name)
        _entity(expected, "chest").update(x=x, sprite=f"assets/sprites/{name}")
        assert editor.save() == expected


def test_the_inspectors_edits_are_in_the_file(editor: Editor) -> None:
    """A light's offset was lost and the editor said it was saved; a place typed there was saved and it said it wasn't."""
    from engine.editor.inspector_components_model import _set_nested_value

    start, key = _with_a_lamp(editor), editor.key
    _inspector(editor, "lamp", "x", key.RIGHT)
    x = editor.sc.debug_find_sprite_by_entity_id("lamp").center_x
    assert x != 40.0
    expected = copy.deepcopy(start)
    _entity(expected, "lamp").update(x=x)
    assert editor.save() == expected
    inspector = editor.editor.inspector  # (the other of its two lists of fields)
    data = copy.deepcopy(inspector.get_selected_entity_json_for_inspector())
    inspector.apply_inspector_entity_update(
        _set_nested_value(data, "behaviour_config.LightSource.offset_x", 3.0), "behaviour_config.LightSource.offset_x")
    saved = _entity(editor.save(), "lamp")
    assert saved["behaviour_config"]["LightSource"]["offset_x"] == 3.0
    editor.enter()
    lamp = editor.sc.debug_find_sprite_by_entity_id("lamp")
    light = next(b for b in lamp.mesh_behaviours_runtime if b.mesh_behaviour_type == "LightSource")
    assert light.config["offset_x"] == saved["behaviour_config"]["LightSource"]["offset_x"] and lamp.center_x == x


def test_two_tools_that_each_changed_a_setting_of_one_behaviour_are_both_saved(editor: Editor) -> None:
    """One changes the object, the other only its entry in the running scene: the second's was dropped in silence."""
    from engine.editor.inspector_components_model import _set_nested_value

    def by_the_inspector(field: str, value: Any) -> None:
        sprite = editor.select("lamp")
        setattr(editor.editor, "_primary_entity_id", sprite.mesh_entity_data["id"])
        inspector = editor.editor.inspector
        data = copy.deepcopy(inspector.get_selected_entity_json_for_inspector())
        inspector.apply_inspector_entity_update(_set_nested_value(data, field, value), field)

    _with_a_lamp(editor)
    editor.select("lamp")
    editor.editor.inspector.update_param("LightSource", "radius", 162.0)
    by_the_inspector("behaviour_config.LightSource.offset_x", 9.0)
    saved = _entity(editor.save(), "lamp")
    assert saved["behaviour_config"] == {"LightSource": {"radius": 162.0, "offset_x": 9.0}}
    # Both changed the same one, to two values: the object's is saved, and the Inspector's is named.
    by_the_inspector("behaviour_config.LightSource.radius", 50.0)
    assert _entity(editor.save(all_of_it=False), "lamp") == saved
    assert "lamp: behaviour_config.LightSource.radius (the object itself was changed to another value" in editor.said()


def test_an_edit_that_cannot_be_saved_is_named_for_a_new_object_too_and_not_for_a_deleted_one(editor: Editor) -> None:
    from engine.editor.editor_actions_parts import hd2d_actions
    from engine.editor_runtime import ops

    _by_ai(editor, type="add_entity_from_prefab", prefab_id="crab", id="new_crab", x=60.0, y=60.0)
    label = "new_crab"
    _console(editor, "entity", "set", str(list(editor.sc.all_sprites).index(editor.select(label))), "tag", "friend")
    setattr(editor.editor, "_primary_selected_id", label)
    hd2d_actions._action_toggle_entity_shadow_contact_enabled(editor.window)
    saved = editor.save(all_of_it=False)
    assert f"{label}: shadow_contact_enabled" in editor.said() and _entity(saved, label)["tag"] == "friend"
    editor.select(label)
    ops.delete_selected(editor.editor)
    assert label not in [e.get("id") for e in editor.save()["entities"]]


def test_a_copy_has_the_name_and_the_edits_it_is_shown_with(editor: Editor) -> None:
    from engine.editor_runtime import ops

    _with_a_lamp(editor)
    editor.editor._apply_entity_rename(editor.select("lamp"), "Lantern")
    editor.editor.inspector.update_param("LightSource", "offset_x", 5.0)
    _console(editor, "spawn_like", str(list(editor.sc.all_sprites).index(editor.sc.debug_find_sprite_by_entity_id("lamp"))), "90", "90")
    editor.select("plain")
    ops.duplicate_selected(editor.editor)
    editor.save()
    shown = sorted((s.mesh_name, s.center_x) for s in editor.sc.all_sprites)
    editor.enter()
    assert sorted((s.mesh_name, s.center_x) for s in editor.sc.all_sprites) == shown
    copy_ = editor.sc.debug_find_sprite_by_entity_id("lamp__dup1")
    assert copy_.mesh_entity_data["behaviour_config"]["LightSource"]["offset_x"] == 5.0


def test_a_dragged_copy_moved_back_is_saved_where_it_stands(editor: Editor) -> None:
    """The running scene's entry stays where the drag had left it: that place was saved."""
    editor.select("own")
    setattr(editor.editor, "_selected_entity_ids", ["own"])
    editor.editor.duplicate.begin(160.0, 96.0)
    copy_ = next(s for s in editor.sc.all_sprites if str(s.mesh_entity_data.get("id")).startswith("own_copy"))
    x = copy_.center_x
    editor.editor.duplicate.update(192.0, 96.0)
    editor.editor.duplicate.end()
    assert copy_.center_x == x + 32.0
    _nudge(editor, copy_.mesh_entity_data["id"], -32)
    assert copy_.center_x == x and _entity(editor.save(), copy_.mesh_entity_data["id"])["x"] == x


def test_a_copy_that_was_undone_and_made_again_is_saved_with_nothing_to_name(editor: Editor) -> None:
    from engine.editor_runtime import ops

    expected = _with_a_lamp(editor)
    editor.select("lamp")
    ops.duplicate_selected(editor.editor)
    editor.undo()
    assert editor.editor.undo.redo() is True
    lamp = {k: v for k, v in _entity(expected, "lamp").items() if k not in ("x", "y", "name")}
    saved = [e for e in editor.save()["entities"] if e.get("id") == "lamp"]
    assert [(e.pop("name"), e.pop("x"), e.pop("y")) for e in saved] == [("Lamp", 40, 40), ("Lamp_copy", 56.0, 24.0)]
    assert saved[0] == lamp


def test_an_undone_look_leaves_a_room_without_settings_as_it_was(editor: Editor) -> None:
    from engine.json_io import write_json_atomic

    start = editor.read()
    start.pop("settings", None)
    write_json_atomic(editor.room, start)
    before = editor.room.read_bytes()
    editor.enter()
    assert editor.editor.hd2d.commit_preset("soft") is True
    assert editor.save()["settings"]
    editor.undo()
    editor.save()
    assert editor.room.read_bytes() == before


def test_what_only_the_screen_or_only_the_room_has_is_named(editor: Editor) -> None:
    """No tool is known to leave this: the comparison itself, for the one that does."""
    before = editor.room.read_bytes()
    editor.sc.loaded_scene_data["occluders"] = [{"id": "o", "points": [[0, 0], [8, 0], [8, 8]]}]
    editor.save(all_of_it=False)
    assert "Room saved without these changes: occluders (" in editor.said() and editor.room.read_bytes() == before
    editor.enter()
    editor.editor.feedback.clear()
    _entity(editor.sc._loaded_scene_source_data, "own")["tag"] = "nobody saw this"
    editor.save(all_of_it=False)
    assert "Room saved without these changes: own: tag (" in editor.said()


def test_a_prefabs_object_keeps_a_name_and_a_cleared_value_of_its_own(editor: Editor) -> None:
    expected = editor.read()
    editor.editor._apply_entity_rename(editor.select("plain"), "Bob")
    setattr(editor.editor, "_primary_entity_id", "plain")
    assert editor.editor.entity_panels_controller.entity_panels_apply_field_update("rotation", 0) is True
    _entity(expected, "plain").update(mesh_name="Bob", rotation=0)  # (its ``name`` is the prefab's to give)
    assert editor.save() == expected
    editor.enter()
    crab = editor.sc.debug_find_sprite_by_entity_id("plain")
    assert crab.mesh_name == "Bob" and crab.angle == 0.0


def test_a_save_that_fails_is_told_on_the_screen_and_the_room_is_not_left(editor: Editor, monkeypatch: Any) -> None:
    """A refused save was told in the log alone, and "Save" in the question about unsaved changes went to the next room all
    the same: the work was gone."""
    from engine import project_ownership
    from engine.tooling_runtime import entity_persist

    before = editor.room.read_bytes()
    went: list[str] = []

    def refused(*_a: Any, **_kw: Any) -> Any:
        return entity_persist.PersistResult(ok=False, path=str(editor.room), wrote=False,
                                            errors=[project_ownership.refused_write("save", OSError("held by Studio"))])

    def broken(*_a: Any, **_kw: Any) -> Any:
        raise OSError("the disk is full")

    real = entity_persist.persist_scene_payload
    for write in (refused, broken):
        monkeypatch.setattr(entity_persist, "persist_scene_payload", write)
        editor.editor.feedback.clear()
        _nudge(editor, "plain")
        editor.save(all_of_it=False)
        assert "Room not saved: " in editor.said() and "Scene saved" not in editor.said()
        assert editor.editor.confirm_unsaved_changes("Open another room", lambda: went.append("left")) is True
        editor.editor.unsaved_confirm.apply_choice(0)
        assert went == [] and editor.editor.unsaved_confirm.is_open is False
        assert editor.editor.play_from_here() is False
        editor.editor.unsaved_confirm.apply_choice(0)
        assert editor.editor.play_session.is_playing is False
        assert editor.editor.scene_dirty is True and editor.room.read_bytes() == before
    monkeypatch.setattr(entity_persist, "persist_scene_payload", real)
    assert editor.editor.confirm_unsaved_changes("Open another room", lambda: went.append("left")) is True
    editor.editor.unsaved_confirm.apply_choice(0)
    assert went == ["left"] and _entity(editor.read(), "plain")["x"] == 160.0


# --------------------------------------------------------------------------------- after loading a save, in the editor


def _a_loaded_save(editor: Editor) -> dict[str, Any]:
    """The room with objects that aren't told by an id of their own, played, saved and loaded. Returns the room."""
    from engine.json_io import write_json_atomic

    start = editor.read()
    start["entities"] += [{"name": "Loot", "sprite": "assets/placeholder.png", "x": 40, "y": 40},
                          {"id": "twin", "name": "A", "sprite": "assets/placeholder.png", "x": 72, "y": 40},
                          {"id": "twin", "name": "B", "sprite": "assets/placeholder.png", "x": 104, "y": 40}]
    write_json_atomic(editor.room, start)
    editor.enter()
    editor.press(editor.key.F4)
    for sprite in editor.sc.all_sprites:
        if getattr(sprite, "mesh_name", None) in ("Loot", "A", "B"):
            editor.sc.apply_entity_mutation(sprite, y=56.0)
    _load(editor, "slot_1")
    editor.open()
    return start


def _load(game: Play, name: str) -> None:
    game.slot(name)
    assert game.window.save_manager.load_game(name) is True
    game.window.on_update(1 / 60)


def _named(game: Play, name: str) -> Any:
    return next(s for s in game.sc.all_sprites if getattr(s, "mesh_name", None) == name)


def test_after_loading_a_save_an_edit_reaches_its_own_object_or_is_named(editor: Editor) -> None:
    from engine.editor_runtime import ops

    start = _a_loaded_save(editor)
    before = editor.room.read_bytes()
    editor.editor.selected_entity = _named(editor, "B")
    ops.nudge_selected(editor.editor, 8, 0)
    expected = copy.deepcopy(start)
    expected["entities"][-1].update(x=112.0)
    assert editor.save() == expected, "the second of two with one id"
    ops.delete_selected(editor.editor)
    assert editor.save()["entities"] == start["entities"][:-1]
    editor.undo()
    editor.undo()
    editor.save()
    assert editor.room.read_bytes() == before, "both undone: the room's own object, not the save's"
    for change, said in ((lambda: ops.nudge_selected(editor.editor, 8, 0), "Loot (it has no id"),
                         (lambda: ops.delete_selected(editor.editor), "Loot: deleted (it has no id")):
        editor.editor.selected_entity = _named(editor, "Loot")
        change()
        for _ in range(2):
            editor.editor.feedback.clear()
            editor.save(all_of_it=False)
            assert editor.room.read_bytes() == before and said in editor.said()
    editor.undo()  # (it is there again, moved: still an edit the room can't be given)
    editor.save(all_of_it=False)
    assert editor.room.read_bytes() == before, "not a second one"
    editor.undo()
    editor.save()
    assert editor.room.read_bytes() == before


def test_a_tool_given_an_id_that_two_objects_have_changes_only_the_one_that_was_meant(editor: Editor) -> None:
    from engine.json_io import write_json_atomic

    start = _a_loaded_save(editor)
    write_json_atomic(editor.room, start)
    editor.enter()
    editor.editor.selected_entity = _named(editor, "B")
    setattr(editor.editor, "_primary_entity_id", "twin")
    assert editor.editor.entity_panels_controller.entity_panels_apply_field_update("tags_add", ["new"]) is True
    expected = copy.deepcopy(start)
    expected["entities"][-1]["tags"] = ["new"]
    assert editor.save() == expected
    # What only the Inspector shows can be either's: written to neither, and named, also when the first is gone.
    from engine.editor_runtime import ops

    def elevate() -> None:
        data = copy.deepcopy(editor.editor.inspector.get_selected_entity_json_for_inspector())
        editor.editor.inspector.apply_inspector_entity_update({**data, "elevation": 2.0}, "elevation")

    elevate()
    assert editor.save(all_of_it=False) == expected and "twin: elevation (more than one object has this id" in editor.said()
    already = copy.deepcopy(start)
    already["entities"][-1]["elevation"] = 2.0  # (the second has that value: it says nothing about whose the change is)
    write_json_atomic(editor.room, already)
    editor.enter()
    editor.editor.feedback.clear()
    editor.editor.selected_entity = _named(editor, "A")
    elevate()
    assert editor.save(all_of_it=False) == already and "twin: elevation (more than one object has this id" in editor.said()
    write_json_atomic(editor.room, start)
    editor.enter()
    editor.editor.selected_entity = _named(editor, "A")
    ops.delete_selected(editor.editor)
    editor.editor.selected_entity = _named(editor, "B")
    elevate()
    editor.editor.feedback.clear()
    saved = editor.save(all_of_it=False)
    assert "twin: elevation (more than one object has this id" in editor.said() and "elevation" not in _entity(saved, "twin")


def test_after_loading_a_save_an_edit_is_in_the_next_save_too(editor: Editor) -> None:
    _a_loaded_save(editor)
    editor.editor.selected_entity = _named(editor, "Loot")
    editor.editor._apply_entity_rename(editor.editor.selected_entity, "Chest")
    editor.save(all_of_it=False)
    editor.editor._mark_clean()
    editor.press(editor.key.F4)
    names = [e.get("name") for e in editor.slot("slot_2")["entities"]]
    assert "Chest" in names and "Loot" not in names


def test_a_save_from_the_console_with_the_editor_open_has_the_editors_edits(editor: Editor, monkeypatch: Any) -> None:
    said: list[str] = []
    monkeypatch.setattr(editor.window.console_controller, "log", said.append)
    expected = editor.read()
    _nudge(editor, "plain")
    _entity(expected, "plain").update(x=128.0)
    _console(editor, "scene save")
    assert editor.read() == expected and said[-1].startswith("Scene saved")
    _console(editor, "beh set", str(list(editor.sc.all_sprites).index(editor.sc.debug_find_sprite_by_entity_id("plain"))),
             "Health", "max_hp", "8")
    assert _entity(editor.save(), "plain")["behaviour_config"] == {"Health": {"max_hp": 8}}
    _contact_shadow(editor)
    _console(editor, "scene save")
    assert "saved without these changes: own: shadow_contact_enabled" in said[-1]
    editor.editor._mark_clean()
    editor.press(editor.key.F4)
    _console(editor, "scene save")
    assert "saved without these changes: own: shadow_contact_enabled" in said[-1], "the editor is closed: it still isn't there"


# ------------------------------------------------------------------------------------------------ the game's console


def _console(game: Play, *command: str) -> None:
    from engine.console_runtime import handlers_behaviour, handlers_entity, handlers_scene

    name, args = command[0], list(command[1:])
    handler = {"entity": handlers_entity.handle_entity, "spawn": handlers_entity.handle_spawn,
               "spawn_like": handlers_entity.handle_spawn_like, "scene save": handlers_scene.handle_save_scene,
               "beh set": lambda console, rest: handlers_behaviour.handle_beh(console, ["set", *rest])}[name]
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


def test_the_consoles_beh_set_is_in_the_file(play: Play) -> None:  # noqa: F811
    """The console said that it was set, and "Scene saved": the file didn't have it."""
    expected = play.read()
    _plays_on(play)
    _console(play, "beh set", str(list(play.sc.all_sprites).index(play.sc.debug_find_sprite_by_entity_id("plain"))),
             "Health", "max_hp", "8")
    _console(play, "scene save")
    _entity(expected, "plain")["behaviour_config"] = {"Health": {"max_hp": 8}}
    assert play.read() == expected


def test_the_console_says_when_an_object_cannot_be_told_after_loading_a_save(play: Play, monkeypatch: Any) -> None:  # noqa: F811
    from engine.json_io import write_json_atomic

    start = play.read()
    start["entities"].append({"name": "Loot", "sprite": "assets/placeholder.png", "x": 40, "y": 40})
    write_json_atomic(play.room, start)
    play.window.reload_scene_from_disk()
    said: list[str] = []
    monkeypatch.setattr(play.window.console_controller, "log", said.append)
    before = play.room.read_bytes()
    _load(play, "slot_1")
    _console(play, "entity", "set", str(list(play.sc.all_sprites).index(_named(play, "Loot"))), "x", "64")
    assert any("not saved with the room: it has no id" in line for line in said)
    _console(play, "scene save")
    assert play.room.read_bytes() == before and "saved without these changes: Loot: x (it has no id" in said[-1]
    play.window.reload_scene_from_disk()
    _console(play, "entity", "set", str(list(play.sc.all_sprites).index(play.sc.debug_find_sprite_by_entity_id("plain"))), "scale", "nan")
    assert any("not saved with the room: can't be saved" in line for line in said)
    _console(play, "scene save")
    assert play.room.read_bytes() == before and "plain: scale" in said[-1] and "Loot" not in said[-1]


def test_the_consoles_scene_save_knows_the_room_by_any_path(play: Play) -> None:  # noqa: F811
    before = play.room.read_bytes()
    _plays_on(play)
    _console(play, "scene save", "packs/core_regions/scenes/../scenes/start.json")
    assert play.room.read_bytes() == before


def test_the_consoles_scene_save_to_another_path_is_still_a_copy_of_the_running_scene(play: Play) -> None:  # noqa: F811
    import json

    before = play.room.read_bytes()
    _plays_on(play)
    copy_ = play.root / "copy.json"
    _console(play, "scene save", str(copy_))
    running = json.loads(copy_.read_text(encoding="utf-8"))
    assert _entity(running, "own")["x"] == 222.0 and running["state"]["flags"]["met_the_guide"] is True
    assert play.room.read_bytes() == before
