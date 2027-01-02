"""Renaming a room (9b): the name Studio shows; the key, the file and what points at them stay; the doors to it follow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine import authoring_session
from engine.project_scaffold import create_project

pytestmark = pytest.mark.integration


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "game"
    create_project(path, "Game", template_id="blank")
    made = authoring_session.apply(path, [{"op": "add_room", "label": "Harbour"}])
    assert made["ok"], made
    return path


def _world(root: Path) -> dict[str, Any]:
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    return json.loads((root / config["world_file"]).read_text(encoding="utf-8"))


def _keys(root: Path) -> tuple[str, str]:
    scenes = _world(root)["scenes"]
    harbour = next(k for k, v in scenes.items() if v.get("label") == "Harbour")
    return next(k for k in scenes if k != harbour), harbour


def _room(root: Path, key: str) -> dict[str, Any]:
    return json.loads((root / _world(root)["scenes"][key]["path"]).read_text(encoding="utf-8"))


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and ".mesh" not in p.parts}


def _linked(root: Path) -> tuple[str, str]:
    start, harbour = _keys(root)
    done = authoring_session.apply(root, [{"op": "link_rooms", "key_a": start, "at_a": [96, 96], "key_b": harbour}])
    assert done["ok"], done
    return start, harbour


def _rename(root: Path, key: str, label: str, **kw: Any) -> dict[str, Any]:
    return authoring_session.apply(root, [{"op": "rename_room", "key": key, "label": label}], **kw)


def test_the_label_the_room_name_and_the_doors_change_and_the_key_and_file_do_not(root: Path) -> None:
    start, harbour = _linked(root)
    path = _world(root)["scenes"][harbour]["path"]
    done = _rename(root, harbour, "Old Harbour")
    assert done["ok"], done
    world = _world(root)
    assert world["scenes"][harbour]["label"] == "Old Harbour" and world["scenes"][harbour]["path"] == path
    assert _room(root, harbour)["name"] == "Old Harbour"
    names = {e.get("name") for e in _room(root, start)["entities"]} | {e.get("name") for e in _room(root, harbour)["entities"]}
    assert "Door to Old Harbour" in names and "Door to Harbour" not in names and "Arrival from Harbour" not in names


def test_without_the_doors_tick_the_doors_stay(root: Path) -> None:
    start, harbour = _linked(root)
    done = authoring_session.apply(root, [{"op": "rename_room", "key": harbour, "label": "Old Harbour", "doors": False}])
    assert done["ok"], done
    assert "Door to Harbour" in {e.get("name") for e in _room(root, start)["entities"]}


def test_a_door_something_uses_keeps_its_old_name_and_says_so(root: Path) -> None:
    start, harbour = _linked(root)
    (root / "main.py").write_text("find('Door to Harbour')\n", encoding="utf-8")
    done = _rename(root, harbour, "Old Harbour")
    assert done["ok"], done
    door = next(e for e in _room(root, start)["entities"] if e.get("tag") == "door")
    assert (door["name"], door["mesh_name"]) == ("Door to Old Harbour", "Door to Harbour")
    assert "main.py goes on finding it as 'Door to Harbour'" in " ".join(done["warnings"])


def test_an_empty_or_duplicate_name_is_refused_and_nothing_is_written(root: Path) -> None:
    start, harbour = _linked(root)
    before = _files(root)
    own = _world(root)["scenes"][start]["label"]
    for bad in ("  ", "a\nb", "x" * 81, own, own.upper()):
        refused = _rename(root, harbour, bad)
        assert not refused["ok"], bad
        assert _files(root) == before  # (byte for byte)
    assert _rename(root, harbour, "HARBOUR")["ok"]  # (only its own capitals)


def test_a_door_that_leads_elsewhere_keeps_its_name(root: Path) -> None:
    start, harbour = _linked(root)
    room = _room(root, start)
    room["entities"].append({"id": "odd", "name": "Door to Harbour", "tag": "door", "x": 10.0, "y": 10.0})
    (root / _world(root)["scenes"][start]["path"]).write_text(json.dumps(room), encoding="utf-8")
    assert _rename(root, harbour, "Old Harbour")["ok"]
    assert next(e for e in _room(root, start)["entities"] if e["id"] == "odd")["name"] == "Door to Harbour"


def test_one_undo_step_puts_everything_back(root: Path) -> None:
    from engine.studio_project import Project

    start, harbour = _linked(root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    project = Project.open(root, config["world_file"])
    assert project is not None
    steps = len(project._undo)
    project.rename_room(harbour, "Old Harbour")
    assert len(project._undo) == steps + 1 and project.label(harbour) == "Old Harbour"
    project.undo()
    assert project.label(harbour) == "Harbour"
    assert "Door to Harbour" in {e.get("name") for e in project.scene(start)["entities"]}
