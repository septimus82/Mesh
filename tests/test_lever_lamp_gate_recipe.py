"""The recipe the guide gives for what a lever drives (docs/developer_guide.md, ToggleSceneLights; docs/capabilities.md,
Puzzles), built the way Studio builds it (engine.project_ops: place_blank, add_behaviour, set_behaviour_param, set_show_when,
set_campfire: a step Studio refuses fails this test) and played in a 2D room and in an HD-2D room.

The lever (ToggleSwitch) has the first "Set a flag" on `switch_toggled` (`state` "True" sets the flag); an object holds one
of each behaviour, so ANOTHER object in the room has the second ("False" clears it). The lamp has Show when on that flag
(a `LightSource` in 2D; a `Campfire` with `flame` and `smoke` off in HD-2D, where a LightSource gives no light); the gate
that opens has Show when's "Gone once set" list. Pull, leave, return, save, load: all agree every time; in 2D the lamp's light
is the room's (the lighting has its light), not only its picture.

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
from engine import project_ops as ops
from engine.prefabs import get_prefab_manager
from tests._b01_arena import Arena, close_window, hero, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function")]

REPO = Path(__file__).resolve().parents[1]
FLAG = "lever_on"


def made(scene: dict[str, Any], name: str, x: float, *behaviours: str) -> tuple[dict[str, Any], str]:
    """A new object with ``behaviours``, as Studio adds them one by one (each refused if the object has it)."""
    scene, eid = ops.place_blank(scene, "room", name, x, 120)
    for behaviour in behaviours:
        scene = ops.add_behaviour(scene, eid, behaviour)
    return scene, eid


def set_flag_step(scene: dict[str, Any], eid: str, state: str, **flags: Any) -> dict[str, Any]:
    """The "Set a flag" step on the lever's event (`state` "True"/"False": capital letters)."""
    scene = ops.add_behaviour(scene, eid, "SetGameStateOnEvent")
    for param, value in (("event_type", "switch_toggled"), ("payload_field", "state"), ("payload_value", state), *flags.items()):
        scene = ops.set_behaviour_param(scene, eid, "SetGameStateOnEvent", param, value)
    return scene


def recipe_room(scene: dict[str, Any], hd2d: bool) -> dict[str, Any]:
    scene, lever = made(scene, "lever", 100, "ToggleSwitch")
    scene = ops.set_behaviour_param(scene, lever, "ToggleSwitch", "allowed_tag", "")
    scene = set_flag_step(scene, lever, "True", set_flags={FLAG: True})  # (the first "Set a flag": on the lever)
    with pytest.raises(ops.OpError):  # (an object holds one of each: Studio refuses a second one on the lever)
        ops.add_behaviour(scene, lever, "SetGameStateOnEvent")
    scene, off = made(scene, "off switch", 400)
    scene = set_flag_step(scene, off, "False", clear_flags=[FLAG])  # (the second: on any other object)
    scene, lamp = made(scene, "lamp", 200, *(() if hd2d else ("LightSource",)))
    if hd2d:  # (where LightSource gives no light)
        scene = ops.set_campfire(scene, lamp, flame=False, smoke=False)
    else:
        scene = ops.set_behaviour_param(scene, lamp, "LightSource", "radius", 120)
    scene = ops.set_show_when(scene, lamp, [FLAG], [])
    scene, gate = made(scene, "gate", 300)
    return ops.set_show_when(scene, gate, [], [FLAG])  # (opens when the lever is on)


class Recipe:
    def __init__(self, arena: Arena, frame: Callable[[int], None], hd2d: bool) -> None:
        self.arena, self.frame, self.hd2d = arena, frame, hd2d

    def present(self, eid: str) -> bool:
        return any(getattr(s, "mesh_name", None) == eid for s in self.arena.sprites())

    def lit(self) -> bool:
        if not self.hd2d:  # (the room's lighting has the lamp's light, not only the lamp's picture)
            return self.present("lamp") and bool(self.arena.window.lighting._dynamic_handles)
        from engine.fire import fires_of

        return bool(fires_of(self.arena.window))

    def pull(self) -> None:
        lever = next(b for s in self.arena.sprites() if getattr(s, "mesh_name", None) == "lever"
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
        lever = next(b for s in self.arena.sprites() if getattr(s, "mesh_name", None) == "lever"
                     for b in s.mesh_behaviours_runtime if type(b).__name__ == "ToggleSwitch")
        assert lever.state is on


@pytest.fixture(params=["2D", "HD-2D"])
def recipe(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Recipe]:
    hd2d = request.param == "HD-2D"
    if not hd2d:
        window = make_window()
        window.paused = False
        arena = Arena(window, tmp_path)
        scene = recipe_room({"name": "Arena", "schema_version": 1, "version": 1, "layers": [], "entities": [hero()]}, False)
        arena.room.write_text(json.dumps(scene), encoding="utf-8")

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
    scene["entities"] = [dict(hero(), x=384.0, y=120.0)]
    scene = recipe_room(scene, True)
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
