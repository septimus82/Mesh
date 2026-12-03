"""E20 (#806): an export bundles every model an HD-2D room names, wherever it is in the project, and refuses (naming
it) when one is missing, rather than shipping a game whose room silently falls back to 2D."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]  # (projects and exports in tmp_path)

GLB = b"glTF-not-really"  # (the exporter copies files; it doesn't parse models)


def _game(root: Path, models: list[str], *, keep: tuple[str, ...]) -> Path:
    from engine.project_scaffold import create_project

    create_project(root, "Hd2d", "starter")
    for rel in keep:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(GLB)
    scene_path = root / "packs" / "core_regions" / "scenes" / "start.json"
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene.setdefault("settings", {})["hd2d"] = {
        "structures": [{"id": f"s{i}", "model": m, "x": 0, "y": 0} for i, m in enumerate(models)]}
    scene_path.write_text(json.dumps(scene), encoding="utf-8")
    return root


def _export(game: Path, out: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    import mesh_cli

    capsys.readouterr()
    code = mesh_cli.main(["export", "build", "--repo-root", str(game), "--out", str(out)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_models_outside_assets_packs_are_bundled(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    models = ["assets/models/mygame/hut.glb", "models/elsewhere/tower.glb"]
    game = _game(tmp_path / "game", models, keep=tuple(models))
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    for rel in models:
        assert (tmp_path / "bundle" / rel).read_bytes() == GLB


def test_a_missing_model_refuses_the_export_naming_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", ["models/gone.glb", "assets/models/ok.glb"], keep=("assets/models/ok.glb",))
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0
    assert "models/gone.glb" in said
    assert not (tmp_path / "bundle").exists()
