"""TD4 A1 (authoring fixes): T3d D4 (the AI world ops default to the project's world, config.json's ``world_file``),
T3d follow-ups #12 (a list-shaped ``scenes`` is refused with ``set_start_room``'s message, not an AttributeError) and
#13 (that message lists only rooms a game can start in), and Q8 (owner 2026-12-21: Studio's "new room with a door" is
one undo step, as ``authoring.apply`` makes it for the AI and the CLI)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.ai_ops import AIOps
from engine.mcp_server import tools
from engine.project_scaffold import create_project
from engine.studio import Studio
from engine.studio_project import Project

pytestmark = pytest.mark.fast


@pytest.fixture(scope="module")
def _made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("a1") / "game"
    create_project(root, "Game", template_id="blank")
    return root


@pytest.fixture
def game(_made: Path, tmp_path: Path) -> Path:
    import shutil

    root = tmp_path / "game"
    shutil.copytree(_made, root)
    return root


def _world_file(root: Path) -> Path:
    return root / json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# --------------------------------------------------------------------- a room is a room's file
def test_a_file_that_is_no_room_never_becomes_one(game: Path) -> None:
    """Studio closed: config.json as a "room" took the next edit of that room, and the project didn't open again."""
    world = _world_file(game).relative_to(game).as_posix()
    (game / "quests.json").write_text('{"quests": []}', encoding="utf-8")
    before = _files(game)
    for path in ("config.json", "./config.json", world, "quests.json", "assets/prefabs.json"):
        out = tools.apply_ops([{"type": "add_world_scene", "scene_key": "settings", "path": path}], root=str(game))
        assert out["ok"] is False, (path, out)
    edited = tools.apply_changes([{"op": "add_light", "room": "settings", "x": 10, "y": 10}], root=str(game))
    assert edited["ok"] is False and {**_files(game), ".mesh/owner.lock": b""} == {**before, ".mesh/owner.lock": b""}
    assert tools.read_project(str(game))["ok"] is True, "it still opens"


# --------------------------------------------------------------------- T3d D4: the project's own world by default
def test_the_world_ops_default_to_the_world_config_json_names(game: Path) -> None:
    world = _world_file(game)
    assert world.relative_to(game).as_posix() != "worlds/main_world.json"  # (where Mesh projects keep it)
    assert not (game / "worlds" / "main_world.json").exists()
    out = AIOps(game).apply_job({"operations": [
        {"type": "add_world_scene", "scene_key": "cave", "path": "scenes/cave.json"},
        {"type": "link_world_scenes", "from_key": "start", "to_key": "cave"},
        {"type": "set_world_start", "start_scene": "start", "start_spawn": "gate"}]})
    assert out["ok"] is True, out
    data = json.loads(world.read_text(encoding="utf-8"))
    assert data["scenes"]["cave"]["path"] == "scenes/cave.json"
    assert {"from": "start", "to": "cave", "via": None} in data["links"]
    assert (data["start_scene"], data["start_spawn"]) == ("start", "gate")
    assert not (game / "worlds" / "main_world.json").exists()
    read = tools.read_world(None, str(game))  # (the read counterpart keys on the same world)
    assert read["ok"] is True and read["world_path"] == world.relative_to(game).as_posix(), read
    assert "cave" in {scene["key"] for scene in read["scenes"]}


def test_without_a_world_in_config_json_the_old_default_stays(tmp_path: Path) -> None:
    world = tmp_path / "worlds" / "main_world.json"
    world.parent.mkdir()
    world.write_text(json.dumps({"scenes": {"start": {"path": "scenes/start.json"}}}), encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"title": "No world here"}), encoding="utf-8")
    assert AIOps(tmp_path).set_world_start(start_scene="start", start_spawn="gate").ok
    assert json.loads(world.read_text(encoding="utf-8"))["start_spawn"] == "gate"


def test_a_world_config_json_names_outside_the_project_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "game"
    root.mkdir()
    outside = tmp_path / "elsewhere.json"
    outside.write_text(json.dumps({"scenes": {"start": {"path": "s.json"}}}), encoding="utf-8")
    (root / "config.json").write_text(json.dumps({"world_file": "../elsewhere.json"}), encoding="utf-8")
    before = outside.read_bytes()
    out = AIOps(root).apply_job({"operations": [{"type": "set_world_start", "start_spawn": "gate"}]})
    assert out["ok"] is False and "escapes" in out["results"][0]["message"], out
    assert outside.read_bytes() == before


def _broken_config(tmp_path: Path) -> Path:
    """A broken config.json beside a worlds/main_world.json: the old default must not be guessed and written."""
    world = tmp_path / "worlds" / "main_world.json"
    world.parent.mkdir()
    world.write_text(json.dumps({"scenes": {"start": {"path": "scenes/start.json"}}}), encoding="utf-8")
    (tmp_path / "config.json").write_text('{"world_file": "packs/w.json",', encoding="utf-8")  # (cut short)
    return tmp_path


def test_an_unreadable_config_json_refuses_the_world_ops_and_writes_nothing(tmp_path: Path) -> None:
    root = _broken_config(tmp_path)
    files = _files(root)
    out = AIOps(root).apply_job({"operations": [
        {"type": "add_world_scene", "scene_key": "cave", "path": "scenes/cave.json"},
        {"type": "link_world_scenes", "from_key": "start", "to_key": "cave"},
        {"type": "set_world_start", "start_scene": "start", "start_spawn": "gate"}]})
    assert out["ok"] is False and [r["ok"] for r in out["results"]] == [False, False, False], out
    assert all("config.json" in r["message"] for r in out["results"]), out
    assert _files(root) == files, "no world guessed, nothing written"


def test_mcp_read_world_on_an_unreadable_config_json_says_so_and_does_not_raise(tmp_path: Path) -> None:
    read = tools.read_world(None, str(_broken_config(tmp_path)))
    assert read["ok"] is False and "config.json" in read["message"], read


# --------------------------------------------------------------------- T3d #12 / #13: set_start_room's refusal
def test_a_list_of_scenes_lists_no_rooms_and_the_refusal_is_set_start_rooms(tmp_path: Path) -> None:
    listed = {"scenes": [{"path": "scenes/start.json"}], "start_scene": "start"}
    assert ops.world_rooms(listed) == []
    world = tmp_path / "world.json"
    world.write_text(json.dumps(listed), encoding="utf-8")
    before = world.read_bytes()
    out = AIOps(tmp_path).apply_job({"operations": [
        {"type": "set_world_start", "world_path": str(world), "start_scene": "start"}]})
    assert out["ok"] is False
    assert out["results"][0]["message"] == "There's no room 'start' in this world (its rooms: )."
    assert world.read_bytes() == before


def test_a_listed_room_without_a_file_is_not_offered_as_a_room_to_start_in() -> None:
    world = {"scenes": {"start": {"path": "scenes/start.json"}, "nopath": {"label": "No file"}}}
    with pytest.raises(ops.OpError) as info:
        ops.set_start_room(world, "nopath")
    assert str(info.value) == "There's no room 'nopath' in this world (its rooms: start)."


# --------------------------------------------------------------------- Q8: one undo step in Studio
def _studio(project: Project, door_at: tuple[float, float] | None, form: dict[str, Any] | None = None) -> Any:
    said: list[tuple[str, bool]] = []
    studio = SimpleNamespace(
        project=project, pending_door_at=door_at, new_room_form=form or {}, panel="new_room", said=said,
        _flush_fields=lambda: None, _say=lambda text, ok=True: said.append((text, ok)),
        _after_change=lambda text: said.append((text, True)), switch_room=lambda key: setattr(project, "current", key))
    return studio


def _names(project: Project, key: str) -> list[str]:
    return [str(e.get("name")) for e in ops.entities(project.scene(key))]


def _state(project: Project) -> Any:
    return (json.dumps(project.all_documents(), sort_keys=True), project.current, sorted(project.dirty),
            project.world_dirty, project.player_dirty, project.can_undo(), project.can_redo())


def test_a_new_room_with_a_door_is_one_undo_step_and_undo_restores_the_project_exactly(game: Path) -> None:
    world = _world_file(game).relative_to(game).as_posix()
    project = Project(game, world)
    files, state = _files(game), _state(project)
    origin = project.current
    studio = _studio(project, (128.0, 128.0))
    Studio.create_room(studio, "Cellar")  # (unbound: only what it uses)
    assert studio.said[-1][1] is True, studio.said
    key = next(k for k, label, _p in project.rooms() if label == "Cellar")
    assert "Door to Cellar" in _names(project, origin) and f"Door to {project.label(origin)}" in _names(project, key)
    made = sorted(set(_files(game)) - set(files))
    assert len(made) == 1 and made[0].endswith(".json"), made  # (the new room's map file, written at once)
    assert len(project._undo) == 1, "one undo step for the room and its two doors"

    assert project.undo()
    assert _state(project)[:-1] == state[:-1] and project.can_redo()
    assert not project.can_undo(), "nothing left of the room to undo"
    after = _files(game)
    assert {k: v for k, v in after.items() if k not in made} == files, "every file as it was"
    assert set(after) - set(files) == set(made), "only the map file, kept for redo (#462 S4)"

    assert project.redo()  # (the room and both doors come back together)
    assert "Door to Cellar" in _names(project, origin) and f"Door to {project.label(origin)}" in _names(project, key)
    assert project.undo()
    project.discard_unsaved_files()  # (closed without saving: the map file Mesh made goes)
    assert _files(game) == files, "the project on disk exactly as before"
    assert project.save() == [] and _files(game) == files, "a save after the undo writes nothing"


def test_a_door_that_is_refused_leaves_no_room_behind(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = Project(game, _world_file(game).relative_to(game).as_posix())
    files, state = _files(game), _state(project)

    def refuse(*_a: Any, **_k: Any) -> None:
        raise ops.OpError("no door there")

    monkeypatch.setattr(project, "link_rooms", refuse)
    studio = _studio(project, (128.0, 128.0))
    Studio.create_room(studio, "Cellar")
    assert studio.said[-1] == ("no door there", False)
    assert studio.pending_door_at == (128.0, 128.0), "the door spot is kept for another try"
    assert _state(project) == state and _files(game) == files, "no room, no undo step, no map file"


def test_a_refused_door_says_the_hd2d_starter_kit_it_installed_stays(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = Project(game, _world_file(game).relative_to(game).as_posix())
    assert project.hd2d_kit_gaps()[0], "a 2D project: no HD-2D starter kit yet"
    state = _state(project)

    def refuse(*_a: Any, **_k: Any) -> None:
        raise ops.OpError("no door there.")

    monkeypatch.setattr(project, "link_rooms", refuse)
    studio = _studio(project, (128.0, 128.0), {"kind": "hd2d", "width": "20", "depth": "16"})
    Studio.create_room(studio, "Glade")
    text, ok = studio.said[-1]
    assert not ok and text.startswith("no door there.") and "HD-2D starter kit" in text, studio.said
    assert not project.hd2d_kit_gaps()[0] and _state(project) == state, "the kit stays (not undoable), no room"
