"""TD2-S5b item 5: the player finder walks the room once per scene tick, and every change that can move who the player
is forgets that walk (engine.player_identity.find_player_sprite's memo).

The memo is keyed on the scene's tick (``mesh_tick``, advanced by the scene's update) and on ``sprites_changed``,
which the engine calls on a spawn or despawn (the entity store's drain, a layer added to, a room's layers cleared, an
entity sprite removed) and a tag change (an entity mutation, a save's tags, an action list's add_tag/remove_tag). A
controller that is never updated has no tick and is walked on every call, as before. Who is the player never changes:
the contract test (test_player_identity_contract.py) holds on ticked rooms too, here."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.player_identity import find_player_sprite, is_player, sprites_changed
from engine.scene_entity_store_controller import SceneEntityStoreController

pytestmark = pytest.mark.fast


class PlayerController:  # (the runtime rule matches the running behaviour by class name)
    pass


def actor(name: str, tag: str | None = None, *, controlled: bool = False) -> SimpleNamespace:
    return SimpleNamespace(mesh_id=name, mesh_tag=tag, mesh_tags=[tag] if tag else [], mesh_behaviours=[],
                           mesh_behaviours_runtime=[PlayerController()] if controlled else [])


class Room:
    """A scene controller as the finder sees it, with its real entity store, counting the finder's walks."""

    def __init__(self, *sprites: Any, tick: int | None = 1) -> None:
        self.layers: dict[str, list[Any]] = {"entities": list(sprites)}
        self.solid_sprites: list[Any] = []
        self.entities = SceneEntityStoreController(self)
        self.walks = 0
        if tick is not None:
            self.mesh_tick = tick

    @property
    def all_sprites(self) -> list[Any]:
        self.walks += 1
        return [s for layer in self.layers.values() for s in layer]


def test_one_walk_a_tick_shared_by_every_asker() -> None:
    hero, npcs = actor("hero", "player"), [actor(f"npc{i}", "npc") for i in range(5)]
    room = Room(*npcs, hero)
    assert find_player_sprite(room) is hero
    assert [is_player(s, room) for s in (*npcs, hero)] == [False] * 5 + [True]
    assert find_player_sprite(room) is hero and room.walks == 1
    room.mesh_tick += 1  # (the next frame)
    assert find_player_sprite(room) is hero and room.walks == 2


def test_an_unticked_controller_is_walked_every_time() -> None:
    hero = actor("hero", "player")
    room = Room(hero, tick=None)
    assert find_player_sprite(room) is hero and find_player_sprite(room) is hero
    assert room.walks == 2
    hero.mesh_tag, hero.mesh_tags = "npc", ["npc"]  # (no memo: a change shows at once, as before)
    assert find_player_sprite(room) is None


def test_a_spawn_and_a_despawn_in_the_same_tick_are_seen() -> None:
    escort, hero = actor("escort", controlled=True), actor("hero", "Player")
    room = Room(escort)
    assert find_player_sprite(room) is escort
    room.entities.enqueue_spawn(hero, layer_name="entities", is_solid=False)
    room.entities.apply_pending_ops(room)
    assert find_player_sprite(room) is hero  # (a tagged player beats the earlier PlayerController)
    room.entities.enqueue_despawn(hero)
    room.entities.apply_pending_ops(room)
    assert find_player_sprite(room) is escort
    assert is_player(escort, room) and not is_player(hero, room)


def test_a_tag_change_in_the_same_tick_is_seen() -> None:
    first, second = actor("first", "player"), actor("second", "player")
    room = Room(first, second)
    assert find_player_sprite(room) is first
    room.entities.apply_entity_mutation(first, tag="npc")  # (the entity store's tag change)
    first.mesh_tags = ["npc"]
    assert find_player_sprite(room) is second
    room.entities.apply_entity_mutation(first, tag="player")
    first.mesh_tags = ["player"]
    assert find_player_sprite(room) is first


def test_a_saves_tags_in_the_same_tick_are_seen() -> None:
    from engine.save_runtime.entity_state import SavedEntityState, apply_entity_state

    npc, hero = actor("npc", "npc"), actor("hero", "player")
    room = Room(npc, hero)
    assert find_player_sprite(room) is hero
    apply_entity_state(npc, SavedEntityState(entity_id="npc", tags=["player"], primary_tag="player"))
    assert find_player_sprite(room) is npc


def test_an_action_lists_tag_in_the_same_tick_is_seen() -> None:
    from engine.behaviours.action_list_runner import ActionListRunnerBehaviour

    npc, hero = actor("npc", "npc"), actor("hero", "player")
    room = Room(npc, hero)
    assert find_player_sprite(room) is hero
    runner = ActionListRunnerBehaviour.__new__(ActionListRunnerBehaviour)
    runner._resolve_target = lambda action: hero  # type: ignore[method-assign]
    hero.mesh_tag = "hero"  # (its primary tag isn't "player"; only its tags list says so)
    runner._action_modify_tag({"tag": "player"}, add=False)
    assert find_player_sprite(room) is None


def test_sprites_changed_forgets_the_walk_and_nothing_else_does() -> None:
    hero = actor("hero", "player")
    room = Room(hero)
    assert find_player_sprite(room) is hero
    hero.mesh_tag, hero.mesh_tags = "npc", ["npc"]  # (a change the engine doesn't report: kept until the next tick)
    assert find_player_sprite(room) is hero and room.walks == 1
    sprites_changed()
    assert find_player_sprite(room) is None and room.walks == 2
