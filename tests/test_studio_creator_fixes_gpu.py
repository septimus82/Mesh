"""Bugs a creator met on the normal path in Mesh Studio, played with Studio's own keys and buttons in a real hidden
window: a box keeps a refused value after a good one was taken; an enemy made from a Person can't be hurt.
GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine import project_ops as ops

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

START = "packs/core_regions/scenes/start.json"


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="starter")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
    opened = None
    try:
        window.audio.set_muted(True)
        window.scene_controller.load_scene(START, strict=False)
        world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
        opened = open_studio(window, root, world, START)
        assert opened is not None
        yield opened
    finally:
        if opened is not None:
            opened.release_project()
        dispose_game_window(window)
        clear_launched_project_root()


def _guide(studio: Any) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Guide")
    return found


def _type(studio: Any, key: str, text: str) -> None:
    """Click in the box, type ``text`` and press Enter."""
    field = studio._focusable[key]
    if not field.active:
        field.activate()
    field.text = text
    studio.on_key_press(optional_arcade.arcade.key.ENTER, 0)


def test_a_box_shows_the_value_it_took_after_a_refused_one(studio: Any) -> None:
    studio.select(_guide(studio)["id"])
    studio._open_tab("look")
    _type(studio, "look_scale", "41")
    assert "between 0.1 and 10" in studio.message and studio._focusable["look_scale"].text == "41", "refused: kept to correct"
    assert not studio.save() and studio.message.startswith("Not saved.")
    _type(studio, "look_scale", "4")
    assert _guide(studio)["scale"] == 4.0
    assert studio._focusable["look_scale"].text == "4", "the box shows what it took, not the refused text"
    assert studio.save(), studio.message
    assert _guide(studio)["scale"] == 4.0
