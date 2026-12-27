"""F5 while the lines after a DialogueRunner answer show, then load: the lines are still there."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
import engine.ui_overlays.dialogue_box as dialogue_box_module
from engine.behaviours.dialogue_runner import DialogueRunnerBehaviour
from engine.input import InputManager
from engine.ui_overlays.dialogue_box import DialogueBox

SCRIPT = {
    "start": {"text": "Choose.", "choices": [{"text": "Go", "next": "one"}]},
    "one": {"speaker": "Mentor", "text": "First line.", "next": "two"},
    "two": {"speaker": "Mentor", "text": "Second line.", "next": "three"},
    "three": {"speaker": "Mentor", "text": "Third line."},
}


class _TextStub:
    def __init__(self, **kwargs: Any) -> None:
        self.text = str(kwargs.get("text", ""))
        self.x = self.y = self.width = 0
        self.content_height = 0.0

    def draw(self) -> None:
        return


def _runner(monkeypatch: pytest.MonkeyPatch, script: dict[str, Any] | None = None) -> tuple[DialogueRunnerBehaviour, DialogueBox]:
    monkeypatch.setattr(dialogue_box_module.optional_arcade.arcade, "Text", _TextStub)
    box = DialogueBox(SimpleNamespace(width=1280, height=720))
    ui = SimpleNamespace(dialogue_box=box, close_dialogue=lambda owner=None: box.clear(owner=owner))
    manager = InputManager()
    manager.bind("interact", optional_arcade.arcade.key.E)
    window = SimpleNamespace(ui_controller=ui, input=manager, width=1280, height=720,
                             emit_signal=lambda *a, **k: None)
    runner = DialogueRunnerBehaviour(SimpleNamespace(mesh_name="mentor"), window, script=script or SCRIPT, show_box=True,
                                     auto_advance=False)
    return runner, box


@pytest.mark.fast
def test_lines_after_an_answer_survive_a_save_and_load(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, box = _runner(monkeypatch)
    runner.start()
    runner.late_update(0.0)
    assert runner.choose(0)  # (the answer: three lines follow, as an auto-advancing mentor goes through them)
    runner._go_to_node("two")
    runner._go_to_node("three")
    runner.late_update(0.0)
    assert box.is_active() and box.get_current_entry()["text"] == "First line."
    state = runner.saveable_state()

    fresh, fresh_box = _runner(monkeypatch)
    fresh.restore_state(state)
    fresh.late_update(0.0)
    assert fresh_box.get_current_entry()["text"] == "First line."
    assert [e["text"] for e in fresh_box.unread_entries(owner=fresh_box.owner or "")] == [
        "First line.", "Second line.", "Third line."]  # (and the two after it are queued behind it)


@pytest.mark.fast
def test_an_older_save_without_the_lines_loads_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, _box = _runner(monkeypatch)
    runner.start()
    runner.late_update(0.0)
    older = runner.saveable_state()
    older["state"].pop("unread", None)  # (what an older game wrote)

    fresh, fresh_box = _runner(monkeypatch)
    fresh.restore_state(older)
    fresh.late_update(0.0)
    assert fresh_box.get_current_entry()["text"] == "Choose."


def _three_unread(monkeypatch: pytest.MonkeyPatch) -> tuple[DialogueRunnerBehaviour, DialogueBox]:
    runner, box = _runner(monkeypatch)
    runner.start()
    runner.late_update(0.0)
    assert runner.choose(0)
    runner._go_to_node("two")
    runner._go_to_node("three")
    runner.late_update(0.0)
    return runner, box


def _press_e(runner: DialogueRunnerBehaviour) -> None:
    manager = runner.window.input
    manager.press(optional_arcade.arcade.key.E)
    runner.late_update(0.0)
    manager.release(optional_arcade.arcade.key.E)
    manager.update(0.0)


@pytest.mark.fast
def test_the_answer_is_not_applied_twice_after_a_load(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, _box = _three_unread(monkeypatch)
    fresh, box = _runner(monkeypatch)
    fresh.restore_state(runner.saveable_state())
    fresh.late_update(0.0)
    assert fresh._choice_history == runner._choice_history and len(fresh._choice_history) == 1
    for _ in range(6):
        _press_e(fresh)
    assert not box.is_active()
    assert len(fresh._choice_history) == 1 and fresh.current_node == "three"  # (read on, never answered again)


@pytest.mark.fast
def test_saving_twice_in_a_row_gives_the_same_state_and_loading_it_saves_it_again(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, _box = _three_unread(monkeypatch)
    first = runner.saveable_state()
    assert runner.saveable_state() == first
    fresh, _fresh_box = _runner(monkeypatch)
    fresh.restore_state(first)
    assert fresh.saveable_state() == first  # (before it shows anything)
    fresh.late_update(0.0)
    assert fresh.saveable_state() == first  # (and with the lines on screen)


@pytest.mark.fast
def test_lines_that_were_read_do_not_come_back(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, box = _three_unread(monkeypatch)
    for _ in range(6):
        _press_e(runner)
    assert not box.is_active()
    state = runner.saveable_state()
    assert "unread" not in state["state"]
    fresh, fresh_box = _runner(monkeypatch)
    fresh.restore_state(state)
    fresh.late_update(0.0)
    assert not fresh_box.is_active()


@pytest.mark.fast
def test_one_read_halfway_comes_back_with_only_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, box = _three_unread(monkeypatch)
    for _ in range(3):  # (the first line is read: a first press may only settle the box's own held key)
        _press_e(runner)
        if box.get_current_entry()["text"] == "Second line.":
            break
    assert box.get_current_entry()["text"] == "Second line."
    fresh, fresh_box = _runner(monkeypatch)
    fresh.restore_state(runner.saveable_state())
    fresh.late_update(0.0)
    assert [e["text"] for e in fresh_box.unread_entries(owner=fresh_box.owner or "")] == ["Second line.", "Third line."]


@pytest.mark.fast
def test_a_load_while_the_box_shows_another_speaker_waits_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The room it is loaded into may be showing something else: the lines wait their turn, and are not lost."""
    runner, _box = _three_unread(monkeypatch)
    state = runner.saveable_state()
    fresh, box = _runner(monkeypatch)
    assert box.play([{"text": "Hey, you two!"}], owner="somebody else")
    fresh.restore_state(state)
    fresh.late_update(0.0)
    assert box.get_current_entry()["text"] == "Hey, you two!"  # (not cut off)
    box.clear(owner="somebody else")
    fresh.late_update(0.0)
    assert box.get_current_entry()["text"] == "First line."


def _saved_question(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    runner, box = _runner(monkeypatch)
    runner.start()
    runner.late_update(0.0)
    assert box.has_choices()  # (the question is on screen)
    return runner.saveable_state()


def _questions() -> list[dict[str, Any]]:
    """What a game update does to the question's answers: changed, reordered, removed, added."""
    one = {"speaker": "Mentor", "text": "Taken.", "next": "two"}
    return [
        {"start": {"text": "Choose.", "choices": [{"text": "Pay", "next": "one"}]}, "one": one, "two": SCRIPT["two"]},
        {"start": {"text": "Choose.", "choices": [{"text": "Stay", "next": "two"}, {"text": "Go", "next": "one"}]},
         "one": one, "two": SCRIPT["two"]},
        {"start": {"text": "Choose.", "choices": [{"text": "Fight", "next": "two"}, {"text": "Go", "next": "one"},
                                                   {"text": "Pay", "next": "one"}]}, "one": one, "two": SCRIPT["two"]},
        {"start": {"text": "Now none.", "next": "two"}, "one": one, "two": SCRIPT["two"]},
    ]


@pytest.mark.fast
@pytest.mark.parametrize("script", _questions())
def test_a_saved_question_comes_from_the_game_as_it_is_now(monkeypatch: pytest.MonkeyPatch, script: dict[str, Any]) -> None:
    state = _saved_question(monkeypatch)
    fresh, box = _runner(monkeypatch, script)
    fresh.restore_state(state)
    fresh.late_update(0.0)
    entry = box.get_current_entry()
    assert entry is not None
    assert [c["text"] for c in entry.get("choices", [])] == [c["text"] for c in script["start"].get("choices", [])]
    for _ in range(4):  # (whatever is shown can be answered or read on: never stuck, never wrong)
        if box.has_choices():
            picked = box.get_current_entry()["choices"][0]["text"]
            assert fresh.choose(0)
            assert fresh.current_node == next(c for c in script["start"]["choices"] if c["text"] == picked)["next"]
            return
        _press_e(fresh)
    assert not box.has_choices()


@pytest.mark.fast
@pytest.mark.parametrize("bad_id", [None, "x", [1], {"a": 1}, 0.5, 99, -1])
def test_a_damaged_answer_number_in_a_save_changes_nothing(monkeypatch: pytest.MonkeyPatch, bad_id: Any) -> None:
    state = _saved_question(monkeypatch)
    state["state"]["unread"][0]["choices"] = [{"id": bad_id, "text": "Go"}]
    fresh, box = _runner(monkeypatch)
    fresh.restore_state(state)
    fresh.late_update(0.0)
    assert [c["text"] for c in box.get_current_entry()["choices"]] == ["Go"] and fresh.choose(0)
    assert fresh.current_node == "one"


@pytest.mark.fast
@pytest.mark.parametrize("junk", [None, "x", 5, 0.5, True, {}, {"text": "x"}, [], [None], [1, "a", [], {"text": 5}],
                                  [{"text": "x", "choices": "no"}], [{"text": "x", "choices": [None, 3, {"id": {}}]}],
                                  [{"text": ["x"]}], [{"text": "ok", "speaker": []}]])
def test_a_damaged_unread_never_ends_the_game(monkeypatch: pytest.MonkeyPatch, junk: Any) -> None:
    state = _saved_question(monkeypatch)
    state["state"]["unread"] = junk
    fresh, box = _runner(monkeypatch)
    fresh.restore_state(state)
    for _ in range(6):
        fresh.late_update(0.0)
        if box.is_active():
            _press_e(fresh)
