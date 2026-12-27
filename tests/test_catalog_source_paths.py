"""G1-5: the model catalogue stored the maker's full path of the .glb it was imported from, which whoever gets the
project folder then reads (and an export has no such path). It is stored relative to the project when inside, as
``~/...`` under the person's own folder; an older catalogue's full path still reimports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.hd2d import catalog

pytestmark = [pytest.mark.fast, pytest.mark.usefixtures("previews_drawn_once")]

COTTAGE = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets" / "cottage.glb"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    assert Path.home() == folder
    return folder


def _entry(project: Path) -> dict[str, Any]:
    source: dict[str, Any] = json.loads((project / catalog.CATALOG).read_text(encoding="utf-8"))["models"][0]["source"]
    return source


def _project(home: Path) -> Path:
    project = home / "games" / "mine"
    project.mkdir(parents=True)
    return project


def test_a_model_from_the_persons_folder_is_stored_with_a_tilde(home: Path) -> None:
    project = _project(home)
    source = home / "blender" / "cottage.glb"
    source.parent.mkdir()
    source.write_bytes(COTTAGE.read_bytes())
    catalog.import_model(project, source)
    assert _entry(project)["file"] == "~/blender/cottage.glb"
    assert str(home) not in json.dumps(_entry(project))
    assert Path(catalog.source_path(project, _entry(project))) == source


def test_a_model_from_inside_the_project_is_stored_relative_to_it(home: Path) -> None:
    project = _project(home)
    source = project / "art" / "cottage.glb"
    source.parent.mkdir()
    source.write_bytes(COTTAGE.read_bytes())
    catalog.import_model(project, source, pixels="closest")
    assert _entry(project)["file"] == "art/cottage.glb"
    assert Path(catalog.source_path(project, _entry(project))) == source


def test_a_model_from_elsewhere_keeps_its_path(home: Path, tmp_path: Path) -> None:
    project = _project(home)
    source = tmp_path / "elsewhere" / "cottage.glb"
    source.parent.mkdir()
    source.write_bytes(COTTAGE.read_bytes())
    catalog.import_model(project, source)
    assert _entry(project)["file"] == str(source)


def test_reimport_follows_each_form_of_the_stored_path_and_an_older_full_path(home: Path) -> None:
    project = _project(home)
    source = home / "blender" / "cottage.glb"
    source.parent.mkdir()
    source.write_bytes(COTTAGE.read_bytes())
    asset = catalog.import_model(project, source)
    assert catalog.plan_reimport(project, asset.id).inspection.ok, "from '~/blender/cottage.glb'"
    path = project / catalog.CATALOG
    doc = json.loads(path.read_text(encoding="utf-8"))
    for stored in (str(source), "../../blender/cottage.glb"):  # (an older catalogue's full path; a path from the project)
        doc["models"][0]["source"]["file"] = stored
        path.write_bytes(json.dumps(doc).encode("utf-8"))
        assert catalog.plan_reimport(project, asset.id).inspection.ok, stored
    catalog.reimport_model(project, asset.id)
    assert _entry(project)["file"] == "~/blender/cottage.glb", "a reimport writes the new form"


def test_a_model_from_outside_the_project_and_the_home_keeps_its_full_path_even_if_typed_relative(
        home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(home)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "cot.glb").write_bytes(COTTAGE.read_bytes())
    monkeypatch.chdir(elsewhere)
    catalog.import_model(project, "cot.glb")
    assert Path(str(_entry(project)["file"])).is_absolute(), "not left relative: it would be looked for in the project"
    assert catalog.plan_reimport(project, "cot").inspection.ok


def test_the_reimport_form_shows_the_path_to_open_not_the_stored_one(home: Path) -> None:
    from types import SimpleNamespace

    from engine import studio_models

    project = _project(home)
    source = home / "blender" / "cottage.glb"
    source.parent.mkdir()
    source.write_bytes(COTTAGE.read_bytes())
    catalog.import_model(project, source)
    studio = SimpleNamespace(project=SimpleNamespace(root=project, model_assets=lambda: catalog.assets(project)),
                             _flush_fields=lambda: True, _rebuild=lambda: None, panel="inspect", panel_scroll=3)
    view: Any = SimpleNamespace(studio=studio)
    library = studio_models.ModelLibrary(view)
    library.open_reimport("cottage")
    assert Path(library.reimport_form["path"]) == source and studio.panel == "reimport_model"
