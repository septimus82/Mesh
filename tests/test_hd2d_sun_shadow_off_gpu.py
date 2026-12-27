"""#375 in a real hidden window: in the HD-2D RPG template's cottage, "From the sun: Off" on the inside door, clicked in
Mesh Studio, takes the door's shadow off the floor and nothing else; the click is one undo step, and On stores nothing
again. GL-gated: MESH_GL_SMOKE=1."""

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

COTTAGE = "packs/core_regions/scenes/cottage.json"


def test_a_door_set_to_cast_no_shadow_loses_the_suns_and_only_that(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import numpy as np

    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="hd2d_rpg")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True
    studio: Any = None

    def seen() -> Any:
        """The room as the game's camera shows it (its light on the floor: the world before anything is laid over it)."""
        window.dispatch_event("on_draw")
        data = window.hd2d_renderer.draw(read=True)
        return np.frombuffer(data, dtype=np.uint8).reshape(-1, 3).astype(int)

    def door() -> dict[str, Any]:
        return next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Door to Village")

    def click(label: str) -> None:
        """On the door's Look tab, scrolled down to its shadows."""
        studio.select(door()["id"])
        studio._open_tab("look")
        studio.panel_scroll = 7
        studio._rebuild()
        next(w for w in studio.ui.walk_widgets() if getattr(w, "text", "") == label and hasattr(w, "on_click")).on_click(None)

    try:
        window.audio.set_muted(True)
        window.scene_controller.load_scene(COTTAGE, strict=False)
        studio = open_studio(window, root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"], COTTAGE)
        assert studio is not None
        as_made, was = door(), seen()
        assert "cast_shadow" not in as_made
        click("From the sun: On")
        assert door()["cast_shadow"] == {"enabled": False} and "The sun casts no shadow of it" in studio.message
        off = seen()
        lighter = (off - was).max(axis=1)
        assert (lighter > 8).sum() > 1000, "its shadow is gone from the floor and the walls"
        assert (was - off).max() <= 2, "nothing is darker, the door itself stands there as before"
        studio.undo()
        assert door() == as_made and (seen() == was).all(), "one undo step"
        click("From the sun: On")
        click("From the sun: Off")
        assert door() == as_made and (seen() == was).all(), "on again: nothing stored"
        studio.undo()
        assert door()["cast_shadow"] == {"enabled": False}, "one undo step too"
    finally:
        if studio is not None:
            studio.release_project()
        dispose_game_window(window)
        clear_launched_project_root()
