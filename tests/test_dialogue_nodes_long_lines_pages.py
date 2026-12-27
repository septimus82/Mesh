"""A conversation made of nodes (Studio's): a line too long for the box is read to its end with E before the next node
or its answers, with a real box."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.ui_overlays.dialogue_box as dialogue_box_module
from engine.behaviours.dialogue import Dialogue
from engine.ui_overlays.dialogue_box import DialogueBox
from tests.test_dialogue_interaction import DummyEntity, DummyWindow

LONG = "segment " * 120


class _TextStub:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.text = str(kwargs.get("text", ""))
        self.x = self.y = self.width = 0
        self.content_height = 0.0

    def draw(self) -> None:
        return


def _talk(monkeypatch: pytest.MonkeyPatch, nodes: dict[str, Any]) -> tuple[Dialogue, DialogueBox, DummyEntity]:
    monkeypatch.setattr(dialogue_box_module.optional_arcade.arcade, "Text", _TextStub)
    window = DummyWindow()
    box = DialogueBox(SimpleNamespace(width=640.0, height=360.0))
    window.dialogue_box = box
    npc = Dialogue(DummyEntity("Elder", []), window, dialogue={"start": "a", "nodes": nodes})
    player = DummyEntity("Player", [])
    npc.on_interact(window, player)
    return npc, box, player


def _pages(box: DialogueBox) -> int:
    return box._current_layout().body_page_count


@pytest.mark.fast
def test_a_long_line_with_answers_is_read_page_by_page_then_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    nodes = {"a": {"text": LONG, "choices": [{"id": "x", "text": "Yes", "next": "b"}, {"id": "y", "text": "No", "next": "b"}]},
             "b": {"text": "Thanks."}}
    npc, box, player = _talk(monkeypatch, nodes)
    labels: list[str] = []
    for name in dir(dialogue_box_module.optional_arcade.arcade):
        if name.startswith("draw_"):  # (nothing is really drawn: no window here)
            monkeypatch.setattr(dialogue_box_module.optional_arcade.arcade, name, lambda *a, **k: None)
    real_label = dialogue_box_module.format_choice_label
    monkeypatch.setattr(dialogue_box_module, "format_choice_label", lambda *a, **k: labels.append(a[0]) or real_label(*a, **k))
    assert _pages(box) > 1
    while box._body_page + 1 < _pages(box):
        assert box.answers_pending() and not box.has_choices()  # (no answer is drawn or chosen before the last page)
        box.draw()
        assert labels == []  # (drawn: none of the answers)
        npc.on_interact(npc.window, player)
        assert box.is_active() and npc._current_node_id == "a"  # (not finished, not on to another node)
    assert box.has_choices() and box.get_current_entry()["text"].strip() == LONG.strip()
    box.draw()
    assert labels == ["Yes", "No"]  # (and with the last page, both are drawn)


@pytest.mark.fast
def test_a_long_line_without_answers_is_read_to_its_end_before_the_next_node(monkeypatch: pytest.MonkeyPatch) -> None:
    nodes = {"a": {"text": LONG, "next": "b"}, "b": {"text": "Next."}}
    npc, box, player = _talk(monkeypatch, nodes)
    pages = _pages(box)
    assert pages > 1
    for _ in range(pages - 1):
        assert npc._current_node_id == "a"
        npc.on_interact(npc.window, player)
    assert npc._current_node_id == "a" and box._body_page == pages - 1  # (the last page of it is up)
    npc.on_interact(npc.window, player)
    assert npc._current_node_id == "b" and box.get_current_entry()["text"] == "Next."
