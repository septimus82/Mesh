"""`mesh plan test-ai` and `plan test --sandbox` try a plan on a copy of the project: whatever file the plan names, by a
full path, with "..", or through a link, nothing outside the copy is written. Only a door's target may be elsewhere."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import mesh_cli
from engine.paths import reset_path_caches

pytestmark = pytest.mark.integration  # (projects in temporary folders)

ROOM = {"entities": [{"name": "Guide", "x": 1, "y": 1}], "settings": {}}
WORLD = {"scenes": {"attic": {"path": "scenes/attic.json"}, "a_hub": {"path": "a"}, "a_interior": {"path": "b"}}, "links": []}
# every action that takes a file, with the setting that names it, and the rest it needs
ACTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "init_pack": ("path", {"id": "p"}),
    "create_scene": ("path", {"template": "topdown"}),
    "create_quest": ("path", {"id": "q", "title": "Q", "type": "fetch"}),
    "polish_scene": ("path", {}),
    "add_npc": ("scene_path", {"role": "guard"}),
    "add_transition": ("scene_path", {"target_scene": "packs/core_regions/scenes/start.json"}),
    "add_puzzle_switch_door": ("scene_path", {"switch": {"x": 1, "y": 1}, "door": {"x": 2, "y": 2}, "reward": {"x": 3, "y": 3},
                                              "id_prefix": "p"}),
    "add_npc_dialogue": ("scene_path", {"npc_name": "Guide", "lines": ["Hi"]}),
    "validate": ("scene_path", {}),
    "wire_world": ("world_path", {"scene_path": "scenes/new.json", "scene_id": "new"}),
    "auto_wire_transitions": ("world_path", {}),
}
COMMANDS = {"test-ai": ["plan", "test-ai", "plan.json"], "sandbox": ["plan", "test", "plan.json", "--sandbox"],
            "sandbox-full": ["plan", "test", "plan.json", "--sandbox-full"]}


@pytest.fixture
def game(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    from engine.project_scaffold import create_project

    create_project(tmp_path / "game", "game")
    (tmp_path / "game" / "scenes").mkdir(exist_ok=True)
    (tmp_path / "theirs").mkdir()
    (tmp_path / "temp").mkdir()  # (where the sandbox is made: what a plan leaves beside it shows)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    monkeypatch.chdir(tmp_path / "game")
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    reset_path_caches()
    yield tmp_path / "game"
    reset_path_caches()


def _state(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {p.relative_to(folder).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _plan(game: Path, kind: str, name: str, **more: Any) -> None:
    key, rest = ACTIONS[kind]
    actions = [{"type": kind, "description": kind, "args": {**rest, key: name, **more}}]
    (game / "plan.json").write_text(json.dumps({"wizard": "ai", "version": 1, "inputs": {}, "actions": actions}), encoding="utf-8")


def _their_file(tmp_path: Path, kind: str) -> Path:
    """A real file outside the project that the action could work on."""
    if kind == "init_pack":
        (tmp_path / "theirs" / "pack").mkdir()
        return tmp_path / "theirs" / "pack" / "manifest.json"
    file = tmp_path / "theirs" / "file.json"
    file.write_text(json.dumps(WORLD if ACTIONS[kind][0] == "world_path" else {"quests": []} if kind == "create_quest" else ROOM),
                    encoding="utf-8")
    os.utime(file, (1_000_000_000, 1_000_000_000))
    return file


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("kind", ACTIONS)
def test_no_action_writes_a_file_outside(game: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str,
                                         command: str) -> None:
    file = _their_file(tmp_path, kind)
    named = file.parent if kind == "init_pack" else file
    new = tmp_path / "theirs" / "new.json"
    before, project = _state(tmp_path / "theirs"), _state(game)
    for name in (str(named), "../theirs/" + named.relative_to(tmp_path / "theirs").as_posix(), str(new), "../theirs/new.json",
                 "scenes/../../new.json", str(game / "scenes" / "inside.json")):
        _plan(game, kind, name)
        assert mesh_cli.main(COMMANDS[command]) == 1, name
        assert "nothing of it is written" in capsys.readouterr().out, name
        assert _state(tmp_path / "theirs") == before and list((tmp_path / "temp").iterdir()) == [], name
        assert not (tmp_path / "new.json").exists()
    (game / "plan.json").unlink()
    assert _state(game) == project


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("kind", ACTIONS)
def test_through_a_link_only_the_copy_changes(game: Path, tmp_path: Path, kind: str, command: str) -> None:
    file = _their_file(tmp_path, kind)
    link = game / "scenes" / "shared"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(tmp_path / "theirs")], check=True, capture_output=True)
    else:
        link.symlink_to(tmp_path / "theirs", target_is_directory=True)
    before = _state(tmp_path / "theirs")
    named = file.parent if kind == "init_pack" else file
    _plan(game, kind, "scenes/shared/" + named.relative_to(tmp_path / "theirs").as_posix())
    mesh_cli.main(COMMANDS[command])  # (tried or refused: either may be right)
    assert _state(tmp_path / "theirs") == before and list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize("command", COMMANDS)
def test_auto_wire_leaves_rooms_a_world_names_outside(game: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                      command: str) -> None:
    """The plan names only the project's own world; the rooms to wire are the world's."""
    for name in ("a_hub", "a_interior"):
        (tmp_path / "theirs" / f"{name}.json").write_text(json.dumps(ROOM), encoding="utf-8")
    (game / "worlds").mkdir(exist_ok=True)
    (game / "worlds" / "w.json").write_text(json.dumps({"links": [], "scenes": {
        name: {"path": str(tmp_path / "theirs" / f"{name}.json")} for name in ("a_hub", "a_interior")}}), encoding="utf-8")
    before = _state(tmp_path / "theirs")
    _plan(game, "auto_wire_transitions", "worlds/w.json")
    assert mesh_cli.main(COMMANDS[command]) == 1
    assert "nothing of it is written" in capsys.readouterr().out
    assert _state(tmp_path / "theirs") == before


def test_a_door_may_lead_to_a_room_outside_which_is_only_read(game: Path, tmp_path: Path) -> None:
    theirs = _their_file(tmp_path, "validate")
    before = _state(tmp_path / "theirs")
    (game / "scenes" / "cellar.json").write_text(json.dumps(ROOM), encoding="utf-8")
    _plan(game, "add_transition", "scenes/cellar.json", target_scene=str(theirs))
    assert mesh_cli.main(COMMANDS["test-ai"]) == 0
    assert _state(tmp_path / "theirs") == before


def test_every_action_that_takes_a_file_is_tried_here() -> None:
    from engine.tooling.plan_linter import ACTION_SCHEMAS

    takes_a_file = {name for name, schema in ACTION_SCHEMAS.items() if any(key.endswith("path") for key in schema["required"])}
    assert takes_a_file == set(ACTIONS)
