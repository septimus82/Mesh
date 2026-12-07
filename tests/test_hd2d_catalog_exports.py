"""An exported game kept inside a project (any folder holding bundle_manifest.json) is never a source of models."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine import authoring
from engine.hd2d import catalog, glb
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


def _scene_with_structure(root: Path, model: str) -> Path:
    scene = next((root / "packs" / "core_regions" / "scenes").glob("*.json"))
    data = json.loads(scene.read_text(encoding="utf-8"))
    data.setdefault("settings", {})["hd2d"] = {"structures": [{"id": "old_house", "model": model, "x": 64, "y": 64}]}
    scene.write_text(json.dumps(data), encoding="utf-8")
    return scene


def test_doctor_warns_for_a_structure_already_pointing_into_an_export(tmp_path: Path) -> None:
    project = _project(tmp_path)
    scene = _scene_with_structure(project.root, EXPORT_MODEL)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "MESH_USER_DIR": str(tmp_path / "u"),
           "MESH_PROJECTS_PATH": str(tmp_path / "u" / "p.json"), "MESH_PROJECTS_DIR": str(tmp_path / "u" / "pr"),
           "MESH_RUNTIME_SETTINGS_PATH": str(tmp_path / "u" / "rs.json")}
    out = subprocess.run([sys.executable, "-m", "mesh_cli", "doctor"], cwd=project.root, env=env, capture_output=True,
                         text=True, timeout=300).stdout
    line = next((ln for ln in out.splitlines() if "old_house" in ln), "")
    assert scene.name in line and EXPORT_MODEL in line and "project's own copy" in line, out
    _scene_with_structure(project.root, "assets/models/cottage.glb")
    out = subprocess.run([sys.executable, "-m", "mesh_cli", "doctor"], cwd=project.root, env=env, capture_output=True,
                         text=True, timeout=300).stdout
    assert "old_house" not in out


def test_a_link_into_an_export_is_caught(tmp_path: Path) -> None:
    project = _project(tmp_path)
    link = project.root / "assets" / "models" / "linked.glb"
    try:
        link.symlink_to(project.root / EXPORT_MODEL)
    except OSError:
        pytest.skip("symlinks need privileges on this machine")
    assert glb.in_export_folder(project.root, "assets/models/linked.glb")


def test_a_path_outside_the_project_is_never_in_its_export_folder(tmp_path: Path) -> None:
    outer = tmp_path / "outer"
    (outer / "game").mkdir(parents=True)
    (outer / "bundle_manifest.json").write_text("{}", encoding="utf-8")  # a marker in the project's parent
    (outer / "x.glb").write_bytes(b"")
    root = outer / "game"
    assert not glb.in_export_folder(root, "../x.glb")
    assert not glb.in_export_folder(root, str(outer / "x.glb"))
    assert glb.export_model_warnings(root, {"settings": {"hd2d": {"structures": [{"model": "../x.glb"}]}}}, "S") == []
