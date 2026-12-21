"""T3d Q1 (owner 2026-12-21): ``set_world_start`` takes only a room the world lists, by ``project_ops.set_start_room``'s
rule and message; an unlisted room writes nothing. ``None`` leaves the start room; ``start_spawn`` is unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine import project_ops
from engine.ai_ops import AIOps
from engine.mcp_server import tools
from engine.project_scaffold import create_project

pytestmark = pytest.mark.fast
WORLD = "packs/core_regions/worlds/main.json"


def _world(tmp_path: Path) -> Path:
    path = tmp_path / "worlds" / "main_world.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"scenes": {"start": {"path": "scenes/start.json"}}, "links": [],
                                "start_scene": "start", "start_spawn": "door"}), encoding="utf-8")
    return path


def _refusal(world: Path, key: str) -> str:
    with pytest.raises(project_ops.OpError) as info:
        project_ops.set_start_room(json.loads(world.read_text(encoding="utf-8")), key)
    return str(info.value)


def test_an_unlisted_room_is_refused_with_set_start_rooms_message_and_nothing_is_written(tmp_path: Path) -> None:
    world = _world(tmp_path)
    before = world.read_bytes()
    out = AIOps(tmp_path).apply_job({"operations": [
        {"type": "set_world_start", "world_path": str(world), "start_scene": "ghost", "start_spawn": "gate"}]})
    assert out["ok"] is False
    assert out["results"][0]["message"] == _refusal(world, "ghost") == \
        "There's no room 'ghost' in this world (its rooms: start)."
    assert world.read_bytes() == before


def test_none_leaves_the_start_room_and_the_spawn_is_still_set(tmp_path: Path) -> None:
    world = _world(tmp_path)
    assert AIOps(tmp_path).set_world_start(world_path=str(world), start_spawn="gate").ok
    data = json.loads(world.read_text(encoding="utf-8"))
    assert (data["start_scene"], data["start_spawn"]) == ("start", "gate")


def test_an_empty_name_still_clears_the_start_room_and_is_written(tmp_path: Path) -> None:
    world = _world(tmp_path)  # (cleared: the world's "start" tag or config.json decides, as before Q1)
    out = AIOps(tmp_path).apply_job({"operations": [
        {"type": "set_world_start", "world_path": str(world), "start_scene": "", "start_spawn": "gate"}]})
    assert out["ok"] is True, out
    data = json.loads(world.read_text(encoding="utf-8"))
    assert (data["start_scene"], data["start_spawn"]) == ("", "gate")


def test_a_batch_adds_the_room_first_then_starts_in_it(tmp_path: Path) -> None:
    world = _world(tmp_path)
    start = {"type": "set_world_start", "world_path": str(world), "start_scene": "cave", "start_spawn": "mouth"}
    add = {"type": "add_world_scene", "world_path": str(world), "scene_key": "cave", "path": "scenes/cave.json"}
    wrong_order = AIOps(tmp_path).apply_job({"operations": [start, add]})
    assert [r["ok"] for r in wrong_order["results"]] == [False, True]
    assert json.loads(world.read_text(encoding="utf-8"))["start_scene"] == "start"
    assert AIOps(tmp_path).apply_job({"operations": [add, start]})["ok"] is True
    data = json.loads(world.read_text(encoding="utf-8"))
    assert (data["start_scene"], data["start_spawn"]) == ("cave", "mouth")


def test_mcp_apply_ops_refuses_an_unlisted_room_and_takes_a_listed_one(tmp_path: Path) -> None:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    world = root / WORLD
    before = world.read_bytes()
    refused = tools.apply_ops([{"type": "set_world_start", "world_path": WORLD, "start_scene": "ghost"}],
                              root=str(root), validate=False)
    assert refused["ok"] is False, refused
    assert refused["results"][0]["message"] == _refusal(world, "ghost")
    assert world.read_bytes() == before
    taken = tools.apply_ops([{"type": "set_world_start", "world_path": WORLD, "start_scene": "start",
                              "start_spawn": "gate"}], root=str(root), validate=False)
    assert taken["ok"] is True, taken
    data = json.loads(world.read_text(encoding="utf-8"))
    assert (data["start_scene"], data["start_spawn"]) == ("start", "gate")
