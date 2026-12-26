"""#1057's review, P3-1: a mistyped ``lighting_shadows_mode`` is reported under the room's own file, once, also when the
room comes back from a save (it named the save file, once more for each slot). A real hidden window (the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import engine.scene_lifecycle_controller as lifecycle
from engine import optional_arcade
from engine.save_manager import SaveManager
from tests._b01_arena import PIC, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1")]


def test_a_loaded_save_does_not_report_the_rooms_shadow_word_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hero = {"id": "hero", "name": "Hero", "tag": "player", "x": 100, "y": 100, "sprite": PIC}
    room = tmp_path / "typo.json"
    room.write_text(json.dumps({"name": "Typo", "schema_version": 1, "version": 1, "layers": [], "entities": [hero],
                                "settings": {"lighting_shadows_mode": "sfot"}}), encoding="utf-8")
    said: list[str] = []
    monkeypatch.delenv("MESH_SHADOWS_MODE", raising=False)
    monkeypatch.setattr(lifecycle, "_MUSIC_WARNED", set())
    monkeypatch.setattr(lifecycle.logger, "warning", lambda msg, *a: said.append(msg % a))
    window = make_window()
    try:
        window.main_menu_overlay.close()  # (a started game)
        window.save_manager = manager = SaveManager(window, save_dir=str(tmp_path / "saves"))
        window.scene_controller.load_scene(str(room))
        for slot in ("one", "two"):
            assert manager.save_game(slot, quiet=True) and manager.load_game(slot)
            lifecycle.handle_pending_scene_load(window.scene_controller)
            assert Path(window.scene_controller.loaded_scene_file).stem == slot
        reported = [w for w in said if "lighting_shadows_mode" in w]
        assert len(reported) == 1 and "typo.json: " in reported[0], reported
    finally:
        close_window(window)
