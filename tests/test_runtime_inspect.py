"""``debug_inspect`` (engine.runtime_inspect, ``Behaviour.explain``): what a character is doing, and why. The reason given is the one
that holds: with it gone, the enemy strikes. The time left is the time that passes. Asking changes nothing. A game's own behaviour
appears without a line written for it, and whatever it holds or does, the answer is JSON within its limit.
Headless: the room of tests/test_pattern_attacker_pack.py; a real window in tests/test_runtime_inspect_gpu.py."""

from __future__ import annotations

import gc
import json
import math
import random
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from engine import runtime_diagnose, runtime_inspect
from engine.behaviours.auto_attack import AutoAttack, alive, centre_m, line_clear, pad_m
from engine.behaviours.base import Behaviour
from engine.behaviours.floor_route import FloorRouteBehaviour
from engine.behaviours.health import Health
from engine.behaviours.pattern_attacker import PatternAttacker
from engine.combat_phases import TICK_HZ, Cooldown, in_reach
from engine.hd2d.world import same_level
from tests import test_pattern_attacker_pack as pack
from tests.test_chase_way_round import _chase, _lake, _run
from tests.test_pattern_attacker_pack import DT, Room, _sprite

pytestmark = pytest.mark.integration  # (several let rooms run for seconds of game time)

BITE = {"name": "bite", "windup_s": 0.4, "lock_s": 0.1, "recovery_s": 0.3, "damage": 5.0, "start_range": 1.0,
        "area": {"shape": "circle", "reach": 0.8, "radius": 0.6}}


class Keys:
    """The player's keys: ``press`` taps the attack action; ``down`` holds key codes."""

    def __init__(self) -> None:
        self.tapped, self.down = False, set[int]()

    def get_axis(self, _low: str, _high: str) -> int:
        return 0

    def was_action_pressed(self, _action: str) -> bool:
        tapped, self.tapped = self.tapped, False
        return tapped

    def is_key_down(self, key: int) -> bool:
        return key in self.down


def _room(distance: float = 40.0, **config: Any) -> tuple[Room, PatternAttacker]:
    """A hero at x 0 and a wolf ``distance`` px to its right, within reach of a bite unless told otherwise."""
    room = Room()
    flags: set[str] = set()
    room.window.flags, room.window.get_flag = flags, lambda name, default=False: name in flags
    room.window.game_state_controller = SimpleNamespace(state=SimpleNamespace(playtime_seconds=0.0), get_player_stats=lambda: {"defense": 0})
    return room, room.enemy("Wolf", distance, **{"patterns": [BITE], "rest": 0.0, **config})


def _wound_up(room: Room) -> bool:
    return any(e.type == "enemy_attack_windup" for e in room.bus.events)


def _wall(room: Room) -> None:
    room.window.scene_controller.solid_sprites.append(_sprite("Wall", 20.0, tag="wall"))
    room.window.scene_controller.solid_sprites[0].width = 4.0


WHY: dict[str, tuple[dict[str, Any], Callable[..., Any], str, Callable[..., Any]]] = {  # config, cause, its words, the cause gone
    "its flag": ({"require_flag": "war"}, lambda r, w: None, "the flag war isn't set", lambda r, w: r.window.flags.add("war")),
    "too far": ({"distance": 300.0}, lambda r, w: None, "too far to be noticed", lambda r, w: setattr(r.hero, "center_x", 260.0)),
    "its leash": ({"distance": 300.0, "aggro_range": 900.0, "leash_range": 90.0}, lambda r, w: None, "outside its leash",
                  lambda r, w: setattr(r.hero, "center_x", 260.0)),
    "a wall": ({}, lambda r, w: _wall(r), "something is between them", lambda r, w: r.window.scene_controller.solid_sprites.clear()),
    "another level": ({}, lambda r, w: setattr(w, "_same_level", lambda _t: False), "on another level",
                      lambda r, w: setattr(w, "_same_level", lambda _t: True)),
    "hidden": ({}, lambda r, w: setattr(r.hero, "visible", False), "gone (beaten, hidden", lambda r, w: setattr(r.hero, "visible", True)),
    "nobody": ({}, lambda r, w: setattr(r.hero, "mesh_tag", "tree"), "nobody tagged 'player'",
               lambda r, w: setattr(r.hero, "mesh_tag", "player")),
    "paused": ({}, lambda r, w: setattr(r.window, "paused", True), "the game is paused", lambda r, w: setattr(r.window, "paused", False)),
    "over": ({}, lambda r, w: setattr(r.window, "game_over", True), "the game is over", lambda r, w: setattr(r.window, "game_over", False)),
    "a conversation": ({}, lambda r, w: setattr(r.window, "is_dialogue_active", lambda: True), "a conversation shows",
                       lambda r, w: setattr(r.window, "is_dialogue_active", None)),
    "a cutscene": ({}, lambda r, w: setattr(r.window, "is_input_locked", lambda: True), "input is locked",
                   lambda r, w: setattr(r.window, "is_input_locked", None)),
    "a stun": ({}, lambda r, w: w.resting.start(1000), "set from outside its own attacks", lambda r, w: w.resting.start(0)),
    "no speed": ({"distance": 100.0}, lambda r, w: None, "can not walk (speed 0) to Hero", lambda r, w: setattr(w, "speed", 96.0)),
    "no pattern": ({}, lambda r, w: w.patterns.clear(), "has no attack pattern",
                   lambda r, w: w.patterns.append(type(w.patterns).__call__(PatternAttacker(_sprite("X", 0.0), r.window, patterns=[BITE]).patterns)[0])),
}


@pytest.mark.parametrize("case", WHY)
def test_the_reason_an_enemy_stands_still_is_what_keeps_it_from_striking(case: str) -> None:
    config, cause, words, gone = WHY[case]
    room, wolf = _room(**config)
    cause(room, wolf)
    for _ in range(40):
        room.update()
        assert words in wolf.explain()["doing"], wolf.explain()["doing"]
    assert not _wound_up(room)
    gone(room, wolf)
    room.update(40)
    assert _wound_up(room), f"with {case} gone it strikes"


def test_a_chaser_at_a_bank_says_it_looks_for_a_way_round_then_goes_round_or_that_it_does_not() -> None:
    def said(**config: Any) -> list[str]:
        room, (wolf,) = _chase(_lake(), **config)
        heard: list[str] = []
        for _ in range(60 * 20):
            _run(room, [wolf], 1 / 60)
            words = str(wolf.explain()["doing"])
            if words.startswith("was held up") and words.split(": ")[1] not in heard:
                heard.append(words.split(": ")[1])
        return heard

    assert said()[:2] == ["stands while a way round is looked for", "goes round"]
    assert said(goes_round=False) == ["stands, and doesn't go round"]


def test_the_time_left_it_tells_is_the_time_that_passes() -> None:
    room, wolf = _room(aggro_range=400.0)
    wolf.rest = 6
    told: list[tuple[int, str, int]] = []  # (the tick it was said in, the event, the tick it should come in)
    came: list[tuple[int, str]] = []
    for tick in range(200):
        room.bus.events.clear()
        room.update()
        came += [(tick, e.type) for e in room.bus.events]
        words = str(wolf.explain()["doing"])
        for said, event in (("lands in ", "combat_hit"), ("bite: ", "enemy_attack_done"), ("rests ", "enemy_attack_windup")):
            if said in words and not (said == "bite: " and "lands" in words):
                told.append((tick, event, tick + round(float(words.split(said)[1].split(" ")[0]) * TICK_HZ)))
    for event in ("combat_hit", "enemy_attack_done", "enemy_attack_windup"):
        said_in = [(at, due) for at, kind, due in told if kind == event]
        assert len(said_in) > 20
        for at, due in said_in:
            assert due >= 199 or (due, event) in came, f"in tick {at} it said {event} comes in tick {due}"


def test_a_blow_that_missed_says_whom_and_why() -> None:
    room, wolf = _room()
    while not wolf.explain()["doing"].startswith("winds up"):
        room.update()
    attack = wolf.explain()["attack"]
    assert attack["pattern"] == "bite" and attack["damage"] == 5.0 and attack["target_in_area"] is True
    room.hero.center_x = -100.0  # (out of its way)
    room.update(12)
    blow = wolf.explain()["last_blow"]
    assert blow["hit"] == [] and blow["missed"] == [{"target": "Hero", "target_id": "p1", "why": "outside its area, 4.38 m away"}]
    room.hero.center_x = 0.0
    room.update(40)
    assert wolf.explain()["last_blow"]["hit"] == ["Hero"] and wolf.explain()["last_blow"]["missed"] == []


def _fighter(room: Room, **config: Any) -> tuple[AutoAttack, Keys]:
    keys = Keys()
    room.window.input, room.window.player_input_blocked = keys, None
    fighter = AutoAttack(room.hero, room.window, **config)
    room.hero.mesh_behaviours_runtime.append(fighter)
    return fighter, keys


def test_the_player_is_told_why_no_swing_comes_and_why_one_missed() -> None:
    room, wolf = _room(distance=200.0)
    fighter, keys = _fighter(room, swing_windup=0.2, approach_step=0.0)
    keys.tapped = True
    fighter.update(DT)
    assert fighter.target is None and fighter.explain()["doing"] == "has nobody engaged: Wolf can not be (out of reach)"
    wolf.entity.center_x, keys.tapped = 90.0, True
    fighter.update(DT)
    assert fighter.explain()["doing"] == "has engaged Wolf, no swing: out of reach" and fighter.explain()["last_swing"] is None
    wolf.entity.center_x = 40.0
    fighter.update(DT)
    assert fighter.explain()["doing"] == "a swing at Wolf lands in 0.2 s"
    wolf.entity.center_x = 90.0
    for _ in range(4):
        fighter.update(DT)
    swing = fighter.explain()["last_swing"]
    assert (swing["target_id"], swing["missed"], swing["took"]) == ("Wolf", "out of reach", 0.0)
    wolf.entity.center_x = 40.0
    for _ in range(30):
        fighter.update(DT)
    assert fighter.explain()["last_swing"]["missed"] == "" and fighter.explain()["last_swing"]["took"] == 10.0
    assert fighter.guard_key is not None
    keys.down.add(fighter.guard_key)
    fighter.update(DT)
    assert fighter.explain()["doing"].startswith("guards") and fighter.explain()["guarding"] is True


def test_health_tells_the_numbers_behind_each_blow_also_one_that_did_nothing() -> None:
    room, _wolf = _room()
    room.window.game_state_controller.get_player_stats = lambda: {"defense": 8, "max_hp": 100}
    health = Health(room.hero, room.window, max_hp=100.0, hp=100.0)
    clock = room.window.game_state_controller.state
    for at, amount, guard, invulnerable in ((1.0, 5.0, 0.0, False), (2.0, 20.0, 0.5, False), (3.0, 20.0, 0.0, True), (4.0, 999.0, 0.0, False)):
        clock.playtime_seconds, room.hero.mesh_guard, health.invulnerable = at, guard, invulnerable
        health.apply_damage(amount, source_entity="Wolf", source_behaviour="PatternAttacker")
    last, shielded, guarded, armoured = health.explain()["last_blows"]
    assert (armoured["came"], armoured["after_defence"], armoured["took"]) == (5.0, 0.0, 0.0), "the armour took it all"
    assert (guarded["came"], guarded["after_defence"], guarded["guard"], guarded["took"], guarded["left"]) == (20.0, 12.0, 0.5, 6.0, 94.0)
    assert shielded["invulnerable"] is True and shielded["took"] == 0.0 and shielded["at_s"] == 3.0
    assert (last["took"], last["left"], last["from"], last["by"]) == (94.0, 0.0, "Wolf", "PatternAttacker")
    assert health.explain()["doing"] == "beaten"


def test_notes_of_blows_are_few_are_not_saved_and_keep_nobody_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    class Body(SimpleNamespace):
        """(a stand-in that can be watched for being gone)"""

    monkeypatch.setattr(pack, "_sprite", lambda *a, **k: Body(**vars(_sprite(*a, **k))))
    room, wolf = _room(hp=25.0)
    fighter, keys = _fighter(room, swing_windup=0.0)
    hero_health = room.hero.mesh_behaviours_runtime[0]
    for _ in range(20):
        hero_health.apply_damage(1.0, source_entity="Wolf")
    assert len(hero_health.explain()["last_blows"]) == 5
    assert set(hero_health.saveable_state()) == {"version", "hp", "max_hp", "invulnerable", "dead"}
    keys.tapped = True
    for _ in range(80):
        room.update()
        fighter.update(DT)
    assert not alive(wolf.entity) and fighter.target is None and fighter.explain()["last_swing"]["target_id"] == "Wolf"
    watched = weakref.ref(wolf.entity)
    wolf.entity = wolf.body = None  # type: ignore[assignment]  # (the test's own hold on it)
    del wolf
    room.bus.events.clear()
    gc.collect()
    assert watched() is None


def test_a_walker_on_a_route_says_where_to_and_what_has_no_way() -> None:
    world = _lake()
    who = _sprite("Carter", 320.0, 768.0)
    who.mesh_entity_data, who.scale_x, who.height = {"elevation": 0.0, "components": {"collider": {"kind": "box", "auto": True}}}, 1.0, 48.0
    window = SimpleNamespace(scene_controller=SimpleNamespace(solid_sprites=[]), hd2d_world=world, event_bus=None)
    walker = FloorRouteBehaviour(who, window, route=[[420, 768], [1024, 768], [320, 768]], speed=96.0, wait=0.5)  # type: ignore[arg-type]
    heard: list[str] = []
    no_way: list[dict[str, Any]] = []
    for _ in range(60 * 12):
        walker.update(1 / 60)
        told = walker.explain()
        words = "stands" if told["doing"].endswith("0 of 3") and told["doing"].startswith("stands 0") else told["doing"]
        heard += [words] if words not in heard[-1:] and not words.startswith("stands 0") else []
        no_way = no_way or told["no_way_to"]
    assert "walks to point 0 of 3" in heard and "walks to point 2 of 3" in heard
    assert no_way and no_way[0]["point"] == 1 and no_way[0]["tries"] == 1, "the middle of the lake"
    window.hd2d_world = None
    assert walker.explain()["doing"] == "stands: the room has no HD-2D floors"


# ------------------------------------------------------------------ the rule is the one it was, and asking changes nothing

def test_who_can_be_fought_is_decided_as_before_in_random_rooms() -> None:
    """``why_not`` says "" exactly where the rule written out here (the behaviours' own until it told its reason) says yes."""
    rnd = random.Random(5)
    worlds, seen = [None, _lake(), _lake(False)], {True: 0, False: 0}
    for _ in range(300):
        room, wolf = _room()
        room.window.hd2d_world = world = rnd.choice(worlds)
        fighter, _keys = _fighter(room)
        for body in (room.hero, wolf.entity):
            body.center_x, body.center_y = rnd.uniform(600, 900), rnd.uniform(500, 700)
            body.mesh_entity_data = {"elevation": rnd.choice([0.0, 0.0, 0.0, 64.0])}
            body.visible = rnd.random() < 0.95
        if rnd.random() < 0.5:
            room.window.scene_controller.solid_sprites.append(_sprite("Wall", rnd.uniform(600, 900), rnd.uniform(500, 700), tag="wall"))
        me, them, within = room.hero, wolf.entity, rnd.choice([1.5, 4.0, 8.0])
        free = alive(them) and same_level(world, me, them) and line_clear(room.window, me, them)
        assert fighter.valid(them, within) is (free and in_reach(centre_m(me), centre_m(them), within, pad_m(them)))
        assert wolf._valid(me) is (alive(me) and same_level(world, them, me) and line_clear(room.window, them, me))
        seen[fighter.valid(them, within)] += 1
    assert min(seen.values()) > 40


def _fight(ask: bool) -> tuple[list[str], int]:
    """600 updates: a hero who strikes and guards, three wolves over a lake from it, two beside it, a walker; ``ask``: everybody
    is inspected in every update. What happened, update by update, and how often somebody was asked."""
    random.seed(3)
    rnd = random.Random(11)
    world = _lake()
    room, wolves = _chase(world, count=3, rest=0.3)
    room.window.get_flag = lambda _name, default=False: default
    room.window.game_state_controller = SimpleNamespace(state=SimpleNamespace(playtime_seconds=0.0), get_player_stats=lambda: {"defense": 1})
    for k in range(2):
        near = room.enemy(f"Near{k}", 1408.0 + 40 * (k + 1), patterns=[BITE], speed=60.0, hp=20.0, aggro_range=500.0, leash_range=600.0)
        near.entity.center_y, near.entity.mesh_entity_data = 786.0, {"elevation": 0.0}
        near.home = centre_m(near.entity)
        wolves.append(near)
    fighter, keys = _fighter(room, follow=True)
    carter = room.add(_sprite("Carter", 320.0, 300.0, tag="npc"))
    carter.mesh_entity_data, carter.scale_x = {"elevation": 0.0}, 1.0
    carter.mesh_behaviours_runtime.append(FloorRouteBehaviour(carter, room.window, route=[[420, 300], [1024, 768], [320, 500]]))
    studio = SimpleNamespace(mode="play", window=room.window, project=SimpleNamespace(root="."), playtest={})
    trace, asked = [], 0
    for tick in range(600):
        room.window.game_state_controller.state.playtime_seconds += 1 / 60
        keys.tapped = rnd.random() < 0.05
        keys.down = {fighter.guard_key} if rnd.random() < 0.05 and fighter.guard_key is not None else set()
        room.window.paused = 200 < tick < 210
        for sprite in list(room.sprites):
            for behaviour in sprite.mesh_behaviours_runtime:
                behaviour.update(1 / 60)
        for other in list(room.sprites) if ask else ():
            out = runtime_diagnose.diagnose(studio, other.mesh_id, runtime_inspect.inspect)
            assert out["ok"] and not any("failed" in row for row in out["behaviours"]), out
            asked += 1
        room.deliver()
        trace.append(repr([(e.type, sorted((k, v) for k, v in e.payload.items() if k != "actor")) for e in room.bus.events]))
        room.bus.events.clear()
        trace.append(repr([(s.mesh_id, s.center_x, s.center_y, getattr(s, "mesh_telegraph", None), [
            (b.target and b.target.mesh_id, b.run and b.run.tick, b.facing, b.resting.remaining, b._round.route, b._round.tries, b._unseen)
            if isinstance(b, PatternAttacker) else (b.hp,) if isinstance(b, Health) else (b.swing and b.swing["tick"], b.following)
            if isinstance(b, AutoAttack) else (b.model.index, b.model.path) for b in s.mesh_behaviours_runtime]) for s in room.sprites]))
    planner = world.planner()
    return [*trace, repr(random.getstate()), repr({k: v for k, v in sorted(vars(planner).items()) if isinstance(v, (int, float))})], asked


def test_a_fight_of_600_updates_is_the_same_with_everybody_inspected_all_the_time() -> None:
    plain, _none = _fight(ask=False)
    asked, times = _fight(ask=True)
    assert times > 3_000 and len(plain) == len(asked)
    for at, (without, with_) in enumerate(zip(plain, asked)):
        assert without == with_, f"from update {at // 2} on"
    told = "".join(plain)
    for event in ("enemy_attack_impact", "enemy_hurt", "auto_attack_hit", "auto_attack_miss", "combat_death", "guard_started"):
        assert event in told, f"a real fight has a {event}"


# ------------------------------------------------------------------ a game's own behaviours, and the answer's limits

def _answer(room: Room, entity_id: str, root: Path | str = ".") -> dict[str, Any]:
    studio = SimpleNamespace(mode="play", window=room.window, project=SimpleNamespace(root=root), playtest={"id": "t"})
    out = runtime_diagnose.diagnose(studio, entity_id, runtime_inspect.inspect)
    assert len(json.dumps(out, allow_nan=False)) <= runtime_inspect.BYTES_MAX
    return out


class DogNose(Behaviour):
    """(a game's own behaviour: nothing written for the inspector)"""

    def __init__(self, entity: Any, window: Any, **config: Any) -> None:
        super().__init__(entity, window, **config)
        self.smells, self.bored_s, self._sniffs = window.scene_controller._find_player_sprite(), math.nan, Cooldown(7)

    @property
    def dangerous(self) -> int:
        raise AssertionError("no property of a game's is asked")


def _own(room: Room, explain: Callable[[], Any]) -> None:
    nose = DogNose(room.sprites[1], room.window)
    nose.explain = explain  # type: ignore[method-assign]
    room.sprites[1].mesh_behaviours_runtime.append(nose)


def test_a_games_own_behaviour_shows_its_plain_fields(tmp_path: Path) -> None:
    room, wolf = _room()
    wolf.entity.mesh_behaviours_runtime.append(DogNose(wolf.entity, room.window))
    wolf.entity.frozen = True
    out = _answer(room, "Wolf", tmp_path)
    assert out["status"] == "playing" and out["in_room"] is True and out["entity"]["id"] == "Wolf" and out["player_m"] == 1.25
    assert out["waits"] == "it is frozen: none of its behaviours runs"
    assert [row["type"] for row in out["behaviours"]] == ["Health", "PatternAttacker", "DogNose"]
    assert out["behaviours"][1]["target"] == {"entity": "Hero"}
    assert out["behaviours"][2]["fields"] == {"smells": {"entity": "Hero"}, "bored_s": "nan", "_sniffs": {"remaining": 7}}


class Oops(Exception):
    """(a game's own error)"""


def _raise() -> Any:
    raise Oops("no nose")


def _itself() -> dict[str, Any]:
    loop: dict[str, Any] = {"deep": {}}
    loop["deep"]["loop"] = loop
    return loop


@pytest.mark.parametrize(("explain", "kept"), [
    (_raise, {"failed": "Oops"}),
    (lambda: {"doing": 10 ** 5000}, {"failed": "ValueError"}),
    (lambda: {"doing": "x" * 100_000}, None),
    (lambda: {str(i): {str(k): ["y" * 300] * 100 for k in range(100)} for i in range(200)}, {"omitted": "size_limit"}),
    (_itself, None),
    (lambda: {"doing": {1: math.inf, "1": object(), None: {b"bytes"}}, "type": "Health"}, None),
    (lambda: ["not", "a", "dict"], None),
], ids=["raises", "a number too long to write", "a long text", "too much", "itself", "no JSON", "no dict"])
def test_whatever_a_games_explain_does_the_others_are_told_and_the_answer_is_small_json(explain: Any, kept: dict[str, Any] | None) -> None:
    room, _wolf = _room()
    _own(room, explain)
    health, attacker, own = _answer(room, "Wolf")["behaviours"]
    assert health["doing"] == "100 of 100" and attacker["doing"].startswith("is about to engage Hero") and own["type"] == "DogNose"
    assert kept is None or own == {"type": "DogNose", **kept}


def test_many_large_behaviours_leave_room_for_the_small_ones() -> None:
    room, _wolf = _room()
    for _ in range(60):
        _own(room, lambda: {"doing": "z" * 150, "more": ["w" * 150] * 20})
    rows = _answer(room, "Wolf")["behaviours"]
    assert len(rows) == runtime_inspect.BEHAVIOURS_MAX and rows[0]["doing"] == "100 of 100" and "doing" in rows[1]
    assert sum("omitted" in row for row in rows) > 10
