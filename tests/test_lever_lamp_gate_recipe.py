"""The recipe the guide gives for what a lever drives (docs/developer_guide.md, ToggleSceneLights; docs/capabilities.md,
Puzzles), played exactly as written, in a 2D room and in an HD-2D room: a lever (ToggleSwitch) with TWO "Set a flag" steps
(`state` "True" sets the flag, "False" clears it), a lamp that has `require_flags` on that flag (a `LightSource` in 2D; a
`Campfire` with `flame` and `smoke` off in HD-2D, where a LightSource gives no light), and a gate that opens with
`forbid_flags`. Pull, leave, return, save, load: all three agree every time.

Real hidden windows, the production SaveManager. GL-gated: set MESH_GL_SMOKE=1.
"""
from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.prefabs import get_prefab_manager
from tests._b01_arena import PIC, Arena, close_window, hero, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function")]

REPO = Path(__file__).resolve().parents[1]
FLAG = "lever_on"


def piece(eid: str, x: float, *behaviours: str, config: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    return {"id": eid, "name": eid, "x": x, "y": 50, "sprite": PIC, "layer": "entities", "behaviours": list(behaviours),
            "behaviour_config": config or {}, **fields}


def setter(eid: str, state: str, **settings: Any) -> dict[str, Any]:
    """One "Set a flag" step on the lever's event: it matches the lever's `state` (capital letters)."""
    return piece(eid, 400, "SetGameStateOnEvent", config={"SetGameStateOnEvent": {
        "event_type": "switch_toggled", "payload_field": "state", "payload_value": state, **settings}})


def lamp(hd2d: bool) -> dict[str, Any]:
    if hd2d:
        return piece("lamp", 200, "Campfire", require_flags=[FLAG],
                     config={"Campfire": {"flame": False, "smoke": False}})
    return piece("lamp", 200, "LightSource", require_flags=[FLAG], config={"LightSource": {"radius": 120}})


def room(hd2d: bool) -> list[dict[str, Any]]:
    return [piece("lever", 100, "ToggleSwitch", config={"ToggleSwitch": {"allowed_tag": ""}}),
            setter("sets", "True", set_flags={FLAG: True}), setter("clears", "False", clear_flags=[FLAG]),
            lamp(hd2d), piece("gate", 300, forbid_flags=[FLAG])]


class Recipe:
    def __init__(self, arena: Arena, frame: Callable[[int], None], hd2d: bool) -> None:
        self.arena, self.frame, self.hd2d = arena, frame, hd2d

    def present(self, eid: str) -> bool:
        return any(getattr(s, "mesh_id", None) == eid for s in self.arena.sprites())

    def lit(self) -> bool:
        if not self.hd2d:
            return self.present("lamp")
        from engine.fire import fires_of

        return bool(fires_of(self.arena.window))

    def pull(self) -> None:
        lever = next(b for s in self.arena.sprites() if getattr(s, "mesh_id", None) == "lever"
                     for b in s.mesh_behaviours_runtime if type(b).__name__ == "ToggleSwitch")
        lever.on_interact(self.arena.window, self.arena.by_id("hero"))
        self.frame(3)

    def leave_and_return(self) -> None:
        mine = self.arena.room
        other = mine.with_name("other.json")
        other.write_text(json.dumps({"name": "Other", "schema_version": 1, "version": 1, "layers": [],
                                     "entities": [hero()]}), encoding="utf-8")
        self.arena.room = other
        self.arena.enter()
        self.frame(2)
        self.arena.room = mine
        self.arena.enter()
        self.frame(3)

    def agrees(self, on: bool) -> None:
        assert self.lit() is on
        assert self.present("gate") is (not on)
        lever = next(b for s in self.arena.sprites() if getattr(s, "mesh_id", None) == "lever"
                     for b in s.mesh_behaviours_runtime if type(b).__name__ == "ToggleSwitch")
        assert lever.state is on


@pytest.fixture(params=["2D", "HD-2D"])
def recipe(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Recipe]:
    hd2d = request.param == "HD-2D"
    if not hd2d:
        window = make_window()
        window.paused = False
        arena = Arena(window, tmp_path)
        arena.write_room(hero(), *room(False))
        def frame(n: int) -> None:
            for _ in range(n):
                window.on_update(0.05)

        yield Recipe(arena, frame, False)
        close_window(window)
        get_prefab_manager().load(force=True)
        return
    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "user_settings.json"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    monkeypatch.syspath_prepend(str(REPO / "tooling"))
    import hd2d_demo

    project = hd2d_demo.build(tmp_path / "project")
    start = project / hd2d_demo.SCENES / "start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    scene["entities"] = [dict(hero(), x=384.0, y=120.0), *(dict(e, y=120) for e in room(True))]
    start.write_text(json.dumps(scene), encoding="utf-8")
    game = hd2d_demo.HiddenGame(project)
    try:
        game.window.audio.set_muted(True)
        arena = Arena(game.window, tmp_path)
        arena.room = start
        yield Recipe(arena, game.step, True)
    finally:
        game.close()
        sys.modules.pop("hd2d_demo", None)


def test_lever_lamp_and_gate_stay_together_through_leaving_returning_and_loading(recipe: Recipe) -> None:
    recipe.arena.enter()
    recipe.frame(3)
    recipe.agrees(False)
    recipe.pull()
    recipe.agrees(True)
    recipe.leave_and_return()
    recipe.agrees(True)
    recipe.arena.save("on")
    recipe.pull()  # off: the second step clears the flag (one step alone never would)
    recipe.agrees(False)
    recipe.leave_and_return()
    recipe.agrees(False)
    recipe.pull()
    recipe.agrees(True)
    assert recipe.arena.load("on")
    recipe.frame(3)
    recipe.agrees(True)
    recipe.pull()
    recipe.agrees(False)
