"""E38 in a real renderer and a hidden window (the production tick, renderer, World and SaveManager): a structure with a
``move`` is drawn live from the start, goes up when its flag is set (the picture, the lamp shadows' boxes and the floors
together), a game's own ``set_live_ids`` leaves it live, and a loaded save starts it where its flag says, with no movement
and no events. Hidden window only. Set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


def _differing(a: Any, b: Any, top: int = 190) -> int:
    import numpy as np

    rows = slice(top, None)  # (below the HUD's toasts; the lantern is above them: top=0)
    return int((np.asarray(a.convert("RGB")).astype(int)[rows] != np.asarray(b.convert("RGB")).astype(int)[rows]).any(axis=2).sum())


def test_a_structure_with_a_move_goes_with_its_flag_and_a_loaded_save_starts_it_there(tmp_path: Path) -> None:
    import hd2d_demo

    project = hd2d_demo.build(tmp_path / "HD-2D move")
    start = project / hd2d_demo.SCENES / "start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    cottage = REPO / "assets" / "hd2d_starter" / "models" / "cottage.glb"  # (it has floors and walls to collide with)
    (project / "assets/models/cottage.glb").write_bytes(cottage.read_bytes())
    scene["entities"] = [e for e in scene["entities"] if e.get("id") != "outpost_keeper"]  # (a person who stands there holds a rising floor)
    first = scene["settings"]["hd2d"]["structures"][0]
    first.update(model="assets/models/cottage.glb", id="outpost", move={"to": {"up": 4.0}, "seconds": 1.0, "when": {"require_flags": ["lift"]}})
    scene["settings"]["hd2d"]["structures"].append({"id": "crate", "model": first["model"], "x": 560.0, "y": 380.0,
                                                  "move": {"to": {"up": 1.0}, "seconds": 1.0, "when": {"require_flags": ["lift2"]}}})
    start.write_text(json.dumps(scene), encoding="utf-8")
    game = hd2d_demo.HiddenGame(project)
    told: list[str] = []
    try:
        game.load(f"{hd2d_demo.SCENES}/start.json")
        game.step(30)
        window = game.window
        assert getattr(window, "hd2d_error", None) is None
        emit = window.emit_event

        def tell(event: Any) -> None:
            told.append(event.type)
            emit(event)

        window.emit_event = tell
        hd, world = window.hd2d_renderer, window.hd2d_world
        assert not hd.live and hd.static, "at its place it is batched with the rest"
        still = game.draw()
        game.step(2)
        assert _differing(still, game.draw()) == 0, "a still room draws the same twice"
        boxes: list[Any] = []
        invalidate = hd.lighting.invalidate

        def watch(b: Any = None) -> None:
            boxes.append(b)
            invalidate(b)

        hd.lighting.invalidate = watch
        window.set_flag("lift")
        game.step(10)
        assert 0.0 < world.pose["outpost"][2] < 4.0 and told == ["structure_move_started"]
        assert set(hd.live) == {"outpost"}, "drawn on its own while it goes"
        hd.set_live_ids({"crate"})  # (a game's own way of moving a structure: the one that is going stays live)
        assert set(hd.live) == {"outpost", "crate"}
        hd.set_live("crate", 560.0, 380.0, 0.0, 0.0, 1.0)
        assert len(boxes) >= 9 and all(b is not None for b in boxes), "its lamp shadows follow, box by box"
        game.step(90)
        assert world.pose["outpost"] == (0.0, 0.0, 4.0) and told == ["structure_move_started", "structure_move_finished"]
        moved = game.draw()
        assert _differing(still, moved) > 500
        place = hd.live["outpost"]
        hd.set_live_ids({"crate"})  # (a game's own call once it has arrived: it is not drawn shut again)
        assert hd.live["outpost"] == place and _differing(moved, game.draw()) == 0
        count = len(boxes)
        game.step(10)
        assert len(boxes) == count, "at rest nothing is drawn again"
        window.save_manager.save_game("moved")
        window.set_flag("lift", False)
        game.step(120)
        assert world.pose["outpost"] == (0.0, 0.0, 0.0) and _differing(still, game.draw()) == 0
        assert "outpost" not in hd.live and "crate" in hd.live, "back at its place: batched again, the game's own stays"
        told.clear()
        assert window.save_manager.load_game("moved")
        game.step(2)
        hd, world = window.hd2d_renderer, window.hd2d_world  # (the room was loaded again)
        assert window.get_flag("lift") and world.pose["outpost"] == (0.0, 0.0, 4.0), "there in its first frame"
        assert "outpost" in hd.live, "away from its place it is drawn on its own"
        assert "structure_move_started" not in told and _differing(moved, game.draw()) == 0
        place = hd.live["outpost"]
        window.set_flag("lift2")  # (another structure starts: the first stays where it is, up)
        game.step(3)
        assert "crate" in hd.live and hd.live["outpost"] == place and world.pose["outpost"] == (0.0, 0.0, 4.0)
    finally:
        game.close()


def test_a_hot_reload_starts_the_room_where_its_flags_say_and_a_lamp_stays_where_it_was(tmp_path: Path) -> None:
    import hd2d_demo

    project = hd2d_demo.build(tmp_path / "HD-2D reload")
    start = project / hd2d_demo.SCENES / "start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    (project / "assets/models/cottage.glb").write_bytes(
        (REPO / "assets" / "hd2d_starter" / "models" / "cottage.glb").read_bytes())
    scene["entities"] = [e for e in scene["entities"] if e.get("id") != "outpost_keeper"]  # (a person who stands there holds a rising floor)
    first = scene["settings"]["hd2d"]["structures"][0]
    first.update(model="assets/models/cottage.glb", id="outpost",
                 move={"to": {"up": 4.0}, "seconds": 1.0, "when": {"require_flags": ["lift"]}})
    scene["lights"] = [{"x": first["x"] + 40.0, "y": first["y"] + 40.0, "radius": 200.0, "color": [255, 220, 160]}]
    start.write_text(json.dumps(scene), encoding="utf-8")
    game = hd2d_demo.HiddenGame(project)
    try:
        game.load(f"{hd2d_demo.SCENES}/start.json")
        game.step(30)
        window = game.window
        hd = window.hd2d_renderer
        world = window.hd2d_world
        lamp = [(lamp.x, lamp.y, lamp.elevation) for lamp in hd.lighting.lamps]
        assert len(lamp) == 1
        window.set_flag("lift")
        game.step(100)
        assert window.hd2d_world.pose["outpost"] == (0.0, 0.0, 4.0)
        assert [(lamp.x, lamp.y, lamp.elevation) for lamp in hd.lighting.lamps] == lamp, "the light stays where it was"
        moved = game.draw()
        told: list[str] = []
        emit = window.emit_event

        def tell(event: Any) -> None:
            told.append(event.type)
            emit(event)

        window.emit_event = tell
        assert window.scene_controller.reload_scene(None)  # (Studio's play-test: the scene file is read again)
        game.step(2)
        assert window.hd2d_renderer is not hd and window.hd2d_world is not world
        hd, world = window.hd2d_renderer, window.hd2d_world  # (a new room: a new world and a new renderer)
        assert world.pose["outpost"] == (0.0, 0.0, 4.0) and "outpost" in hd.live, "its flag is still set: moved at once"
        assert told == [] and _differing(moved, game.draw()) == 0, "no movement, no events, the same picture"
        assert [(lamp.x, lamp.y, lamp.elevation) for lamp in hd.lighting.lamps] == lamp
        window.set_flag("lift", False)
        game.step(100)
        assert world.pose["outpost"] == (0.0, 0.0, 0.0) and "outpost" not in hd.live
    finally:
        game.close()


def test_a_lamp_post_drawn_on_its_own_still_lights_its_lantern_still_and_moving(tmp_path: Path) -> None:
    import hd2d_demo
    import hd2d_lighting_demo

    from engine.project_scaffold import create_project

    project = tmp_path / "Lantern"
    create_project(project, "Lantern", "hd2d_rpg")
    room = hd2d_lighting_demo.fixture_room(project)
    game = hd2d_demo.HiddenGame(project)
    try:
        game.load(room)
        game.step(30)
        hd = game.window.hd2d_renderer
        game.draw()
        still = game.draw()
        assert hd.lighting.fixtures[0] == {"lamp_a"}
        hd.set_live_ids({"lamp_a"})  # (drawn on its own, at its place: what a plain move does from its first step)
        game.draw()
        assert len(hd._live_glow) == 1, "the glow of its lamp head goes with it"
        assert _differing(still, game.draw(), 0) < 1, "its lantern does not shade its own light, nor lose its glow"
        x, y = 8.0 * 32, 8.0 * 32
        hd.set_live("lamp_a", x + 0.003, y, 0.1, 0.0, 1.0)  # (a tenth of a millimetre... and a little up)
        moved = game.draw()
        assert _differing(still, moved, 0) < 500, "moving a little does not put the pool of light out (it was 200,000 pixels)"
        hd.set_live("lamp_a", x, y, 0.0, 0.0, 1.0)
        hd.set_live_ids(set())
        assert _differing(still, game.draw()) == 0
    finally:
        game.close()
