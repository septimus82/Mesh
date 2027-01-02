"""#462 S2 in Mesh Studio's own window (hidden): a saved new room undone, saved, redone and saved again.

The person creates a room (a 2D room, then an HD-2D one), saves with Ctrl+S, undoes the room with Ctrl+Z and saves
again. Studio's Save crashed there (KeyError: the room looked up in a world without it). Now each save says so, the
world on disk drops the room and gets it back on Ctrl+Y and Ctrl+S, and the project reopens with the room and its
contents. GL-gated: set MESH_GL_SMOKE=1.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


@pytest.fixture
def driver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    import hd2d_floors_demo
    from hd2d_studio_demo import StudioDriver

    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    project = hd2d_floors_demo.build(tmp_path / "HD-2D studio")
    d = StudioDriver(project)
    try:
        yield d
    finally:
        d.close()


def _rooms_on_disk(project: Any) -> set[str]:
    return set(json.loads((project.root / project.world_file).read_text(encoding="utf-8"))["scenes"])


@pytest.mark.parametrize("kind", ["2d", "hd2d"])
def test_a_saved_new_room_undone_saves_redoes_and_reopens_in_studio(driver: Any, kind: str) -> None:
    d, studio = driver, driver.studio
    k, ctrl = d.arcade.key, d.arcade.key.MOD_CTRL
    origin = studio.project.current
    studio.new_room_form = {"kind": kind, "width": 24, "depth": 16, "outdoor": True}
    studio.create_room("Cellar")
    d.advance()
    key = studio.project.current
    assert key != origin and studio.project.is_dirty
    room_file = studio.project.root / studio.project.path(key)

    d.key(k.S, ctrl)
    assert not studio.project.is_dirty and key in _rooms_on_disk(studio.project) and room_file.is_file()
    saved = room_file.read_bytes()

    d.key(k.Z, ctrl)  # the room's creation
    assert key not in studio.project.world["scenes"] and studio.project.current == origin
    d.key(k.S, ctrl)  # was: KeyError out of Studio's Save
    assert studio.message.startswith("Saved"), studio.message
    assert not studio.project.is_dirty and key not in _rooms_on_disk(studio.project)
    assert room_file.read_bytes() == saved  # (its file is left as it is)

    d.key(k.Y, ctrl)
    assert key in studio.project.world["scenes"] and studio.project.is_dirty
    d.key(k.S, ctrl)
    assert studio.message.startswith("Saved"), studio.message
    assert not studio.project.is_dirty and key in _rooms_on_disk(studio.project)
    assert room_file.read_bytes() == saved

    from engine.studio_project import Project

    again = Project(studio.project.root, studio.project.world_file)
    assert again.scene(key)["name"] == studio.project.scene(key)["name"]
    assert again.map_path(key) and (again.root / str(again.map_path(key))).is_file()


@pytest.mark.parametrize("what", ["an object", "its collider's handle"])
def test_esc_in_the_middle_of_a_drag_leaves_the_room_and_its_undo_steps_as_they_were(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                                     what: str) -> None:
    """In a 2D room; the mouse, still held, moves nothing any more. (In the 3D view: test_hd2d_studio_gpu.)"""
    from hd2d_studio_demo import StudioDriver

    from engine import project_ops as ops
    from engine.project_scaffold import create_project

    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    create_project(tmp_path / "game", "Esc", "starter")
    d = StudioDriver(tmp_path / "game")
    try:
        k, studio, send = d.arcade.key, d.studio, d.window.dispatch_event
        entity = next(e for e in studio.project.scene()["entities"] if "player" in e["id"])
        studio._edit(lambda s: ops.set_collider(s, entity["id"], "box", w=40, h=40))
        studio._edit(lambda s: ops.move_entity(s, entity["id"], entity["x"] + 64, entity["y"]))
        d.key(k.Z, k.MOD_CTRL)  # (one step to undo and one to redo)
        studio.select(entity["id"])
        studio.tab = "collision" if "handle" in what else "look"
        d.advance(2)
        corner = (entity["x"] + 20, entity["y"] - 20)
        at = corner if "handle" in what else (entity["x"], entity["y"])
        x, y = d.window.camera.project(at)[:2]
        before, picture = json.dumps(studio.project.scene(), sort_keys=True), d.frame()
        send("on_mouse_motion", x, y, 0, 0)
        send("on_mouse_press", x, y, d.arcade.MOUSE_BUTTON_LEFT, 0)
        for step in range(1, 4):
            send("on_mouse_drag", x + 30 * step, y, 30, 0, d.arcade.MOUSE_BUTTON_LEFT, 0)
        assert (studio.handle_drag if "handle" in what else studio.drag)["moved"]
        d.key(k.ESCAPE)
        send("on_mouse_drag", x + 120, y, 30, 0, d.arcade.MOUSE_BUTTON_LEFT, 0)
        send("on_mouse_release", x + 120, y, d.arcade.MOUSE_BUTTON_LEFT, 0)
        d.advance()
        assert json.dumps(studio.project.scene(), sort_keys=True) == before and studio.selected == entity["id"]
        left, right, bottom, top = (int(v) for v in studio._map_rect())
        box = (left, picture.height - top, right, picture.height - bottom)
        assert d.frame().crop(box).tobytes() == picture.crop(box).tobytes()
        d.key(k.Y, k.MOD_CTRL)
        moved = next(e for e in studio.project.scene()["entities"] if e["id"] == entity["id"])
        assert moved["x"] == entity["x"] + 64  # (the step that waited to be redone is still there)
    finally:
        d.close()
