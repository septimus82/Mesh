"""A damaged number in a save (gold, say) is left out, and the log says which."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest

from engine import persistence_io
from engine.persistence_io import without_broken_numbers

pytestmark = [pytest.mark.fast]


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@pytest.fixture()
def said() -> Iterator[list[str]]:
    """What the module's own logger says (whatever the process's logging setup does with it)."""
    handler = _Records()
    persistence_io.logger.addHandler(handler)
    try:
        yield handler.messages
    finally:
        persistence_io.logger.removeHandler(handler)


def test_a_left_out_number_is_named_in_the_log(said: list[str]) -> None:
    data = {"counters": {"gold": float("nan"), "wood": 3}, "list": [1, float("inf"), 2], "fine": True}
    assert without_broken_numbers(data) == {"counters": {"wood": 3}, "list": [1, 2], "fine": True}
    assert len(said) == 1
    assert "$/counters/gold" in said[0] and "$/list[1]" in said[0]


def test_a_good_save_says_nothing(said: list[str]) -> None:
    assert without_broken_numbers({"a": [1, 2.5, {"b": True}]}) == {"a": [1, 2.5, {"b": True}]}
    assert said == []
