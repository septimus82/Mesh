"""TD2-S5b item 5: the player finder walks the room once per scene tick, and every change that can move who the player
is forgets that walk (engine.player_identity.find_player_sprite's memo).

The memo is keyed on the tick (``mesh_tick``, advanced by the window every frame, paused or not, and by the scene's
update) and on ``sprites_changed``, which the engine calls wherever who the player is may change: every behaviour build
(``_rebuild_behaviours_for_sprite``: ``_create_sprite`` and ``add_sprite_to_layer``), every entity's ending
(``_end_behaviours``: its removal, a debug or editor delete), a room's layers cleared or rebuilt, a sprite appended to a
layer directly, the entity store's drain, a tag change (an entity mutation, a save's tags, an action list's
add_tag/remove_tag) and a project switch. A controller that is never updated has no tick and is walked on every call,
as before. Who is the player never changes:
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


# #908 review (F1, F2): each place the memo is forgotten, and each part of its key, has a test that fails without it.

def test_an_entitys_ending_forgets_the_walk() -> None:
    from engine.scene_controller_parts.entity_factory import _end_behaviours

    escort, hero = actor("escort", controlled=True), actor("hero", "player")
    room = Room(escort, hero)
    assert find_player_sprite(room) is hero
    room.layers["entities"].remove(hero)  # (a debug or editor delete: the list's own remove, then the ending)
    _end_behaviours(hero)
    assert find_player_sprite(room) is escort and is_player(escort, room)


def test_a_mesh_entity_sprite_removed_from_its_lists_is_no_longer_found() -> None:
    from engine import optional_arcade
    from engine.scene_controller_parts.entity_factory import _entity_sprite_class

    arcade = optional_arcade.arcade
    hero = _entity_sprite_class(arcade.Sprite)()
    hero.mesh_id, hero.mesh_tag, hero.mesh_tags, hero.mesh_behaviours_runtime = "hero", "player", ["player"], []
    escort = actor("escort", controlled=True)
    room = Room(escort)
    layer = arcade.SpriteList()
    layer.append(hero)
    room.layers["entities"] = [escort, *layer]
    room.layers["hero"] = layer
    assert find_player_sprite(room) is hero
    hero.remove_from_sprite_lists()  # (death, a pickup, expiry: kill())
    room.layers["entities"].remove(hero)
    assert find_player_sprite(room) is escort


class _BuildingRoom(Room):
    """A room whose sprites get behaviours made by the real ``_rebuild_behaviours_for_sprite``: each "behaviour" asks
    whether its sprite is the player as Health's and Combat's constructors do."""

    def __init__(self, *sprites: Any) -> None:
        super().__init__(*sprites)
        self.window = SimpleNamespace(event_bus=None)
        self.asked: list[tuple[str, bool]] = []

    def _ensure_entity_data_dict(self, sprite: Any) -> dict[str, Any]:
        return {}

    def track_scene_subscription(self, unsubscribe: Any) -> None:
        pass

    def _rebuild_behaviours_for_sprite(self, sprite: Any) -> None:
        from engine.scene_controller_parts.entity_factory import _rebuild_behaviours_for_sprite

        _rebuild_behaviours_for_sprite(self, sprite)


@pytest.fixture()
def building(monkeypatch: pytest.MonkeyPatch) -> Any:
    import engine.scene_controller_parts.entity_factory as factory

    def made(room: _BuildingRoom, sprite: Any, names: list[str], config_root: dict[str, Any]) -> list[Any]:
        room.asked.append((sprite.mesh_id, is_player(sprite, room)))
        return []

    monkeypatch.setattr(factory, "_create_behaviour_instances", made)
    return factory


def test_a_sprite_being_built_is_judged_afresh_and_seen_once_added(building: Any) -> None:
    """#908 F1: an undo or the palette rebuilds the room in one tick; the old hero's walk mustn't judge the new one."""
    old, hero = actor("old", "player"), actor("hero", "player")
    room = _BuildingRoom(old)
    assert find_player_sprite(room) is old  # (the walk this tick: the hero before the rebuild)
    room.layers["entities"].clear()  # (gone by a path that reports nothing)
    building._rebuild_behaviours_for_sprite(room, hero)  # (_create_sprite: built before it joins a layer)
    assert room.asked == [("hero", True)]  # (Health's max_hp from the player's stats)
    building.add_sprite_to_layer(room, hero)
    assert find_player_sprite(room) is hero and not is_player(old, room)


def test_a_rooms_layers_cleared_forget_the_walk() -> None:
    from engine.scene_controller_core import SceneController

    hero = actor("hero", "player")
    room = Room(hero)
    room._clear_tilemap_layers = lambda: None  # type: ignore[attr-defined]
    room.window = SimpleNamespace(clear_ui_elements=lambda: None)  # type: ignore[attr-defined]
    assert find_player_sprite(room) is hero
    SceneController._clear_layers(room)  # type: ignore[arg-type]
    assert find_player_sprite(room) is None


def test_a_project_switch_forgets_the_walk() -> None:
    from engine.paths import _project_changed

    hero = actor("hero", "player")
    room = Room(hero)
    assert find_player_sprite(room) is hero
    hero.mesh_tag, hero.mesh_tags = "npc", ["npc"]  # (another project's rooms: nothing else reported)
    _project_changed()
    assert find_player_sprite(room) is None


def test_is_player_answers_from_the_memo_only_for_its_tick_and_its_changes() -> None:
    first, second = actor("first", "player"), actor("second", "player")
    room = Room(first, second)
    assert is_player(first, room) and not is_player(second, room)
    first.mesh_tag, first.mesh_tags = "npc", ["npc"]  # (unreported: this tick's answer stands)
    assert is_player(first, room)
    room.mesh_tick += 1  # (the next frame)
    assert is_player(second, room) and not is_player(first, room)
    first.mesh_tag, first.mesh_tags = "player", ["player"]
    sprites_changed()  # (reported, in the same tick)
    assert is_player(first, room) and not is_player(second, room)


@pytest.mark.parametrize("tick", [1, None], ids=["ticked", "unticked"])
def test_in_a_room_without_a_player_no_sprite_is_the_player(tick: int | None) -> None:
    npcs = [actor(f"npc{i}", "npc") for i in range(3)]
    room = Room(*npcs, tick=tick)
    assert [is_player(s, room) for s in npcs] == [False] * 3
    assert is_player(actor("hero", "player"), room)  # (a candidate being built: the one, nothing queued)


def test_the_scenes_update_moves_the_tick_on() -> None:
    from engine.scene_controller_parts import runtime_hooks

    hero = actor("hero", "player")
    room = Room(hero)
    room.updater = SimpleNamespace(handle_update=lambda dt, controller: None)  # type: ignore[attr-defined]
    assert find_player_sprite(room) is hero
    hero.mesh_tag, hero.mesh_tags = "npc", ["npc"]  # (unreported)
    runtime_hooks.update(room, 1 / 60)
    assert find_player_sprite(room) is None


@pytest.mark.parametrize("state", ["paused", "game over"])
def test_the_window_moves_the_tick_on_every_frame_even_paused(state: str) -> None:
    """#908 F1: the scene's update is skipped while paused (an editor, Studio's edit mode, the pause menu) and on game
    over, so the window's frame moves the tick on itself: the memo never outlives a frame."""
    from engine.game_runtime.tick import on_update

    hero = actor("hero", "player")
    room = Room(hero)
    room.update = lambda dt: pytest.fail("the scene updated")  # type: ignore[attr-defined]
    window = SimpleNamespace(
        scene_controller=room, paused=state == "paused", game_over=state == "game over",
        input_controller=SimpleNamespace(update=lambda dt: None), ui_controller=SimpleNamespace(update=lambda dt: None),
        input=SimpleNamespace(is_key_down=lambda key: False, was_action_pressed=lambda action: False),
        game_over_screen=SimpleNamespace(space_was_down=True, visible=True))
    assert find_player_sprite(room) is hero
    hero.mesh_tag, hero.mesh_tags = "npc", ["npc"]  # (an edit made while paused, unreported)
    on_update(window, 1 / 60)  # type: ignore[arg-type]
    assert find_player_sprite(room) is None


def test_an_entity_added_by_the_palette_or_paint_is_seen_in_the_same_tick() -> None:
    """#908 F1: debug_add_entity_payload (entity paint, the palette, undo of a delete) appends to the layer directly,
    after the sprite's behaviours were made."""
    from engine.scene_runtime.authoring.entity_ops_parts.selection_ops import debug_add_entity_payload

    escort, hero = actor("escort", controlled=True), actor("hero", "player")
    room = Room(escort)
    room._loaded_scene_data = {"entities": []}  # type: ignore[attr-defined]
    room._create_sprite = lambda entity: hero  # type: ignore[attr-defined]  # (made: its build reported before it joined)
    assert find_player_sprite(room) is escort
    assert debug_add_entity_payload(room, {"id": "hero", "prefab_id": "player"})  # type: ignore[arg-type]
    assert find_player_sprite(room) is hero


def test_a_pasted_entity_is_seen_in_the_same_tick() -> None:
    """#908 review P4: debug_paste_entities_from_clipboard appends to the layer directly. Paste skips player payloads,
    but a prefab can resolve into a tagged player (here _create_sprite stands for that resolution)."""
    from engine.scene_runtime.authoring.selection_ops import debug_paste_entities_from_clipboard

    escort, hero = actor("escort", controlled=True), actor("hero", "player")
    room = Room(escort)
    room._loaded_scene_source_data = {"entities": []}  # type: ignore[attr-defined]
    room._create_sprite = lambda entity: hero  # type: ignore[attr-defined]
    assert find_player_sprite(room) is escort
    clipboard = {"entities": [{"orig_id": "a", "prefab_id": "knight"}], "rel_offsets": {"a": {"dx": 0, "dy": 0}},
                 "primary_id": "a"}
    pasted, _ = debug_paste_entities_from_clipboard(room, clipboard, anchor_x=0, anchor_y=0)  # type: ignore[arg-type]
    assert pasted and find_player_sprite(room) is hero


def test_a_console_spawn_is_seen_in_the_same_tick() -> None:
    """#908 review P4: the console's spawn appends to the layer directly."""
    from engine.console_runtime.handlers_entity import handle_spawn

    escort, hero = actor("escort", controlled=True), actor("hero", "player")
    room = Room(escort)
    room._create_sprite = lambda entity: hero  # type: ignore[attr-defined]
    console = SimpleNamespace(window=SimpleNamespace(scene_controller=room, all_sprites=[escort]), log=lambda text: None)
    assert find_player_sprite(room) is escort
    assert handle_spawn(console, ["hero.png", "1", "2"])
    assert find_player_sprite(room) is hero


# TD2-S5c (S5-3): a tagged sprite being built beside a player with only a PlayerController is the player (D1: tagged
# outranks PlayerController-only), in any case; never beside a tagged player, never once ended, never untagged.

@pytest.mark.parametrize("tag", ["player", "Player"])
@pytest.mark.parametrize("tick", [1, None], ids=["ticked", "unticked"])
def test_a_tagged_newcomer_outranks_a_playercontroller_only_player(tag: str, tick: int | None) -> None:
    escort, hero = actor("escort", controlled=True), actor("hero", tag)
    room = Room(escort, tick=tick)
    assert find_player_sprite(room) is escort
    assert is_player(hero, room) and is_player(hero, room)  # (the first walk, then the memo)
    assert is_player(escort, room)  # (until the hero joins the room)


def test_a_tagged_newcomer_doesnt_outrank_a_tagged_player() -> None:
    first, second = actor("first", "player"), actor("second", "Player")
    room = Room(first)
    assert not is_player(second, room) and not is_player(second, room)


def test_an_untagged_newcomer_doesnt_outrank_a_playercontroller_only_player() -> None:
    escort, other = actor("escort", controlled=True), actor("other", controlled=True)
    room = Room(escort)
    assert not is_player(other, room) and not is_player(other, room)


def test_a_despawned_tagged_sprite_isnt_a_newcomer() -> None:
    from engine.scene_controller_parts.entity_factory import _end_behaviours

    escort, hero = actor("escort", controlled=True), actor("hero", "player")
    room = Room(escort)
    _end_behaviours(hero)  # (gone from the room: its behaviours ended)
    assert not is_player(hero, room) and not is_player(hero, room)


@pytest.mark.parametrize("tick", [1, None], ids=["ticked", "unticked"])
def test_a_peers_tagged_avatar_doesnt_outrank_a_playercontroller_only_player(tick: int | None) -> None:
    """#911 review P3: a newcomer outranks a PlayerController-only player only as a candidate; a multiplayer peer's
    avatar (REMOTE_AVATAR) never is one, before or after it joins the room."""
    from engine.player_identity import REMOTE_AVATAR

    escort, peer = actor("escort", controlled=True), actor("net_player_2", "player")
    setattr(peer, REMOTE_AVATAR, True)
    room = Room(escort, tick=tick)
    assert find_player_sprite(room) is escort
    assert not is_player(peer, room) and not is_player(peer, room)  # (the first walk, then the memo)
    room.layers["entities"].append(peer)
    sprites_changed()
    assert not is_player(peer, room) and not is_player(peer, room)
    assert find_player_sprite(room) is escort and is_player(escort, room)
