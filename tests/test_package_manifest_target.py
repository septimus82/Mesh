"""``mesh package-player --manifest PATH`` never replaces a file that isn't an earlier package-player manifest, and
writes the manifest only after the package is published. Disposable folders only (``tmp_path``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.runtime_only import DEFAULT_SMOKE_SCENE
from engine.tooling import export_bundle as eb
from mesh_cli import player_package as pp
from mesh_cli.main import main

pytestmark = [pytest.mark.integration]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "work" / "repo"
    for rel, text in {"engine/__init__.py": "", "engine/runtime.py": "A = 1\n", "engine/editor/tool.py": "",
                      "mesh_cli/__init__.py": "", DEFAULT_SMOKE_SCENE: "{}\n"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setattr(pp, "_resolve_repo_root", lambda start: root)
    return root


def _package(out: Path, manifest: Path | None = None) -> int:
    return int(main(["package-player", "--out", str(out)] + (["--manifest", str(manifest)] if manifest else [])))


def test_an_unrelated_file_at_the_manifest_path_is_refused_and_untouched(
        project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    important = tmp_path / "neighbour" / "important.json"
    important.parent.mkdir()
    important.write_bytes(b'{"user": "data"}\n')
    out = tmp_path / "out" / "pkg"
    assert _package(out, important) == 1
    assert important.read_bytes() == b'{"user": "data"}\n'
    assert not out.exists()
    assert "not an earlier package-player manifest" in capsys.readouterr().out


def test_a_manifest_path_that_is_a_folder_or_not_json_is_refused(project: Path, tmp_path: Path) -> None:
    junk = tmp_path / "junk.json"
    junk.write_bytes(b"not json")
    folder = tmp_path / "folder"
    folder.mkdir()
    assert _package(tmp_path / "o1", junk) == 1 and junk.read_bytes() == b"not json"
    assert _package(tmp_path / "o2", folder) == 1 and folder.is_dir()


def test_an_earlier_manifest_is_replaced_and_the_paths_are_printed(
        project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    manifest = tmp_path / "neighbour" / "m.json"
    for _ in range(2):  # (the second run replaces the first run's manifest)
        assert _package(tmp_path / "out" / "pkg", manifest) == 0
    assert json.loads(manifest.read_text(encoding="utf-8"))["created_by"] == "mesh_cli package-player"
    shown = capsys.readouterr().out
    assert str(manifest) in shown and str(tmp_path / "out" / "pkg") in shown


def test_a_manifest_inside_the_output_still_works(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "pkg"
    assert _package(out, out / "manifest.json") == 0
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["schema_version"] == 1


def test_a_failed_build_writes_no_manifest_and_keeps_the_old_one(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = tmp_path / "neighbour" / "m.json"
    assert _package(tmp_path / "pkg", manifest) == 0
    old = manifest.read_bytes()

    def failing(*args: object, **kwargs: object) -> object:
        raise OSError("disk full (injected)")

    monkeypatch.setattr(eb, "seal_bundle", failing)  # (fails after the build wrote its manifest)
    assert _package(tmp_path / "pkg", manifest) == 1
    assert manifest.read_bytes() == old
    fresh = tmp_path / "neighbour" / "fresh.json"
    assert _package(tmp_path / "pkg2", fresh) == 1
    assert not fresh.exists()


def test_the_default_manifest_is_still_written_into_the_package(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "pkg"
    assert _package(out) == 0
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["created_by"] == "mesh_cli package-player"
