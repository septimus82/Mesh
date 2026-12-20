"""T3c defect D1: the generic settings editor (``set_behaviour_param``: MCP, ``mesh author``, Studio's behaviour
settings form) refuses a campfire setting the game can't use, with ``set_campfire``'s message, instead of saving a fire
the game then switches off."""

from __future__ import annotations

from typing import Callable

import pytest

from engine import project_ops as ops

pytestmark = pytest.mark.fast


def _scene() -> dict:
    return ops.set_campfire({"entities": [{"id": "f1", "name": "Campfire", "x": 320, "y": 96}]}, "f1")


def _refusal(op: Callable[..., object], *args: object, **kwargs: object) -> str:
    with pytest.raises(ops.OpError) as caught:
        op(*args, **kwargs)
    return str(caught.value)


@pytest.mark.parametrize(("param", "value"), [("size", 5), ("size", 0.1), ("light", 3.5), ("light", -1),
                                              ("light_radius", 4), ("light_radius", 1000)])
def test_an_out_of_range_campfire_setting_is_refused_with_set_campfires_message(param: str, value: float) -> None:
    got = _refusal(ops.set_behaviour_param, _scene(), "f1", "Campfire", param, value)
    assert got == _refusal(ops.set_campfire, _scene(), "f1", **{param: value})
    assert got.startswith(f"A campfire's {param} is a number from ")


@pytest.mark.parametrize(("param", "value"), [("size", 1.5), ("size", 0.5), ("light", 0), ("light", 3),
                                              ("light_radius", 32), ("light_radius", 640), ("smoke", False)])
def test_a_campfire_setting_the_game_can_use_is_saved_as_before(param: str, value: object) -> None:
    scene = ops.set_behaviour_param(_scene(), "f1", "Campfire", param, value)
    assert scene["entities"][0]["behaviour_config"]["Campfire"][param] == value
    assert "error" not in (ops.campfire_of(scene["entities"][0]) or {})


def test_a_key_the_game_ignores_does_not_block_editing_the_fire() -> None:
    scene = _scene()
    scene["entities"][0]["behaviour_config"]["Campfire"]["note"] = "hand-written"  # the game reads only its settings
    edited = ops.set_behaviour_param(scene, "f1", "Campfire", "size", 1.25)
    assert edited["entities"][0]["behaviour_config"]["Campfire"]["size"] == 1.25
