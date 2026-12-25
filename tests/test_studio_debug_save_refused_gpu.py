"""A debug save in a Mesh Studio play-test never writes a room file behind Studio's open copy of it.

The play-test runs in Studio's own window, whose debug keys (Shift+F3, then Ctrl+S, Ctrl+Shift+S, the console's
``save``) saved the room being played into its file with Studio's own hold on the project: the file then differed from
what Studio had open and would save next. They now refuse and say why, with the file byte for byte as it was. Studio's
own save (Ctrl+S in Studio) is unchanged: tests/test_studio_save_ownership_gpu.py. A real hidden window and Studio, as
tests/test_session_reset_studio_real_window.py; GL-gated (MESH_GL_SMOKE=1).
"""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]
ROOM = "packs/core_regions/scenes/start.json"


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=800, height=600, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True
    opened = None
    try:
        window.audio.set_muted(True)
        window.scene_controller.load_scene(ROOM, strict=False)
        world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
        opened = open_studio(window, root, world, ROOM)
        assert opened is not None
        yield opened
    finally:
        if opened is not None:
            opened.release_project()
        from tests._game_window_live import dispose_game_window

        dispose_game_window(window)
        clear_launched_project_root()


def _play_and_change_the_room(studio: Any) -> Path:
    """A play-test whose running room differs from its file (a debug tool moved an object)."""
    studio.play()
    sc = studio.window.scene_controller
    payload = sc.get_authored_scene_payload()  # (the room as authored, live: what the debug entity tools edit)
    before = copy.deepcopy(payload)
    payload["entities"][0]["x"] += 96
    assert payload != before, "the room must differ from its file for a save to write it"
    return Path(studio.project.root) / ROOM


def test_a_debug_save_in_a_play_test_refuses_and_leaves_the_room_file(studio: Any) -> None:
    path = _play_and_change_the_room(studio)
    before = path.read_bytes()
    result = studio.window.persist_scene_to_disk()
    assert not result.ok and not result.wrote and "Mesh Studio" in " ".join(result.errors)
    assert path.read_bytes() == before


def test_a_debug_save_as_in_a_play_test_refuses_and_writes_nothing(studio: Any) -> None:
    path = _play_and_change_the_room(studio)
    studio.window.scene_persist_armed = True
    files = sorted(p.name for p in path.parent.iterdir())
    before = path.read_bytes()
    for name in ("", "packs/core_regions/scenes/copy.json"):
        result = studio.window.save_scene_as(name)
        assert not result.ok and "Mesh Studio" in " ".join(result.errors)
    assert path.read_bytes() == before and sorted(p.name for p in path.parent.iterdir()) == files


def test_the_consoles_save_in_a_play_test_refuses_for_any_file_of_the_project(studio: Any) -> None:
    from engine.console_runtime.handlers_scene import handle_save_scene

    path = _play_and_change_the_room(studio)
    other = path.with_name("other_room.json")
    other.write_bytes(path.read_bytes())
    before = {p: p.read_bytes() for p in (path, other)}
    logged: list[str] = []
    console = type("Console", (), {"window": studio.window, "log": staticmethod(logged.append)})()
    for target in (str(path), str(other)):
        assert handle_save_scene(console, [target])
    assert {p: p.read_bytes() for p in (path, other)} == before
    assert len(logged) == 2 and all("Mesh Studio" in line for line in logged), logged
