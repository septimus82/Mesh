"""The sentences of ``debug_inspect`` against what the game then does: each case is set up, its sentence read, and the game goes on to
see whether that is what happens; then random fights, every sentence held to the updates after it. Headless, with the rooms of
tests/test_runtime_inspect.py (what the tool answers, and that asking changes nothing) and tests/test_chase_way_round.py."""

from __future__ import annotations

import collections
import math
import random
import re
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.auto_attack import PX, centre_m
from engine.behaviours.floor_route import FloorRouteBehaviour
from engine.behaviours.health import Health
from engine.behaviours.pattern_attacker import PatternAttacker
from tests.test_chase_way_round import _chase, _lake
from tests.test_pattern_attacker_pack import DT, Room, _sprite
from tests.test_runtime_inspect import BITE, _answer, _fighter, _room, _wall

pytestmark = pytest.mark.integration  # (they let rooms run for seconds of game time: about 15 s)

LEAP = {**BITE, "name": "leap", "start_range": 6.0, "cooldown_s": 8.0}


def _says(behaviour: Any) -> str:
    return str(behaviour.explain()["doing"])


def _go(room: Room, wolf: PatternAttacker, seconds: float, hz: int = 60) -> tuple[float, list[tuple[float, str]]]:
    """The wolf alone goes on: how far it is then from where it stood (m), and its events, each with its time."""
    at, came = centre_m(wolf.entity), []
    for i in range(round(seconds * hz)):
        room.bus.events.clear()
        wolf.update(1 / hz)
        came += [(round((i + 1) / hz, 2), e.type) for e in room.bus.events]
    return math.dist(at, centre_m(wolf.entity)), came


def _first(came: list[tuple[float, str]], event: str) -> float:
    return next((at for at, kind in came if kind == event), math.inf)


# ------------------------------------------------------------------ an enemy

def test_with_one_attack_cooling_down_it_says_it_walks_in_for_the_other() -> None:
    room, wolf = _room(160.0, patterns=[BITE, LEAP], speed=96.0, aggro_range=900.0)
    wolf.cooldowns["leap"].start(160)
    _go(room, wolf, 0.05)
    assert _says(wolf).startswith("walks to Hero: from here the next blow begins in 7.9") and _says(wolf).endswith(", nearer maybe sooner")
    moved, came = _go(room, wolf, 2.0)
    assert moved > 3.0 and _first(came, "enemy_attack_windup") < 2.0


@pytest.mark.parametrize("goes_round", [True, False])
def test_held_up_on_its_way_then_in_reach_it_says_when_its_blow_begins(goes_round: bool) -> None:
    room, (wolf,) = _chase(_lake(), goes_round=goes_round)
    for _ in range(60 * 10):
        _go(room, wolf, 1 / 60)
        if _says(wolf).endswith(": goes round" if goes_round else ", and doesn't go round"):
            break
    wolf.cooldowns[wolf.patterns[0].name].start(40)
    room.hero.center_x, room.hero.center_y = wolf.entity.center_x - 28.0, wolf.entity.center_y  # (the hero steps beside it)
    _go(room, wolf, 0.05)
    said = re.fullmatch(r"in reach of Hero: the next blow begins in ([0-9.]+) s", _says(wolf))
    assert said, _says(wolf)
    moved, came = _go(room, wolf, 3.0)
    assert _first(came, "enemy_attack_windup") == pytest.approx(float(said[1]), abs=0.1) and moved < 0.5


def test_outside_its_own_leash_it_says_it_stands() -> None:
    room, wolf = _room(40.0, speed=96.0, aggro_range=900.0, leash_range=160.0)
    wolf.entity.center_x, room.hero.center_x = 300.0, 150.0  # (thrown out of it; the hero is inside)
    _go(room, wolf, 0.1)
    assert _says(wolf) == "stands outside its own leash: it doesn't walk to Hero from there"
    assert _go(room, wolf, 3.0)[0] == 0.0
    room.hero.center_x = wolf.entity.center_x - 32.0
    wolf.home = centre_m(wolf.entity)
    assert _first(_go(room, wolf, 1.0)[1], "enemy_attack_windup") < 0.2, "its leash was all that kept it"


def test_away_from_home_and_stunned_it_says_so_and_goes_home_after() -> None:
    room, wolf = _room(40.0, speed=96.0)
    wolf.entity.center_x = 900.0
    wolf.resting.start(60)
    assert _says(wolf).endswith("; rests 3 s, set from outside its own attacks (a stun), then goes home")
    assert _go(room, wolf, 2.9)[0] == 0.0
    assert _go(room, wolf, 1.0)[0] > 2.0 and _says(wolf).endswith("; on its way home")


def test_away_from_home_without_speed_it_says_it_can_not_walk() -> None:
    room, wolf = _room(40.0)
    wolf.entity.center_x = 900.0
    assert _says(wolf).endswith("; away from home, and can not walk (speed 0)")
    assert _go(room, wolf, 2.0)[0] == 0.0
    wolf.speed = 96.0
    assert _go(room, wolf, 1.0)[0] > 2.0 and _says(wolf).endswith("; on its way home")


def test_walking_home_it_says_when_it_stands_to_look_for_a_way() -> None:
    room, (wolf,) = _chase(_lake())
    room.hero.visible = False
    wolf.home = (1408.0 / PX, 786.0 / PX)  # (over the lake)
    heard = []
    for _ in range(60 * 20):
        moved, _came = _go(room, wolf, 1 / 60)
        words = _says(wolf).split("; ")[-1]
        if words != (heard[-1][0] if heard else ""):
            heard.append((words, []))
        heard[-1][1].append(moved)
    assert [words for words, _steps in heard[:3]] == ["on its way home", "stands while its way home is looked for", "on its way home"]
    assert sum(heard[0][1]) > 1.0 and sum(heard[1][1][1:]) == 0.0 and sum(heard[2][1]) > 10.0


def test_its_flag_taken_back_in_mid_chase_it_says_it_has_not_let_go() -> None:
    room, wolf = _room(150.0, speed=96.0, require_flag="war", aggro_range=900.0)
    room.window.flags.add("war")
    _go(room, wolf, 0.1)
    room.window.flags.clear()
    assert _says(wolf).endswith("; it begins no blow, but hasn't let go of Hero")
    moved, came = _go(room, wolf, 3.0)
    assert moved > 2.0 and _first(came, "enemy_attack_windup") == math.inf
    assert wolf.target is room.hero, "(nor at the end of its way, or without speed)"


@pytest.mark.parametrize(("why", "words"), [
    ("rest", r"rests [0-9.]+ s"), ("cooldown", r"in reach of Hero: the next blow begins in [0-9.]+ s"),
    ("held", r"was held up on its way to Hero: stands, and doesn't go round"),
    ("no way", r"was held up on its way to Hero: stands, no way round found; tries again soon")])
def test_one_that_steps_aside_for_a_mate_says_so_while_it_does(why: str, words: str) -> None:
    blocked = why in ("held", "no way")
    x = 45.0 if blocked else 36.0  # (45: in reach of a blow, and further than it stops)
    room, mate = _room(2000.0)
    wolf = room.enemy("Zed", x, patterns=[BITE], rest=0.0, speed=96.0, goes_round=why != "held")
    if blocked:  # (something is in its way towards the hero; the way aside is free)
        room.window.scene_controller.move_entity_with_collision = lambda body, _dx, dy: setattr(body, "center_y", body.center_y + dy)
    wolf.cooldowns["bite"].start(60)
    if why == "rest":
        wolf._own_rest = 40
        wolf.resting.start(40)
    _go(room, wolf, 0.6)
    assert re.fullmatch(words, _says(wolf)), _says(wolf)
    mate.entity.center_x = x  # (now a mate stands where it does)
    heard: set[bool] = set()
    for _ in range(60):
        moved = _go(room, wolf, 1 / 60)[0] > 1e-4
        if _says(wolf).startswith("walks to Hero"):
            continue  # (after its step aside the way is another: it goes on, until it is held again)
        aside = _says(wolf).endswith("steps round Hero, out of a mate's way")
        assert aside is moved and (aside or re.fullmatch(words, _says(wolf))), (moved, _says(wolf))
        heard.add(aside)
    assert heard == {True, False}


def test_a_hair_beyond_what_it_notices_and_hidden_it_does_not_say_it_is_about_to_engage() -> None:
    room, wolf = _room(160.1)
    assert _says(wolf) == "doesn't engage Hero: too far to be noticed"
    assert _first(_go(room, wolf, 1.0)[1], "enemy_engaged") == math.inf
    room.hero.center_x = 60.0
    wolf.entity.visible = False
    assert _says(wolf) == "does nothing: it is hidden or beaten"
    assert _go(room, wolf, 1.0)[1] == []
    wolf.entity.visible = True
    assert _says(wolf) == "is about to engage Hero" and _first(_go(room, wolf, 1.0)[1], "enemy_engaged") < 0.1


# ------------------------------------------------------------------ the player

def test_the_player_is_told_of_the_one_the_attack_key_would_engage() -> None:
    room, _wolf = _room(40.0)
    _wall(room)
    room.enemy("Free", -60.0, patterns=[BITE])
    fighter, keys = _fighter(room, approach_step=0.0)
    assert _says(fighter) == "has nobody engaged: Free could be"
    keys.tapped = True
    fighter.update(DT)
    assert fighter.target is not None and fighter.target.mesh_name == "Free"


@pytest.mark.parametrize(("way", "why"), [("gone", "broken off: target lost"), ("thrown", "broken off: target lost"),
                                          ("beaten", "broken off: target defeated"), ("let go", "broken off: let go by the player")])
def test_a_swing_broken_off_says_so(way: str, why: str) -> None:
    room, wolf = _room(40.0)
    fighter, keys = _fighter(room, swing_windup=0.5)
    keys.tapped = True
    fighter.update(DT)
    assert _says(fighter) == "a swing at Wolf lands in 0.5 s" and fighter.explain()["last_swing"] is None
    if way == "gone":
        wolf.entity.remove_from_sprite_lists()
    elif way == "thrown":
        wolf.entity.center_x = 2000.0
    elif way == "beaten":
        wolf.entity.mesh_behaviours_runtime[0].hp = 0.0
    else:
        fighter.cancel("player")
    for _ in range(20):
        fighter.update(DT)
    assert fighter.swing is None and not any(e.type == "auto_attack_hit" for e in room.bus.events)
    swing = fighter.explain()["last_swing"]
    assert (swing["target"], swing["missed"], swing["took"]) == ("Wolf", why, 0.0)


@pytest.mark.parametrize("reason", ["it is invulnerable", "its defence took all of it", "the blow has no damage",
                                    "it has no Health", ""])
def test_a_hit_that_did_nothing_says_why_in_the_attackers_own_note_too(reason: str) -> None:
    room, wolf = _room(40.0)
    room.hero.mesh_behaviours_runtime.clear()
    health = Health(room.hero, room.window, max_hp=100.0, hp=100.0)
    if reason != "it has no Health":
        room.hero.mesh_behaviours_runtime.append(health)
    health.invulnerable = reason == "it is invulnerable"
    if reason == "its defence took all of it":
        room.window.game_state_controller.get_player_stats = lambda: {"defense": 50, "max_hp": 100}
    if reason == "the blow has no damage":
        wolf.patterns = PatternAttacker(wolf.entity, room.window, patterns=[{**BITE, "damage": 0.0}]).patterns
    _go(room, wolf, 0.6)
    blow = wolf.explain()["last_blow"]
    assert blow["hit"] == ["Hero"] and blow["no_damage"] == ([{"target": "Hero", "target_id": "p1", "why": reason}] if reason else [])
    assert (health.hp == 100.0) is bool(reason)
    if reason == "it is invulnerable":  # (and the player's own swing, the same way)
        wolf.entity.mesh_behaviours_runtime[0].invulnerable = True
        fighter, keys = _fighter(room)
        keys.tapped = True
        for _ in range(20):
            fighter.update(DT)
        swing = fighter.explain()["last_swing"]
        assert (swing["missed"], swing["took"], swing["no_damage"]) == ("", 0.0, reason)


def test_a_blow_a_games_own_code_swallows_is_not_given_the_reason_of_the_one_before() -> None:
    room, wolf = _room(40.0)
    health = room.hero.mesh_behaviours_runtime[0]
    fighter, keys = _fighter(room, swing_windup=0.0)
    for body in (room.hero, wolf.entity):
        body.mesh_behaviours_runtime[0].invulnerable = True
        body.mesh_behaviours_runtime[0].apply_damage(1.0)
        body.mesh_behaviours_runtime[0].invulnerable = False
        body.mesh_behaviours_runtime[0].apply_damage = lambda *_a, **_k: None  # (a dodge: this Health hears nothing of it)
    keys.tapped = True
    for _ in range(12):
        fighter.update(DT)
    _go(room, wolf, 0.6)
    swing, blow = fighter.explain()["last_swing"], wolf.explain()["last_blow"]
    assert health.hp == 100.0 and blow["hit"] == ["Hero"] and blow["no_damage"] == []
    assert (swing["missed"], swing["took"], swing["no_damage"]) == ("", 0.0, "")


# ------------------------------------------------------------------ a walker, and a game that stands still

def _carter(room: Room, route: list[list[float]], x: float, y: float) -> FloorRouteBehaviour:
    body = room.add(_sprite("Carter", x, y, tag="npc"))
    body.mesh_entity_data = {"elevation": 0.0, "components": {"collider": {"kind": "box", "auto": True}}}
    body.scale_x, body.height = 1.0, 48.0
    walker = FloorRouteBehaviour(body, room.window, route=route, speed=96.0, wait=0.5)
    body.mesh_behaviours_runtime.append(walker)
    return walker


@pytest.mark.parametrize("stop", ["paused", "game_over"])
def test_a_paused_or_lost_game_is_named_for_everybody(stop: str) -> None:
    room = Room()
    room.window.hd2d_world, room.window.get_flag = _lake(False), lambda _name, default=False: default
    _carter(room, [[420, 300], [320, 300]], 320.0, 300.0)
    assert _answer(room, "Carter")["waits"] == ""
    setattr(room.window, stop, True)
    assert _answer(room, "Carter")["waits"] == f"the game is {stop.replace('game_', '')}: nothing in the room moves"


def test_a_walker_held_by_somebody_says_so_and_then_which_point_it_gave_up_and_why() -> None:
    room = Room()
    room.window.hd2d_world = _lake(False)
    walker = _carter(room, [[640, 300], [320, 300]], 320.0, 300.0)
    body = walker.entity
    ring = [SimpleNamespace(center_x=480.0 + dx, center_y=y, mesh_behaviours=[], mesh_entity_data={
        "id": f"c{dx}{y}", "elevation": 0.0, "components": {"collider": {"kind": "box", "w": w, "h": h}}})
        for dx, y, w, h in ((0.0, 100.0, 32, 330), (0.0, 1000.0, 32, 1350))]  # (a wall with a gap at y 265 to 325)
    somebody = room.add(_sprite("Guard", 480.0, 300.0, tag="npc"))
    somebody.mesh_entity_data = {"elevation": 0.0, "components": {"collider": {"kind": "box", "w": 32, "h": 200}}}
    somebody.mesh_behaviours = ["PatternAttacker"]  # (a character: no way is planned round one)
    room.window.scene_controller.solid_sprites.extend([*ring, somebody])
    held, still, given_up = 0, 0, ""
    for _ in range(60 * 15):
        before = (body.center_x, body.center_y)
        walker.update(1 / 60)
        stands = math.dist(before, (body.center_x, body.center_y)) < 0.1
        words = _says(walker)
        still = still + 1 if stands and words.startswith("walks to") else 0
        assert still <= 2, f"it says it {words}, and stands"
        held += words == "is held up on its way to point 0 of 2"
        if "given up" in words:
            given_up = words
            break
    assert held > 60 and re.fullmatch(r"stands [0-9.]+ s \(point 0 given up: something stood in its way\), then goes on to point 1 of 2",
                                      given_up), (held, given_up)
    for _ in range(60 * 12):
        walker.update(1 / 60)
        if not _says(walker).startswith("stands "):
            break
    assert _says(walker) == "walks to point 1 of 2"


# ------------------------------------------------------------------ a game's own code

class Odd:
    def __getattr__(self, name: str) -> Any:
        raise RuntimeError("odd")


def test_one_odd_field_hides_no_other_and_sys_exit_stops_nothing() -> None:
    room, wolf = _room()
    own: Any = SimpleNamespace(odd=Odd(), long=10 ** 5000, sniffs=7)
    wolf.entity.mesh_behaviours_runtime.append(own)
    row = _answer(room, "Wolf")["behaviours"][2]
    assert row["fields"] == {"odd": "<not readable: RuntimeError>", "long": "<not readable: ValueError>", "sniffs": 7}

    def leave() -> Any:
        raise SystemExit(3)

    own.explain = leave
    rows = _answer(room, "Wolf")["behaviours"]
    assert rows[2] == {"type": "SimpleNamespace", "failed": "SystemExit"} and "doing" in rows[1]


# ------------------------------------------------------------------ random fights

def test_in_random_fights_every_sentence_agrees_with_the_updates_after_it() -> None:
    wrong: dict[str, Any] = {}
    heard: collections.Counter[str] = collections.Counter()
    for seed in range(10):
        _random_fight(seed, wrong, heard)
    assert not wrong, "\n".join(f"{kind}: {case}" for kind, case in wrong.items())
    for words in ("walks to", "in reach of", "rests", "winds up", "on its way home", "doesn't engage", "was held up", "has lost",
                  "isn't hostile", "goes round", "stands outside", "has nobody engaged", "broken off"):
        assert any(words in said for said in heard), f"no fight had: {words}"


def _random_fight(seed: int, wrong: dict[str, Any], heard: collections.Counter[str]) -> None:
    rnd = random.Random(seed)
    hz, hero_at = rnd.choice([20, 60]), (rnd.choice([1408.0, 620.0]), 786.0)
    flags = {"war"} if rnd.random() < 0.7 else set()
    room, foes = _chase(_lake(seed % 2 == 0), hero=hero_at, count=rnd.randint(1, 4), rest=rnd.choice([0.0, 0.4]))
    room.window.get_flag = lambda name, default=False: name in flags
    room.hero.mesh_behaviours_runtime[0].hp = room.hero.mesh_behaviours_runtime[0].max_hp = 1e9
    for foe in foes:
        foe.require_flag, foe.leash_range = rnd.choice(["", "", "war"]), rnd.choice([12.0, 600.0])
        foe.goes_round, foe.entity.center_x = rnd.random() < 0.8, foe.entity.center_x + rnd.uniform(-60, 60)
        foe.home = centre_m(foe.entity)
    fighter, keys = _fighter(room, engage_range=rnd.choice([112.0, 600.0]), leash_range=2000.0)
    if rnd.random() < 0.5:
        _wall(room)
        room.window.scene_controller.solid_sprites[0].center_x, room.window.scene_controller.solid_sprites[0].center_y = hero_at[0] - 40, hero_at[1]
    last: dict[str, SimpleNamespace] = {}
    for i in range(8 * hz):
        now = i / hz
        keys.tapped = rnd.random() < 2 / hz
        if rnd.random() < 0.3 / hz:
            room.hero.center_x += rnd.choice([-90.0, 90.0, 200.0])
        if rnd.random() < 0.5 / hz:
            foe = rnd.choice(foes)
            foe.entity.center_x += rnd.choice([-500.0, 40.0])
        if rnd.random() < 0.2 / hz:
            flags ^= {"war"}
        if rnd.random() < 0.3 / hz:
            rnd.choice(foes).resting.start(rnd.randint(1, 40))
        if rnd.random() < 0.3 / hz:
            rnd.choice(room.sprites).visible = rnd.random() < 0.7
        jumped = {s.mesh_id: (s.center_x, s.center_y) for s in room.sprites}
        for sprite in list(room.sprites):
            for behaviour in list(sprite.mesh_behaviours_runtime):
                behaviour.update(1 / hz)
        begun = {e.payload["attacker"] for e in room.bus.events if e.type == "enemy_attack_windup"}
        room.bus.events.clear()
        for foe in [f for f in foes if f.entity in room.sprites]:
            name = foe.entity.mesh_id
            _hold(foe, name in begun, math.dist(jumped[name], (foe.entity.center_x, foe.entity.center_y)), last, now, 1 / hz,
                  lambda kind, said: wrong.setdefault(kind, (seed, i, name, said)))
            heard[_says(foe)] += 1
        told = fighter.explain()
        heard.update((told["doing"], (told["last_swing"] or {}).get("missed", "")))
        before = last.get("hero")
        if "can not be" in told["doing"] and fighter.pick() is not None:
            wrong.setdefault("the player can't engage, and can", (seed, i, told["doing"]))
        if before is not None and before.swing and fighter.swing is None and told["last_swing"] is before.note:
            wrong.setdefault("a swing ended without a word", (seed, i, before.said, told["doing"]))
        last["hero"] = SimpleNamespace(swing=fighter.swing is not None, note=told["last_swing"], said=told["doing"])


def _hold(foe: PatternAttacker, begun: bool, moved: float, last: dict[str, SimpleNamespace], now: float, dt: float, bad: Any) -> None:
    """One enemy's sentence of the update before held to this one (``moved`` px), and for how long it has stood or said the same."""
    said, name = _says(foe), foe.entity.mesh_id
    kind = re.sub(r"[0-9.]+(e-[0-9]+)?", "#", said)
    p = last.get(name)
    if p is not None and begun and p.due is not None and p.due - now > 0.11:
        bad("a blow began earlier than said", p.said)
    same = p is not None and p.kind == kind
    still = p.still + dt if p is not None and same and moved < 1e-3 else 0.0
    for_s = p.for_s + dt if p is not None and same else 0.0
    if still > 0.6 and (kind.startswith("walks") or kind.endswith(("on its way home", ": goes round"))):
        bad("says it walks, and stands", said)
    # (over 0.3 of a walking step: held at a bank it may slide along it by a hair)
    if same and moved > 0.3 * 96.0 * dt and re.search(r"stands|^rests|can not walk|^does nothing|; rests", kind) and "steps round" not in kind:
        bad("says it stands, and moves", said)
    if for_s > 0.15 and "is about to engage" in kind:
        bad("is about to engage, and doesn't", said)
    begins = re.match(r"in reach of .* begins in ([0-9.]+) s$", said)
    ready = (p.ready + dt if p is not None else 0.0) if begins and float(begins[1]) < 0.06 else 0.0
    if ready > 0.15:
        bad("its next blow begins now, and none comes", said)
    last[name] = SimpleNamespace(said=said, kind=kind, still=still, for_s=for_s, ready=ready,
                                 due=now + float(begins[1]) if begins else None)
