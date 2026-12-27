"""F5 while the lines after a DialogueRunner answer show, then load: the lines are still there."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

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


def _runner(monkeypatch: pytest.MonkeyPatch) -> tuple[DialogueRunnerBehaviour, DialogueBox]:
    monkeypatch.setattr(dialogue_box_module.optional_arcade.arcade, "Text", _TextStub)
    box = DialogueBox(SimpleNamespace(width=1280, height=720))
    ui = SimpleNamespace(dialogue_box=box, close_dialogue=lambda owner=None: box.clear(owner=owner))
    window = SimpleNamespace(ui_controller=ui, input=InputManager(), width=1280, height=720,
                             emit_signal=lambda *a, **k: None)
    runner = DialogueRunnerBehaviour(SimpleNamespace(mesh_name="mentor"), window, script=SCRIPT, show_box=True,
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
