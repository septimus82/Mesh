"""A long line with answers: its answers come with its last page, and the interact key turns the pages."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
import engine.ui_overlays.dialogue_box as dialogue_box_module
from engine.behaviours.dialogue_runner import DialogueRunnerBehaviour
from engine.input import InputManager
from engine.ui_overlays.dialogue_box import DialogueBox

LONG = "segment " * 120
ANSWERS = [{"id": "a", "text": "Yes"}, {"id": "b", "text": "No"}, {"id": "c", "text": "Maybe"}, {"id": "d", "text": "Later"}]


class _TextStub:
    def __init__(self, **kwargs: Any) -> None:
        self.text = str(kwargs.get("text", ""))
        self.x = self.y = self.width = 0
        self.content_height = 0.0

    def draw(self) -> None:
        return


def _box(monkeypatch: pytest.MonkeyPatch, *, width: float = 640.0, height: float = 360.0) -> DialogueBox:
    monkeypatch.setattr(dialogue_box_module.optional_arcade.arcade, "Text", _TextStub)
    return DialogueBox(SimpleNamespace(width=width, height=height))


def _pages(box: DialogueBox) -> int:
    return box._current_layout().body_page_count


@pytest.mark.fast
def test_answers_wait_for_the_last_page(monkeypatch: pytest.MonkeyPatch) -> None:
    box = _box(monkeypatch)
    box.play([{"speaker": "A", "text": LONG, "choices": ANSWERS}], owner="npc")
    assert _pages(box) > 1
    while box._body_page + 1 < _pages(box):
        assert box.has_choices() is False
        assert box.submit_choice(owner="npc") is None
        assert box.advance(owner="npc") is True  # (E turns the page)
    assert box.has_choices() is True
    assert box.advance(owner="npc") is False  # (the answers are there: E chooses)
    picked = box.submit_choice(owner="npc")
    assert picked is not None and picked["id"] == "a"


@pytest.mark.fast
def test_a_line_that_fits_one_page_shows_its_answers_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    box = _box(monkeypatch, width=1280.0, height=720.0)
    box.play([{"speaker": "A", "text": "Short.", "choices": ANSWERS}], owner="npc")
    assert _pages(box) == 1
    assert box.has_choices() is True
    assert box.advance(owner="npc") is False


@pytest.mark.fast
def test_dialogue_runner_interact_turns_pages_then_chooses(monkeypatch: pytest.MonkeyPatch) -> None:
    box = _box(monkeypatch)
    manager = InputManager()
    manager.bind("interact", optional_arcade.arcade.key.E)
    ui = SimpleNamespace(dialogue_box=box, close_dialogue=lambda owner=None: box.clear(owner=owner))
    window = SimpleNamespace(ui_controller=ui, input=manager, width=640, height=360, emit_signal=lambda *a, **k: None)
    runner = DialogueRunnerBehaviour(
        SimpleNamespace(mesh_name="npc"), window,
        script={"start": {"text": LONG, "choices": [{"text": c["text"], "next": "end"} for c in ANSWERS]},
                "end": {"text": "Bye."}},
        show_box=True,
    )
    runner.start()
    runner.late_update(0.0)  # (shows the line)
    assert box.is_active() and not box.has_choices()
    node_before = runner.current_node
    presses = 0
    while not box.has_choices() and presses < 50:
        manager.press(optional_arcade.arcade.key.E)
        runner.late_update(0.0)
        manager.release(optional_arcade.arcade.key.E)
        manager.update(0.0)
        presses += 1
    assert box.has_choices() and presses > 0
    assert runner.current_node == node_before  # (turning pages never leaves the node)
