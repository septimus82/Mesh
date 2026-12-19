"""Episode checks that read the game's state mid-run, on the shipped window (T3g-2C, #946).

``mesh episode replay-check`` (tests/test_episode_paths_real_window.py) plays an action and asserts a flag. What the old
hand-wired harnesses also read, and the game still answers, is here: whether a cutscene is running at a save, the hit
points a save keeps, which entities a mode's flags switch on, the clock and the quest stage after a restore. The room
is the one ``replay-check`` plays: a hidden ``GameWindow``, the scene loaded, the episode's quest started, the game's own
``SaveManager`` on a private folder. Damage goes through ``Health.apply_damage``, as in the game.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine.event_emit import emit_gameplay_event
from tooling.replay_window import EventTap, SaveSlots, close_replay_window, hold_scene_changes, open_replay_window

pytestmark = [pytest.mark.slow]

_EP01 = ("scenes/episode_01_intro.json", "episode_01", "ep01")
_EP02 = ("scenes/episode_02_ep02.json", "episode_02_ep02", "ep02")
_EP04 = ("scenes/episode_04_ep04.json", "episode_04_ep04", "ep04")
_EP05 = ("scenes/episode_05_ep05.json", "episode_05_ep05", "ep05")
_INTRO_DONE = {"ep01": "ep01_intro_cutscene_done", "ep02": "ep02_intro_done", "ep04": "ep04_intro_done"}


class _Room:
    def __init__(self, episode: tuple[str, str, str]) -> None:
        scene, quest_id, self.prefix = episode
        self.window = open_replay_window()
        hold_scene_changes(self.window)
        self.tap = EventTap(self.window, root=Path.cwd())
        self.slots = SaveSlots(self.window, self.tap)
        self.quest_id = quest_id
        self.window.load_scene(scene)
        assert self.window.quest_manager.start_quest(quest_id)
        self.settle()

    def settle(self) -> None:
        for _ in range(64):
            before = len(self.tap.events)
            self.window.on_update(0.0)
            if len(self.tap.events) == before:
                return
        raise AssertionError("the game kept sending events")

    def tick(self, dt: float) -> None:
        self.window.on_update(dt)
        self.settle()

    def emit(self, event: str) -> None:
        emit_gameplay_event(self.window, event, {})
        self.settle()

    def sprite(self, entity_id: str) -> Any:
        for sprite in self.window.scene_controller.all_sprites:
            if getattr(sprite, "mesh_id", None) == entity_id:
                return sprite
        raise AssertionError(f"no entity {entity_id}")

    def behaviour(self, entity_id: str, kind: str) -> Any:
        return next(b for b in self.sprite(entity_id).mesh_behaviours_runtime if type(b).__name__ == kind)

    def interact(self, entity_id: str) -> None:
        target = self.sprite(entity_id)
        player = self.sprite(f"{self.quest_id}_player" if self.prefix != "ep01" else "episode_01_player")
        player.center_x, player.center_y = float(target.center_x), float(target.center_y)
        assert self.behaviour(entity_id, "InteractableBehaviour").try_interact()
        self.settle()

    def choose(self, choice: int) -> None:
        runners = [b for s in self.window.scene_controller.all_sprites for b in s.mesh_behaviours_runtime
                   if type(b).__name__ == "DialogueRunnerBehaviour" and b.is_running]
        assert len(runners) == 1
        assert runners[0].choose(choice)
        self.settle()

    def save_and_load(self, slot: str) -> None:
        assert self.slots.save(slot)
        assert self.slots.load(slot)
        self.settle()

    def save_change_load(self, slot: str, change: Any) -> None:
        """Save, let ``change()`` move the game away from the save, then load: only a real restore brings it back."""
        assert self.slots.save(slot)
        change()
        self.settle()
        assert self.slots.load(slot)
        self.settle()

    def set_flag(self, name: str, value: bool) -> None:
        self.window.game_state_controller.state.flags[name] = value

    def flag(self, name: str) -> bool:
        return bool(self.window.get_flag(name, False))

    def quest(self) -> dict[str, Any]:
        record = self.window.quest_manager.get_state_snapshot(self.quest_id)
        assert record is not None
        return record

    def cutscene(self) -> tuple[str, int, float] | None:
        """The running cutscene and how far it has played (a restored cutscene plays on from its step, not from the
        start: the room's entry trigger fires again on a load and would start it over)."""
        controller = self.window.cutscene_controller
        active = controller.active
        return (str(active.id), int(controller.step_index), round(float(controller.step_elapsed), 6)) if active else None

    def dialogue(self) -> tuple[str, str] | None:
        """The running dialogue's entity and node."""
        running = [(str(s.mesh_id), str(b.current_node)) for s in self.window.scene_controller.all_sprites
                   for b in s.mesh_behaviours_runtime if type(b).__name__ == "DialogueRunnerBehaviour" and b.is_running]
        assert len(running) <= 1
        return running[0] if running else None

    def names(self) -> list[str]:
        return [str(e["event_type"]) for e in self.tap.events]

    def hp(self, entity_id: str) -> float:
        return float(self.behaviour(entity_id, "Health").hp)

    def damage(self, entity_id: str, amount: float) -> None:
        self.behaviour(entity_id, "Health").apply_damage(amount)
        self.settle()

    def close(self) -> None:
        self.slots.close()
        close_replay_window(self.window)


@pytest.fixture
def room_of() -> Iterator[Any]:
    rooms: list[_Room] = []

    def open_room(episode: tuple[str, str, str]) -> _Room:
        rooms.append(_Room(episode))
        return rooms[-1]

    yield open_room
    for room in rooms:
        room.close()


# --- A cutscene is running at the save, and is still running, then finishes, after the restore ---------------------

@pytest.mark.parametrize("episode", [_EP01, _EP02, _EP04], ids=["ep01", "ep02", "ep04"])
def test_the_intro_cutscene_is_running_at_the_save_and_after_the_restore(room_of: Any, episode: Any) -> None:
    room = room_of(episode)
    prefix = episode[2]
    room.emit(f"{prefix}_entered")
    room.tick(0.2)
    running = room.cutscene()
    assert running is not None and running[0].startswith(prefix) and running[2] > 0.0  # the intro, mid-way
    assert _INTRO_DONE[prefix] not in room.names()

    assert room.slots.save("cutscene")
    for _ in range(10):  # (the cutscene plays out; a load must bring it back, as in a game that was closed)
        room.tick(0.2)
    assert room.cutscene() is None
    assert room.slots.load("cutscene")
    room.settle()
    assert room.cutscene() == running  # (the same cutscene, at the same step and time, not started over)
    assert _INTRO_DONE[prefix] not in room.names()

    for _ in range(10):
        room.tick(0.2)
    assert room.cutscene() is None
    assert _INTRO_DONE[prefix] in room.names()


@pytest.mark.parametrize("episode", [_EP01, _EP02, _EP04], ids=["ep01", "ep02", "ep04"])
def test_the_mentor_dialogue_is_running_at_the_save_and_comes_back_with_the_restore(room_of: Any, episode: Any) -> None:
    room = room_of(episode)
    room.emit(f"{episode[2]}_entered")
    room.tick(0.4)
    running = room.dialogue()
    assert running is not None and running[1] == "start"
    assert room.slots.save("dialogue")
    room.choose(0)  # (the player answers: the dialogue moves on and ends)
    assert room.dialogue() is None
    assert room.slots.load("dialogue")
    room.settle()
    assert room.dialogue() == running  # (the same speaker, at the question again)
    room.choose(0)
    assert room.dialogue() is None


# --- Episode 04: the hit points a save keeps, and the flags a mode sets -------------------------------------------

_E4 = "episode_04_ep04_"


def test_episode_04_easy_mode_ends_with_the_sentry_dead_by_real_damage(room_of: Any) -> None:
    room = room_of(_EP04)
    room.emit("ep04_entered")
    room.tick(0.4)
    room.choose(0)  # easy
    assert room.flag("ep04.easy_mode") and not room.flag("ep04.hard_mode") and room.flag("ep04.combat_started")
    room.damage(_E4 + "sentry_easy", 10.0)
    assert room.flag("ep04.all_enemies_dead") and room.flag("ep04.exit_unlocked")
    assert "ep04_all_enemies_dead" in room.names()
    room.interact(_E4 + "reward_cache")
    room.tick(0.3)
    assert room.quest()["status"] == "completed"
    assert "quest_ep04_complete" in room.names()


def test_episode_04_hard_mode_hit_points_survive_a_save(room_of: Any) -> None:
    room = room_of(_EP04)
    room.emit("ep04_entered")
    room.tick(0.4)
    room.save_and_load("dialogue")  # (mid dialogue)
    room.choose(1)  # hard
    assert room.flag("ep04.hard_mode") and not room.flag("ep04.easy_mode")
    # (The shipped player has no Health in this room, so the old harness' player hit points have no counterpart.)
    hard_a = _E4 + "sentry_hard_a"
    full = room.hp(hard_a)
    room.damage(hard_a, 4.0)
    assert room.hp(hard_a) == full - 4.0
    assert room.hp(_E4 + "sentry_hard_b") == full

    room.save_and_load("combat")
    assert room.hp(hard_a) == full - 4.0
    assert room.hp(_E4 + "sentry_hard_b") == full

    room.damage(hard_a, full - 4.0)
    assert not room.flag("ep04.all_enemies_dead")  # (one sentry left)
    room.damage(_E4 + "sentry_hard_b", full)
    assert room.flag("ep04.all_enemies_dead") and room.flag("ep04.exit_unlocked")

    def undo_the_kills() -> None:
        room.set_flag("ep04.all_enemies_dead", False)
        room.set_flag("ep04.exit_unlocked", False)

    room.save_change_load("after_kills", undo_the_kills)
    assert room.flag("ep04.all_enemies_dead") and room.flag("ep04.exit_unlocked")

    room.interact(_E4 + "reward_cache")
    room.tick(0.3)
    assert room.quest()["status"] == "completed"


# --- Episode 05: the clock and the quest stage after a restore at midday -------------------------------------------

_E5 = "episode_05_ep05_"


def test_episode_05_clock_and_stage_survive_a_restore_at_midday(room_of: Any) -> None:
    room = room_of(_EP05)
    clock = room.window.day_night
    clock.set_hour(5.0)
    room.emit("ep05_entered")
    room.tick(0.4)
    room.choose(0)  # the side objective
    room.interact(_E5 + "notice_board")
    clock.set_hour(8.0)
    room.settle()
    room.interact(_E5 + "vendor")
    assert room.flag("ep05.side_done") and room.flag("ep05.vendor.spoken")
    assert room.quest()["current_stage"] == "step2"

    def night_falls_and_the_story_moves_on() -> None:
        room.window.day_night.set_hour(21.0)
        room.settle()
        room.interact(_E5 + "mentor")
        assert room.quest()["current_stage"] != "step2"

    room.save_change_load("midday", night_falls_and_the_story_moves_on)
    assert room.window.day_night.hour == 8.0
    assert room.flag("ep05.side_done") and room.flag("ep05.vendor.spoken")
    assert room.quest()["current_stage"] == "step2"

    room.window.day_night.set_hour(21.0)
    room.settle()
    room.interact(_E5 + "mentor")
    room.interact(_E5 + "reward_bonus_cache")
    room.interact(_E5 + "exit_door")
    room.tick(0.3)
    assert room.quest()["status"] == "completed"
