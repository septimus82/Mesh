"""An exported game kept inside a project (any folder holding bundle_manifest.json) is never a source of models."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from engine import authoring
from engine.hd2d import catalog
from engine.project_scaffold import create_project
from engine.studio_project import Project

pytestmark = pytest.mark.integration

ASSETS = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets"
EXPORT_MODEL = "builds/v1/assets/models/stairs.glb"


def _project(tmp_path: Path) -> Project:
    root = tmp_path / "game"
    create_project(root, "Models", "blank")
    (root / "assets" / "models").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ASSETS / "cottage.glb", root / "assets" / "models" / "cottage.glb")
    export = root / "builds" / "v1"
    (export / "assets" / "models").mkdir(parents=True)
    (export / "bundle_manifest.json").write_text("{}", encoding="utf-8")
    shutil.copyfile(ASSETS / "stairs.glb", export / "assets" / "models" / "stairs.glb")
    deeper = root / "a" / "b" / "c"  # the marker may sit at any depth
    deeper.mkdir(parents=True)
    (deeper / "bundle_manifest.json").write_text("{}", encoding="utf-8")
    shutil.copyfile(ASSETS / "stairs.glb", deeper / "deep_stairs.glb")
    project = Project.open(root, "packs/core_regions/worlds/main.json")
    assert project is not None
    project.edit_scene(lambda s: {**s, "settings": {**(s.get("settings") or {}), "hd2d": {}}}, project.current)
    return project


def test_export_models_are_not_listed_found_or_placed(tmp_path: Path) -> None:
    project = _project(tmp_path)
    assert catalog.glb_files(project.root) == ["assets/models/cottage.glb"]
    assert [a.model for a in catalog.assets(project.root)] == ["assets/models/cottage.glb"]
    assert catalog.find(project.root, "stairs") is None and catalog.find(project.root, "deep_stairs") is None
    before = project.scene(project.current)
    for name in ("stairs", EXPORT_MODEL):  # a bare name found only in the export, and its explicit path
        with pytest.raises(authoring.ChangeError):
            authoring.apply(project, [{"op": "place_structure", "model": name, "x": 160, "y": 160}])
    assert project.scene(project.current) == before
    authoring.apply(project, [{"op": "place_structure", "model": "cottage", "x": 160, "y": 160}])  # the project's own
