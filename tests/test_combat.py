"""Tests for combat system."""

from unittest.mock import MagicMock

import pytest

import engine.optional_arcade as optional_arcade
from engine.behaviours.combat import Combat
from engine.behaviours.health import Health
from engine.behaviours.hitbox import Hitbox
from engine.combat_constants import (
    EVENT_COMBAT_DAMAGE,
    EVENT_COMBAT_DEATH,
    EVENT_COMBAT_HIT,
    EVENT_DAMAGE_APPLIED_ALIAS,
)
from engine.config import EngineConfig
from engine.events import MeshEventBus
from engine.game import GameWindow
from engine.game_state_controller import GameStateController


class MockEntity(optional_arcade.arcade.Sprite):
    def __init__(self, name="Mock"):
        super().__init__()
        self.mesh_name = name
        self.mesh_tag = "player"
        self.mesh_behaviours_runtime = []
        self.center_x = 0
        self.center_y = 0


class StatsWindow:
    def __init__(self, enabled: bool = True):
        self.engine_config = EngineConfig()
        self.engine_config.player_stats_enabled = enabled
        self.event_bus = MeshEventBus()
        self.game_state_controller = GameStateController(self)
        self.scene_controller = MagicMock()
        self.audio = MagicMock()

@pytest.fixture
def window():
    win = MagicMock(spec=GameWindow)
    win.scene_controller = MagicMock()
    win.scene_controller.all_sprites = []
    win.audio = MagicMock()
    win.engine_config = None
    win.game_state_controller = None
    win.input_controller = None
    return win

def test_combat_attack_cooldown(window):
    entity = MockEntity()
    combat = Combat(entity, window, cooldown=1.0)

    # First attack should succeed
    assert combat.attack() is True

    # Immediate second attack should fail due to cooldown
    assert combat.attack() is False

    # Update timer
    combat.update(0.5)
    assert combat.attack() is False

    combat.update(0.6)
    assert combat.attack() is True

def test_hitbox_damage(window):
    # Setup attacker hitbox
    hitbox_entity = MockEntity("Hitbox")
    hitbox = Hitbox(hitbox_entity, window, damage=10.0, target_tag="enemy")

    # Setup target
    target = MockEntity("Target")
    target.mesh_tag = "enemy"
    health = Health(target, window, max_hp=20.0)
    target.mesh_behaviours_runtime.append(health)

    # Mock scene controller to return target
    window.scene_controller.all_sprites = [hitbox_entity, target]

    # Mock collision check to return True
    with pytest.MonkeyPatch.context() as m:
        m.setattr(optional_arcade.arcade, "check_for_collision", lambda sprite, other: other is target)

        # Update hitbox
        hitbox.update(0.1)

        # Check damage
        assert health.hp == 10.0

        # Update again, should not damage again (hit list)
        hitbox.update(0.1)
        assert health.hp == 10.0

def test_health_death(window):
    entity = MockEntity()
    health = Health(entity, window, max_hp=10.0)

    # Setup event bus mock
    window.event_bus = MagicMock()

    health.apply_damage(5.0)
    assert health.hp == 5.0
    assert not health._dead

    health.apply_damage(5.0)
    assert health.hp == 0.0
    assert health._dead

    # Verify event emitted
    window.event_bus.emit.assert_called_with("died", actor=entity, name="Mock")


def test_player_defense_applied_when_enabled():
    window = StatsWindow(enabled=True)
    player = MockEntity("Hero")
    player.mesh_tag = "player"
    health = Health(player, window)
    starting_hp = health.hp
    defense = window.game_state_controller.get_player_stats().get("defense", 0)
    health.apply_damage(defense + 3)
    assert health.hp == pytest.approx(max(0.0, starting_hp - 3))


def test_combat_respects_player_stats_toggle():
    window_enabled = StatsWindow(enabled=True)
    player_enabled = MockEntity("HeroAtk")
    combat_enabled = Combat(player_enabled, window_enabled)
    assert combat_enabled.damage == window_enabled.game_state_controller.get_player_stats()["attack"]

    window_disabled = StatsWindow(enabled=False)
    player_disabled = MockEntity("HeroFlat")
    combat_disabled = Combat(player_disabled, window_disabled)
    # When disabled, default damage stays at the default (1.0) because stats are ignored
    assert combat_disabled.damage == 1.0


def test_health_emits_combat_alias_events_on_mesh_event_bus():
    window = StatsWindow(enabled=False)
    target = MockEntity("Dummy")
    target.mesh_tag = "enemy"
    health = Health(target, window, max_hp=4.0, hp=4.0)

    health.apply_damage(1.5, source_entity="archer", source_behaviour="Projectile")
    names = window.event_bus.get_recent_event_names(10)
    assert EVENT_COMBAT_HIT in names
    assert EVENT_COMBAT_DAMAGE in names
    assert EVENT_DAMAGE_APPLIED_ALIAS in names
    assert EVENT_COMBAT_DEATH not in names

    health.apply_damage(10.0, source_entity="archer", source_behaviour="Projectile")
    names = window.event_bus.get_recent_event_names(20)
    assert EVENT_COMBAT_DEATH in names
    assert names[-1] == "died"


def _wearing(gear: tuple[str, ...]) -> StatsWindow:
    """A game whose player has ``gear`` in the bag."""
    from engine.inventory import get_or_create_inventory

    window = StatsWindow()
    window.input_controller = None
    for item_id in gear:
        get_or_create_inventory(window.game_state_controller.state.values).add_item(item_id, 1)
    return window


@pytest.fixture
def gear(monkeypatch):
    import engine.inventory
    from engine.inventory import ItemDatabase, ItemDefinition

    db = ItemDatabase({
        item_id: ItemDefinition(id=item_id, name=item_id, description="", icon=None, stackable=False, max_stack=1,
                                tags=["equipment", slot], effects=effects)
        for item_id, slot, effects in (("sword", "weapon", {"attack": 5}), ("mail", "armor", {"max_hp": 20}))})
    monkeypatch.setattr(engine.inventory, "_ITEM_DB_CACHE", None)
    monkeypatch.setattr(engine.inventory.ItemDatabase, "load", classmethod(lambda cls, *a, **k: db))
    yield ("sword", "mail")
    engine.inventory._ITEM_DB_CACHE = None


def _hit(combat: Combat, window: StatsWindow) -> float:
    combat._cooldown_timer = 0.0
    assert combat.attack()
    return window.scene_controller._create_sprite.call_args.args[0]["behaviour_config"]["Hitbox"]["damage"]


@pytest.mark.fast
def test_a_hit_is_the_attack_the_character_page_shows_with_the_weapon_once(gear):
    """#751 (owner, 2026-12-26): a +5 sword showed attack 10 and hit for 15."""
    window = _wearing(gear)
    gs = window.game_state_controller
    combat = Combat(MockEntity("Hero"), window)
    bare = gs.get_player_stats()["attack"]
    assert _hit(combat, window) == bare
    assert gs.equip_item("sword")["ok"]  # (put on in the room, or worn as it is entered: the same)
    assert gs.get_player_stats()["attack"] == bare + 5
    assert _hit(combat, window) == _hit(Combat(MockEntity("Hero"), window), window) == bare + 5
    gs.unequip("weapon")
    assert _hit(combat, window) == bare


@pytest.mark.fast
def test_damage_a_creator_or_a_game_sets_still_gets_the_weapon_on_top(gear):
    window = _wearing(gear)
    assert window.game_state_controller.equip_item("sword")["ok"]
    assert _hit(Combat(MockEntity("Hero"), window, damage=3.0), window) == 8.0
    combat = Combat(MockEntity("Hero"), window)
    combat.damage = 40.0  # (a game's own code, in play)
    assert _hit(combat, window) == 45.0


@pytest.mark.fast
def test_a_higher_maximum_health_is_room_to_heal_at_once_and_no_free_health(gear):
    window = _wearing(gear)
    gs = window.game_state_controller
    health = Health(MockEntity("Hero"), window)
    full = gs.get_player_stats()["max_hp"]
    assert (health.hp, health.max_hp) == (full, full)
    assert gs.equip_item("mail")["ok"]
    assert health.heal(5.0) == 5.0  # (in the bag: no frame has passed)
    health.update(0.1)
    assert (health.hp, health.max_hp) == (full + 5, full + 20)
    gs.unequip("armor")
    health.update(0.1)
    assert (health.hp, health.max_hp) == (full, full)  # (what no longer fits is gone, as at a door)


@pytest.mark.fast
def test_a_maximum_a_creator_or_a_game_sets_is_left_alone(gear):
    window = _wearing(gear)
    own = Health(MockEntity("Hero"), window, max_hp=7.0)
    raised = Health(MockEntity("Hero"), window)
    raised.max_hp = 99.0
    foe = MockEntity("Foe")
    foe.mesh_tag = "enemy"
    enemy = Health(foe, window, max_hp=12.0)
    for health in (own, raised, enemy):
        health.update(0.1)
    assert (own.max_hp, raised.max_hp, enemy.max_hp) == (7.0, 99.0, 12.0)
    raised.hp = 80.0
    assert window.game_state_controller.equip_item("mail")["ok"]
    for health in (own, raised, enemy):
        health.update(0.1)
    assert (own.max_hp, raised.max_hp, raised.hp, enemy.max_hp) == (7.0, 99.0, 80.0, 12.0)


@pytest.mark.fast
def test_the_maximum_follows_the_stats_after_a_load_too(gear):
    window = _wearing(gear)
    gs = window.game_state_controller
    health = Health(MockEntity("Hero"), window)
    bare = health.max_hp
    assert gs.equip_item("mail")["ok"]
    health.restore_state({"hp": 12.0, "max_hp": bare + 20})  # (a save made with the mail on)
    health.update(0.1)
    assert (health.hp, health.max_hp) == (12.0, bare + 20)
    gs.unequip("armor")
    health.update(0.1)
    assert (health.hp, health.max_hp) == (12.0, bare)
