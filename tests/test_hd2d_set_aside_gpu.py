"""#393 in a real hidden window: the HD-2D RPG template's village with a few settings hand-edited wrong, and one of a
newer Mesh, opens 3D in Mesh Studio, which says what it left out; its panels work, and an edit, a save and a play-test
leave those settings in the room's file as they were. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine import project_ops as ops

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

START = "packs/core_regions/scenes/start.json"


def test_a_room_with_wrong_settings_stays_3d_in_studio_and_in_play_and_keeps_them(tmp_path: Path,
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="hd2d_rpg")
    path = root / START
    scene = json.loads(path.read_text(encoding="utf-8"))
    hd2d = scene["settings"]["hd2d"]
    hd2d.update(sky="blue-ish", fireflies={"count": 9})
    hd2d["camera"]["pitch"] = 95
    hd2d["structures"][0]["scale"] = "big"
    hd2d["structures"][1]["x"] = None
    path.write_text(json.dumps(scene), encoding="utf-8")
    left_out = hd2d["structures"][1]["id"]
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True
    studio: Any = None

    def shown_3d() -> set[str]:
        assert window.hd2d_error is None and window.hd2d_renderer is not None
        window.dispatch_event("on_draw")
        return {st.id for st in window.hd2d_renderer.settings.structures}

    def in_file() -> dict[str, Any]:
        found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))["settings"]["hd2d"]
        return found

    try:
        window.audio.set_muted(True)
        window.scene_controller.load_scene(START, strict=False)
        studio = open_studio(window, root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"], START)
        assert studio is not None
        everyone = {st["id"] for st in hd2d["structures"]}
        assert shown_3d() == everyone - {left_out}
        for part in ("sky", "fireflies", "camera.pitch", "structures[0].scale", "structures[1].x"):
            assert part in studio.message, (part, studio.message)
        studio.hd2d.open_environment()  # (the camera, sun and room size panel)
        shown_3d()
        player = next(e for e in ops.entities(studio.project.scene()) if ops.is_player_payload(e))
        studio.select(player["id"])
        assert studio._edit(lambda s: ops.move_entity(s, player["id"], player["x"] + 32, player["y"]), "Moved."), studio.message
        assert studio.save(), studio.message
        assert in_file() == hd2d, "as it was written, wrong parts and all"
        studio.play()
        window.dispatch_event("on_update", 1 / 60)
        assert shown_3d() == everyone - {left_out}
        studio.stop()
        assert in_file() == hd2d
    finally:
        if studio is not None:
            studio.release_project()
        dispose_game_window(window)
        clear_launched_project_root()
