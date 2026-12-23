"""Saving a room from a running game changes only what the user changed.

Until TD4-PS every room save of ``mesh play`` (Ctrl+S, Save as, the entity paint tool's Enter) started from the scene
the game had built, every object filled in from its prefab: opening an untouched project and saving it copied the shared
player (its picture, behaviours, animations) into the room, so a later change to the player no longer reached it. After
loading a save, the same keys wrote the save's world (positions, flags) into the room. Real (hidden) windows, real keys,
new projects from the 2D and the HD-2D template (their rooms are in a pack)."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

ROOM = "packs/core_regions/scenes/start.json"
CRAB = {"id": "crab", "display_name": "Crab", "tags": [], "entity": {
    "sprite": "assets/placeholder.png", "tag": "enemy", "tags": ["shell"], "rotation": 30.0, "behaviours": ["Health"],
    "behaviour_config": {"Health": {"max_hp": 5}}}}
# One crab that only names its prefab, and one with the room's own values: the tag equals the prefab's, the rotation an
# object's default (not the prefab's).
PLAIN = {"id": "plain", "prefab_id": "crab", "x": 96, "y": 96}
OWN = {"id": "own", "prefab_id": "crab", "x": 160, "y": 96, "tag": "enemy",
       "behaviour_config": {"Health": {"max_hp": 9, "_note": "the user's own words"}}, "rotation": 0.0}


class Play:
    """``mesh play`` on a new project, debug mode on and saving armed."""

    MODE = "play"
    SIZE = (320, 200)

    def __init__(self, root: Path) -> None:
        from engine.config import load_config
        from engine.game import GameWindow
        from engine.prefabs import get_prefab_manager

        get_prefab_manager().load(force=True)
        self.root, self.room = root, root / ROOM
        cfg = load_config("config.json")
        (cfg.width, cfg.height), cfg.vsync = self.SIZE, False
        cfg.tour_completed = True  # (the legacy editor's tour takes the keys)
        setattr(cfg, "_mesh_launch_mode", self.MODE)
        self.window = GameWindow(width=self.SIZE[0], height=self.SIZE[1], title="room save", vsync=False, config=cfg)
        self.window._allow_dispatch_event = True
        self.window.load_scene(ROOM)
        if self.window.main_menu_overlay is not None and self.window.main_menu_overlay.visible:
            self.window.main_menu_overlay.close()
        self.sc = self.window.scene_controller
        self.key = optional_arcade.arcade.key
        self.press(self.key.F3, self.key.MOD_SHIFT)  # debug mode
        self.press(self.key.S, self.key.MOD_CTRL | self.key.MOD_SHIFT)  # arm

    def press(self, symbol: int, mods: int = 0) -> None:
        self.window.dispatch_event("on_key_press", symbol, mods)
        self.window.dispatch_event("on_key_release", symbol, mods)
        self.window.on_update(1 / 60)

    def click(self, x: int, y: int) -> None:
        left = optional_arcade.arcade.MOUSE_BUTTON_LEFT
        self.window.dispatch_event("on_mouse_press", x, y, left, 0)
        self.window.dispatch_event("on_mouse_release", x, y, left, 0)

    def save(self) -> dict[str, Any]:
        self.press(self.key.S, self.key.MOD_CTRL)
        return self.read()

    def read(self) -> dict[str, Any]:
        return json.loads(self.room.read_text(encoding="utf-8"))

    def slot(self, name: str) -> dict[str, Any]:
        assert self.window.save_manager.save_game(name) is True
        return json.loads(Path(self.window.save_manager.get_save_path(name)).read_text(encoding="utf-8"))

    def edit(self, change: Callable[[], Any]) -> None:
        self.window.push_undo_frame("test")
        assert change()
        self.window.mark_scene_dirty("test")


@pytest.fixture(params=["adventure", "hd2d_rpg"])
def project(request: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from engine.json_io import write_json_atomic
    from engine.project_scaffold import create_project

    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    root = tmp_path / "game"
    create_project(root, "Room Save", request.param)
    prefabs = json.loads((root / "assets/prefabs.json").read_text(encoding="utf-8"))
    write_json_atomic(root / "assets/prefabs.json", [*prefabs, CRAB])
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    room["entities"] += [PLAIN, OWN]
    write_json_atomic(root / ROOM, room)
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_REPO_ROOT", str(root))
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    return root


@pytest.fixture()
def play(project: Path) -> Iterator[Play]:
    game = Play(project)
    try:
        yield game
    finally:
        dispose_game_window(game.window)


def _entity(scene: dict[str, Any], entity_id: str) -> dict[str, Any]:
    return next(e for e in scene["entities"] if e.get("id") == entity_id)


def _player_id(scene: dict[str, Any]) -> str:
    return str(next(e["id"] for e in scene["entities"] if e.get("prefab_id") == "player"))


def _change_the_prefabs_and_check_the_room_follows(root: Path, *, crabs: tuple[str, ...] = ("plain",)) -> None:
    """The shared player and the crab change; the saved room shows it, except where the room has its own value."""
    from engine.prefabs import get_prefab_manager
    from engine.scene_loader import SceneLoader

    path = root / "assets/prefabs.json"
    before = path.read_bytes()
    prefabs = json.loads(before)
    for prefab in prefabs:
        if prefab["id"] in ("player", "crab"):
            prefab["entity"].update(name="Changed", tags=["changed"], behaviours=[*prefab["entity"]["behaviours"], "Dialogue"])
        if prefab["id"] == "crab":
            prefab["entity"].update(tag="friend", behaviour_config={"Health": {"max_hp": 77}})
    try:
        path.write_text(json.dumps(prefabs), encoding="utf-8")
        get_prefab_manager().load(force=True)
        scene = SceneLoader().load_scene(str(root / ROOM), strict=True)
    finally:
        path.write_bytes(before)
        get_prefab_manager().load(force=True)
    for entity_id in (_player_id(scene), *crabs):
        entity = _entity(scene, entity_id)
        assert entity["name"] == "Changed" and entity["tags"] == ["changed"], entity_id
        assert entity["behaviours"][-1]["type"] == "Dialogue", entity_id
    for entity_id in crabs:
        assert _entity(scene, entity_id)["tag"] == "friend"
        assert _entity(scene, entity_id)["behaviour_config"]["Health"] == {"max_hp": 77}
    own = _entity(scene, "own")
    assert own["name"] == "Changed" and own["tag"] == "enemy" and own["behaviour_config"] == OWN["behaviour_config"]
    assert own["rotation"] == 0.0


def test_with_nothing_edited_the_file_stays_as_it_was_byte_for_byte(play: Play, capsys: Any) -> None:
    before, written = play.room.read_bytes(), play.room.stat().st_mtime_ns
    for _ in range(3):
        play.save()
        play.window.on_update(1 / 60)
    assert capsys.readouterr().out.count("SCENE_PERSIST ok") == 3
    assert play.room.read_bytes() == before and play.room.stat().st_mtime_ns == written
    _change_the_prefabs_and_check_the_room_follows(play.root)


def test_a_file_written_by_hand_keeps_its_comments_and_spelled_out_defaults_and_is_written_as_studio_would(
        play: Play) -> None:
    from engine.json_io import json_bytes

    raw = play.read()
    entities = [dict(reversed(list(e.items()))) for e in raw.pop("entities")]
    entities[-1]["layer"] = "entities"  # a default, spelled out
    by_hand = {"entities": entities, **dict(reversed(list(raw.items()))), "layers": [{"name": "entities"}],
               "settings": {**raw.get("settings", {}), "background_color": "#000000", "_why": "a comment"}}
    play.room.write_text(json.dumps(by_hand, indent=4), encoding="utf-8")
    text = play.room.read_bytes()
    play.window.reload_scene_from_disk()
    play.save()
    assert play.room.read_bytes() == text
    play.edit(lambda: play.sc.debug_move_entity_by_id("plain", x=128, y=64))
    play.save()
    expected = copy.deepcopy(by_hand)
    _entity(expected, "plain").update(x=128.0, y=64.0)
    assert play.room.read_bytes() == json_bytes(expected), "only the moved object, in the one format every tool writes"


def test_each_edit_changes_only_its_own_data_and_undo_takes_it_out_again(play: Play) -> None:
    start, before = play.read(), play.room.read_bytes()
    built = copy.deepcopy(play.sc.loaded_scene_data)

    # one tile, with the real tool (F11 and a click)
    play.press(play.key.F11)
    state = play.window.tile_paint_state
    state.layer_id, state.tile_id = start["tilemap"]["tile_layers"][0]["id"], 3
    play.click(200, 120)
    play.press(play.key.F11)
    tiled = play.save()
    was, now = start["tilemap"]["tile_layers"][0].pop("tiles"), tiled["tilemap"]["tile_layers"][0].pop("tiles")
    assert [b for a, b in zip(was, now, strict=True) if a != b] == [3]
    assert tiled == start
    start["tilemap"]["tile_layers"][0]["tiles"] = was
    _change_the_prefabs_and_check_the_room_follows(play.root)
    play.press(play.key.Z, play.key.MOD_CTRL)
    play.save()
    assert play.room.read_bytes() == before

    edits: list[tuple[str, Callable[[], Any], Callable[[dict[str, Any]], None], tuple[str, ...]]] = [
        ("moved", lambda: play.sc.debug_move_entity_by_id("plain", x=128, y=64),
         lambda s: _entity(s, "plain").update(x=128.0, y=64.0), ("plain",)),
        ("duplicated", lambda: play.sc.debug_duplicate_entities_by_ids(["plain", "own"], dx=32, dy=0),
         lambda s: s["entities"].extend([{**OWN, "id": "own__dup1", "x": 192.0, "y": 96.0},
                                         {**PLAIN, "id": "plain__dup1", "x": 128.0, "y": 96.0}]), ("plain", "plain__dup1")),
        ("deleted", lambda: play.sc.debug_remove_entity_by_id("plain"),
         lambda s: s["entities"].remove(_entity(s, "plain")), ()),
        ("rotated", lambda: play.sc.debug_rotate_selection(["plain"], 90)["rotated"],
         lambda s: _entity(s, "plain").update(rotation=120.0), ("plain",)),
    ]
    for name, change, expect, follows in edits:
        expected = copy.deepcopy(start)
        play.edit(change)
        expect(expected)
        assert play.save() == expected, name
        saved = play.room.read_bytes()
        play.save()
        assert play.room.read_bytes() == saved, f"{name}: saved twice"
        _change_the_prefabs_and_check_the_room_follows(play.root, crabs=follows)
        assert play.window.reload_scene_from_disk() is True
        play.save()
        assert play.room.read_bytes() == saved, f"{name}: saved, reloaded, saved"
        play.press(play.key.Z, play.key.MOD_CTRL)
        play.save()
        assert play.room.read_bytes() == before, f"{name}: undone"
        assert play.sc.loaded_scene_data == built, f"{name}: undone, the running room is as it was entered"


def test_the_paint_tools_own_save_and_save_as_write_the_same_unfilled_room(play: Play) -> None:
    from engine.entity_paint_mode import select_prefab_id

    start = play.read()
    play.press(play.key.HOME)
    state = play.window.entity_paint_state
    assert select_prefab_id(state, "crab")
    play.click(200, 120)
    assert state.adds == 1
    state.persist_armed = True
    play.press(play.key.ENTER)
    painted = play.read()
    added = painted["entities"].pop()
    assert painted == start and set(added) == {"id", "prefab_id", "x", "y"} and added["prefab_id"] == "crab"
    _change_the_prefabs_and_check_the_room_follows(play.root, crabs=("plain", added["id"]))
    play.press(play.key.HOME)
    play.press(play.key.A, play.key.MOD_CTRL | play.key.MOD_SHIFT)
    copied = play.room.with_name("start__v001.json")
    assert copied.read_bytes() == play.room.read_bytes()


def test_an_edit_of_a_prefabs_list_keeps_the_prefabs_entries_and_its_own_values(play: Play) -> None:
    """The room holds no copy of the prefab's values, so an edit reads them from the prefab (prefabs.with_prefab)."""
    start = play.read()
    play.edit(lambda: play.sc.debug_add_tag(["plain"], "red")[0])
    play.edit(lambda: play.sc.debug_add_behaviour(["plain"], "Dialogue")[0])
    expected = copy.deepcopy(start)
    _entity(expected, "plain").update(tags=["shell", "red"], behaviours=["Health", "Dialogue"])
    assert play.save() == expected
    sprite = play.sc.debug_find_sprite_by_entity_id("plain")
    assert {type(b).__name__ for b in sprite.mesh_behaviours_runtime} == {"Health", "Dialogue"}
    assert sprite.mesh_behaviours_runtime[0].max_hp == 5, "the running object is still the prefab's"


def test_an_edited_setting_keeps_the_prefabs_other_values_and_an_unchanged_one_is_not_written(play: Play) -> None:
    from engine.json_io import write_json_atomic
    from engine.prefabs import get_prefab_manager

    catalogue = play.root / "assets/prefabs.json"
    door = {"target_scene": ROOM, "spawn_id": "here", "spawn_point": "here"}
    gate = {"id": "gate", "display_name": "Gate", "tags": [], "entity": {
        "sprite": "assets/placeholder.png", "behaviours": ["SceneTransition", "TriggerZone"],
        "behaviour_config": {"SceneTransition": door, "TriggerZone": {"zone_id": "gate", "trigger_radius": 40.0}}}}
    write_json_atomic(catalogue, [*json.loads(catalogue.read_text(encoding="utf-8")), gate])
    get_prefab_manager().load(force=True)
    start = play.read()
    start["entities"].append({"id": "gate_1", "prefab_id": "gate", "x": 64, "y": 64})
    write_json_atomic(play.room, start)
    assert play.window.reload_scene_from_disk() is True

    play.edit(lambda: play.sc.debug_config_triggerzone_set_radius(["gate_1"], 64.0)[0])
    expected = copy.deepcopy(start)
    _entity(expected, "gate_1")["behaviour_config"] = {"TriggerZone": {"zone_id": "gate", "trigger_radius": 64.0}}
    assert play.save() == expected, "the zone's own id is still there, the door still the prefab's"

    room, _created, updated = play.sc.debug_build_macro_door_transition_payload(
        center_x=0.0, center_y=0.0, target_scene=ROOM, spawn_id="here", primary_id="gate_1", require_flags=["night"])
    assert updated == 1
    play.edit(lambda: play.sc.debug_apply_authored_scene_payload(room))
    _entity(expected, "gate_1")["require_flags"] = ["night"]
    assert play.save() == expected, "the door leads where it did: not written"


def test_the_tile_tool_and_a_save_leave_a_room_alone_whose_tiles_are_in_a_map_file(
        play: Play, capsys: pytest.CaptureFixture[str]) -> None:
    """The tool paints tiles the room file holds. With all of them in a separate map file there is nothing of the room's to
    paint: the stroke does nothing, and neither file changes."""
    from engine.json_io import write_json_atomic

    room = play.read()
    tiles = room["tilemap"].pop("tile_layers")
    room["tilemap"].pop("collision_layer_id", None)
    room["tilemap"]["layers"] = [{"name": layer["id"]} for layer in tiles]
    map_file = play.room.parent / room["tilemap"]["path"]
    size = {key: room["tilemap"][key] for key in ("width", "height")}
    write_json_atomic(map_file, {**json.loads(map_file.read_text(encoding="utf-8")), "layers": [
        {"name": layer["id"], "type": "tilelayer", "data": layer["tiles"], **size} for layer in tiles]})
    write_json_atomic(play.room, room)
    assert play.window.reload_scene_from_disk() is True
    assert play.sc.tilemap_instance is not None and play.sc.tilemap_instance.layer_data[tiles[0]["id"]] == tiles[0]["tiles"]
    before = play.room.read_bytes(), map_file.read_bytes()
    play.press(play.key.F11)
    state = play.window.tile_paint_state
    state.layer_id, state.tile_id = tiles[0]["id"], 3
    capsys.readouterr()
    play.click(200, 120)
    assert "TILE_STROKE noop" in capsys.readouterr().out
    play.press(play.key.F11)
    play.save()
    assert (play.room.read_bytes(), map_file.read_bytes()) == before


def test_a_room_saved_after_play_or_after_loading_a_save_takes_nothing_from_play(play: Play) -> None:
    """Not where things walked, what was spawned, collected or remembered; the edits made since are saved."""
    before, start = play.room.read_bytes(), play.read()

    def plays_on() -> None:
        play.sc.apply_entity_mutation(play.sc.debug_find_sprite_by_entity_id("plain"), x=222.0, y=77.0)
        play.sc.apply_entity_mutation(play.sc._find_player_sprite(), x=140.0, y=140.0)
        play.window.set_flag("met_the_guide", True)
        play.sc.layers["entities"].append(play.sc.create_sprite({"id": "arrow", "sprite": "assets/placeholder.png",
                                                                 "x": 10, "y": 10, "require_flags": ["night"]}))
        play.sc.debug_find_sprite_by_entity_id("own").remove_from_sprite_lists()
        play.window.on_update(1 / 60)

    plays_on()
    play.save()
    assert play.room.read_bytes() == before, "after playing"

    assert play.window.save_manager.save_game("slot_1") is True
    assert play.window.save_manager.load_game("slot_1") is True
    play.window.on_update(1 / 60)
    moved = play.sc.debug_find_sprite_by_entity_id("plain")
    assert (moved.center_x, moved.center_y) == (222.0, 77.0), "the save was loaded"
    play.save()
    assert play.room.read_bytes() == before, "after loading a save"

    play.edit(lambda: play.sc.debug_duplicate_entities_by_ids(["own"], dx=32, dy=0))
    start["entities"].append({**OWN, "id": "own__dup1", "x": 192.0, "y": 96.0})
    assert play.save() == start, "the edit, and nothing of the save"
    # and the next save still has both: where play left things, and the object just added
    slot = play.slot("slot_2")
    assert _entity(slot, "plain")["x"] == 222.0 and _entity(slot, "own__dup1")
    # and an object only the save has, though a flag keeps it out of the room for now
    assert play.sc.debug_find_sprite_by_entity_id("arrow") is None and _entity(slot, "arrow")["x"] == 10.0


def test_a_save_whose_room_is_gone_never_becomes_a_room(play: Play, capsys: Any) -> None:
    """An older save (from before #390) carries its own copy of the room, and loads without it. That copy is a save's
    world: no room tool writes it, under the room's name or another."""
    assert play.window.save_manager.save_game("slot_1") is True
    path = Path(play.window.save_manager.get_save_path("slot_1"))
    slot = json.loads(path.read_text(encoding="utf-8"))
    slot["meta"].pop("room_entity_ids")
    room = play.read()
    play.room.unlink()
    from engine.scene_loader import SceneLoader

    old = path.with_name("old.json")
    old.write_text(json.dumps({**room, **{k: v for k, v in slot.items() if k not in ("settings",)}}), encoding="utf-8")
    assert SceneLoader().load_scene(str(old))["entities"]
    play.window.load_scene(str(old))
    capsys.readouterr()
    play.press(play.key.S, play.key.MOD_CTRL)
    play.press(play.key.A, play.key.MOD_CTRL | play.key.MOD_SHIFT)
    out = capsys.readouterr().out
    assert "SCENE_PERSIST fail" in out and "SCENE_SAVE_AS fail" in out, out
    assert sorted(p.name for p in play.room.parent.glob("start*")) == []
