"""The sample fight room and episodes 4 and 6 can be played to their end by a person: the player there can fight (it has
Combat and Health), and every path (both answers of each episode) ends with the room's own completion flag. Real key
presses in a hidden game window; the rooms are the shipped ones. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

from engine import optional_arcade
from tests._b01_arena import close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="real-GPU test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")]

K = optional_arcade.arcade.key if optional_arcade.has_arcade() else None


class Person:
    """Keys and frames through the window's own dispatch, as a player: arrows, E, SPACE (attack)."""

    def __init__(self, room: str) -> None:
        self.window = make_window()
        self.window._allow_dispatch_event = True
        self.scene = self.window.scene_controller
        self.held: set[int] = set()
        self.window.load_scene(room)
        self.window.main_menu_overlay.close()
        self.step(60)

    def step(self, frames: int = 1) -> None:
        for _ in range(frames):
            self.window.dispatch_event("on_update", 1 / 60)

    def hold(self, keys: set[int]) -> None:
        for key in self.held - keys:
            self.window.dispatch_event("on_key_release", key, 0)
        for key in keys - self.held:
            self.window.dispatch_event("on_key_press", key, 0)
        self.held = set(keys)

    def press(self, key: int, frames: int = 3) -> None:
        self.window.dispatch_event("on_key_press", key, 0)
        self.step(1)
        self.window.dispatch_event("on_key_release", key, 0)
        self.step(frames)

    def hero(self) -> Any:
        return self.scene._find_player_sprite()

    def named(self, name: str) -> Any:
        return next((s for s in self.scene.all_sprites if getattr(s, "mesh_name", "") == name), None)

    def flag(self, name: str) -> bool:
        return bool(self.window.game_state_controller.get_flag(name))

    def alive(self, name: str) -> bool:
        sprite = self.named(name)
        return sprite is not None and any(type(b).__name__ == "Health" and b.hp > 0 for b in sprite.mesh_behaviours_runtime)

    def walk_to(self, x: float, y: float, tol: float = 6.0, frames: int = 900) -> None:
        for _ in range(frames):
            hero = self.hero()
            dx, dy = x - hero.center_x, y - hero.center_y
            if abs(dx) <= tol and abs(dy) <= tol:
                break
            keys = {K.RIGHT} if dx > tol else {K.LEFT} if dx < -tol else set()
            keys |= {K.UP} if dy > tol else {K.DOWN} if dy < -tol else set()
            self.hold(keys)
            self.step(1)
        self.hold(set())
        self.step(1)

    def answer(self, text: str) -> None:
        """Read the talk with E to the question, move down to ``text`` and take it, then read on to the end."""
        box = self.window.ui_controller.dialogue_box
        assert box.is_active(), "the question is asked"
        for _ in range(30):
            if box.has_choices():
                texts = [str(c.get("text")) for c in box.get_choices()]
                for _ in range(texts.index(text)):
                    self.press(K.DOWN)
                self.press(K.E, 5)
                break
            self.press(K.E)
        for _ in range(12):
            if not box.is_active():
                return
            self.press(K.E)

    def fight(self, name: str, frames: int = 1500) -> None:
        """Walk at ``name`` holding the attack key until it is gone."""
        for _ in range(frames):
            if not self.alive(name):
                break
            hero, target = self.hero(), self.named(name)
            dx, dy = target.center_x - hero.center_x, target.center_y - hero.center_y
            if abs(dx) > 30:
                keys = {K.RIGHT if dx > 0 else K.LEFT}
            else:
                keys = {K.UP if dy > 0 else K.DOWN} if abs(dy) > 10 else ({K.RIGHT if dx > 0 else K.LEFT} if abs(dx) > 4 else set())
            self.hold(keys | {K.SPACE})
            self.step(1)
        self.hold(set())
        self.step(2)
        assert not self.alive(name), f"{name} was beaten"

    def use(self, name: str) -> None:
        """Stand beside ``name`` and press E."""
        target = self.named(name)
        self.walk_to(target.center_x - 30, target.center_y)
        self.hold({K.RIGHT})
        self.step(3)
        self.hold(set())
        self.step(2)
        self.press(K.E, 5)
        self.step(30)


@pytest.fixture()
def person(request: pytest.FixtureRequest) -> Iterator[Person]:
    made = Person(request.param)
    try:
        yield made
    finally:
        close_window(made.window)


def _room(name: str) -> Any:
    return pytest.mark.parametrize("person", [f"scenes/{name}.json"], indirect=True)


@_room("combat_vignette_01")
def test_the_sample_fight_room_is_finished_by_winning_the_fight(person: Person) -> None:
    person.fight("SentryArcher")
    assert person.flag("cv.reward_unlocked")
    person.use("RewardChest")
    assert person.flag("cv.completed")


@_room("episode_04_ep04")
@pytest.mark.parametrize("answer, sentries, reward", [
    ("Take the safe route.", ["Episode04SentryEasy"], "Episode04RewardCache"),
    ("Challenge yourself.", ["Episode04SentryHardA", "Episode04SentryHardB"], "Episode04RewardCache")])
def test_episode_4_is_finished_either_way(person: Person, answer: str, sentries: list[str], reward: str) -> None:
    person.answer(answer)
    for name in sentries:
        person.fight(name)
    assert person.flag("ep04.exit_unlocked")
    person.use(reward)
    person.use("Episode04ExitDoor")
    assert person.flag("ep04.complete")


@_room("episode_04_ep04")
def test_two_sentries_beaten_in_the_same_swing_still_open_the_exit(person: Person) -> None:
    person.answer("Challenge yourself.")
    for name in ("Episode04SentryHardA", "Episode04SentryHardB"):  # (the last hit of both lands in one update)
        health = next(b for b in person.named(name).mesh_behaviours_runtime if type(b).__name__ == "Health")
        health.apply_damage(health.hp)
    person.step(5)
    assert person.flag("ep04.hard_sentry_a_dead") and person.flag("ep04.hard_sentry_b_dead")
    assert person.flag("ep04.all_enemies_dead") and person.flag("ep04.exit_unlocked")


@_room("episode_06_ep06")
@pytest.mark.parametrize("answer, sentry, reward", [
    ("Fight through.", "Episode06FightSentry", "Episode06RewardCache"),
    ("Solve first.", "Episode06PuzzleSentry", "Episode06RewardBonusCache")])
def test_episode_6_is_finished_either_way(person: Person, answer: str, sentry: str, reward: str) -> None:
    person.answer(answer)
    person.fight(sentry)
    person.use("Episode06RuneA")
    person.use("Episode06RuneB")
    assert person.flag("ep06.exit_unlocked")
    person.use(reward)
    person.use("Episode06ExitDoor")
    assert person.flag("ep06.complete")


@_room("episode_06_ep06")
@pytest.mark.parametrize("answer, sentry, reward", [
    ("Fight through.", "Episode06FightSentry", "Episode06RewardCache"),
    ("Solve first.", "Episode06PuzzleSentry", "Episode06RewardBonusCache")])
def test_episode_6_is_finished_with_the_runes_solved_before_the_fight(person: Person, answer: str, sentry: str,
                                                                      reward: str) -> None:
    person.answer(answer)
    person.use("Episode06RuneA")
    person.use("Episode06RuneB")
    assert person.flag("ep06.puzzle_solved") and not person.flag("ep06.exit_unlocked")
    person.fight(sentry)
    assert person.flag("ep06.exit_unlocked")
    person.use(reward)
    person.use("Episode06ExitDoor")
    assert person.flag("ep06.complete")


RUNE_PLANS = {"A then B": ("A", "B"), "B first, then A, then B": ("B", "A", "B")}
FIGHT_AT = {"fight first": 0, "fight between": 1, "fight last": 99}


@_room("episode_06_ep06")
@pytest.mark.parametrize("answer, sentry, reward", [
    ("Fight through.", "Episode06FightSentry", "Episode06RewardCache"),
    ("Solve first.", "Episode06PuzzleSentry", "Episode06RewardBonusCache")])
@pytest.mark.parametrize("plan", RUNE_PLANS)
@pytest.mark.parametrize("when", FIGHT_AT)
def test_episode_6_is_finished_in_every_order_of_runes_and_fight(person: Person, answer: str, sentry: str, reward: str,
                                                                 plan: str, when: str) -> None:
    """Touching rune B first starts the puzzle over (it may be touched again); the exit opens when both are done."""
    person.answer(answer)
    touches = [f"Episode06Rune{letter}" for letter in RUNE_PLANS[plan]]
    for index, rune in enumerate(touches):
        if index == FIGHT_AT[when]:
            person.fight(sentry)
        person.use(rune)
        person.step(120)  # (a wrong order's reset runs its course)
    if person.alive(sentry):
        assert not person.flag("ep06.exit_unlocked"), "the runes alone don't open it"
        person.fight(sentry)
    assert person.flag("ep06.exit_unlocked")
    before = {f: person.flag(f) for f in ("ep06.puzzle_solved", "ep06.seq1", "ep06.exit_unlocked")}
    person.use("Episode06RuneB")  # (touched again once solved: nothing changes)
    person.use("Episode06RuneA")
    assert {f: person.flag(f) for f in before} == before
    person.use(reward)
    person.use("Episode06ExitDoor")
    assert person.flag("ep06.complete")


@_room("episode_06_ep06")
def test_episode_6_exit_stays_shut_after_the_fight_without_the_runes(person: Person) -> None:
    person.answer("Fight through.")
    person.fight("Episode06FightSentry")
    person.step(60)
    assert person.flag("ep06.combat_cleared") and not person.flag("ep06.exit_unlocked")
