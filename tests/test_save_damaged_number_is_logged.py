"""A damaged number in a save (gold, say) is left out, and the log says which."""

from __future__ import annotations

import logging

import pytest

from engine.persistence_io import without_broken_numbers

pytestmark = [pytest.mark.fast]


def test_a_left_out_number_is_named_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    data = {"counters": {"gold": float("nan"), "wood": 3}, "list": [1, float("inf"), 2], "fine": True}
    with caplog.at_level(logging.WARNING, logger="engine.persistence_io"):
        cleaned = without_broken_numbers(data)
    assert cleaned == {"counters": {"wood": 3}, "list": [1, 2], "fine": True}
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "$/counters/gold" in message and "$/list[1]" in message


def test_a_good_save_says_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="engine.persistence_io"):
        assert without_broken_numbers({"a": [1, 2.5, {"b": True}]}) == {"a": [1, 2.5, {"b": True}]}
    assert not caplog.records
