"""TD3-T3b: the rules the environment's presentation clock keeps, in the real game loop and Mesh Studio (hidden
windows, GL-gated: MESH_GL_SMOKE=1). Written against the clocks as they were before T3b merged them and kept
unchanged after, so the rules are proven on both sides of the change:

- pausing stops the water, the decoration's motion and the weather; unpausing carries them on from where they were;
- Mesh Studio's edit view runs them although no game update runs;
- the decoration's motion runs on across a room load (nothing jumps);
- the water and the weather restart when a room is built.

Read through the window's names (``window.water_time``, ``window.motion_time``) and the weather layer's ``time``."""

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
DT = 1 / 60


def _village(root: Path) -> Path:
    """The HD-2D starter village with a pond, a campfire, moving decoration and steady rain."""
    from hd2d_demo import SCENES

    from engine import project_ops as ops
    from engine.project_scaffold import create_project

    create_project(root, "Clock rules", "hd2d_rpg")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(master_volume=0.0, tour_completed=True, vsync=False)
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    path = root / SCENES / "start.json"
    scene = json.loads(path.read_text(encoding="utf-8"))
    player = next(e for e in scene["entities"] if e.get("prefab_id") == "player" or e.get("tag") == "player")
    px, py = float(player["x"]), float(player["y"])
    scene = ops.set_weather(scene, "rain", strength="steady")
    scene = ops.set_motion(scene, enabled=True)
    scene, fire = ops.place_blank(scene, "start", "Fire", px + 64, py + 48)
    scene = ops.set_campfire(scene, fire, enabled=True)
    scene, pond = ops.place_blank(scene, "start", "Pond", px - 128, py + 96)
    scene = ops.set_water(scene, pond, preset="natural_pond", width=96, height=80)
    path.write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")
    return root


def _readings(window: Any) -> tuple[float, float, float]:
    """(water, motion, weather) as the drawing reads them."""
    return (float(window.water_time), float(window.motion_time), float(window.hd2d_renderer.particles.time))


def test_pausing_stops_the_water_the_motion_and_the_weather_and_unpausing_carries_them_on(tmp_path: Path) -> None:
    from hd2d_demo import SCENES, HiddenGame

    from engine.window_pause import set_paused

    game = HiddenGame(_village(tmp_path / "pause"))
    try:
        game.load(f"{SCENES}/start.json")
        game.step(12)
        before = _readings(game.window)
        assert all(r > 0.1 for r in before), before
        set_paused(game.window, True, "clock rules")
        game.step(45)
        assert _readings(game.window) == before, "paused: nothing moves"
        set_paused(game.window, False, "clock rules")
        game.step(3)
        after = _readings(game.window)
        assert all(a - b == pytest.approx(3 * DT, abs=1e-9) for a, b in zip(after, before)), (before, after)
    finally:
        game.close()


def test_studio_s_edit_view_runs_the_water_and_the_motion_with_no_game_update(tmp_path: Path,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    import hd2d_studio_demo

    driver = hd2d_studio_demo.StudioDriver(_village(tmp_path / "studio"))
    try:
        assert driver.studio.mode != "play"
        window = driver.window
        water, motion = float(window.water_time), float(window.motion_time)
        driver.advance(20)
        assert float(window.water_time) - water == pytest.approx(20 * DT, abs=1e-9)
        assert float(window.motion_time) - motion == pytest.approx(20 * DT, abs=1e-9)
    finally:
        driver.close()


def test_the_motion_runs_on_across_a_room_load_and_the_water_and_weather_restart(tmp_path: Path) -> None:
    from hd2d_demo import SCENES, HiddenGame

    game = HiddenGame(_village(tmp_path / "rooms"))
    try:
        game.load(f"{SCENES}/start.json")
        game.step(30)
        water, motion, weather = _readings(game.window)
        assert water == pytest.approx(30 * DT, abs=1e-9) and weather == pytest.approx(30 * DT, abs=1e-9)
        game.load(f"{SCENES}/start.json")  # the room built again (a door back, a respawn, a save loaded)
        assert float(game.window.motion_time) == motion, "the decoration's clock is not reset: nothing jumps"
        assert float(game.window.water_time) == 0.0, "the water starts afresh"
        assert float(game.window.hd2d_renderer.particles.time) == 0.0, "so does the weather"
        game.step(6)
        water, moved, weather = _readings(game.window)
        assert moved - motion == pytest.approx(6 * DT, abs=1e-9)
        assert water == pytest.approx(6 * DT, abs=1e-9) and weather == pytest.approx(6 * DT, abs=1e-9)
    finally:
        game.close()
