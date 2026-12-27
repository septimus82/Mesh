"""TD3-T3d U1: Mesh Studio's HD-2D model library (``engine.studio_models.ModelLibrary``) on a real project, with a
fake Studio and view (no window, no GL): a model's facts (good, missing, damaged file), the browser's search, the
import form's checks, and a reimport the room can't use putting the previous files back."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import studio_models
from engine.hd2d import catalog
from engine.project_scaffold import create_project
from engine.studio_inspector import LazyRow
from engine.studio_project import Project

pytestmark = [pytest.mark.fast, pytest.mark.usefixtures("previews_drawn_once")]

ASSETS = Path(__file__).resolve().parents[1] / "tooling" / "hd2d_assets"
COTTAGE, COTTAGE_V2, STAIRS, CROSSING = (ASSETS / f"{n}.glb" for n in ("cottage", "cottage_v2", "stairs", "stone_crossing"))


class Rows(list):  # a panel's rows (and a row's widgets), as Studio's panels hold them
    def add(self, widget: Any) -> Any:
        self.append(widget)
        return widget


def _texts(rows: list[Any]) -> list[str]:
    out = []
    for w in rows:
        if isinstance(w, list):
            out += _texts(w)
        elif isinstance(w, LazyRow):
            out.append(f"row:{w.make.args[1]}")
        elif isinstance(w, SimpleNamespace) and hasattr(w, "text"):
            out.append(w.text)
    return out


def _buttons(rows: list[Any]) -> list[SimpleNamespace]:
    return [b for w in rows for b in (_buttons(w) if isinstance(w, list) else [w] if hasattr(w, "action") else [])]


def _button(rows: list[Any], text: str) -> SimpleNamespace:
    found = [b for b in _buttons(rows) if b.text == text]
    assert len(found) == 1, f"no one button {text!r} in {_texts(rows)}"
    return found[0]


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> studio_models.ModelLibrary:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    studio = SimpleNamespace(project=project, window=SimpleNamespace(hd2d_error=None), panel="inspect", panel_scroll=3,
                             _images={}, _thumbs=[], _textures={}, said=[], rebuilds=0, reloads=0)
    studio._label = lambda text, **kw: SimpleNamespace(text=text, **kw)
    studio._button = lambda text, action, **kw: SimpleNamespace(text=text, action=action, disabled=kw.get("disabled", False))
    studio._field = lambda text, commit, **kw: SimpleNamespace(field=text, commit=commit, key=kw.get("key"))
    studio._labeled = lambda rows, label, field, width: rows.add(SimpleNamespace(text=label, field=field))
    studio._flush_fields = lambda: True
    studio._say = lambda text, ok=True: studio.said.append((text, ok))

    def rebuild() -> None:
        studio.rebuilds += 1

    def reload() -> None:
        studio.reloads += 1

    studio._rebuild, studio._reload = rebuild, reload
    placed: list[tuple[Any, ...]] = []
    view = SimpleNamespace(studio=studio, structures=lambda: [], placed=placed,
                           start_placing=lambda *args: placed.append(args),
                           _button=lambda text, action, tip, **kw: studio._button(text, action, **kw))
    monkeypatch.setattr(studio_models, "_row", Rows)
    monkeypatch.setattr(studio_models.gui, "UISpace", lambda **kw: SimpleNamespace(**kw))
    return studio_models.ModelLibrary(view)  # type: ignore[arg-type]


def _art(tmp_path: Path, src: Path, name: str | None = None) -> Path:
    folder = tmp_path / "blender_exports"
    folder.mkdir(exist_ok=True)
    out = folder / (name or src.name)
    out.write_bytes(src.read_bytes())
    return out


def test_facts_of_a_good_a_missing_and_a_damaged_model(library: studio_models.ModelLibrary) -> None:
    root = Path(library.studio.project.root)
    for src in (COTTAGE, STAIRS, CROSSING):
        catalog.import_model(root, src)
    good, missing, damaged = (library._asset(i) for i in ("cottage", "stairs", "stone_crossing"))
    report, problem = library.facts(good)
    assert problem is None and report is not None and report.lines()
    assert library.facts(good)[0] is report, "read once per version of the file"
    (root / missing.model).unlink()
    assert library.facts(missing) == (None, f"The file {missing.model} is missing: reimport it, or put it back.")
    (root / damaged.model).write_bytes(CROSSING.read_bytes()[:400])
    report, problem = library.facts(damaged)
    assert report is None and problem and "damaged" in problem


def test_the_search_shows_only_matching_models(library: studio_models.ModelLibrary) -> None:
    root = Path(library.studio.project.root)
    catalog.import_model(root, COTTAGE, name="Cottage", category="Buildings")
    catalog.import_model(root, STAIRS, name="Stairs", category="Paths")
    catalog.import_model(root, CROSSING, name="Stone Crossing", category="Paths", notes="over the brook")
    library.open_models()
    assert (library.studio.panel, library.studio.panel_scroll) == ("structures", 0)

    def shown(text: str) -> list[str]:
        library.set_model_filter(text)
        rows = Rows()
        library.models_panel(rows, 300)
        return [t for t in _texts(rows) if t.startswith("row:") or t.startswith("No model")]

    assert shown("") == ["row:Cottage", "row:Stairs", "row:Stone Crossing"]
    assert shown("  PATHS ") == ["row:Stairs", "row:Stone Crossing"] and library.model_filter == "PATHS"
    assert shown("brook stone") == ["row:Stone Crossing"], "every word, in the name, category, id or notes"
    assert shown("castle") == ["No model matches 'castle'."]
    library.studio.panel_scroll = 5
    library.choose_model("stairs")
    rows = Rows()
    library.models_panel(rows, 300)
    assert library.studio.panel_scroll == 0 and "Stairs" in _texts(rows) and "row:Cottage" not in _texts(rows)
    _button(rows, "Place in scene").action()
    assert library.view.placed == [("assets/models/stairs.glb", 0.0, 1.0)]  # type: ignore[attr-defined]


def test_the_import_form_checks_the_file_before_importing(library: studio_models.ModelLibrary, tmp_path: Path) -> None:
    junk = _art(tmp_path, COTTAGE, "junk.glb")
    junk.write_bytes(b"not a model")
    library.set_import_path(f'  "{junk}" ')
    assert library.import_form["path"] == str(junk) and library.import_form["name"] == "Junk"
    rows = Rows()
    library.import_panel(rows, 300)
    assert _button(rows, "Import").disabled and any("not a GLB" in t for t in _texts(rows))

    good = _art(tmp_path, COTTAGE, "my_cottage.glb")
    library.import_form["name"] = ""
    library.set_import_path(str(good))
    rows = Rows()
    library.import_panel(rows, 300)
    assert library.import_form["name"] == "My Cottage" and not _button(rows, "Import").disabled
    assert "It becomes assets/models/my_cottage.glb." in _texts(rows)
    _button(rows, "Import").action()
    root = Path(library.studio.project.root)
    assert (root / "assets/models/my_cottage.glb").read_bytes() == COTTAGE.read_bytes()
    assert library.chosen_model == "my_cottage" and library.import_form["path"] == "" and library.studio.panel == "structures"
    assert library.studio.said[-1][0].startswith("Imported My Cottage as assets/models/my_cottage.glb.")

    library.set_import_path(str(good))  # the same file again
    rows = Rows()
    library.import_panel(rows, 300)
    assert _button(rows, "Import").disabled and "Already imported as 'my_cottage'." in _texts(rows)


@pytest.mark.parametrize("room_refuses", [True, False])
def test_a_reimport_the_room_cant_use_puts_the_previous_files_back(library: studio_models.ModelLibrary, tmp_path: Path,
                                                                   room_refuses: bool) -> None:
    root = Path(library.studio.project.root)
    catalog.import_model(root, _art(tmp_path, COTTAGE))
    before = {rel: (root / rel).read_bytes() for rel in ("assets/models/cottage.glb", "assets/models/previews/cottage.png",
                                                         catalog.CATALOG)}
    studio = library.studio

    def reload() -> None:  # the room is rebuilt from the new file; it refuses it the first time
        studio.reloads += 1
        studio.window.hd2d_error = "a wall cuts the door" if room_refuses and studio.reloads == 1 else None

    studio._reload = reload
    library.open_reimport("cottage")
    assert studio.panel == "reimport_model" and library.reimport_form["id"] == "cottage"
    library.set_reimport_path(f'"{COTTAGE_V2}"')
    library.reimport_now()
    after = {rel: (root / rel).read_bytes() for rel in before}
    if room_refuses:
        assert after == before, "every previous byte is back"
        assert studio.reloads == 2 and studio.said[-1] == (
            "The room couldn't use the new Cottage (a wall cuts the door); the previous version is back.", False)
    else:
        assert after["assets/models/cottage.glb"] == COTTAGE_V2.read_bytes() and studio.reloads == 1
        assert studio.panel == "structures" and studio.said[-1][0].startswith("Reimported Cottage: ")


def test_the_views_models_button_opens_the_library() -> None:
    from engine.studio_hd2d import Hd2dView

    made: list[Any] = []
    library = SimpleNamespace(open_models=lambda: None)
    view = SimpleNamespace(library=library, studio=SimpleNamespace(panel="inspect"),
                           _button=lambda text, action, tip, **kw: made.append((text, action)))
    Hd2dView.models_button(view, Rows(), 200)  # type: ignore[arg-type]
    assert made == [("Models...", library.open_models)]


def test_opening_models_reads_the_catalogue_again(library: studio_models.ModelLibrary) -> None:
    """REVIEW_979 B1: "Models..." reads the catalogue again: a model imported since (by an AI tool, by hand) is listed."""
    root = Path(library.studio.project.root)
    catalog.import_model(root, COTTAGE)
    library.open_models()
    assert [a.id for a in library.models()] == ["cottage"]
    catalog.import_model(root, STAIRS)
    assert [a.id for a in library.models()] == ["cottage"], "read once per visit"
    library.open_models()  # closed ...
    library.open_models()  # ... and opened again
    assert sorted(a.id for a in library.models()) == ["cottage", "stairs"]


def test_place_in_scene_uses_the_model_s_default_turn_and_scale(library: studio_models.ModelLibrary) -> None:
    """REVIEW_979 B2: the model follows the mouse turned and scaled as its catalogue entry says."""
    root = Path(library.studio.project.root)
    catalog.import_model(root, STAIRS)
    catalog.set_properties(root, "stairs", rotation=90, scale=2.5)
    library.open_models()
    library.choose_model("stairs")
    rows = Rows()
    library.models_panel(rows, 300)
    _button(rows, "Place in scene").action()
    assert library.view.placed == [("assets/models/stairs.glb", 90.0, 2.5)]  # type: ignore[attr-defined]
