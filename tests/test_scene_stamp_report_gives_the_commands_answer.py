"""``mesh scene stamp-report`` says what ``mesh scene stamp`` will do (TD4 X-b): it refuses what the command refuses, with
the command's words, and changes nothing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import mesh_cli

pytestmark = [pytest.mark.fast]

GRID = {"width": 4, "height": 3, "tilewidth": 16, "tileheight": 16}
LAYER = {"id": "Ground", "z": -100, "parallax": 1.0, "draw": True, "collision": False, "tiles": [0] * 12}
TILES = [{"layer_id": "Ground", "x": 0, "y": 0, "w": 1, "h": 1, "tile": 7}]


def _run(verb: str, scene: Path, stamp: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    rc = mesh_cli.main(["scene", verb, str(scene), "--stamp", str(stamp), "--x", "1", "--y", "1"])
    return rc, capsys.readouterr().out


def _files(tmp_path: Path, scene: dict[str, Any], tiles: list[dict[str, Any]]) -> tuple[Path, Path]:
    (tmp_path / "m.tmj").write_text(json.dumps(GRID), encoding="utf-8")
    (tmp_path / "scene.json").write_text(json.dumps(scene), encoding="utf-8")
    (tmp_path / "stamp.json").write_text(json.dumps({"id": "s", "width": 2, "height": 2, "tiles": tiles}), encoding="utf-8")
    return tmp_path / "scene.json", tmp_path / "stamp.json"


@pytest.mark.parametrize(
    ("scene", "says"),
    [
        ({"tilemap": {**GRID, "path": "m.tmj", "tile_layers": [LAYER]}, "entities": [{"id": "a"}, 3]}, "scene.entities entries must be objects"),
        ({"tilemap": {**GRID, "path": "m.tmj", "tile_layers": [LAYER, {**LAYER, "z": "front"}]}, "entities": []}, "z must be an int"),
        ({"tilemap": {"width": 4, "height": 3, "tile_layers": [LAYER]}, "entities": []}, "scene validation failed after stamp"),
    ],
    ids=["an entity that is no object", "a broken tile layer", "a scene that fails validation"],
)
def test_it_refuses_what_the_command_refuses(
    scene: dict[str, Any], says: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scene_path, stamp_path = _files(tmp_path, scene, TILES)
    before = scene_path.read_bytes()
    report = _run("stamp-report", scene_path, stamp_path, capsys)
    command = _run("stamp", scene_path, stamp_path, capsys)
    assert command[0] == 1 and says in command[1]
    assert report == command
    assert scene_path.read_bytes() == before


def test_it_accepts_what_the_command_accepts_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    scene_path, stamp_path = _files(tmp_path, {"tilemap": {**GRID, "path": "m.tmj", "tile_layers": [LAYER]}, "entities": []}, TILES)
    before = scene_path.read_bytes()
    rc, out = _run("stamp-report", scene_path, stamp_path, capsys)
    assert (rc, json.loads(out)["tile_changes"]) == (0, [{"layer_id": "Ground", "x": 1, "y": 1, "before": 0, "after": 7}])
    assert scene_path.read_bytes() == before
    assert _run("stamp", scene_path, stamp_path, capsys)[0] == 0
    assert scene_path.read_bytes() != before


def test_a_stamp_without_objects_needs_no_prefab_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from engine.paths import resolve_path as real
    from engine.tooling_runtime import stamp_report

    monkeypatch.setattr(stamp_report, "resolve_path",
                        lambda p, **kw: tmp_path / "none.json" if str(p) == "assets/prefabs.json" else real(p, **kw))
    scene_path, stamp_path = _files(tmp_path, {"tilemap": {**GRID, "path": "m.tmj", "tile_layers": [LAYER]}, "entities": []}, TILES)
    assert _run("stamp-report", scene_path, stamp_path, capsys)[0] == 0
    assert _run("stamp", scene_path, stamp_path, capsys)[0] == 0
