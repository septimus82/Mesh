from __future__ import annotations

import json
import math

import pytest

from engine import project_ops as ops
from engine.physics_model import Aabb
from engine.scene_loader import SceneLoader, document_key

pytestmark = pytest.mark.fast

PLAYER = {
    "id": "start_player", "name": "Player", "tag": "player", "x": 128.0, "y": 128.0,
    "sprite": "assets/sprites/animated_player.png", "behaviours": ["PlayerController"],
}
PERSON_PREFAB = {
    "id": "person",
    "display_name": "Person",
    "entity": {
        "name": "Person", "tag": "npc", "sprite": "assets/sprites/animated_player.png",
        "behaviours": ["Dialogue"],
        "behaviour_config": {"Dialogue": {"dialogue": {"speaker": "Person", "start": "root", "nodes": {"root": {"text": "Hello!"}}}}},
    },
}


def _scene() -> dict:
    return {"name": "Start", "schema_version": 1, "version": 1, "entities": [dict(PLAYER)]}


def _world() -> dict:
    return {"id": "main", "start_scene": "start", "scenes": {"start": {"label": "Start", "path": "packs/core_regions/scenes/start.json"}}}


def test_place_prefab_gives_unique_ids_and_names_without_mutating_input() -> None:
    scene = _scene()
    s1, id1 = ops.place_prefab(scene, "start", PERSON_PREFAB, 300, 200)
    s2, id2 = ops.place_prefab(s1, "start", PERSON_PREFAB, 300, 200)
    assert id1 != id2
    names = [e["name"] for e in ops.entities(s2)]
    assert len(set(names)) == len(names)
    assert len(ops.entities(scene)) == 1  # pure
    assert ops.find_entity(s2, id2)["x"] == 300.0


def test_move_remove_and_rename_updates_matching_speaker() -> None:
    scene, pid = ops.place_prefab(_scene(), "start", PERSON_PREFAB, 300, 200)
    scene = ops.move_entity(scene, pid, 10, 20)
    assert (ops.find_entity(scene, pid)["x"], ops.find_entity(scene, pid)["y"]) == (10.0, 20.0)
    scene = ops.rename_entity(scene, pid, "Elder")
    entity = ops.find_entity(scene, pid)
    assert entity["name"] == "Elder"
    assert entity["behaviour_config"]["Dialogue"]["dialogue"]["speaker"] == "Elder"
    scene = ops.remove_entity(scene, pid)
    with pytest.raises(ops.OpError):
        ops.find_entity(scene, pid)
    with pytest.raises(ops.OpError):
        ops.rename_entity(scene, "start_player", "  ")


def test_add_behaviour_uses_registry_defaults_and_rejects_bad_requests() -> None:
    scene = ops.add_behaviour(_scene(), "start_player", "Health")
    entity = ops.find_entity(scene, "start_player")
    assert "Health" in ops.entity_behaviours(entity)
    fields = {f["name"]: f for f in next(b for b in ops.behaviour_catalog() if b["name"] == "Health")["fields"]}
    for name, spec in fields.items():
        if name in ops.DERIVED_WHEN_UNSET["Health"]:  # #651: hp starts full, max_hp is the player's stats'
            assert name not in entity["behaviour_config"]["Health"]
        elif spec.get("default") is not None:
            assert entity["behaviour_config"]["Health"][name] == spec["default"]
    combat = ops.find_entity(ops.add_behaviour(_scene(), "start_player", "Combat"), "start_player")
    assert "damage" not in combat["behaviour_config"]["Combat"]  # (the player's stats' attack)
    assert combat["behaviour_config"]["Combat"]["cooldown"] == 1.0
    with pytest.raises(ops.OpError, match="already"):
        ops.add_behaviour(scene, "start_player", "Health")
    with pytest.raises(ops.OpError, match="Unknown behaviour"):
        ops.add_behaviour(scene, "start_player", "NoSuchThing")
    scene = ops.remove_behaviour(scene, "start_player", "Health")
    assert "Health" not in ops.entity_behaviours(ops.find_entity(scene, "start_player"))
    assert "Health" not in ops.find_entity(scene, "start_player").get("behaviour_config", {})


def test_an_attack_or_a_hazard_starts_with_damage_a_new_player_feels_but_never_the_players_own() -> None:
    scene, spikes = ops.place_blank(_scene(), "start", "Spikes", 300, 200)
    want = {"Combat": {"damage": 5.0}, "Shooter": {"damage": 5.0}, "Projectile": {"damage": 5.0},
            "DamageOnTouch": {"damage": 5.0, "cooldown": 1.0}}
    for name, values in want.items():
        added = ops.find_entity(ops.add_behaviour(scene, spikes, name), spikes)["behaviour_config"][name]
        assert {key: added[key] for key in values} == values, name
        defaults = {f["name"]: f["default"] for f in next(b for b in ops.behaviour_catalog() if b["name"] == name)["fields"]}
        assert defaults["damage"] == 1.0, "the behaviour's own default, for a room that leaves it out, is as it was"
        assert {k: v for k, v in added.items() if k not in values} == {k: v for k, v in defaults.items() if k not in values}
    player = ops.find_entity(ops.add_behaviour(scene, "start_player", "Combat"), "start_player")
    assert "damage" not in player["behaviour_config"]["Combat"]  # (its stats' attack)


def test_set_behaviour_param_coerces_and_validates() -> None:
    scene = ops.add_behaviour(_scene(), "start_player", "Health")
    numeric = next(f for f in ops.behaviour_catalog() if f["name"] == "Health")["fields"]
    field = next(f for f in numeric if f["type"] in ("int", "float"))
    scene = ops.set_behaviour_param(scene, "start_player", "Health", field["name"], "42")
    assert ops.find_entity(scene, "start_player")["behaviour_config"]["Health"][field["name"]] == 42
    with pytest.raises(ops.OpError):
        ops.set_behaviour_param(scene, "start_player", "Health", field["name"], "lots")
    with pytest.raises(ops.OpError, match="no setting"):
        ops.set_behaviour_param(scene, "start_player", "Health", "nope", 1)


def test_dialogue_text_round_trip_and_added_when_missing() -> None:
    scene, pid = ops.place_prefab(_scene(), "start", PERSON_PREFAB, 300, 200)
    assert ops.dialogue_text(ops.find_entity(scene, pid)) == "Hello!"
    scene = ops.set_dialogue_text(scene, pid, "Hej! Åsa?")
    assert ops.dialogue_text(ops.find_entity(scene, pid)) == "Hej! Åsa?"
    scene = ops.set_dialogue_text(scene, "start_player", "I can talk too")
    player = ops.find_entity(scene, "start_player")
    assert "Dialogue" in ops.entity_behaviours(player)
    assert ops.dialogue_text(player) == "I can talk too"


def test_new_room_registers_world_and_copies_player() -> None:
    world, scene, key, path = ops.new_room(_world(), "The House", "packs/core_regions/scenes", PLAYER)
    assert key == "the_house"
    assert world["scenes"]["the_house"] == {"label": "The House", "path": "packs/core_regions/scenes/the_house.json", "tags": []}
    assert path.endswith("the_house.json")
    players = [e for e in ops.entities(scene) if e.get("tag") == "player"]
    assert len(players) == 1 and players[0]["id"] != PLAYER["id"]
    assert ops.scene_errors(scene) == []
    with pytest.raises(ops.OpError, match="already"):
        ops.new_room(world, "the house", "packs/core_regions/scenes", PLAYER)


def test_link_rooms_creates_mirrored_doors_with_arrival_spots() -> None:
    world, house, key_b, _ = ops.new_room(_world(), "House", "packs/core_regions/scenes", PLAYER)
    start, house = ops.link_rooms(_scene(), "start", "Start", (400, 300), house, key_b, "House", (200, 300))
    for scene, other_scene, other_key in ((start, house, key_b), (house, start, "start")):
        door = next(e for e in ops.entities(scene) if e.get("tag") == "door")
        config = door["behaviour_config"]["SceneTransition"]
        assert config["target_scene"] == other_key
        assert config["trigger_on_touch"] is True
        arrival = [e for e in ops.entities(other_scene) if e.get("spawn_id") == config["spawn_id"]]
        assert len(arrival) == 1, "the door's arrival spot must exist in the room it leads to"
        other_door = next(e for e in ops.entities(other_scene) if e.get("tag") == "door")
        gap = math.dist((arrival[0]["x"], arrival[0]["y"]), (other_door["x"], other_door["y"]))
        assert gap >= 64, "arriving on top of a walk-in door would bounce the player straight back"
        assert ops.scene_errors(scene) == []
    with pytest.raises(ops.OpError):
        ops.link_rooms(start, "start", "Start", (0, 0), start, "start", "Start", (0, 0))



def test_a_door_near_the_bottom_edge_gets_its_arrival_spot_on_the_map() -> None:
    """Milestone 8: arrivals were always 96 px below the door, so a door on a room's bottom row put
    players outside the map (seen in the real window: arriving at y = -48 and walking into the void)."""
    world, house, key_b, _ = ops.new_room(_world(), "House", "packs/core_regions/scenes", PLAYER)
    house, _, _ = ops.add_map(house, f"packs/core_regions/scenes/{key_b}.json", width=20, height=15)
    start, house = ops.link_rooms(_scene(), "start", "Start", (400, 300), house, key_b, "House", (128, 48))
    arrival = next(e for e in ops.entities(house) if e.get("tag") == "spawn_point")
    assert 32 <= arrival["x"] <= 640 - 32 and 32 <= arrival["y"] <= 480 - 32, arrival
    assert math.dist((arrival["x"], arrival["y"]), (128, 48)) >= 64


def _walker() -> dict:
    """The starter player: a 32x48 walking picture whose collider is its feet (an automatic box)."""
    clip = {"sheet": "assets/sprites/starter_hero.png", "frame_width": 32, "frame_height": 48, "frames": 1, "start": 0}
    return {**PLAYER, "components": {"collider": {"kind": "box", "auto": True}},
            "behaviour_config": {"Animator": {"animation_state": "idle_down", "animations": {"idle_down": clip}}}}


def test_the_players_collider_is_the_games() -> None:
    from engine.physics_model import footprint

    feet = footprint(32, 48)
    assert ops.player_box(_walker()) == (feet["w"], feet["h"], feet["offset_x"], feet["offset_y"])
    assert ops.player_box({**_walker(), "scale": 2.0})[:2] == (footprint(64, 96)["w"], footprint(64, 96)["h"])
    assert ops.player_box({**PLAYER, "components": {"collider": {"kind": "box", "w": 10, "h": 6, "offset_y": -4}}}) \
        == (10.0, 6.0, 0.0, -4.0)


def test_a_door_above_a_wall_gets_its_arrival_spot_clear_of_the_wall() -> None:
    """The final acceptance smoke: the door's arrival spot, 96 px below it, put the player's feet into the wall tile
    under it, and the player got stuck there. The spot is now one where the player's collider is clear."""
    room = {**_scene(), "entities": [_walker()]}
    room, _, _ = ops.add_map(room, "packs/core_regions/scenes/start.json", width=24, height=16)
    info = ops.map_info(room)
    under = ops.cell_at(info, 336, 176)  # the tile (y 160..192) the feet (y 184..196) would stand in at (336, 208)
    room = ops.paint_tiles(room, ops.WALLS, [under], ops.STARTER_WALL)
    _world_doc, house, key_b, _ = ops.new_room(_world(), "House", "packs/core_regions/scenes", PLAYER)

    start, _house = ops.link_rooms(room, "start", "Start", (336, 304), house, key_b, "House", (200, 300))
    arrival = next(e for e in ops.entities(start) if e.get("tag") == "spawn_point")
    w, h, ox, oy = ops.player_box(_walker())
    feet = Aabb(arrival["x"] + ox, arrival["y"] + oy, w, h)
    wall = Aabb(*ops.cell_center(info, *under), 32, 32)
    assert (arrival["x"], arrival["y"]) != (336, 208) and feet.intersection(wall) is None, arrival
    assert math.dist((arrival["x"], arrival["y"]), (336, 304)) >= 96, "still clear of the walk-in door"

    # A solid object there counts too; the room's own player is what's measured when no player is given
    blocker = {"id": "rock", "name": "Rock", "x": 336, "y": 400, "solid": True}
    start, _house = ops.link_rooms({**room, "entities": [*room["entities"], blocker]}, "start", "Start", (336, 304),
                                   house, key_b, "House", (200, 300))
    arrival = next(e for e in ops.entities(start) if e.get("tag") == "spawn_point")
    assert (arrival["x"], arrival["y"]) not in ((336, 208), (336, 400)), arrival


def test_with_no_clear_spot_the_arrival_is_as_before_with_a_warning(capsys: pytest.CaptureFixture[str]) -> None:
    room = {**_scene(), "entities": [_walker()]}
    room, _, _ = ops.add_map(room, "packs/core_regions/scenes/start.json", width=24, height=16)
    room = ops.paint_tiles(room, ops.WALLS, [(c, r) for c in range(24) for r in range(16)], ops.STARTER_WALL)
    _world_doc, house, key_b, _ = ops.new_room(_world(), "House", "packs/core_regions/scenes", PLAYER)
    start, _house = ops.link_rooms(room, "start", "Start", (336, 304), house, key_b, "House", (200, 300))
    arrival = next(e for e in ops.entities(start) if e.get("tag") == "spawn_point")
    assert (arrival["x"], arrival["y"]) == (336, 208)
    assert "No clear arrival spot" in capsys.readouterr().err  # (engine loggers write to stderr, not propagating)


def test_ensure_entity_ids_fills_only_missing_ids() -> None:
    scene = {"entities": [{"name": "A", "x": 1, "y": 2}, {"id": "keep", "name": "B", "x": 0, "y": 0}]}
    out = ops.ensure_entity_ids(scene, "start")
    assert out["entities"][1]["id"] == "keep"
    assert out["entities"][0]["id"]
    assert "id" not in scene["entities"][0]


def test_scene_loader_prefers_open_documents_over_disk(tmp_path, monkeypatch) -> None:
    path = tmp_path / "room.json"
    path.write_text(json.dumps({"name": "On disk", "entities": []}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    loader = SceneLoader()
    assert loader.load_scene(str(path))["name"] == "On disk"
    loader.documents[document_key(path)] = {"name": "Open in editor", "entities": []}
    assert loader.load_scene(str(path))["name"] == "Open in editor"
    unsaved = tmp_path / "not_saved_yet.json"
    loader.documents[document_key(unsaved)] = {"name": "Only in editor", "entities": []}
    assert loader.load_scene(str(unsaved))["name"] == "Only in editor"


# --- maps ----------------------------------------------------------------------------------


def test_map_file_paths_sit_next_to_the_room_in_either_separator_style() -> None:
    expected = ("packs/core_regions/maps/house.json", "../maps/house.json")
    assert ops.map_file_paths("packs/core_regions/scenes/house.json") == expected
    assert ops.map_file_paths("packs/core_regions/scenes/house.json".replace("/", chr(92))) == expected
    skeleton = ops.map_skeleton("packs/core_regions/maps/house.json", 6, 4)
    assert skeleton["tilesets"] == [{"firstgid": 1, "source": "../../../assets/tilesets/starter.json"}]
    assert [layer["name"] for layer in skeleton["layers"]] == [ops.GROUND, ops.WALLS, ops.OVERHEAD]
    assert all(len(layer["data"]) == 24 for layer in skeleton["layers"])


def test_add_map_fills_ground_draws_border_and_validates() -> None:
    scene, map_path, skeleton = ops.add_map(_scene(), "packs/core_regions/scenes/start.json",
                                            width=6, height=4, ground=ops.STARTER_FLOOR, border=ops.STARTER_WALL)
    info = ops.map_info(scene)
    assert (info["width"], info["height"], info["tilewidth"]) == (6, 4, ops.TILE_SIZE)
    assert set(info["layers"][ops.GROUND]) == {ops.STARTER_FLOOR}
    walls = info["layers"][ops.WALLS]
    assert walls[0] == walls[5] == walls[18] == walls[23] == ops.STARTER_WALL  # corners
    assert walls[7] == 0  # interior is open
    assert scene["tilemap"]["collision_layer_id"] == ops.WALLS
    assert map_path == "packs/core_regions/maps/start.json" and skeleton["width"] == 6
    assert ops.scene_errors(scene) == []
    with pytest.raises(ops.OpError, match="already has a map"):
        ops.add_map(scene, "packs/core_regions/scenes/start.json", width=6, height=4)
    with pytest.raises(ops.OpError, match="between"):
        ops.add_map(_scene(), "packs/core_regions/scenes/start.json", width=2, height=4)


def test_paint_and_clear_cells() -> None:
    scene, _, _ = ops.add_map(_scene(), "s/scenes/a.json", width=4, height=4, ground=ops.STARTER_GRASS)
    scene = ops.paint_tiles(scene, ops.WALLS, [(0, 0), (1, 0), (9, 9)], ops.STARTER_WALL)  # (9, 9) is off the map
    walls = ops.map_info(scene)["layers"][ops.WALLS]
    assert walls[:2] == [ops.STARTER_WALL, ops.STARTER_WALL] and walls.count(ops.STARTER_WALL) == 2
    scene = ops.paint_tiles(scene, ops.WALLS, [(0, 0)], 0)  # the eraser paints 0 on the active layer
    info = ops.map_info(scene)
    assert info["layers"][ops.WALLS][:2] == [0, ops.STARTER_WALL] and info["layers"][ops.GROUND][0] == ops.STARTER_GRASS
    with pytest.raises(ops.OpError, match="no map"):
        ops.paint_tiles(_scene(), ops.GROUND, [(0, 0)], 1)


def test_new_maps_have_an_overhead_layer_drawn_above_and_never_blocking() -> None:
    scene, _, skeleton = ops.add_map(_scene(), "s/scenes/a.json", width=4, height=4)
    overhead = next(layer for layer in scene["tilemap"]["tile_layers"] if layer["id"] == ops.OVERHEAD)
    assert overhead["z"] >= 0 and overhead["collision"] is False and overhead["draw"] is True
    assert [layer["name"] for layer in skeleton["layers"]] == [ops.GROUND, ops.WALLS, ops.OVERHEAD]


def test_painting_overhead_on_an_older_map_adds_the_layer() -> None:
    scene, _, _ = ops.add_map(_scene(), "s/scenes/a.json", width=4, height=4)
    scene["tilemap"]["tile_layers"] = [la for la in scene["tilemap"]["tile_layers"] if la["id"] != ops.OVERHEAD]
    scene = ops.paint_tiles(scene, ops.OVERHEAD, [(1, 1)], 7)
    assert ops.map_info(scene)["layers"][ops.OVERHEAD][5] == 7
    assert ops.scene_errors(scene) == []


def test_stamps_tile_from_their_anchor() -> None:
    scene, _, _ = ops.add_map(_scene(), "s/scenes/a.json", width=6, height=4)
    stamp = [[1, 2], [3, 4]]
    scene = ops.paint_tiles(scene, ops.GROUND, ops.rect_cells((1, 1), (4, 2)), stamp, anchor=(1, 1))
    ground = ops.map_info(scene)["layers"][ops.GROUND]
    assert ground[6:12] == [0, 1, 2, 1, 2, 0]
    assert ground[12:18] == [0, 3, 4, 3, 4, 0]


def test_rect_cells_any_corner_order() -> None:
    assert ops.rect_cells((2, 1), (0, 0)) == [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)]


def test_fill_on_ground_stays_inside_walls_and_on_other_layers_follows_tiles() -> None:
    scene, _, _ = ops.add_map(_scene(), "s/scenes/a.json", width=6, height=5, ground=ops.STARTER_GRASS,
                              border=ops.STARTER_WALL)
    inside = ops.fill_cells(scene, ops.GROUND, (2, 2))
    assert inside == ops.rect_cells((1, 1), (4, 3))  # the walled interior only
    assert len(ops.fill_cells(scene, ops.GROUND, (0, 0))) == 6 * 2 + 3 * 2  # the wall ring itself
    assert len(ops.fill_cells(scene, ops.WALLS, (2, 2))) == 12  # empty walls cells, connected
    assert ops.fill_cells(scene, ops.GROUND, (9, 9)) == []


def test_tileset_references_append_without_changing_existing_ids() -> None:
    map_path = "packs/p/maps/a.json"
    doc = ops.map_skeleton(map_path, 4, 4)
    assert ops.map_tilesets(doc, map_path) == [(ops.TILESET_SOURCE, 1)]
    counts = {ops.TILESET_SOURCE: 16}
    doc2 = ops.with_tileset(doc, map_path, "assets/tilesets/forest.json", counts)
    assert ops.map_tilesets(doc2, map_path) == [(ops.TILESET_SOURCE, 1), ("assets/tilesets/forest.json", 17)]
    assert doc2["tilesets"][1]["source"] == "../../../assets/tilesets/forest.json"
    assert ops.with_tileset(doc2, map_path, "assets/tilesets/forest.json", counts) == doc2  # once only
    tileset = ops.tileset_document("Forest", "forest.png", 96, 64)
    assert (tileset["columns"], tileset["tilecount"], tileset["tilewidth"]) == (3, 6, 32)
    with pytest.raises(ops.OpError, match="smaller"):
        ops.tileset_document("Tiny", "tiny.png", 16, 16)


def test_paste_entity_copies_with_fresh_id_and_name_but_not_players() -> None:
    scene, pid = ops.place_prefab(_scene(), "start", PERSON_PREFAB, 300, 200)
    person = ops.find_entity(scene, pid)
    scene, copy_id = ops.paste_entity(scene, "start", person, 400, 200)
    pasted = ops.find_entity(scene, copy_id)
    assert copy_id != pid and pasted["name"] != person["name"] and pasted["x"] == 400.0
    assert pasted["behaviour_config"] == person["behaviour_config"]
    with pytest.raises(ops.OpError, match="player"):
        ops.paste_entity(scene, "start", ops.find_entity(scene, "start_player"), 0, 0)


def test_cell_and_world_coordinates_round_trip() -> None:
    scene, _, _ = ops.add_map(_scene(), "s/scenes/a.json", width=10, height=5)
    info = ops.map_info(scene)
    for col, row in ((0, 0), (9, 4), (3, 2)):
        assert ops.cell_at(info, *ops.cell_center(info, col, row)) == (col, row)
    assert ops.cell_center(info, 0, 0) == (16.0, 5 * 32 - 16.0)  # row 0 is the top row
    assert ops.cell_at(info, -1, 10) is None and ops.cell_at(info, 10, 5 * 32 + 1) is None


def test_resize_map_grows_and_shrinks_at_the_top_right_keeping_painted_cells() -> None:
    scene, _, _ = ops.add_map(_scene(), "s/scenes/a.json", width=4, height=4)
    scene = ops.paint_tiles(scene, ops.WALLS, [(0, 3)], ops.STARTER_WALL)  # bottom-left cell (row 3 of 4)
    bigger = ops.resize_map(scene, 6, 5)
    info = ops.map_info(bigger)
    assert (info["width"], info["height"]) == (6, 5)
    assert info["layers"][ops.WALLS][4 * 6] == ops.STARTER_WALL  # still bottom-left: the new row went on top
    assert ops.resize_map(bigger, 4, 4)["tilemap"] == scene["tilemap"]
    with pytest.raises(ops.OpError, match="between"):
        ops.resize_map(scene, 2, 4)


def test_set_entity_fields_sets_and_removes_but_refuses_what_the_runtime_would_not_load() -> None:
    scene = _scene()
    collider = {"kind": "circle", "r": 12, "offset_y": -20}
    scene = ops.set_entity_fields(scene, "start_player", solid=False, components={"collider": collider})
    player = ops.find_entity(scene, "start_player")
    assert player["solid"] is False and player["components"]["collider"] == collider
    assert "solid" not in ops.find_entity(ops.set_entity_fields(scene, "start_player", solid=None), "start_player")
    feet = ops.set_entity_fields(scene, "start_player", feet="frame")  # (E40: where an HD-2D picture stands)
    assert ops.find_entity(feet, "start_player")["feet"] == "frame"
    with pytest.raises(ops.OpError, match="unloadable"):
        ops.set_entity_fields(scene, "start_player", feet="toes")
    with pytest.raises(ops.OpError, match="unloadable"):
        ops.set_entity_fields(scene, "start_player", wobble=1)  # unknown to the strict schema
    with pytest.raises(ops.OpError, match="own operations"):
        ops.set_entity_fields(scene, "start_player", behaviours=[])


def test_array_fields_take_comma_separated_text() -> None:
    assert ops.coerce_field({"type": "array"}, "a, b,,c ") == ["a", "b", "c"]
    assert ops.coerce_field({"type": "array"}, ["x"]) == ["x"]


def test_a_save_slot_finds_its_map_next_to_the_room_it_was_saved_in(tmp_path, monkeypatch) -> None:
    room_path = tmp_path / "packs" / "r" / "scenes" / "a.json"
    room_path.parent.mkdir(parents=True)
    scene, _, _ = ops.add_map(_scene(), "packs/r/scenes/a.json", width=4, height=4)
    slot = {**scene, "save_format_version": 1, "meta": {"scene_path": str(room_path)}}
    (tmp_path / "saves").mkdir()
    (tmp_path / "saves" / "quicksave.json").write_text(json.dumps(slot), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    loaded = SceneLoader().load_scene(str(tmp_path / "saves" / "quicksave.json"))
    expected = (room_path.parent / scene["tilemap"]["path"]).resolve()
    assert loaded["tilemap"]["resolved_path"] == str(expected)  # not saves/../maps/a.json


def test_patrol_points_typed_as_pairs_become_points() -> None:
    """Patrol's waypoints were split on commas into ["464", "192 700", "192"]: the patrol silently never ran."""
    spec = {"name": "patrol_points", "type": "array", "description": "List of {x,y} waypoints to visit"}
    assert ops.coerce_field(spec, "464,192; 700,192") == [{"x": 464.0, "y": 192.0}, {"x": 700.0, "y": 192.0}]
    assert ops.points_text(ops.coerce_field(spec, "464, 192 700, 192")) == "464,192; 700,192"
    with pytest.raises(ops.OpError):
        ops.coerce_field(spec, "464,192 700")
    assert ops.coerce_field({"name": "tags", "type": "array"}, '["a", "b"]') == ["a", "b"]  # JSON is read as JSON
    assert ops.coerce_field({"name": "tags", "type": "array"}, "a, b") == ["a", "b"]
