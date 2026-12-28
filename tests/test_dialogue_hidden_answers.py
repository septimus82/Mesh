"""E47: a conversation's choice with ``"when_unmet": "hide"`` is not listed while its conditions aren't met (flags, items,
counters, once); without the key it is greyed as before. A line whose choices are all hidden behaves as a line without
choices. The validator refuses any other value; Studio's tester follows the setting; the debugger still explains it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.behaviours.dialogue import Dialogue, choice_when_unmet_errors
from tests.test_dialogue_interaction import DummyEntity, DummyWindow

pytestmark = [pytest.mark.fast]

HIDDEN = {"id": "secret", "text": "Tell me the secret", "require_flags": ["trusted"], "when_unmet": "hide", "end": True}
GREY = {"id": "grey", "text": "Ask about the key", "require_flags": ["trusted"], "end": True}
OPEN = {"id": "bye", "text": "Goodbye", "end": True}


class _Window(DummyWindow):
    def __init__(self) -> None:
        super().__init__()
        self.game_state = SimpleNamespace(values={}, flags={})
        self.counters: dict[str, float] = {}

    def get_counter(self, name: str, default: float = 0.0) -> float:
        return self.counters.get(name, default)


def _talk(choices: list[dict[str, Any]], *, flags: tuple[str, ...] = (), node: dict[str, Any] | None = None,
          once: bool = False) -> tuple[Dialogue, _Window]:
    window = _Window()
    window.game_state.flags.update({f: True for f in flags})
    entity = DummyEntity("Smith", [])
    entity.mesh_entity_data = {"dialogue": {"start": "root", "once": once, "nodes": {
        "root": {"text": "Well?", "choices": choices, **(node or {})}, "after": {"text": "After."}}}}
    dialogue = Dialogue(entity, window)
    assert dialogue._start_dialogue(trigger="interact")
    return dialogue, window


def _listed(window: _Window) -> dict[str, bool]:
    return {c["id"]: c["disabled"] for c in (window.dialogue_box.get_current_entry().get("choices") or [])}


def test_a_hidden_choice_is_not_listed_until_its_flag_is_set_and_a_grey_one_is() -> None:
    _dialogue, window = _talk([HIDDEN, GREY, OPEN])
    assert _listed(window) == {"grey": True, "bye": False}
    _dialogue, window = _talk([HIDDEN, GREY, OPEN], flags=("trusted",))
    assert _listed(window) == {"secret": False, "grey": False, "bye": False}


def test_items_counters_and_once_hide_too() -> None:
    items = {"id": "i", "text": "x", "require_items": ["rope"], "when_unmet": "hide", "end": True}
    gold = {"id": "g", "text": "y", "require_counters": {"gold": 5}, "when_unmet": "hide", "end": True}
    once = {"id": "o", "text": "z", "once": True, "when_unmet": "hide", "set_flags": {"x": True}, "end": True}
    dialogue, window = _talk([items, gold, once, OPEN])
    assert _listed(window) == {"o": False, "bye": False}  # (item and fee unmet: gone; once not yet used)
    dialogue2, window2 = _talk([items, gold, once, OPEN])
    window2.counters["gold"] = 5
    dialogue2._choice_history.add(dialogue2._graph_nodes["root"]["choices"][2]["once_key"])  # (used up earlier)
    assert dialogue2._start_dialogue(trigger="interact")
    assert _listed(window2) == {"g": False, "bye": False}


def test_all_hidden_behaves_as_a_line_without_choices_following_next_or_ending() -> None:
    dialogue, window = _talk([HIDDEN], node={"next": "after"})
    assert "choices" not in window.dialogue_box.get_current_entry()
    assert dialogue._advance_graph_dialogue() is True
    assert window.dialogue_box.get_current_entry()["text"] == "After."
    dialogue, window = _talk([HIDDEN])
    assert dialogue._advance_graph_dialogue() is False and not window.dialogue_box.is_active()


def test_only_hide_and_grey_are_accepted_by_the_validator() -> None:
    nodes = {"root": {"text": "Hi", "choices": [{"text": "a", "when_unmet": "hide"}, {"text": "b", "when_unmet": "grey"},
                                                {"text": "c"}, {"text": "d", "when_unmet": "gone"},
                                                {"text": "e", "when_unmet": True}]}}
    errors = choice_when_unmet_errors({"nodes": nodes})
    assert len(errors) == 2 and "choice 'd'" in errors[0] and "choice 'e'" in errors[1] and "when_unmet" in errors[0]


def _scene(choice: dict[str, Any]) -> dict[str, Any]:
    entity = {"id": "n", "name": "N", "x": 0, "y": 0, "sprite": "assets/placeholder.png", "behaviours": ["Dialogue"],
              "behaviour_config": {"Dialogue": {"dialogue": {"start": "root", "nodes": {
                  "root": {"text": "Hi", "choices": [choice]}}}}}}
    return {"name": "r", "entities": [entity]}


def test_the_scene_validator_reports_a_bad_value_as_an_error() -> None:
    from engine.scene_loader import SceneLoader

    report = SceneLoader().validate_scene(_scene({"text": "a", "when_unmet": "gone"}))
    assert any("when_unmet" in e for e in report.errors), report.errors
    for fine in ("hide", "grey"):
        assert not any("when_unmet" in e for e in SceneLoader().validate_scene(_scene({"text": "a", "when_unmet": fine})).errors)


def test_the_set_choice_room_edit_sets_and_clears_the_key() -> None:
    scene = _scene({"text": "a"})
    hidden = ops.set_choice(scene, "n", "root", 0, hide_when_unmet=True)
    assert hidden["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]["when_unmet"] == "hide"
    shown = ops.set_choice(hidden, "n", "root", 0, hide_when_unmet=False)
    assert "when_unmet" not in shown["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]


def test_studios_conversation_tester_leaves_out_a_hidden_choice_while_unmet() -> None:
    from engine import studio_inspector as si

    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_preview_listed"))
    tester = SimpleNamespace(_preview_items_missing=lambda choice, state: cls._preview_items_missing(tester, choice, state),
                             _preview_counters_missing=cls._preview_counters_missing, _preview_items=cls._preview_items)
    state: dict[str, Any] = {"flags": set(), "items": {}, "counters": {}}
    choices = [HIDDEN, GREY, OPEN, {"id": "fee", "text": "Pay", "require_counters": {"gold": 5}, "when_unmet": "hide"}]
    listed = cls._preview_listed(tester, choices, state)
    assert [(c["id"], bool(missing)) for c, missing, _blocked in listed] == [("grey", True), ("bye", False)]
    state["flags"].add("trusted")
    state["counters"]["gold"] = 5
    assert [c["id"] for c, _m, _b in cls._preview_listed(tester, choices, state)] == ["secret", "grey", "bye", "fee"]
    assert cls._preview_listed(tester, [HIDDEN], {"flags": set(), "items": {}, "counters": {}}) == []  # (Next/End then)
