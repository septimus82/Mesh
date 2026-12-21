"""TD3-T3d PR-0 (characterisation of U3): Studio's lighting editor as it works today, on a fake Studio (as
``test_studio_canvas.py`` does) running the real ``Studio._edit`` / ``_after_change``, so moving it to
``engine.studio_lighting`` (T3d PR-4) can be shown to change nothing: placing, changing, duplicating and deleting a
light are one catalogue edit each (one undo step), selecting one is none, and the selection never points at a light
that is gone."""

from __future__ import annotations

import copy
import functools
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops

pytestmark = pytest.mark.fast

METHODS = ("_edit", "_after_change", "_entity", "_lit", "open_lighting", "arm_light", "place_light", "set_light",
           "duplicate_light", "delete_light", "_select_light", "delete_selected")


def _studio(scene: dict[str, Any], *, lit: bool = False, hd2d: bool = False) -> SimpleNamespace:
    """A fake Studio running the real lighting methods; its project applies each change as one undo step."""
    from engine.studio import Studio
    from engine.studio_lighting import LightingEditor

    fake = SimpleNamespace(light=None, selected=None, place_prefab=None, tool="select", panel="lighting", said=[],
                           hd2d=SimpleNamespace(active=hd2d, newly_buried=[]),
                           window=SimpleNamespace(lighting=SimpleNamespace(enabled=lit)))
    history = [scene]

    def edit_scene(change: Any, key: str | None = None) -> None:
        history.append(change(copy.deepcopy(history[-1])))

    fake.project = SimpleNamespace(scene=lambda: history[-1], edit_scene=edit_scene, history=history)
    fake._flush_fields = fake._rebuild = fake._reload = lambda: None
    fake._say = lambda text, ok=True: fake.said.append(text)
    fake.studio = fake.lighting = fake  # the lighting editor (engine.studio_lighting) and Studio: one fake
    for name in METHODS:
        setattr(fake, name, getattr(LightingEditor if hasattr(LightingEditor, name) else Studio, name).__get__(fake))
    return fake


def _steps(studio: SimpleNamespace) -> int:
    return len(studio.project.history) - 1


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The catalogue ops Studio's own code calls (not the test's, nor the ones an op runs inside)."""
    calls: list[str] = []
    for name in authoring.EDIT_OPS:
        def recorded(*args: Any, _fn: Any = getattr(ops, name), _name: str = name, **kwargs: Any) -> Any:
            if sys._getframe(1).f_globals.get("__name__", "").startswith("engine.studio"):
                calls.append(_name)
            return _fn(*args, **kwargs)
        monkeypatch.setattr(ops, name, functools.wraps(getattr(ops, name))(recorded))
    return calls


def _room() -> dict[str, Any]:
    return {"name": "R", "schema_version": 1, "version": 1, "entities": []}


def test_placing_a_light_in_a_dark_2d_room_turns_its_lighting_on_in_the_same_step(ran: list[str]) -> None:
    studio = _studio(_room())
    studio.arm_light()
    assert (studio.tool, studio.light) == ("light", None)
    studio.place_light(100.4, 200.6)
    assert (ran, _steps(studio), studio.light, studio.tool) == (["add_light", "set_room_lighting"], 1, 0, "select")
    scene = studio.project.scene()
    assert [(light["x"], light["y"]) for light in ops.lights(scene)] == [(100.0, 201.0)]
    assert scene["settings"]["lighting_enabled"] is True and "lighting_ambient_color" in scene["settings"]
    assert studio.said[-1].startswith("Light placed and lighting turned on for this room.")


@pytest.mark.parametrize(("lit", "hd2d"), [(True, False), (False, True)])
def test_placing_a_light_in_a_lit_or_hd2d_room_adds_only_the_light(ran: list[str], lit: bool, hd2d: bool) -> None:
    studio = _studio(_room(), lit=lit, hd2d=hd2d)
    studio.place_light(10.0, 20.0)
    assert (ran, _steps(studio), studio.light) == (["add_light"], 1, 0)
    assert "settings" not in studio.project.scene()


def test_select_change_duplicate_and_delete(ran: list[str]) -> None:
    studio = _studio(ops.add_light(ops.add_light(_room(), 10, 20)[0], 30, 40)[0])
    studio._select_light(1)
    studio._select_light(1)
    studio._select_light(0)
    assert (ran, _steps(studio), studio.light) == ([], 0, 0), "selecting is no edit; the same one again lets go"
    studio.set_light("Bigger.", radius=300)
    assert (ran, _steps(studio), ops.lights(studio.project.scene())[0]["radius"]) == (["set_light"], 1, 300)
    studio.duplicate_light()
    assert (ran[1:], _steps(studio), studio.light) == (["duplicate_light"], 2, 2), "the copy is selected"
    assert (ops.lights(studio.project.scene())[2]["x"], ops.lights(studio.project.scene())[2]["y"]) == (42.0, -12.0)
    studio.delete_selected()
    assert (ran[2:], _steps(studio), studio.light) == (["remove_light"], 3, None), "deleting clears the selection"
    assert len(ops.lights(studio.project.scene())) == 2
    studio.delete_selected()
    studio.set_light("Nothing selected.", radius=10)
    studio.duplicate_light()
    assert len(ran) == _steps(studio) == 3, "with no light selected: no edit"


def test_the_selection_never_points_at_a_light_that_is_gone(ran: list[str]) -> None:
    studio = _studio(ops.add_light(_room(), 10, 20)[0])
    studio._select_light(0)
    studio.project.history.append(_room())  # (as an undo leaves it: the light is gone)
    studio._after_change()
    assert studio.light is None


def test_opening_the_panel_lets_go_of_the_light_and_closing_returns_to_the_inspector(ran: list[str]) -> None:
    studio = _studio(ops.add_light(_room(), 10, 20)[0])
    studio.panel, studio.light, studio.selected, studio.tool = "inspect", 0, "hero", "light"
    studio.open_lighting()
    assert (studio.panel, studio.light, studio.selected, studio.tool) == ("lighting", None, None, "select")
    studio.open_lighting()
    assert studio.panel == "inspect" and ran == []
