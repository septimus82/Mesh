"""An object spawned during play stays in the player's saves, however often they are saved and loaded.

A save lists the ids of the room's own objects (``meta.room_entity_ids``), so that an object its creator deletes later
is left out of it. Until TD4-PS that list was taken from the scene that was running, which after a load is the room and
the save: an object a game had spawned with an ``id`` was then listed as the room's, and gone at the second load. Real
(hidden) windows, new 2D and HD-2D projects, real save slots."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.test_room_save_only_edits_real_window import (
    ROOM,
    Play,
    _entity,
    play,  # noqa: F401  # (a fixture)
    project,  # noqa: F401  # (a fixture)
    pytestmark,  # noqa: F401  # (integration, the gpu lane)
)

OTHER = {"adventure": "house.json", "hd2d_rpg": "cottage.json"}
PICTURE = "assets/placeholder.png"
SLOTS = ("slot_1", "quicksave", "autosave")


def _spawn_everything(game: Play) -> None:
    """One object of each kind that can appear in play, through the code that makes it."""
    from engine.behaviours import drop_table
    from engine.behaviours.shooter import Shooter
    from engine.console_runtime import handlers_entity as console

    player = game.sc._find_player_sprite()
    shooter = Shooter(player, game.window)
    shooter.projectile_speed, shooter.range, shooter.target_tag = 0.01, 1e6, "nobody"
    shooter._spawn_projectile(0)
    drop_table._lay(game.window, None, {"x": 210.0, "y": 60.0}, "healing_potion", 1)
    console.handle_spawn(game.window.console_controller, [PICTURE, "220", "60"])
    console.handle_spawn_like(game.window.console_controller, ["Crab", "230", "60"])
    for data in ({"name": "Summoned", "sprite": PICTURE}, {"id": "summon_1", "name": "Summoned too", "sprite": PICTURE},
                 {"id": "monster_1", "prefab_id": "crab"}):
        sprite = game.sc.create_sprite({"x": 240.0, "y": 60.0, "layer": "entities", **data})
        game.sc.add_sprite_to_layer(sprite, "entities")
    assert game.sc.debug_add_entity_payload({"id": "painted_1", "prefab_id": "crab", "x": 250.0, "y": 60.0})
    game.window.on_update(1 / 60)


def _spawned(game: Play) -> dict[str, int]:
    """How many of each spawned kind the room has now."""
    sprites = [s for s in game.sc.all_sprites if hasattr(s, "mesh_entity_data")]
    ids, names = [s.mesh_id for s in sprites], [str(s.mesh_name) for s in sprites]
    return {"projectile": sum(n.startswith("proj_") for n in names),
            "dropped item": sum("PickupCollectible" in s.mesh_behaviours for s in sprites),
            "console spawn": sum(n.startswith("spawned_") for n in names),
            "console spawn_like": sum(ids.count(f"{i}__dup1") for i in ("plain", "own")),
            "game code, no id": names.count("Summoned"),
            **{f"id {i}": ids.count(i) for i in ("summon_1", "monster_1", "painted_1")}}


def _load(game: Play, slot: str) -> None:
    assert game.window.save_manager.load_game(slot) is True
    game.window.on_update(1 / 60)


def _new_game(game: Play) -> None:
    controller = game.window.game_state_controller
    controller.replace_state(type(controller.state)())
    game.window.load_scene(ROOM)
    game.window.on_update(1 / 60)


def test_every_kind_of_spawned_object_is_there_after_five_rounds_in_every_kind_of_slot(play: Play) -> None:  # noqa: F811
    for slot in SLOTS:
        _new_game(play)
        assert not any(_spawned(play).values())
        _spawn_everything(play)
        assert set(_spawned(play).values()) == {1}, _spawned(play)
        for round_ in range(1, 6):
            meta = play.slot(slot)["meta"]
            assert meta["room_entity_ids"] == sorted(e["id"] for e in play.read()["entities"]), (slot, round_)
            _load(play, slot)
            assert set(_spawned(play).values()) == {1}, (slot, round_, _spawned(play))


def test_leaving_the_room_ends_what_was_spawned_in_it_and_the_saves_after_that_stay_clean(
        play: Play, request: Any) -> None:  # noqa: F811
    other = str(Path(ROOM).with_name(OTHER[request.node.callspec.params["project"]]).as_posix())
    for slot in SLOTS:
        _new_game(play)
        _spawn_everything(play)
        for round_ in range(1, 6):
            for room in (other, ROOM):
                play.window.request_scene_change(room)
                for _ in range(90):
                    play.window.on_update(1 / 60)
                assert play.sc.current_scene_path == room
            assert not any(_spawned(play).values()), (slot, round_)
            play.slot(slot)
            _load(play, slot)
            assert not any(_spawned(play).values()), (slot, round_)
        ids = [s.mesh_id for s in play.sc.all_sprites if hasattr(s, "mesh_entity_data")]
        assert sorted(filter(None, ids)) == sorted(e["id"] for e in play.read()["entities"])


def test_what_the_creator_changes_in_the_room_still_reaches_the_save(play: Play) -> None:  # noqa: F811
    """Deleted from the room: gone from the save, also an object a flag hid, or play had removed, when it was saved.
    Added to the room under the id of a spawned object: an id is one object, so it is the room's, as the room has it,
    standing where the save left it, as for every object the room has."""
    room = play.read()
    room["entities"] += [{"id": "ghost", "name": "Ghost", "x": 40, "y": 40, "require_flags": ["night"]}]
    play.room.write_text(json.dumps(room), encoding="utf-8")
    _new_game(play)
    _spawn_everything(play)
    play.sc.debug_find_sprite_by_entity_id("own").remove_from_sprite_lists()
    for _ in range(2):  # (the second save is made from a loaded one)
        play.slot("slot_1")
        _load(play, "slot_1")
    saved = play.slot("slot_1")
    assert _entity(saved, "ghost") and _entity(saved, "own"), "the save still carries both: nothing proved otherwise"

    room["entities"] = [e for e in room["entities"] if e["id"] not in ("plain", "own", "ghost")]
    room["entities"].append({"id": "summon_1", "name": "A new villager", "x": 32, "y": 32, "sprite": PICTURE})
    play.room.write_text(json.dumps(room), encoding="utf-8")
    _load(play, "slot_1")
    play.window.set_flag("night", True)
    resaved = play.slot("slot_1")
    assert {"plain", "own", "ghost"}.isdisjoint(e.get("id") for e in resaved["entities"])
    assert _spawned(play)["id monster_1"] == _spawned(play)["game code, no id"] == 1
    assert _spawned(play)["id summon_1"] == 1
    villager = play.sc.debug_find_sprite_by_entity_id("summon_1")
    assert (villager.mesh_name, villager.center_x, villager.center_y) == ("A new villager", 240.0, 60.0)


def test_a_spawned_object_never_takes_the_place_of_a_room_object_of_its_kind(play: Play) -> None:  # noqa: F811
    """The room's crab was defeated, its healing potion picked up and another crab is hidden by a flag; then a crab and a
    potion of the same names appear in play. Each is its own object in the save: they are still there after loading,
    and the room's three are as play left them."""
    room = play.read()
    room["entities"] += [{"id": "potion", "name": "Healing Potion", "sprite": PICTURE, "x": 40, "y": 40},
                         {"id": "hidden", "prefab_id": "crab", "x": 48, "y": 48, "require_flags": ["night"]}]
    # (an object without an id can't be told from a room object without one, so this one is there for the first only)
    no_id = {"prefab_id": "crab", "x": 56, "y": 56, "require_flags": ["night"]}
    from engine.behaviours import drop_table

    for monster in ({"id": "monster_1"}, {}):
        entities = room["entities"] + ([no_id] if monster else [])
        play.room.write_text(json.dumps({**room, "entities": entities}), encoding="utf-8")
        _new_game(play)
        for gone in ("plain", "own", "potion"):
            play.sc.debug_find_sprite_by_entity_id(gone).remove_from_sprite_lists()
        sprite = play.sc.create_sprite({"x": 240.0, "y": 60.0, "layer": "entities", "prefab_id": "crab", **monster})
        play.sc.add_sprite_to_layer(sprite, "entities")
        drop_table._lay(play.window, None, {"x": 210.0, "y": 60.0}, "healing_potion", 1)

        def crabs_and_potions() -> list[tuple[Any, str, float]]:
            return sorted(((s.mesh_id, str(s.mesh_name), s.center_x) for s in play.sc.all_sprites
                           if getattr(s, "mesh_name", None) in ("Crab", "Healing Potion")), key=str)

        expected = [(None, "Healing Potion", 210.0), (monster.get("id"), "Crab", 240.0)]
        assert crabs_and_potions() == sorted(expected, key=str)
        for round_ in range(1, 6):
            saved = play.slot("slot_1")
            assert (_entity(saved, "hidden")["x"], _entity(saved, "hidden")["y"]) == (48.0, 48.0)
            assert not monster or [e["x"] for e in saved["entities"] if e.get("x") == 56 and "id" not in e] == [56]
            _load(play, "slot_1")
            assert crabs_and_potions() == sorted(expected, key=str), (monster, round_)


def test_a_different_object_under_a_used_id_or_name_comes_back_as_itself(play: Play) -> None:  # noqa: F811
    """A monster defeated after a load, then another kind of object spawned under its id: it came back as the monster. The
    same for objects without an id that share a name: the second had the first one's picture."""
    picture = next((play.root / "assets/sprites").rglob("*.png")).relative_to(play.root).as_posix()
    old = {"name": "Old man", "sprite": PICTURE, "behaviours": ["Dialogue"], "dialogue_lines": ["I was here first."]}
    chest = {"name": "Chest", "sprite": picture, "tag": "chest", "dialogue_lines": ["Creak."]}
    loot, other = {"name": "Loot", "sprite": PICTURE}, {"name": "Loot", "sprite": picture}
    cases = [({"id": "m", "prefab_id": "crab"}, {"id": "m", **chest}), ({"id": "m", **old}, {"id": "m", "prefab_id": "crab"}),
             ({"id": "m", **old}, {"id": "m", **chest}), (loot, other)]

    def there(kind: dict[str, Any]) -> list[Any]:
        name = "Crab" if "prefab_id" in kind else kind["name"]
        return [s for s in play.sc.all_sprites if getattr(s, "mesh_name", None) == name and s.center_x == 240.0]

    for first, second in cases:
        _new_game(play)
        for kind in (first, second):
            for sprite in there(first) if kind is second else ():
                sprite.remove_from_sprite_lists()
            made = play.sc.create_sprite({"x": 240.0, "y": 60.0, "layer": "entities", **kind})
            play.sc.add_sprite_to_layer(made, "entities")
            for round_ in range(3):
                play.slot("slot_1")
                _load(play, "slot_1")
                (sprite,) = there(kind)
                data = sprite.mesh_entity_data
                assert {k: data.get(k) for k in kind if k != "behaviours"} == {
                    k: v for k, v in kind.items() if k != "behaviours"}, (first, second, round_)
                assert ("dialogue_lines" in kind) == bool(data.get("dialogue_lines")), (first, second, round_)


def test_of_several_objects_with_one_id_as_many_are_the_rooms_as_its_file_has() -> None:
    from engine.scene_runtime.room_memory import id_counts
    from engine.scene_runtime.saved_world import carried

    assert id_counts([{"id": "x"}, {"id": "y"}, {"id": "x"}, {"name": "no id"}]) == {"x": 2, "y": 1}
    entities = [{"id": "x", "n": 0}, {"id": "y"}, {"id": "x", "n": 1}, {"id": "x", "n": 2}, {"id": "spawned"}]
    assert carried(entities, {}, {"x": 2, "y": 1}) == {3, 4}
    assert carried(entities, {}, {"x": 1, "y": 1}) == {2, 3, 4}


def test_a_defeated_spawned_object_stays_gone_and_a_new_one_with_its_id_stays(play: Play, request: Any) -> None:  # noqa: F811
    """Defeated after a load, a spawned object doesn't come back at a later one: a plain object, a monster whose prefab
    respawns (the room's own do, one spawned in play isn't the room's), and a second object with a room object's id. Its
    id is free then: another object spawned with it is as new as any, also after a room change."""
    from engine.json_io import write_json_atomic
    from engine.prefabs import get_prefab_manager

    catalogue = play.root / "assets/prefabs.json"
    boar = {"id": "boar", "display_name": "Boar", "tags": [], "entity": {"sprite": PICTURE, "respawn": True}}
    write_json_atomic(catalogue, [*json.loads(catalogue.read_text(encoding="utf-8")), boar])
    get_prefab_manager().load(force=True)
    other = str(Path(ROOM).with_name(OTHER[request.node.callspec.params["project"]]).as_posix())

    def spawn(entity_id: str, x: float, **kind: Any) -> None:
        sprite = play.sc.create_sprite({"id": entity_id, "x": x, "y": 60.0, "layer": "entities", **kind})
        play.sc.add_sprite_to_layer(sprite, "entities")

    def at(entity_id: str) -> list[float]:
        return sorted(s.center_x for s in play.sc.all_sprites if getattr(s, "mesh_id", None) == entity_id)

    def rounds(how_many: int) -> None:
        for _ in range(how_many):
            play.slot("slot_1")
            _load(play, "slot_1")

    kinds: dict[str, dict[str, Any]] = {"summon": {"sprite": PICTURE}, "boar_1": {"prefab_id": "boar"},
                                        "plain": {"prefab_id": "crab"}}
    for entity_id, kind in kinds.items():
        rooms_own = [96.0] if entity_id == "plain" else []
        for change_room in (False, True):
            _new_game(play)
            spawn(entity_id, 240.0, **kind)
            rounds(2)
            assert at(entity_id) == [*rooms_own, 240.0], entity_id
            next(s for s in play.sc.all_sprites if getattr(s, "mesh_id", None) == entity_id
                 and s.center_x == 240.0).remove_from_sprite_lists()
            for _ in range(3):
                rounds(1)
                assert at(entity_id) == rooms_own, (entity_id, "defeated")
            for room in (other, ROOM) if change_room else ():
                play.window.request_scene_change(room)
                for _ in range(90):
                    play.window.on_update(1 / 60)
                assert play.sc.current_scene_path == room
            assert at(entity_id) == rooms_own, (entity_id, change_room)
            spawn(entity_id, 250.0, **kind)
            for _ in range(3):
                rounds(1)
                assert at(entity_id) == [*rooms_own, 250.0], (entity_id, "spawned again", change_room)


def test_a_new_object_under_the_id_of_one_that_is_gone_starts_as_new(play: Play) -> None:  # noqa: F811
    """What the room remembered of the gone one (a chest: looted) isn't the new one's: right away, and after a save and
    a load. What the new one does is remembered then; loot a defeated one left on the ground still lies there."""
    chest = {"name": "Chest", "sprite": PICTURE, "y": 40, "behaviours": ["RewardChest"],
             "behaviour_config": {"RewardChest": {"gold": 5}}}
    room = play.read()
    room["entities"] += [{**chest, "id": "chest", "x": 40}, {**chest, "id": "other", "x": 80}]
    play.room.write_text(json.dumps(room), encoding="utf-8")

    def one(entity_id: str) -> Any:
        (sprite,) = [s for s in play.sc.all_sprites if getattr(s, "mesh_id", None) == entity_id]
        return next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "RewardChest")

    def spawn(entity_id: str) -> None:
        play.sc.add_sprite_to_layer(play.sc.create_sprite({**chest, "id": entity_id, "x": 200, "layer": "entities"}), "entities")

    def round_() -> None:
        play.slot("slot_1")
        _load(play, "slot_1")

    for entity_id in ("chest", "summoned"):  # (the room's own chest; one that was itself spawned)
        _new_game(play)
        if entity_id == "summoned":
            spawn(entity_id)
            round_()
        for other in (entity_id, "other"):
            one(other).on_interact(play.sc._find_player_sprite())
            assert one(other).looted
        memory = play.window.game_state_controller.get_var("room_memory")
        left = {"left": {"x": 210.0, "y": 60.0, "elevation": 0.0, "items": {"healing_potion": 1}}}
        next(iter(memory.values()))["facts"][entity_id]["DropTable"] = left
        one(entity_id).entity.remove_from_sprite_lists()
        spawn(entity_id)
        assert not one(entity_id).looted, entity_id
        round_()
        assert not one(entity_id).looted and one(other).looted, (entity_id, "after a load")
        assert _spawned(play)["dropped item"] == 1
        one(entity_id).on_interact(play.sc._find_player_sprite())
        round_()
        assert one(entity_id).looted, (entity_id, "its own")
        one(entity_id).entity.remove_from_sprite_lists()
        assert play.window.save_manager.load_game("slot_1") is True
        spawn(entity_id)  # (in the frame the room being left still has: the save's chest is another)
        play.window.on_update(1 / 60)
        assert one(entity_id).looted, (entity_id, "a load on its way")
        spawn("other")  # (one with that id is there: nothing of it is forgotten)
        memory = play.window.game_state_controller.get_var("room_memory")
        assert next(iter(memory.values()))["facts"]["other"] == {"RewardChest": {"looted": True}}


def test_a_room_built_again_by_a_tool_keeps_what_its_objects_remember(play: Play) -> None:  # noqa: F811
    room = play.read()
    room["entities"].append({"id": "chest", "name": "Chest", "x": 40, "y": 40, "sprite": PICTURE, "behaviours": ["RewardChest"],
                             "behaviour_config": {"RewardChest": {"gold": 5}}})
    play.room.write_text(json.dumps(room), encoding="utf-8")
    _new_game(play)

    def chest() -> Any:
        return play.sc.debug_find_sprite_by_entity_id("chest").mesh_behaviours_runtime[0]

    chest().on_interact(play.sc._find_player_sprite())
    assert play.sc.debug_apply_authored_scene_payload(play.sc.get_authored_scene_payload())
    assert chest().looted
