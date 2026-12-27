"""G1-4: an AI proposal could not be shown when a room had a river whose ``points`` is no list, or a scatter entry that
is no list (a TypeError in the summary). What is no list counts as empty there."""

from __future__ import annotations

from typing import Any

import pytest

from engine import authoring

pytestmark = pytest.mark.fast


def _view(hd2d: dict[str, Any], *, entities: int = 0) -> dict[str, Any]:
    room = {"settings": {"hd2d": hd2d}, "entities": [{"id": f"o{i}", "name": f"O{i}"} for i in range(entities)]}
    return {"world": {"scenes": {"yard": {"label": "Yard"}}}, "rooms": {"yard": room}}


@pytest.mark.parametrize("points", [5, "abc", {"x": 1}, None, 1.5])
def test_a_river_whose_points_is_no_list_is_shown_with_no_points(points: Any) -> None:
    after = _view({"rivers": [{"id": "r1", "points": points, "flow": 1.0}]})
    assert authoring.summarize(_view({}), after) == ["Yard: adds river 'r1' (0 points, flowing 1 m/s)"]


@pytest.mark.parametrize("entry", [5, "rock", {"a": 1}, None])
def test_a_scatter_entry_that_is_no_list_is_left_out_of_the_words(entry: Any) -> None:
    before = _view({"scatter": {"rock": [[1.0, 2.0, 0.0]], "bush": entry}})
    after = _view({"scatter": {"rock": [[1.0, 2.0, 0.0], [3.0, 4.0, 0.0]], "bush": entry}})
    lines = authoring.summarize(before, after)
    assert any("scatter +1" in line for line in lines), lines


@pytest.mark.parametrize("row", [[[1.0], 2.0], [{"a": 1}, 2.0], [1.0, [2.0]]])
def test_a_scatter_row_holding_a_list_or_an_object_is_still_counted(row: Any) -> None:
    after = _view({"scatter": {"rock": [[1.0, 2.0, 0.0], row]}})
    lines = authoring.summarize(_view({"scatter": {"rock": [[1.0, 2.0, 0.0]]}}), after)
    assert any("scatter +1" in line for line in lines), lines


@pytest.mark.parametrize("river", [{"flow": "fast"}, {"flow": None}, {"falls": 5}, {"falls": [{"from": 0, "foam": "lots"}]},
                                   {"falls": "x"}])
def test_a_river_with_nonsense_flow_or_falls_is_shown(river: dict[str, Any]) -> None:
    mended = {"id": "r1", "points": [[0, 0], [1, 1]], **river}
    lines = authoring.summarize(_view({}), _view({"rivers": [mended]}))
    assert len(lines) == 1 and lines[0].startswith("Yard: adds river 'r1'"), lines
    changed = authoring.summarize(_view({"rivers": [{"id": "r1", "points": [[0, 0], [1, 1]]}]}), _view({"rivers": [mended]}))
    assert changed and changed[0].startswith("Yard: changes river 'r1'"), changed
