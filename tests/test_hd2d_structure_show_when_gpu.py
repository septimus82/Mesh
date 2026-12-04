"""#802: in a real renderer and a hidden window, a structure with ``show_when`` is not drawn (no triangles, a different
picture, no floors) until its flag is set; it follows the flag live, and a loaded save (the production SaveManager)
shows it as it was saved. Hidden window only. Set MESH_GL_SMOKE=1."""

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


def _differing(a: Any, b: Any) -> int:
    """Pixels that differ below the HUD's toasts ("Game saved", top left)."""
    import numpy as np

    rows = slice(190, None)
    return int((np.asarray(a.convert("RGB")).astype(int)[rows] != np.asarray(b.convert("RGB")).astype(int)[rows]).any(axis=2).sum())


def test_a_structure_appears_with_its_flag_and_follows_a_loaded_save(tmp_path: Path) -> None:
    import hd2d_demo

    project = hd2d_demo.build(tmp_path / "HD-2D show when")
    start = project / hd2d_demo.SCENES / "start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    scene["settings"]["hd2d"]["structures"][0]["show_when"] = {"require_flags": ["gate_up"]}
    start.write_text(json.dumps(scene), encoding="utf-8")
    game = hd2d_demo.HiddenGame(project)
    try:
        game.load(f"{hd2d_demo.SCENES}/start.json")
        game.step(30)
        window = game.window
        assert getattr(window, "hd2d_error", None) is None
        hd = window.hd2d_renderer
        assert hd.hidden == {"structure0"} and hd.triangles == 0 and not hd.static
        hidden_picture = game.draw()
        game.step(2)
        assert _differing(hidden_picture, game.draw()) == 0  # (a still room draws the same twice)
        window.set_flag("gate_up")
        game.step(2)
        assert hd.hidden == frozenset() and hd.triangles > 0 and hd.static
        shown_picture = game.draw()
        assert _differing(hidden_picture, shown_picture) > 500  # (the building is in it now)
        window.save_manager.save_game("show_when")
        window.set_flag("gate_up", False)
        game.step(2)
        assert hd.triangles == 0 and _differing(hidden_picture, game.draw()) == 0
        assert window.save_manager.load_game("show_when")
        game.step(30)
        hd = window.hd2d_renderer  # (the room was loaded again: a new renderer)
        assert window.get_flag("gate_up") and hd.hidden == frozenset() and hd.triangles > 0
        assert _differing(shown_picture, game.draw()) == 0
    finally:
        game.close()


def test_studio_opens_a_room_with_every_structure_shown_as_authored(tmp_path: Path) -> None:
    """(review P2-2) Studio builds the room before ``open_studio`` records it: a structure that needs a flag is still
    drawn and still collides in the editor."""
    import hd2d_demo
    from hd2d_studio_demo import StudioDriver

    project = hd2d_demo.build(tmp_path / "HD-2D show when studio")
    start = project / hd2d_demo.SCENES / "start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    cottage = REPO / "assets" / "hd2d_starter" / "models" / "cottage.glb"  # (it has floors and walls to collide with)
    (project / "assets/models/cottage.glb").write_bytes(cottage.read_bytes())
    structure = scene["settings"]["hd2d"]["structures"][0]
    structure.update(model="assets/models/cottage.glb", show_when={"require_flags": ["gate_up"]})
    start.write_text(json.dumps(scene), encoding="utf-8")
    driver = StudioDriver(project)
    try:
        hd = driver.renderer
        assert hd.hidden == frozenset() and hd.triangles > 0
        world = driver.window.hd2d_world
        assert world is not None and world.hidden == frozenset()
        assert any(sf.floor.startswith("structure0/") for sf in world.surfaces)  # (it collides)
        driver.advance(5)  # (edit mode never refreshes: still shown)
        assert driver.renderer.hidden == frozenset()
    finally:
        driver.close()
