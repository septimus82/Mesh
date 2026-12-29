"""An answer asked for by its words (``debug_play_action`` ``choose``): the one that can be chosen when only one of
several with the same words can; refused as ambiguous, with their numbers, when more than one can."""

from __future__ import annotations

import pytest

from tests.test_runtime_play import E, _presses, _Studio, _until_done, studio  # noqa: F401

pytestmark = pytest.mark.integration  # (the fake Studio's live bridge, like tests/test_runtime_play.py)


@pytest.mark.parametrize(("choices", "index"), [
    ([{"text": "Yes"}, {"text": "Yes", "disabled": True}], 0),
    ([{"text": "Yes", "disabled": True}, {"text": "Yes"}], 1),
    ([{"text": "No"}, {"text": "Yes", "disabled": True}, {"text": "Yes"}, {"text": "Later"}], 2),
])
def test_the_words_of_several_choices_pick_the_one_that_can_be_made(studio: _Studio, choices: list, index: int) -> None:  # noqa: F811
    box = studio.window.box
    box.open, box.choices = True, [dict(c) for c in choices]
    result = _until_done(studio, studio.ai.debug_act({"action": "choose", "choice": "Yes"}))
    assert result["status"] == "done" and result["action"] == {"action": "choose", "choice": index, "text": "Yes"}
    assert box.chosen == ["Yes"] and _presses(studio)[-1] == E


def test_the_same_words_twice_that_can_both_be_made_are_refused_with_their_numbers(studio: _Studio) -> None:  # noqa: F811
    box = studio.window.box
    box.open, box.choices = True, [{"text": "Yes"}, {"text": "No"}, {"text": "Yes"}]
    refused = studio.ai.debug_act({"action": "choose", "choice": "Yes"})
    assert refused["ok"] is False and refused["reason"] == "choice_ambiguous" and "0, 2" in refused["message"]
    studio.frame(5)
    assert studio.window.log == [] and studio.ai.play.running is None and box.chosen == []  # (nothing pressed)
    assert _until_done(studio, studio.ai.debug_act({"action": "choose", "choice": 2}))["action"]["choice"] == 2  # (by number)


def test_the_same_words_twice_that_can_neither_be_made_are_not_available(studio: _Studio) -> None:  # noqa: F811
    box = studio.window.box
    box.open, box.choices = True, [{"text": "Yes", "disabled": True}, {"text": "Yes", "disabled": True}, {"text": "No"}]
    refused = studio.ai.debug_act({"action": "choose", "choice": "Yes"})
    assert refused["ok"] is False and refused["reason"] == "choice_not_available"
