"""PatternAttacker ``pack``: enemies in a pack engage together. When one member engages a target, or is hurt by one,
every other member of that pack in the room is alerted once (in stable entity id order) and engages that target within
its own leash, level and sight. Dead, hidden or frozen members, other packs and enemies without a pack are untouched.

Headless: the behaviour on plain stand-in sprites (no window), stepped by its own update.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.health import Health
from engine.behaviours.pattern_attacker import PatternAttacker
from engine.combat_constants import EVENT_COMBAT_HIT

pytestmark = pytest.mark.fast

DT = 1 / 20  # one combat tick
ROOM = object()  # (a sprite list: alive() asks that a sprite is in one)


class Bus:
    """The window's gameplay event bus, recording what is emitted."""

    def __init__(self) -> None:
        self.events: list[SimpleNamespace] = []

    def emit(self, event_type: str, *, source_entity: str = "", source_behaviour: str = "", **payload: Any) -> None:
        self.events.append(SimpleNamespace(type=event_type, payload=payload, source=source_entity))

    def engaged(self) -> list[str]:
        return [e.payload["attacker"] for e in self.events if e.type == "enemy_engaged"]


def _sprite(name: str, x: float, y: float = 100.0, *, tag: str = "enemy", eid: str | None = None) -> SimpleNamespace:
    sprite = SimpleNamespace(center_x=x, center_y=y, width=32.0, height=32.0, mesh_name=name, mesh_id=eid or name,
                             mesh_tag=tag, mesh_entity_data={}, sprite_lists=[ROOM], visible=True,
                             mesh_behaviours_runtime=[])
    return sprite


class Room:
    def __init__(self) -> None:
        self.bus = Bus()
        self.sprites: list[SimpleNamespace] = []
        controller = SimpleNamespace(all_sprites=self.sprites, solid_sprites=[],
                                     move_entity_with_collision=self._move,
                                     _find_player_sprite=lambda: self.hero)
        self.window = SimpleNamespace(scene_controller=controller, hd2d_world=None, paused=False, game_over=False,
                                      engine_config=None, is_dialogue_active=None, is_input_locked=None, event_bus=None,
                                      gameplay_event_bus=self.bus)
        self.hero = self.add(_sprite("Hero", 0.0, tag="player", eid="p1"))

    @staticmethod
    def _move(entity: Any, dx: float, dy: float) -> None:
        entity.center_x += dx
        entity.center_y += dy

    def add(self, sprite: SimpleNamespace, hp: float = 100.0) -> SimpleNamespace:
        def leave() -> None:  # (Health removes a beaten one from the room: gone from all_sprites, as in the game)
            sprite.sprite_lists.clear()
            self.sprites.remove(sprite)

        sprite.remove_from_sprite_lists = leave
        self.sprites.append(sprite)
        sprite.mesh_behaviours_runtime.append(Health(sprite, self.window, max_hp=hp, hp=hp))
        return sprite

    def enemy(self, name: str, x: float, *, eid: str | None = None, hp: float = 100.0,
              **config: Any) -> PatternAttacker:
        sprite = self.add(_sprite(name, x, eid=eid), hp)
        attacker = PatternAttacker(sprite, self.window, **{"speed": 0.0, **config})
        sprite.mesh_behaviours_runtime.append(attacker)
        return attacker

    def update(self, ticks: int = 1) -> None:
        """Each enemy's update in scene order, ``ticks`` times."""
        for _ in range(ticks):
            for sprite in list(self.sprites):
                for b in sprite.mesh_behaviours_runtime:
                    if isinstance(b, PatternAttacker) and not getattr(sprite, "frozen", False):
                        b.update(DT)

    def deliver(self) -> None:
        """The frame's events to each behaviour's on_event, as the scene controller delivers them."""
        events, self.bus.events = self.bus.events, []
        for event in events:
            for sprite in [s for s in self.sprites if s.sprite_lists]:  # (not to one removed since: #638)
                for b in sprite.mesh_behaviours_runtime:
                    interest = b.subscribed_event_types()
                    if interest is None or event.type in interest:
                        b.on_event(event)
        self.bus.events = events


# The hero stands at x 0; "Near" 100 px east of it (inside the default 160 px aggro_range), the others 174 px east
# (2.3 m from Near, outside their aggro_range, inside the default 256 px leash).
def test_engaging_one_member_engages_its_packmates() -> None:
    room = Room()
    near = room.enemy("Near", 100.0, pack="north")
    mate = room.enemy("Mate", 174.0, pack="north")
    room.update()
    assert near.target is room.hero and mate.target is room.hero
    assert room.bus.engaged() == ["Near", "Mate"]
    assert mate.provoked
    room.update(10)  # one alert per engagement: no rebroadcast, no second engagement
    assert room.bus.engaged() == ["Near", "Mate"]


def test_without_a_pack_the_partner_stands_by_as_before() -> None:
    room = Room()
    near = room.enemy("Near", 100.0)
    mate = room.enemy("Mate", 174.0)
    assert near.subscribed_event_types() == frozenset()
    room.update(10)
    assert near.target is room.hero and mate.target is None
    assert room.bus.engaged() == ["Near"]


def test_another_pack_and_no_pack_are_unaffected() -> None:
    room = Room()
    room.enemy("Near", 100.0, pack="north")
    south = room.enemy("South", 174.0, pack="south")
    alone = room.enemy("Alone", 174.0, eid="alone")
    room.update(5)
    assert south.target is None and alone.target is None
    assert room.bus.engaged() == ["Near"]


def _hit(room: Room, attacker: PatternAttacker, amount: float = 5.0, source: str = "Hero") -> None:
    """The hero hurts ``attacker`` through its Health (combat_hit), delivered as the scene controller does."""
    health = next(b for b in attacker.entity.mesh_behaviours_runtime if isinstance(b, Health))
    health.apply_damage(amount, source_entity=source, source_behaviour="AutoAttack", attack_tags=("melee",))
    assert any(e.type == EVENT_COMBAT_HIT for e in room.bus.events)
    room.deliver()


def test_hitting_one_member_engages_it_and_its_packmates() -> None:
    """The hero 220 px west of "Hit": outside every aggro_range, so nothing engages until it is hurt."""
    room = Room()
    room.hero.center_x = -120.0
    hit = room.enemy("Hit", 100.0, pack="north")
    mate = room.enemy("Mate", 174.0, pack="north", leash_range=400.0)
    other = room.enemy("Other", 174.0, eid="other", leash_range=400.0)  # (no pack)
    room.update(5)
    assert hit.target is None and mate.target is None
    _hit(room, hit)
    room.update()
    assert hit.target is room.hero and mate.target is room.hero and other.target is None
    assert room.bus.engaged() == ["Hit", "Mate"]
    _hit(room, hit)  # hurt again while engaged: its pack was alerted already
    room.update(3)
    assert room.bus.engaged() == ["Hit", "Mate"]


def test_hitting_a_member_without_a_pack_changes_nothing() -> None:
    room = Room()
    room.hero.center_x = -120.0
    hit = room.enemy("Hit", 100.0)
    room.update()
    _hit(room, hit)
    room.update(5)
    assert hit.provoked and hit.target is None and hit._hit_by is None  # (as before: hurt, but out of aggro_range)


def test_a_member_never_engages_or_chases_beyond_its_leash() -> None:
    room = Room()
    room.enemy("Near", 100.0, pack="north", speed=60.0)
    short = room.enemy("Short", 174.0, pack="north", leash_range=128.0, speed=60.0)  # the hero is 174 px from its home
    room.update(60)
    assert short.target is None and short.entity.center_x == 174.0  # never alerted into a chase it may not make
    assert room.bus.engaged() == ["Near"]  # (not engaged, even for a moment)

    room2 = Room()
    near = room2.enemy("Near", 100.0, pack="north", speed=60.0)
    mate = room2.enemy("Mate", 174.0, pack="north", leash_range=200.0, speed=60.0)
    room2.update()
    assert mate.target is room2.hero
    room2.hero.center_x = -200.0  # beyond both leashes: each lets go by its own rule and walks home
    for _ in range(120):
        room2.update()
        assert abs(mate.entity.center_x - 174.0) <= 200.0 + 1e-6
    assert mate.target is None and near.target is None
    assert [e.payload["attacker"] for e in room2.bus.events if e.type == "enemy_disengaged"] == ["Near", "Mate"]


def test_a_member_out_of_sight_does_not_join() -> None:
    """A wall at x 150: Near (x 100) sees the hero (x 0); Walled (x 174) doesn't (its usual sight rule, line_clear)."""
    room = Room()
    near = room.enemy("Near", 100.0, pack="north")
    walled = room.enemy("Walled", 174.0, pack="north")
    wall = _sprite("Wall", 150.0, tag="", eid="wall")
    wall.width, wall.height = 8.0, 400.0
    room.window.scene_controller.solid_sprites = [wall]
    room.update()
    assert near.target is room.hero and walled.target is None
    assert room.bus.engaged() == ["Near"]  # (not engaged, even for a moment)


def test_dead_hidden_and_frozen_members_do_not_join() -> None:
    room = Room()
    room.enemy("Near", 100.0, pack="north")
    dead = room.enemy("Dead", 174.0, pack="north", eid="d")
    hidden = room.enemy("Hidden", 174.0, pack="north", eid="h")
    frozen = room.enemy("Frozen", 174.0, pack="north", eid="f")
    gone = room.enemy("Gone", 174.0, pack="north", eid="g")
    next(b for b in dead.entity.mesh_behaviours_runtime if isinstance(b, Health))._dead = True
    hidden.entity.visible = False  # (show_when hides it)
    frozen.entity.frozen = True
    gone.entity.sprite_lists = []  # (removed from the room)
    room.update(3)
    assert [m.target for m in (dead, hidden, frozen, gone)] == [None] * 4
    assert room.bus.engaged() == ["Near"]


def test_an_engaged_member_keeps_its_own_target() -> None:
    room = Room()
    other = room.add(_sprite("Second", 300.0, tag="player", eid="p2"))
    near = room.enemy("Near", 100.0, pack="north", leash_range=160.0)  # (Second, 200 px off, is beyond its leash)
    busy = room.enemy("Busy", 250.0, pack="north", eid="busy")  # 50 px from Second: engages it first
    room.sprites.remove(busy.entity)
    room.sprites.insert(0, busy.entity)  # (updated first)
    room.update()
    assert busy.target is other and near.target is room.hero  # Near's alert left Busy on Second
    assert room.bus.engaged() == ["Busy", "Near"]


def _join_order(scene_order: list[str]) -> tuple[list[str], list[Any]]:
    room = Room()
    for name in scene_order:
        room.enemy(name, 174.0, pack="north", eid=f"id-{name}")
    near = room.enemy("Near", 100.0, pack="north", eid="id-0")
    room.update(3)
    assert near.target is room.hero
    return room.bus.engaged(), [(e.type, sorted(e.payload.items())) for e in room.bus.events]


def test_alerts_go_in_stable_entity_id_order_whatever_the_scene_order() -> None:
    first, events1 = _join_order(["c", "a", "d", "b"])
    again, events2 = _join_order(["c", "a", "d", "b"])
    shuffled, _ = _join_order(["b", "d", "a", "c"])
    assert first == again == shuffled == ["Near", "a", "b", "c", "d"]
    assert events1 == events2


def test_an_alert_provokes_a_member_still_waiting_for_its_require_flag() -> None:
    """A mixed pack: an ungated member engages; its packmate gated by ``require_flag`` (not set) joins and is hostile
    (documented: hostile once the flag is set, once hurt, or once alerted by its pack)."""
    room = Room()
    room.window.get_flag = lambda name: False
    room.enemy("Near", 100.0, pack="north")
    gated = room.enemy("Gated", 174.0, pack="north", require_flag="alarm")
    assert not gated.hostile()
    room.update()
    assert gated.target is room.hero and gated.hostile()


def test_a_killing_blow_on_one_member_alerts_its_packmates() -> None:
    """The beaten member is removed before events are delivered (it hears nothing): its packmates take up the
    combat_death naming it."""
    room = Room()
    room.hero.center_x = -120.0  # (outside every aggro_range)
    weak = room.enemy("Weak", 100.0, pack="north", hp=5.0)
    mate = room.enemy("Mate", 174.0, pack="north", leash_range=400.0)
    other = room.enemy("Other", 174.0, eid="other", leash_range=400.0, pack="south")
    room.update()
    _hit(room, weak, amount=10.0)
    assert not weak.entity.sprite_lists
    room.update()
    assert mate.target is room.hero and other.target is None
    assert room.bus.engaged() == ["Mate"]


def test_a_hit_from_an_unnamed_player_is_the_rooms_player() -> None:
    """AutoAttack names a player without a name "player": that is the room's player (scene_controller's)."""
    room = Room()
    room.hero.mesh_name = ""
    room.hero.center_x = -120.0
    hit = room.enemy("Hit", 100.0, pack="north")
    mate = room.enemy("Mate", 174.0, pack="north", leash_range=400.0)
    room.update()
    _hit(room, hit, source="player")
    room.update()
    assert hit.target is room.hero and mate.target is room.hero


def test_a_hit_taken_up_only_while_shown() -> None:
    """Hurt, then hidden before its update: the hit is dropped, not acted on when it is shown again."""
    room = Room()
    room.hero.center_x = -120.0
    hit = room.enemy("Hit", 100.0, pack="north")
    room.update()
    _hit(room, hit)
    hit.entity.visible = False
    room.update()
    hit.entity.visible = True
    room.update(3)
    assert hit.target is None and room.bus.engaged() == []


def test_a_packmates_death_never_provokes_a_member_that_cannot_join() -> None:
    """A gated member behind a wall misses the killing blow: no engagement, no provocation; later, with its flag still
    unset, the hero walks into its aggro_range and it still doesn't engage."""
    room = Room()
    room.window.get_flag = lambda name: False
    room.hero.center_x = -120.0
    weak = room.enemy("Weak", 100.0, pack="north", hp=5.0)
    gated = room.enemy("Gated", 174.0, pack="north", require_flag="alarm", leash_range=400.0)
    wall = _sprite("Wall", 150.0, tag="", eid="wall")
    wall.width, wall.height = 8.0, 400.0
    room.window.scene_controller.solid_sprites = [wall]
    room.update()
    _hit(room, weak, amount=10.0)
    room.update()
    assert gated.target is None and not gated.provoked and not gated.hostile()
    room.window.scene_controller.solid_sprites = []
    room.hero.center_x = 60.0  # 114 px off: inside its aggro_range, in sight
    room.update(5)
    assert gated.target is None and room.bus.engaged() == []


def test_one_death_is_one_alert_round(monkeypatch: pytest.MonkeyPatch) -> None:
    """Three survivors none can join (the hero beyond their leash): the first to take the death up alerts the others
    once, and they don't answer it again (no survivors x survivors joins)."""
    joins: list[str] = []
    real_join = PatternAttacker.join

    def counted(self: PatternAttacker, target: Any) -> bool:
        joins.append(self.entity.mesh_name)
        return real_join(self, target)

    monkeypatch.setattr(PatternAttacker, "join", counted)
    room = Room()
    room.hero.center_x = -120.0
    weak = room.enemy("Weak", 100.0, pack="north", hp=5.0, eid="w")
    for name in ("a", "b", "c"):
        room.enemy(name, 174.0, pack="north", leash_range=64.0, eid=name)
    room.update()
    _hit(room, weak, amount=10.0)
    room.update(3)
    assert joins == ["a", "b", "c"]  # a takes it up (its own join), then one alert to b and c
    assert room.bus.engaged() == []


def test_its_own_hit_comes_before_a_packmates_death_in_one_delivery() -> None:
    """In one delivery, the hero hurts Hit, then a second player kills Weak (its packmate): Hit answers its own hit
    (it engages the hero), not the death (which would have it engage the second player)."""
    room = Room()
    room.hero.center_x = -80.0  # 180 px from Hit: outside its aggro_range
    second = room.add(_sprite("Second", 300.0, tag="player", eid="p2"))  # 200 px from Hit
    hit = room.enemy("Hit", 100.0, pack="north", leash_range=400.0)
    weak = room.enemy("Weak", 400.0, pack="north", hp=5.0, aggro_range=8.0)
    room.update()
    assert hit.target is None and weak.target is None
    for victim, source, amount in ((hit, "Hero", 5.0), (weak, "Second", 10.0)):
        health = next(b for b in victim.entity.mesh_behaviours_runtime if isinstance(b, Health))
        health.apply_damage(amount, source_entity=source, source_behaviour="AutoAttack", attack_tags=("melee",))
    assert [e.type for e in room.bus.events if e.type in (EVENT_COMBAT_HIT, "combat_death")] == [
        EVENT_COMBAT_HIT, EVENT_COMBAT_HIT, "combat_death"]
    room.deliver()
    room.update()
    assert hit.target is room.hero and hit.target is not second
