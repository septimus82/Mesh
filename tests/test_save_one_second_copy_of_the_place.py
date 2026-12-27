"""save_1.json holds the player's place twice (``player``, and ``player_x``/``player_y``): when one copy is no number,
the other, if it is good, is the place."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.savegame import load_savegame

pytestmark = [pytest.mark.fast]


def _load(tmp_path: Path, **over: Any) -> Any:
    payload: dict[str, Any] = {"version": 1, "scene_path": "scenes/a.json", "flags": {},
                               "player": {"x": 150.0, "y": 120.0}, "player_x": 150.0, "player_y": 120.0, **over}
    path = tmp_path / "save_1.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return load_savegame(path)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_the_good_second_copy_is_used_when_the_first_is_no_number(tmp_path: Path, bad: float) -> None:
    save = _load(tmp_path, player={"x": bad, "y": 120.0})
    assert save is not None and (save.player_x, save.player_y) == (150.0, 120.0)


def test_both_copies_good_the_first_counts(tmp_path: Path) -> None:
    save = _load(tmp_path, player_x=1.0, player_y=2.0)
    assert save is not None and (save.player_x, save.player_y) == (150.0, 120.0)


def test_only_a_damaged_first_copy_still_loads(tmp_path: Path) -> None:
    save = _load(tmp_path, player={"x": float("nan"), "y": 120.0}, player_x="abc")
    assert save is not None  # (no place at all: the room's own start, as before)
