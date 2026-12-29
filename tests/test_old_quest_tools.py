"""The old quest tools (``apply_ops``: ``edit_quest``, ``delete_quest_definition``) agree with the rest (audit of 2026-12-29).

The id inside a quest decides, in an object-form file as in a list; a name only when no quest has that id. A quest an
object still gives is kept, however the quests file's path is written. A project that can't be read is refused, naming
the file, with nothing written, and so is the modern way (``apply_changes``, ``read_project``, dry runs). A quest an
object names that nobody has is a warning of ``validate_scene`` and ``mesh validate``. Every refusal leaves the files
byte for byte as they were.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from engine.mcp_server import tools
from engine.project_scaffold import create_project

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]
ROOM = "packs/core_regions/scenes/start.json"
WORLD = "packs/core_regions/worlds/main.json"
QUESTS = "assets/data/quests.json"
STEPS = [{"id": "a", "title": "A"}]
SAME_KEYS = {"quests": {"wolf": {"id": "crab", "title": "Crab Hunt", "stages": STEPS},
                        "hunt": {"id": "wolf", "title": "Wolf Hunt", "stages": STEPS}}}
LISTED = {"quests": [{"id": "wolf", "title": "Wolf", "stages": STEPS}, {"id": "o", "title": "O", "stages": STEPS}]}
TITLED = {"quests": [{"id": "crab", "title": "wolf", "stages": STEPS}, {"id": "wolf", "title": "Wolf", "stages": STEPS}]}


def _project(tmp_path: Path, name: str, quests: dict[str, Any], giver: str | None = None) -> Path:
    root = tmp_path / name
    create_project(root, "Game", template_id="blank")
    (root / QUESTS).parent.mkdir(parents=True, exist_ok=True)
    (root / QUESTS).write_bytes(json.dumps(quests).encode("utf-8"))
    if giver:
        room = json.loads((root / ROOM).read_text(encoding="utf-8"))
        room["entities"].append({"id": "elder", "name": "Elder", "x": 50, "y": 50, "sprite": "", "behaviours": ["QuestGiver"],
                                 "behaviour_config": {"QuestGiver": {"quest_id": giver}}})
        (root / ROOM).write_bytes(json.dumps(room).encode("utf-8"))
    return root


def _ids(root: Path) -> list[str]:
    found = json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]
    return [v["id"] for v in (found.values() if isinstance(found, dict) else found)]


def _digest(root: Path) -> dict[str, str]:
    files = [p for p in sorted(root.rglob("*")) if p.is_file() and ".mesh" not in p.parts]
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def _delete(root: Path, quest: str, **extra: Any) -> dict[str, Any]:
    return tools.apply_ops([{"type": "delete_quest_definition", "quest_id": quest, **extra}], root=str(root))


def _text(result: Any) -> str:
    return json.dumps(result, default=str)


@pytest.mark.fast
def test_the_id_decides_for_edit_and_delete_in_an_object_form_file(tmp_path: Path) -> None:
    root = _project(tmp_path, "edit", SAME_KEYS)
    assert tools.inspect_quest("wolf", root=str(root))["title"] == "Wolf Hunt"
    tools.apply_ops([{"type": "edit_quest", "quest_id": "wolf", "patch": {"description": "X"}}], root=str(root))
    held = json.loads((root / QUESTS).read_text(encoding="utf-8"))["quests"]
    assert held["hunt"].get("description") == "X" and "description" not in held["wolf"]
    root = _project(tmp_path, "delete", SAME_KEYS)
    assert _delete(root, "wolf")["ok"] is True
    assert _ids(root) == ["crab"]


def test_the_id_decides_in_a_list_whose_titles_clash(tmp_path: Path) -> None:
    root = _project(tmp_path, "list", TITLED)
    assert _delete(root, "wolf")["ok"] is True
    assert _ids(root) == ["crab"]


def test_a_name_reaches_the_quest_when_no_quest_has_that_id(tmp_path: Path) -> None:
    root = _project(tmp_path, "name", {"quests": {"hunt": {"id": "wolf", "title": "Wolf Hunt", "stages": STEPS}}})
    assert _delete(root, "hunt")["ok"] is True
    assert _ids(root) == []


@pytest.mark.parametrize("spelled", [None, "./" + QUESTS, QUESTS.replace("/", "\\"), "ABS"])
def test_a_quest_an_object_gives_is_kept_however_the_path_is_written(tmp_path: Path, spelled: str | None) -> None:
    root = _project(tmp_path, "used", LISTED, giver="wolf")
    extra = {} if spelled is None else {"quests_path": str(root / QUESTS) if spelled == "ABS" else spelled}
    before = _digest(root)
    result = _delete(root, "wolf", **extra)
    assert result["ok"] is False and "still used" in _text(result)
    assert _digest(root) == before


def test_a_quest_an_object_gives_is_kept_whatever_the_case(tmp_path: Path) -> None:
    root = _project(tmp_path, "case", LISTED, giver="wolf")
    before = _digest(root)
    if os.path.normcase("A") == "a":  # (a case-insensitive file system: the same file; elsewhere it is another one)
        assert _delete(root, "wolf", quests_path="ASSETS/Data/QUESTS.json")["ok"] is False
    assert _digest(root) == before


def test_another_quests_file_stays_allowed(tmp_path: Path) -> None:
    root = _project(tmp_path, "other", LISTED, giver="wolf")
    (root / "assets/data/more.json").write_bytes(json.dumps(LISTED).encode("utf-8"))
    own = _digest(root)[QUESTS]
    assert _delete(root, "wolf", quests_path="assets/data/more.json")["ok"] is True
    assert _digest(root)[QUESTS] == own


def _damage(root: Path, what: str) -> str:
    target = {"config": "config.json", "world": WORLD, "room": ROOM}[what]
    (root / target).write_bytes(b"{ damaged")
    return target


@pytest.mark.parametrize("what", ["config", "world", "room"])
def test_a_project_that_cant_be_read_refuses_naming_the_file(tmp_path: Path, what: str) -> None:
    root = _project(tmp_path, what, LISTED, giver="wolf")
    target = _damage(root, what)
    before = _digest(root)
    result = _delete(root, "wolf")
    assert result["results"][0]["ok"] is False and Path(target).name in _text(result["results"][0]["message"]) and "Change 0" not in _text(result)
    assert _digest(root) == before
    mixed = tools.apply_ops([{"type": "delete_quest_definition", "quest_id": "wolf"},
                             {"type": "edit_quest", "quest_id": "o", "patch": {"description": "Y"}}], root=str(root))
    assert [r["ok"] for r in mixed["results"]] == [False, True] and "wolf" in _ids(root)


def test_a_folder_that_is_no_project_keeps_todays_behaviour(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    (folder / QUESTS).parent.mkdir(parents=True)
    (folder / QUESTS).write_bytes(json.dumps(LISTED).encode("utf-8"))
    assert _delete(folder, "wolf")["ok"] is True
    assert _ids(folder) == ["o"]


@pytest.mark.parametrize("what", ["config", "world", "room"])
def test_the_modern_way_refuses_a_project_that_cant_be_read(tmp_path: Path, what: str) -> None:
    root = _project(tmp_path, f"modern_{what}", LISTED)
    target = _damage(root, what)
    before = _digest(root)
    for dry in (False, True):
        refused = tools.apply_changes([{"op": "remove_quest", "quest_id": "o"}], root=str(root), dry_run=dry)
        assert refused["ok"] is False and refused["reason"] == "invalid_change" and refused["written"] == []
        assert Path(target).name in refused["message"]
    assert tools.read_project(root=str(root))["ok"] is False
    assert _digest(root) == before


def _validated(root: Path) -> list[str]:
    result = tools.validate_scene(root=str(root))
    assert result["ok"] is True
    return [w for w in result["data"]["warnings"] if "names the quest" in w]


def test_validation_says_a_quest_nobody_has_and_the_cli_says_the_same(tmp_path: Path) -> None:
    root = _project(tmp_path, "gone", LISTED, giver="wolf")
    assert _validated(root) == []
    quests = json.loads((root / QUESTS).read_text(encoding="utf-8"))
    quests["quests"] = [q for q in quests["quests"] if q["id"] != "wolf"]
    (root / QUESTS).write_bytes(json.dumps(quests).encode("utf-8"))
    said = _validated(root)
    assert len(said) == 1 and "'wolf'" in said[0] and "Elder" in said[0]
    ran = subprocess.run([sys.executable, "-m", "mesh_cli", "validate", ROOM], cwd=root, capture_output=True, text=True,
                         timeout=300, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert ran.returncode == 0 and "names the quest 'wolf'" in ran.stdout


def test_validation_names_only_exact_references(tmp_path: Path) -> None:
    root = _project(tmp_path, "exact", LISTED)
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    room["entities"].append({"id": "gate", "name": "Gate", "x": 1, "y": 1, "sprite": "", "behaviours": ["Interactable"],
                             "behaviour_config": {"Interactable": {"requires_flag": "quest_ghost_done", "quest": "ghost"}}})
    (root / ROOM).write_bytes(json.dumps(room).encode("utf-8"))
    assert _validated(root) == []


def _world_path(root: Path) -> Path:
    return root / WORLD


def test_a_world_scene_key_is_not_silently_given_another_path(tmp_path: Path) -> None:
    root = _project(tmp_path, "world", LISTED)
    key = next(iter(json.loads(_world_path(root).read_text(encoding="utf-8"))["scenes"]))
    before = _digest(root)
    same = tools.apply_ops([{"type": "add_world_scene", "scene_key": key, "path": ROOM}], root=str(root))
    assert same["results"][0]["ok"] is True and _digest(root) == before
    other = tools.apply_ops([{"type": "add_world_scene", "scene_key": key, "path": "scenes/other.json"}], root=str(root))
    assert other["results"][0]["ok"] is False and key in other["results"][0]["message"] and _digest(root) == before
    new = tools.apply_ops([{"type": "add_world_scene", "scene_key": "fresh", "path": "scenes/fresh.json"}], root=str(root))
    assert new["results"][0]["ok"] is True
    linked = tools.apply_ops([{"type": "link_world_scenes", "from_key": key, "to_key": "nowhere"}], root=str(root))
    assert linked["results"][0]["ok"] is True and "no scene 'nowhere'" in linked["results"][0]["message"]


def test_two_cutscenes_with_one_id_refuse_update_and_delete(tmp_path: Path) -> None:
    root = _project(tmp_path, "cuts", LISTED)
    step = {"type": "wait", "duration": 1}
    (root / "cutscenes.json").write_bytes(json.dumps({"cutscenes": [{"id": "c", "steps": [step]}, {"id": "c", "steps": [step]},
                                                                   {"id": "d", "steps": [step]}]}).encode("utf-8"))
    before = _digest(root)
    for op in ({"type": "update_cutscene", "id": "c", "steps": [step, step]},
               {"type": "delete_cutscene", "id": "c"}):
        result = tools.apply_ops([op], root=str(root))["results"][0]
        assert result["ok"] is False and "2 cutscenes are called 'c'" in result["message"]
        assert _digest(root) == before
    assert tools.apply_ops([{"type": "delete_cutscene", "id": "d"}], root=str(root))["results"][0]["ok"] is True
