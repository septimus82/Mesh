"""engine.tooling_runtime.scene_tilemap (TD4 X-b): the one reading of a scene's tilemap that `mesh scene stamp`,
`mesh scene tilemap ...` and the stamp and brush reports share."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.tooling_runtime.scene_tilemap import migrate_legacy_layers, resolve_dims, resolve_tile_size

pytestmark = [pytest.mark.fast]


def _dims(tmp_path: Path, tilemap: dict[str, Any]) -> tuple[int, int] | None:
    return resolve_dims(scene_path_display="rooms/s.json", scene_path=tmp_path / "s.json", tilemap=tilemap)


def test_the_map_file_beside_the_scene_gives_the_size_else_the_scene_does(tmp_path: Path) -> None:
    (tmp_path / "m.tmj").write_text(json.dumps({"width": 7, "height": 5, "tilewidth": 16, "tileheight": 8}), encoding="utf-8")
    (tmp_path / "bad.tmj").write_text("{", encoding="utf-8")
    (tmp_path / "zero.tmj").write_text('{"width": 0, "height": 5}', encoding="utf-8")
    assert _dims(tmp_path, {"path": "m.tmj", "width": 3, "height": 4}) == (7, 5)
    assert _dims(tmp_path, {"path": "bad.tmj", "resolved_path": str(tmp_path / "m.tmj")}) == (7, 5)
    for path in ("bad.tmj", "zero.tmj", "none.tmj", "  ", None):
        assert _dims(tmp_path, {"path": path, "width": 3, "height": "4"}) == (3, 4)


def test_no_size_anywhere_is_said(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _dims(tmp_path, {"width": 3}) is None
    assert "cannot determine tilemap dimensions for rooms/s.json" in capsys.readouterr().out
    assert _dims(tmp_path, {"width": 3, "height": 0}) is None
    assert "invalid tilemap.width/height for rooms/s.json: 3x0" in capsys.readouterr().out


def test_the_scenes_own_tile_size_wins_over_the_map_files(tmp_path: Path) -> None:
    (tmp_path / "m.tmj").write_text(json.dumps({"tilewidth": 16, "tileheight": 8}), encoding="utf-8")
    scene = tmp_path / "s.json"
    assert resolve_tile_size(scene_path=scene, tilemap={"tilewidth": 32, "tileheight": 32, "path": "m.tmj"}) == (32, 32)
    assert resolve_tile_size(scene_path=scene, tilemap={"tilewidth": 0, "tileheight": 32, "path": "m.tmj"}) == (16, 8)
    assert resolve_tile_size(scene_path=scene, tilemap={}) is None


def test_older_layers_become_tile_layers_once() -> None:
    tilemap: dict[str, Any] = {"layers": {" Ground ": {"z": "background"}, "Top": {"z": "Foreground", "parallax": "0.5"}, "": {}, "x": 3}}
    migrate_legacy_layers(tilemap)
    assert tilemap["tile_layers"] == [
        {"id": "Ground", "z": -100, "parallax": 1.0, "draw": True, "collision": False},
        {"id": "Top", "z": 100, "parallax": 0.5, "draw": True, "collision": False},
    ]
    kept = {"layers": [{"name": "a"}], "tile_layers": []}
    migrate_legacy_layers(kept)
    assert kept["tile_layers"] == []


def test_only_a_map_file_that_is_there_but_unreadable_is_logged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scene may name a map file it doesn't have: its own numbers are used, and that is no problem to report."""
    logged: list[str] = []
    monkeypatch.setattr("engine.tooling_runtime.scene_tilemap._log_swallow", lambda _tag, context: logged.append(context))
    (tmp_path / "bad.tmj").write_text("{", encoding="utf-8")
    for path in ("none.tmj", "bad.tmj"):
        tilemap = {"path": path, "width": 3, "height": 4}
        assert _dims(tmp_path, tilemap) == (3, 4)
        assert resolve_tile_size(scene_path=tmp_path / "s.json", tilemap=tilemap) is None
    assert len(logged) == 2 and all("bad.tmj" in context for context in logged)
