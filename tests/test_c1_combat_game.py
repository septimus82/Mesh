"""Combat prototype C1 in a real hidden GameWindow: AutoAttack (engage, swings, reach, approach step, cancel, Heavy
Strike, Guard), PatternAttacker (fixed-tick windup / commit / impact / recovery, its area, the leash, hostility,
the telegraph), Effect, and ``respawn`` with room memory and saves.

One generated project (blank template, the shared player given Health and AutoAttack), a room per scenario, driven by
keys and frames through the window's own dispatch (tests/_real_game.py). 60 frames a second, 20 combat ticks.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.combat_phases import TICK_HZ
from tests._real_game import RealGame, author, batch, new_project, place, real_game

pytestmark = [pytest.mark.integration,  # (a generated project in a temporary folder; one hidden game window)
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

FRAMES_PER_TICK = 60 // TICK_HZ
ROOMS: dict[str, str] = {}  # room name -> key, filled by the module's game
SWING, SNAP, WALL, RESPAWN, LEASH, SHELTER = "Swing", "Snap", "Wall", "Respawn", "Leash", "Shelter"
TARGET = ("Health", {"max_hp": 1000.0, "hp": 1000.0})
SNAP_PATTERN = {"name": "snap", "windup_s": 0.5, "lock_s": 0.1, "recovery_s": 0.5, "damage": 10.0,
                "start_range": 1.2, "telegraph": True, "area": {"shape": "box", "reach": 1.5, "radius": 0.4}}


def _attacker(**over: Any) -> tuple[str, dict[str, Any]]:
    return ("PatternAttacker", {"patterns": [{**SNAP_PATTERN, **over}], "aggro_range": 160.0, "leash_range": 96.0,
                                "speed": 0.0, "rest": 1.0})


@pytest.fixture(scope="module")
def running(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RealGame]:
    base = tmp_path_factory.mktemp("c1")
    project = new_project(base / "game")
    rooms = {name: project.add_room(name) for name in (SWING, SNAP, WALL, RESPAWN, LEASH, SHELTER)}
    project.save()
    (shared,) = project.shared_players(rooms[SWING])  # (one shared player in every room: Project.player)
    param = {"op": "set_behaviour_param", "entity_id": shared}
    author(project, rooms[SWING], [{"op": "add_behaviour", "entity_id": shared, "behaviour": "Health"},
                                   {**param, "behaviour": "Health", "param": "max_hp", "value": 100.0},
                                   {**param, "behaviour": "Health", "param": "hp", "value": 100.0},
                                   {"op": "add_behaviour", "entity_id": shared, "behaviour": "AutoAttack"}])
    author(project, rooms[SWING], batch(place("Dummy", 200, 120, TARGET, tag="enemy", respawn=True),
                                        place("Other", 200, 40, TARGET, tag="enemy")))
    author(project, rooms[SNAP], batch(place("Snapper", 200, 120, ("Health", {"max_hp": 1000.0, "hp": 1000.0}),
                                             _attacker(), tag="enemy")))
    author(project, rooms[WALL], batch(place("Behind", 200, 120, TARGET, tag="enemy"),
                                       place("Stone", 168, 120, solid=True)))
    author(project, rooms[RESPAWN], batch(place("Comes back", 200, 120, ("Health", {"max_hp": 5.0, "hp": 5.0}),
                                                tag="enemy", respawn=True),
                                          place("Stays gone", 260, 120, ("Health", {"max_hp": 5.0, "hp": 5.0}),
                                                tag="enemy")))
    author(project, rooms[LEASH], batch(place("Homebody", 200, 120, ("Health", {"max_hp": 1000.0, "hp": 1000.0}),
                                              ("PatternAttacker", {"patterns": [SNAP_PATTERN], "aggro_range": 160.0,
                                                                   "leash_range": 48.0, "speed": 60.0}),
                                              tag="enemy")))
    author(project, rooms[SHELTER], batch(place("Sheltered", 200, 120, ("Health", {"max_hp": 1000.0, "hp": 1000.0}),
                                                _attacker(), tag="enemy"),
                                          place("Rock", 400, 40, solid=True)))  # (moved between them in the test)
    launch = base / "elsewhere"
    launch.mkdir()
    ROOMS.update(rooms)
    with real_game(project, launch) as started:
        yield started


@pytest.fixture()
def game(running: RealGame) -> RealGame:
    g = running.resume()
    g.window.game_over = g.window.paused = g.window.game_over_screen.visible = False
    return g


def _enter(g: RealGame, room: str) -> None:
    g.enter(ROOMS[room])


def _fighter(g: RealGame) -> Any:
    return next(b for b in g.player().mesh_behaviours_runtime if type(b).__name__ == "AutoAttack")


def _place_player(g: RealGame, x: float, y: float, facing: str = "right") -> None:
    """Stand the player at (x, y) facing ``facing`` (engaging prefers what is in front: "Other" stands south)."""
    hero = g.player()
    hero.center_x, hero.center_y = x, y
    next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "PlayerController").face(facing)
    g.frames(1)


def _hits(g: RealGame, *, heavy: bool | None = None) -> list[dict[str, Any]]:
    return [p for p in g.events("auto_attack_hit") if heavy is None or bool(p.get("heavy")) == heavy]


# ------------------------------------------------------------------ AutoAttack
def test_engage_swings_on_the_interval_until_cancelled(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)  # 30 px west of the dummy: in reach (48 px plus half its width)
    game.key("SPACE")
    fighter = _fighter(game)
    assert fighter.target is game.named("Dummy")
    game.frames(3 * 60 + 5)
    hits = _hits(game)
    assert len(hits) in (3, 4) and all(h["amount"] == 10.0 and h["target"] == "Dummy" for h in hits)
    assert game.behaviour("Dummy", "Health").hp == 1000.0 - 10.0 * len(hits)
    assert game.window.scene_controller is not None and fighter.target is not None
    game.heard.clear()
    game.key("SPACE")  # cancel
    assert [p["reason"] for p in game.events("auto_attack_cancelled")] == ["player"]
    game.frames(3 * 60)
    assert fighter.target is None and not _hits(game)


def test_swing_facing_points_at_the_target(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 200, 150, "up")  # north of the dummy, facing away: the swing turns it down
    game.key("SPACE")
    game.frames(30)
    assert _hits(game) and game.player().mesh_entity_data["facing"] == "down"
    game.key("SPACE")
    _place_player(game, 170, 120)
    game.key("SPACE")
    game.frames(70)
    assert game.events("auto_attack_swing")[-1]["facing"] == "right"
    assert game.player().mesh_entity_data["facing"] == "right"
    game.key("SPACE")


def test_out_of_reach_is_never_hit_and_never_chased(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 85, 120)  # 115 px: engageable (112 + half its 32 px width), > one step (32) from reach (64)
    game.key("SPACE")
    start = game.player().center_x
    game.frames(3 * 60)
    assert _fighter(game).target is game.named("Dummy")
    assert not _hits(game) and game.player().center_x == start  # no swing, no pursuit
    game.key("SPACE")


def test_one_approach_step_when_just_out_of_reach_and_standing(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 115, 120)  # 85 px: within one approach step (32 px) of reach (48 + half its width)
    game.key("SPACE")
    game.frames(20)
    moved = game.player().center_x - 115
    assert 0 < moved <= 32.0 + 1e-6 and _hits(game)
    game.key("SPACE")


def test_a_target_out_of_range_is_let_go_and_never_switched(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    game.key("SPACE")
    game.behaviour("Dummy", "Health").apply_damage(5000, source_entity="test")  # defeated by something else
    game.frames(12)
    fighter = _fighter(game)
    assert fighter.target is None
    assert [p["reason"] for p in game.events("auto_attack_cancelled")] == ["defeated"]
    game.frames(120)
    assert not _hits(game)  # "Other" stands 80 px north: never switched to


def test_no_target_through_a_wall(game: RealGame) -> None:
    _enter(game, WALL)
    _place_player(game, 140, 120)  # the stone stands between
    game.key("SPACE")
    assert _fighter(game).target is None and not game.events("auto_attack_engaged")
    game.frames(60)
    assert not _hits(game)


def test_heavy_strike_cooldown_and_auto_resumes(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    game.key("SPACE")
    game.frames(25)
    game.key("F")
    game.frames(20)
    heavies = _hits(game, heavy=True)
    assert len(heavies) == 1 and heavies[0]["amount"] == 22.0
    game.key("F")  # within its 7 s cooldown
    game.frames(3 * 60)
    assert len(_hits(game, heavy=True)) == 1
    after = len(_hits(game, heavy=False))
    game.frames(2 * 60)
    assert len(_hits(game, heavy=False)) > after  # ordinary swings carry on
    game.key("SPACE")


def test_guard_cuts_damage_never_all_and_pauses_swings(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    health = next(b for b in game.player().mesh_behaviours_runtime if type(b).__name__ == "Health")
    game.key("SPACE")
    game.window.dispatch_event("on_key_press", optional_arcade.arcade.key.LSHIFT, 0)
    game.frames(3)
    fighter = _fighter(game)
    assert fighter.guarding and game.player().mesh_guard == pytest.approx(0.65)
    game.heard.clear()
    defense = 100.0 - health.hp  # (nothing yet)
    health.apply_damage(20.0, source_entity="test")
    taken = 100.0 - health.hp - defense
    stats = game.window.game_state_controller.get_player_stats()  # (Health takes the player's defence off first)
    assert taken == pytest.approx((20.0 - float(stats.get("defense", 0))) * 0.35, abs=1e-6) and taken > 0
    game.frames(2 * 60)
    assert not _hits(game)  # no swing lands while guarding
    game.window.dispatch_event("on_key_release", optional_arcade.arcade.key.LSHIFT, 0)
    game.frames(70)
    assert not fighter.guarding and game.player().mesh_guard == 0.0 and _hits(game)
    before = health.hp
    health.apply_damage(20.0, source_entity="test")
    assert before - health.hp > taken  # unguarded, more
    game.key("SPACE")


# ------------------------------------------------------------------ the windup (3, 5 and 8 ticks: snappy to deliberate)
@pytest.fixture(params=(3, 5, 8))
def windup(request: pytest.FixtureRequest) -> int:
    return int(request.param)


def _winding(g: RealGame, windup: int) -> Any:
    """Engage the dummy in reach with ``windup`` ticks of windup, up to its first swing's start."""
    _enter(g, SWING)
    _place_player(g, 170, 120)
    fighter = _fighter(g)
    fighter.swing_windup = windup
    g.key("SPACE")
    for _ in range(30):
        if fighter.swing is not None:
            break
        g.frames(1)
    assert fighter.swing is not None and fighter.swing["impact"] == windup and not _hits(g)
    return fighter


def test_damage_lands_at_the_impact_tick_and_the_windup_is_inside_the_interval(game: RealGame, windup: int) -> None:
    fighter = _winding(game, windup)
    starts, impacts, hp = [fighter.tick_count], [], game.behaviour("Dummy", "Health")
    while len(impacts) < 4:
        was, full = fighter.swing, hp.hp
        game.frames(1)
        if fighter.swing is not None and fighter.swing is not was:
            starts.append(fighter.tick_count)
        if hp.hp != full:
            assert full - hp.hp == 10.0
            impacts.append(fighter.tick_count)
        assert len(starts) - len(impacts) in (0, 1) and fighter.tick_count < 10 ** 5
    assert [b - a for a, b in zip(starts, impacts, strict=True)] == [windup] * 4
    assert {b - a for a, b in zip(starts, starts[1:], strict=False)} == {TICK_HZ}  # a second, whatever the windup
    assert hp.hp == 1000.0 - 10.0 * len(impacts) == 1000.0 - 10.0 * len(_hits(game))  # (one hit each, none twice)
    game.key("SPACE")


def test_cancelling_in_the_windup_lands_nothing(game: RealGame, windup: int) -> None:
    fighter = _winding(game, windup)
    game.key("SPACE")
    assert fighter.target is None and fighter.swing is None
    game.frames(2 * 60)
    assert not _hits(game) and game.behaviour("Dummy", "Health").hp == 1000.0


def test_raising_guard_in_the_windup_drops_the_swing(game: RealGame, windup: int) -> None:
    """A tap of Guard, let go before the impact tick, must not let the swing land after all."""
    fighter = _winding(game, windup)
    key = optional_arcade.arcade.key.LSHIFT
    game.window.dispatch_event("on_key_press", key, 0)
    game.frames(1)
    assert fighter.guarding
    game.window.dispatch_event("on_key_release", key, 0)
    game.frames(FRAMES_PER_TICK)  # (the next combat tick decides, the key let go before it or not)
    assert not fighter.guarding and fighter.swing is None
    assert [p["reason"] for p in game.events("auto_attack_miss")] == ["guard"]
    game.frames(windup * FRAMES_PER_TICK + 3)
    assert not _hits(game)  # (still inside the dropped swing's interval)
    game.frames(60)
    assert len(_hits(game)) == 1 and fighter.target is not None  # the rhythm goes on by itself
    game.key("SPACE")


def test_a_target_out_of_reach_at_the_impact_is_missed_and_the_sequence_not_restarted(game: RealGame, windup: int) -> None:
    fighter = _winding(game, windup)
    started, dummy = fighter.tick_count, game.named("Dummy")
    dummy.center_x += 60.0  # (out of reach, inside the leash)
    while fighter.swing is not None:
        game.frames(1)
    assert len(game.events("auto_attack_miss")) == 1 and not _hits(game)
    dummy.center_x -= 60.0  # back at once: the next swing is the interval's, not a new start
    while fighter.swing is None:
        game.frames(1)
    assert fighter.tick_count - started == TICK_HZ and fighter.target is dummy
    game.key("SPACE")


def test_a_target_beaten_during_the_windup_takes_no_queued_hit(game: RealGame, windup: int) -> None:
    fighter = _winding(game, windup)
    game.behaviour("Dummy", "Health").apply_damage(5000.0, source_entity="test")
    game.frames(2 * 60)
    assert fighter.target is None and fighter.swing is None and not _hits(game)
    assert game.behaviour("Other", "Health").hp == 1000.0  # (nor does it fall on another)


# ------------------------------------------------------------------ PatternAttacker
def _snapper(g: RealGame) -> Any:
    return g.behaviour("Snapper", "PatternAttacker")


def _run_to(g: RealGame, kind: str, frames: int = 300) -> bool:
    for _ in range(frames):
        g.frames(1)
        if g.events(kind):
            return True
    return False


def test_phases_are_fixed_ticks_and_damage_only_at_impact(game: RealGame) -> None:
    _enter(game, SNAP)
    _place_player(game, 200, 150)  # north of it, inside its area once it faces up
    health = next(b for b in game.player().mesh_behaviours_runtime if type(b).__name__ == "Health")
    pa = _snapper(game)
    assert _run_to(game, "enemy_attack_windup")
    start, hp0 = pa.tick_count, health.hp
    while not game.events("enemy_attack_impact"):
        assert health.hp == hp0 and game.named("Snapper").mesh_telegraph is not None  # windup: told, no damage
        game.frames(1)
    impact_tick = pa.tick_count
    assert impact_tick - start == round(0.5 * TICK_HZ)  # the windup, in ticks
    assert game.events("enemy_attack_commit") and game.events("enemy_attack_impact")[0]["hits"] == ["Player"]
    stats = game.window.game_state_controller.get_player_stats()
    assert health.hp == pytest.approx(hp0 - (10.0 - float(stats.get("defense", 0))), abs=1e-6)
    assert _run_to(game, "enemy_attack_done")
    assert pa.tick_count - impact_tick == round(0.5 * TICK_HZ)  # (active 1 tick, then the recovery's ticks)


def test_stepping_out_during_the_windup_avoids_the_hit(game: RealGame) -> None:
    _enter(game, SNAP)
    _place_player(game, 200, 150)
    health = next(b for b in game.player().mesh_behaviours_runtime if type(b).__name__ == "Health")
    assert _run_to(game, "enemy_attack_windup")
    game.frames(3)
    _place_player(game, 260, 150)  # sideways, out of the 0.4 m-wide box (after it locked its aim, or before)
    hp0 = health.hp
    assert _run_to(game, "enemy_attack_impact", 60)
    assert game.events("enemy_attack_impact")[0]["hits"] == [] and health.hp == hp0


def test_guard_against_a_pattern(game: RealGame) -> None:
    _enter(game, SNAP)
    _place_player(game, 200, 150)
    health = next(b for b in game.player().mesh_behaviours_runtime if type(b).__name__ == "Health")
    game.window.dispatch_event("on_key_press", optional_arcade.arcade.key.LSHIFT, 0)
    assert _run_to(game, "enemy_attack_windup")
    hp0 = health.hp
    assert _run_to(game, "enemy_attack_impact", 60)
    game.window.dispatch_event("on_key_release", optional_arcade.arcade.key.LSHIFT, 0)
    taken = hp0 - health.hp
    assert 0 < taken < 10.0 * 0.5


def test_telegraph_only_in_the_windup_and_aim_agrees(game: RealGame) -> None:
    _enter(game, SNAP)
    snapper = game.named("Snapper")
    _place_player(game, 160, 120)  # west of it
    assert _run_to(game, "enemy_attack_windup")
    game.frames(3)
    tele = snapper.mesh_telegraph
    assert tele is not None and tele["shape"] == "box" and (tele["fx"], tele["fy"]) == (-1.0, 0.0)
    assert not tele["landed"] and _snapper(game).facing == "left"
    assert _run_to(game, "enemy_attack_impact")
    assert snapper.mesh_telegraph["landed"]  # (it flashes where it landed, a few ticks)
    game.frames(4 * FRAMES_PER_TICK)
    assert _snapper(game).run is not None and _snapper(game).run.phase == "recovery"
    assert snapper.mesh_telegraph is None  # recovering: nothing on the ground


def test_leash_never_leaves_home(game: RealGame) -> None:
    _enter(game, LEASH)
    homebody = game.named("Homebody")
    home = (homebody.center_x, homebody.center_y)
    _place_player(game, 80, 120)  # 120 px away: within aggro, beyond its 48 px leash from home
    game.frames(4 * 60)
    assert abs(homebody.center_x - home[0]) <= 48.0 + 2 and abs(homebody.center_y - home[1]) <= 48.0 + 2


def _centre_x(sprite: Any) -> float:
    """The body centre's x (px): what the leash measures."""
    from engine.behaviours.auto_attack import centre_m

    return centre_m(sprite)[0] * 32.0


def _walker(g: RealGame, offset_px: float) -> tuple[Any, Any, float]:
    """Homebody's PatternAttacker standing ``offset_px`` east of home (speed 60 px/s, leash 96 px: the review's numbers),
    and home's x (px). Only its walk is driven (``_walk``), so no tick picks or drops a target meanwhile."""
    _enter(g, LEASH)
    walker = g.behaviour("Homebody", "PatternAttacker")
    walker.speed, walker.leash_range = 60.0, 96.0 / 32.0
    body = g.named("Homebody")
    home_x = walker.home[0] * 32.0
    body.center_x += home_x + offset_px - _centre_x(body)
    return walker, body, home_x


def test_a_long_frame_never_walks_past_the_leash(game: RealGame) -> None:
    walker, body, home_x = _walker(game, 0.0)
    hero = game.player()
    hero.center_x += home_x + 90.0 - _centre_x(hero)  # 90 px east, inside the 96 px leash
    hero.center_y += body.center_y - hero.center_y
    walker.target = hero
    walker._walk(2.0)  # a two-second stall: 120 px at 60 px/s, more than the 90 px to the target
    assert _centre_x(body) - home_x <= 96.0 + 1e-6
    import math

    from engine.behaviours.auto_attack import centre_m, pad_m

    stop = min(p.start_range for p in walker.patterns) * 0.8 + pad_m(hero)
    assert math.dist(centre_m(hero), centre_m(body)) == pytest.approx(stop, abs=1e-6)  # stops short, not on top of it


def test_enemies_wait_while_input_is_locked(game: RealGame, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cutscene (SequencePlayer locks input by default) holds combat as a conversation does."""
    walker, _body, _home_x = _walker(game, 0.0)
    assert not walker.blocked() and not _fighter(game).blocked()
    monkeypatch.setattr(game.window, "is_input_locked", lambda: True)
    assert walker.blocked() and _fighter(game).blocked()


def test_walking_home_on_a_long_frame_stops_at_home(game: RealGame) -> None:
    walker, body, home_x = _walker(game, 30.0)
    walker.target = None
    walker._walk(2.0)
    assert _centre_x(body) == pytest.approx(home_x, abs=1e-6)


def test_a_normal_frame_walks_speed_times_dt(game: RealGame) -> None:
    walker, body, home_x = _walker(game, 30.0)
    walker.target = None
    walker._walk(1 / 60)
    assert _centre_x(body) == pytest.approx(home_x + 29.0, abs=1e-6)  # 60 px/s for 1/60 s: one pixel nearer home
    assert body.mesh_velocity_x == pytest.approx(-60.0)


# ------------------------------------------------------------------ Effect and respawn
def test_effect_plays_then_removes_itself(game: RealGame) -> None:
    from engine.behaviours.effect import effect_of, spawn_effect

    _enter(game, SWING)
    sprite = spawn_effect(game.window, "assets/sprites/starter_sign.png", 100, 100, frames=2, fps=10.0)
    assert sprite is not None and sprite in game.window.scene_controller.all_sprites
    game.frames(6)
    effect_of(sprite).renew(0.5)
    game.frames(20)
    assert sprite in game.window.scene_controller.all_sprites
    game.frames(30)
    assert sprite not in game.window.scene_controller.all_sprites


def test_an_effect_is_never_saved(game: RealGame) -> None:
    from engine.behaviours.effect import spawn_effect

    _enter(game, SWING)
    sprite = spawn_effect(game.window, "assets/sprites/starter_sign.png", 100, 100, frames=2, loop=True,
                          name="Spark")
    assert sprite is not None and game.named("Spark") is sprite
    game.save_load("c1_effect")
    assert game.named("Spark") is None  # (a loaded game doesn't replay an old hit)


def test_respawn_comes_back_on_entry_and_after_a_save(game: RealGame) -> None:
    _enter(game, RESPAWN)
    for name in ("Comes back", "Stays gone"):
        game.behaviour(name, "Health").apply_damage(100, source_entity="test")
    game.frames(2)
    assert game.named("Comes back") is None and game.named("Stays gone") is None
    game.revisit(ROOMS[RESPAWN])
    assert game.named("Comes back") is not None and game.named("Stays gone") is None
    game.behaviour("Comes back", "Health").apply_damage(100, source_entity="test")
    game.frames(2)
    game.save_load("c1_respawn")
    assert game.named("Comes back") is not None and game.named("Stays gone") is None


def test_scene_file_keeps_respawn(running: RealGame, tmp_path: Path) -> None:
    import json

    path = Path(running.project.root) / running.project.path(ROOMS[RESPAWN])
    entities = json.loads(path.read_text(encoding="utf-8"))["entities"]
    flags = {e.get("name"): e.get("respawn") for e in entities if e.get("name") in ("Comes back", "Stays gone")}
    assert flags == {"Comes back": True, "Stays gone": None}


def test_a_target_out_of_reach_at_the_impact_is_missed(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    game.key("SPACE")
    game.heard.clear()
    while not game.events("auto_attack_swing"):
        game.frames(1)
    dummy = game.named("Dummy")
    dummy.center_x += 60  # stepped out of reach (still within the leash) inside the swing's windup
    game.frames(15)
    assert game.events("auto_attack_miss") and not _hits(game)
    game.key("SPACE") if _fighter(game).target is not None else None


def test_no_approach_step_while_walking_and_one_per_engagement(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 115, 120)
    game.window.dispatch_event("on_key_press", optional_arcade.arcade.key.S, 0)  # walking (south)
    game.frames(2)
    game.key("SPACE")
    game.frames(30)
    game.window.dispatch_event("on_key_release", optional_arcade.arcade.key.S, 0)
    assert not game.events("auto_attack_step")
    game.key("SPACE")
    _place_player(game, 115, 120)
    game.key("SPACE")
    dummy = game.named("Dummy")
    for _ in range(4 * 60):  # it backs off slowly: one step, never followed
        dummy.center_x += 0.4
        game.frames(1)
    assert len(game.events("auto_attack_step")) == 1
    game.key("SPACE")


def test_a_long_frame_runs_five_ticks_at_most(game: RealGame) -> None:
    _enter(game, SWING)
    fighter = _fighter(game)
    before = fighter.tick_count
    game.window.dispatch_event("on_update", 2.0)  # a two-second stall
    assert fighter.tick_count - before <= 5


def test_a_deliberate_cancel_drops_a_queued_heavy(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    game.key("SPACE")
    game.heard.clear()
    while not game.events("auto_attack_swing"):
        game.frames(1)
    game.key("F")  # queued behind the ordinary swing...
    game.key("SPACE")  # ...then a deliberate stop
    game.frames(60)
    assert _fighter(game).target is None and not _hits(game, heavy=True) and not game.events("auto_attack_engaged")


def test_combat_waits_while_a_conversation_shows(game: RealGame, monkeypatch: pytest.MonkeyPatch) -> None:
    _enter(game, SNAP)
    _place_player(game, 200, 150)
    game.key("SPACE")
    game.frames(5)
    monkeypatch.setattr(game.window, "is_dialogue_active", lambda: True)
    game.heard.clear()
    game.frames(3 * 60)
    assert not _hits(game) and not game.events("enemy_attack_impact")
    monkeypatch.undo()
    game.frames(3 * 60)
    assert _hits(game) and game.events("enemy_attack_impact")
    game.key("SPACE")


def test_an_enemy_impact_never_lands_through_a_wall(game: RealGame) -> None:
    _enter(game, SHELTER)
    _place_player(game, 200, 150)  # north of it: in its area once it faces up
    health = next(b for b in game.player().mesh_behaviours_runtime if type(b).__name__ == "Health")
    assert _run_to(game, "enemy_attack_windup")
    rock = game.named("Rock")
    from engine.physics_model import entity_aabb

    me, hero = entity_aabb(game.named("Sheltered")), entity_aabb(game.player())
    foot = entity_aabb(rock)  # its footprint (its collider) between their footprints, in the area, after it took aim
    rock.center_x += me.x - foot.x
    rock.center_y += (me.y + hero.y) / 2 - foot.y
    hp0 = health.hp
    assert _run_to(game, "enemy_attack_impact", 60)
    assert game.events("enemy_attack_impact")[0]["hits"] == [] and health.hp == hp0


def test_an_attacker_hidden_mid_windup_drops_its_attack(game: RealGame) -> None:
    _enter(game, SNAP)
    snapper = game.named("Snapper")
    _place_player(game, 200, 150)
    assert _run_to(game, "enemy_attack_windup")
    game.frames(3)
    assert snapper.mesh_telegraph is not None
    snapper.visible = False  # (as ConditionalActivator hides one)
    game.frames(2)
    assert snapper.mesh_telegraph is None and _snapper(game).run is None
    snapper.visible = True


def test_a_save_lists_respawning_objects_among_the_rooms(game: RealGame) -> None:
    import json

    _enter(game, RESPAWN)
    manager = game.window.save_manager
    assert manager.save_game("c1_ids")
    meta = json.loads(Path(manager.get_save_path("c1_ids")).read_text(encoding="utf-8"))["meta"]
    ids = set(meta.get("room_entity_ids") or [])
    assert game.named("Comes back").mesh_entity_data["id"] in ids


def test_a_hit_reports_the_damage_applied(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    health = game.behaviour("Dummy", "Health")
    health.invulnerable = True
    try:
        game.key("SPACE")
        game.frames(20)
        hits = _hits(game)
        assert hits and all(h["amount"] == 0.0 for h in hits)  # (the swing landed; nothing was taken)
    finally:
        health.invulnerable = False
        game.key("SPACE")


def test_space_and_heavy_in_one_frame_stop_and_stay_stopped(game: RealGame) -> None:
    _enter(game, SWING)
    _place_player(game, 170, 120)
    game.key("SPACE")
    game.frames(30)
    keys = optional_arcade.arcade.key
    game.window.dispatch_event("on_key_press", keys.SPACE, 0)
    game.window.dispatch_event("on_key_press", keys.F, 0)
    game.frames(1)
    game.window.dispatch_event("on_key_release", keys.SPACE, 0)
    game.window.dispatch_event("on_key_release", keys.F, 0)
    game.heard.clear()
    game.frames(60)
    assert _fighter(game).target is None and not _hits(game) and not game.events("auto_attack_engaged")


# ------------------------------------------------------------------ follow (targeting as in an online RPG)
@pytest.fixture()
def follower(game: RealGame) -> Iterator[Any]:
    """The player's AutoAttack in the Swing room, following, with room to walk."""
    _enter(game, SWING)
    _place_player(game, 60, 120)
    fighter = _fighter(game)
    fighter.follow, fighter.engage_range, fighter.leash_range = True, 8.0, 12.0
    yield fighter
    if fighter.target is not None:
        fighter.cancel("player")
    for name in ("D", "A"):
        game.window.dispatch_event("on_key_release", getattr(optional_arcade.arcade.key, name), 0)


def test_follow_walks_in_faces_and_swings(game: RealGame, follower: Any) -> None:
    dummy = game.named("Dummy")
    assert follower.engage(dummy) and dummy.mesh_target_mark is True
    game.frames(10)
    assert game.player().mesh_entity_data["movement_state"] == "walk"  # (walked by PlayerController: its clips)
    game.frames(120)
    assert _hits(game) and follower.valid(dummy, follower.reach)
    assert game.player().mesh_velocity_x == 0.0 and game.player().mesh_entity_data["facing"] == "right"
    swing = game.events("auto_attack_swing")[0]
    assert swing["dx"] > 0.95 and abs(swing["dy"]) < 0.3


def test_follow_keeps_up_and_turns_to_a_moving_target(game: RealGame, follower: Any) -> None:
    dummy = game.named("Dummy")
    follower.engage(dummy)
    game.frames(90)
    dummy.center_x, dummy.center_y = game.player().center_x, game.player().center_y + 150  # off to the north
    game.heard.clear()
    game.frames(120)
    assert _hits(game) and game.player().mesh_entity_data["facing"] == "up"
    assert game.events("auto_attack_swing")[-1]["dy"] > 0.95


def test_follow_the_keys_win_and_space_goes_back(game: RealGame, follower: Any) -> None:
    dummy = game.named("Dummy")
    follower.engage(dummy)
    game.frames(90)
    game.window.dispatch_event("on_key_press", optional_arcade.arcade.key.A, 0)
    game.frames(50)  # walks off west; a swing under way may land, none starts
    game.heard.clear()
    game.frames(10)
    game.window.dispatch_event("on_key_release", optional_arcade.arcade.key.A, 0)
    x = game.player().center_x
    game.frames(90)
    assert not game.events("auto_attack_swing") and game.player().center_x == pytest.approx(x, abs=4)  # (stays put)
    assert follower.target is dummy and follower.following is False
    game.key("SPACE")  # back to it: never a cancel
    game.frames(120)
    assert follower.target is dummy and _hits(game)


def test_follow_heavy_walks_in_first(game: RealGame, follower: Any) -> None:
    game.window.dispatch_event("on_key_press", optional_arcade.arcade.key.F, 0)
    game.frames(3)
    game.window.dispatch_event("on_key_release", optional_arcade.arcade.key.F, 0)
    game.frames(150)
    swings = game.events("auto_attack_swing")
    assert swings and swings[0]["heavy"] is True and _hits(game, heavy=True)


def test_follow_lets_go_of_a_target_it_cannot_reach(game: RealGame, follower: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = next(b for b in game.player().mesh_behaviours_runtime if type(b).__name__ == "PlayerController")
    monkeypatch.setattr(controller, "speed", 0.0)
    follower.engage(game.named("Dummy"))
    game.frames(100)
    assert [p["reason"] for p in game.events("auto_attack_cancelled")] == ["blocked"]
    assert getattr(game.player(), "mesh_move_intent", None) is None and game.named("Dummy").mesh_target_mark is False


def test_follow_switching_targets_drops_the_old_swing(game: RealGame, follower: Any) -> None:
    dummy, other = game.named("Dummy"), game.named("Other")
    follower.engage(dummy)
    game.frames(60)
    assert follower.engage(other) and follower.target is other
    assert dummy.mesh_target_mark is False and other.mesh_target_mark is True
    game.heard.clear()
    game.frames(150)
    assert _hits(game) and all(h["target"] == "Other" for h in _hits(game))


def test_follow_waits_while_a_conversation_shows(game: RealGame, follower: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    follower.engage(game.named("Dummy"))
    game.frames(10)
    monkeypatch.setattr(game.window, "is_dialogue_active", lambda *a, **k: True)
    game.frames(3)
    x = game.player().center_x
    game.frames(30)
    assert game.player().center_x == pytest.approx(x, abs=0.01)


def test_follow_waits_through_a_cutscene_and_keeps_its_target(game: RealGame, follower: Any,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    dummy = game.named("Dummy")
    follower.engage(dummy)
    game.frames(5)
    with monkeypatch.context() as scene:
        scene.setattr(game.window, "is_input_locked", lambda: True)
        game.frames(3)
        x = game.player().center_x
        game.frames(90)  # (more than FOLLOW_STUCK_S of standing still: no "blocked" cancel)
        assert follower.target is dummy and game.player().center_x == pytest.approx(x, abs=0.01)
        assert not game.events("auto_attack_cancelled")
    game.frames(120)
    assert _hits(game)


def test_the_mouse_finds_the_picture_under_it(game: RealGame, follower: Any) -> None:
    from engine.screen_pick import screen_rect, sprite_at

    dummy, other = game.named("Dummy"), game.named("Other")
    for sprite in (dummy, other):
        rect = screen_rect(game.window, sprite)
        assert rect is not None
        x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        assert sprite_at(game.window, x, y, [dummy, other]) is sprite
        assert sprite_at(game.window, rect[0] - 3, y, [dummy, other]) is sprite  # (its grace)
        assert sprite_at(game.window, rect[0] - 40, y, [dummy, other]) is None
    other.center_x, other.center_y = dummy.center_x, dummy.center_y - 6  # overlapping: the one in front
    rect = screen_rect(game.window, dummy)
    assert rect is not None
    assert sprite_at(game.window, (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2, [dummy, other]) is other


def test_an_effects_frames_all_stand_on_the_frames_bottom_edge(game: RealGame) -> None:
    """Frames drawn at different heights never slide the effect: its feet are the frame's bottom edge throughout."""
    from PIL import Image

    from engine.behaviours.effect import spawn_effect

    strip = Image.new("RGBA", (64, 32))
    strip.paste((255, 255, 255, 255), (4, 2, 12, 8))  # frame 0: drawn near the top
    strip.paste((255, 255, 255, 255), (36, 24, 44, 30))  # frame 1: near the bottom
    strip.save(Path(game.project.root) / "assets/sprites/fx_heights.png")
    _enter(game, SWING)
    effect = spawn_effect(game.window, "assets/sprites/fx_heights.png", 200, 100, frame_width=32, frame_height=32,
                          frames=2, fps=10)
    feet = []
    for _ in range(10):
        if effect.sprite_lists:
            feet.append(effect.bottom)
        game.frames(1)
    assert feet and set(feet) == {84.0}


def test_follow_space_picks_the_near_one_beside_over_the_far_one_ahead(game: RealGame, follower: Any) -> None:
    dummy, other = game.named("Dummy"), game.named("Other")
    dummy.center_x, dummy.center_y = 100, 70  # 64 px off to the side and behind
    other.center_x, other.center_y = 260, 120  # 200 px straight ahead
    _place_player(game, 60, 120, "right")
    game.key("SPACE")
    assert follower.target is dummy


def _hold(game: RealGame, key: str, down: bool) -> None:
    game.window.dispatch_event("on_key_press" if down else "on_key_release", getattr(optional_arcade.arcade.key, key), 0)


def test_follow_heavy_in_reach_lands_while_walking(game: RealGame, follower: Any) -> None:
    for attempt in range(3):  # (a combat tick is every third frame: each phase of it)
        follower.cancel("player")
        follower.heavy_ready.remaining = follower.swing_ready.remaining = 0
        _place_player(game, 170, 120)
        follower.engage(game.named("Dummy"))
        game.heard.clear()
        _hold(game, "D", True)
        game.frames(2 + attempt)
        game.key("F")
        _hold(game, "D", False)
        game.frames(20)
        assert _hits(game, heavy=True), attempt


def test_follow_a_waiting_heavy_never_goes_to_another(game: RealGame, follower: Any) -> None:
    dummy, other = game.named("Dummy"), game.named("Other")
    _place_player(game, 60, 120)
    other.center_x, other.center_y = 90, 120  # in reach all along
    follower.engage(dummy)
    game.key("F")
    assert follower._heavy_wanted and follower.target is dummy
    dummy.visible = False  # (gone on the way)
    game.frames(90)
    dummy.visible = True
    assert follower.target is None and not game.events("auto_attack_swing") and follower.heavy_ready.ready


def test_follow_a_click_while_walking_counts_once_the_keys_are_let_go(game: RealGame, follower: Any) -> None:
    _hold(game, "A", True)
    game.frames(5)
    assert follower.engage(game.named("Dummy"))
    game.frames(5)
    _hold(game, "A", False)
    game.frames(150)
    assert _hits(game)


def test_follow_waits_under_a_menu_and_goes_on(game: RealGame, follower: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    dummy = game.named("Dummy")
    follower.engage(dummy)
    game.frames(5)
    with monkeypatch.context() as menu:
        menu.setattr(game.window, "player_input_blocked", lambda: True)
        game.frames(3)
        x = game.player().center_x
        game.frames(90)
        assert follower.target is dummy and game.player().center_x == pytest.approx(x, abs=0.01)
    game.frames(120)
    assert _hits(game)


def test_follow_keeps_a_target_out_of_sight_for_a_moment(game: RealGame, follower: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    dummy, valid = game.named("Dummy"), follower.valid
    follower.engage(dummy)
    monkeypatch.setattr(follower, "valid", lambda *a: False)
    game.frames(20)
    assert follower.target is dummy
    monkeypatch.setattr(follower, "valid", valid)
    game.frames(6)
    monkeypatch.setattr(follower, "valid", lambda *a: False)
    game.frames(45)
    assert follower.target is None


def test_follow_a_target_that_ran_off_and_stopped_is_still_followed(game: RealGame, follower: Any) -> None:
    dummy = game.named("Dummy")
    dummy.center_x, dummy.center_y = 130, 120
    follower.reach = 0.1
    follower.engage(dummy)
    for _ in range(30):
        dummy.center_x += 4
        game.frames(1)
    game.frames(60)
    assert follower.target is dummy and not game.events("auto_attack_cancelled")
    follower.reach = 1.5


def test_nobody_walks_the_player_once_the_asker_is_gone(game: RealGame, follower: Any) -> None:
    follower.engage(game.named("Dummy"))
    game.frames(10)
    hero = game.player()
    hero.mesh_behaviours_runtime.remove(follower)
    game.frames(2)
    x = hero.center_x
    game.frames(30)
    hero.mesh_behaviours_runtime.append(follower)
    assert hero.center_x == pytest.approx(x, abs=0.01)


def test_the_ring_goes_with_the_player(game: RealGame, follower: Any) -> None:
    dummy = game.named("Dummy")
    follower.engage(dummy)
    follower.on_destroy()
    assert dummy.mesh_target_mark is False and follower.target is None


def test_without_follow_no_ring_and_engaging_another_is_no_cancel(game: RealGame, follower: Any) -> None:
    follower.follow = False
    dummy, other = game.named("Dummy"), game.named("Other")
    follower.engage(dummy)
    follower.engage(other)
    assert not getattr(other, "mesh_target_mark", False) and not game.events("auto_attack_cancelled")
