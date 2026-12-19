"""TD2-S12b: CLI follow-ups (FOLLOWUPS.md: S11-F1, the polish graph nit).

- ``polish <world> --export-graph nodir/g.dot`` printed an ERROR, then "Successfully polished world", and exited 0 with
  no file. A graph it can't write now fails the command (exit 1) after the polish result is reported; build-demo makes
  ``dist/`` before it asks for ``dist/demo_world.dot``, so its flow is unchanged.
- ``polish <scene> --export-graph x.dot`` ignored the option silently: graphs are only made for worlds. It says so.
- A stamp with no entities needed ``assets/prefabs.json`` (#900 round-2 P3): it places no prefab, so the list isn't read.
- build-demo compacts its world's scenes (``polish --compact-scenes``) without the write guard (#894 review): behind an
  open Studio. It owns the project now, as polish does, or is refused with nothing written.
- A plan command (edit-scene, place-npc, add-puzzle, new-scene) run from project A on a file of project B changed B and
  kept its undo backup and history in A (S9-D4). It is refused now, with nothing written in either.
- polish validated a world through the current folder's content roots (S9b-D1): run from project A on B's world, a
  scene only B has was "not found" and one only A has passed. It validates in the world's own project now.

Real ``mesh`` subprocesses on scaffolded projects, as ``tests/test_cli_bounded_fixes.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from engine import paths
from engine.tooling import build_demo_command
from mesh_cli import write_guard
from mesh_cli.legacy.dispatch import build_parser
from mesh_cli.scene.stamp import stamp_prefab_error
from tests.test_cli_bounded_fixes import START, _mesh, _snapshot
from tests.test_room_scaffold_target import STAMP, _argv, _held, _let_go, _scaffold_project
from tests.test_world_command_target import SCENES, WORLD, _files, _project
from tests.utils.args_factory import make_build_demo_args

pytestmark = pytest.mark.integration  # (subprocesses)


@pytest.fixture
def game(tmp_path: Path) -> Path:
    return _project(tmp_path / "game", "Game")


# --------------------------------------------------------------------------------- polish --export-graph (S11-F1)
def test_polish_fails_when_it_cant_write_the_graph(game: Path) -> None:
    result = _mesh(game, "polish", WORLD, "--export-graph", "nodir/g.dot")
    out = result.stdout
    assert result.returncode == 1, out + result.stderr
    assert "Successfully polished world" in out, out  # (the polish itself is reported, then the failure)
    assert out.index("Successfully polished world") < out.index("the graph wasn't written to nodir/g.dot"), out
    assert not (game / "nodir").exists()


def test_polish_still_exits_0_when_the_graph_is_written(game: Path) -> None:
    result = _mesh(game, "polish", WORLD, "--export-graph", "g.dot")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (game / "g.dot").read_text(encoding="utf-8").startswith("digraph")


def test_build_demo_makes_dist_before_polish_writes_its_graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    seen: dict[str, Any] = {}

    def polish(world: str, **kwargs: Any) -> int:
        seen.update(kwargs, dist=Path("dist").is_dir())
        return 0

    # (built before the stand-ins: building the parser imports every command module, and a module first imported
    # under a patch keeps the stand-in for good: `from engine.config import load_config` and the like)
    args = make_build_demo_args(strict_audit=False, diff_from=None)
    stats = {"unused_assets_count": 0, "unused_prefabs_count": 0, "unused_items_count": 0, "unused_quests_count": 0}
    policy = {"ignore": [], "allow_packs": [], **{k.replace("_count", "").replace("unused", "max_unused"): 0
                                                   for k in stats}}
    with patch("engine.tooling.check.run_check", return_value=True), \
            patch("engine.config.load_config", return_value=MagicMock(audit_policy=policy)), \
            patch("engine.content_audit.audit_world", return_value={"stats": stats}), \
            patch("engine.content_lock.build_lock", return_value={"packs": []}), \
            patch("engine.content_lock.compute_content_fingerprint", return_value="abc123def4567890"), \
            patch("engine.content_lock.write_lock"), patch("engine.tooling.polish.main", side_effect=polish), \
            patch("shutil.copytree"), patch("shutil.copy"), \
            patch("engine.tooling.build_demo_command.json_io.write_json_atomic"):
        assert build_demo_command.handle_build_demo(args) == 0
    assert seen == {"compact_scenes": True, "export_graph_path": "dist/demo_world.dot", "dist": True}


# ------------------------------------------------------------------------------- polish <scene> --export-graph (nit)
def test_polish_says_a_scene_gets_no_graph(game: Path) -> None:
    result = _mesh(game, "polish", START, "--export-graph", "x.dot")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--export-graph is for worlds" in result.stdout and "no graph is made" in result.stdout, result.stdout
    assert not (game / "x.dot").exists()


def test_polish_of_a_scene_without_the_option_says_nothing_of_graphs(game: Path) -> None:
    before = _snapshot(game)
    result = _mesh(game, "polish", START)
    assert result.returncode == 0 and "graph" not in result.stdout, result.stdout
    assert set(_snapshot(game)) == set(before)


# ------------------------------------------------------------------- a stamp with no entities (#900 round-2 P3)
@pytest.mark.parametrize("stamp", [{"tiles": []}, {"entities": []}, {"entities": None}])
def test_a_stamp_with_no_entities_doesnt_read_the_prefab_list(tmp_path: Path, stamp: dict[str, Any]) -> None:
    assert stamp_prefab_error(stamp, [tmp_path]) is None  # (no assets/prefabs.json there)


def test_a_stamp_with_entities_still_needs_the_prefab_list(tmp_path: Path) -> None:
    error = stamp_prefab_error({"entities": [{"prefab_id": "crate"}]}, [tmp_path])
    assert error is not None and error.startswith("failed to read prefabs")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "prefabs.json").write_text("[]", encoding="utf-8")
    assert stamp_prefab_error({"entities": [{"prefab_id": "crate"}]}, [tmp_path]) == (
        "stamp.entities[0] prefab_id not found: crate")


def test_room_scaffold_with_a_tiles_only_stamp_needs_no_prefab_list(tmp_path: Path) -> None:
    game = _scaffold_project(tmp_path / "game", "Game")
    assert STAMP["entities"] == []
    (game / "assets" / "prefabs.json").unlink(missing_ok=True)
    result = _mesh(game, *_argv(game / WORLD))
    assert result.returncode == 0 and "ROOM_SCAFFOLD ok" in result.stdout, result.stdout[-1500:]


# ---------------------------------------------------------------------- build-demo and the write guard (#894 review)
DEMO_WORLD = "worlds/main_world.json"  # (the world build-demo polishes)


def _demo_project(root: Path) -> Path:
    _project(root, "Demo")
    (root / DEMO_WORLD).parent.mkdir(parents=True, exist_ok=True)
    (root / DEMO_WORLD).write_text((root / WORLD).read_text(encoding="utf-8"), encoding="utf-8")
    return root


def test_build_demo_is_refused_while_studio_has_the_project(tmp_path: Path) -> None:
    game = _demo_project(tmp_path / "game")
    before = _files(game)
    holder = _held(game)
    try:
        result = _mesh(game, "build-demo")
    finally:
        _let_go(holder)
    assert result.returncode == 1, result.stdout[-1500:]
    assert "build-demo: nothing was changed. Mesh Studio has this project open" in result.stdout, result.stdout[-1500:]
    assert _files(game) == before


def test_build_demo_owns_the_scenes_it_compacts_and_its_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    game = _demo_project(tmp_path / "game")
    monkeypatch.chdir(game)
    args = build_parser().parse_args(["build-demo"])
    assert write_guard.writes_project(args)
    found = {p.resolve() for p in write_guard.destinations(args)}
    assert {(game / SCENES / "start.json").resolve(), (game / SCENES / "annex.json").resolve()} <= found
    assert Path(".").resolve() in found  # (dist/ here)


# --------------------------------------------------------------- polish validates in the world's own project (S9b-D1)
def _with_scene_only_in(world_project: Path, holder: Path, name: str) -> str:
    """The world of ``world_project`` lists a scene that only ``holder`` has."""
    ref = f"{SCENES}/{name}.json"
    (holder / ref).write_text((holder / SCENES / "annex.json").read_text(encoding="utf-8"), encoding="utf-8")
    world = json.loads((world_project / WORLD).read_text(encoding="utf-8"))
    world["scenes"][name] = {"path": ref}
    (world_project / WORLD).write_text(json.dumps(world, indent=2), encoding="utf-8")
    return ref


def test_polish_from_a_finds_a_scene_only_the_worlds_project_has(tmp_path: Path) -> None:
    a, b = _project(tmp_path / "a", "A"), _project(tmp_path / "b", "B")
    _with_scene_only_in(b, b, "only_b")
    result = _mesh(a, "polish", str(b / WORLD))
    assert result.returncode == 0, result.stdout[-2000:]
    assert "path not found" not in result.stdout


def test_polish_from_a_doesnt_take_a_scene_only_the_current_project_has(tmp_path: Path) -> None:
    a, b = _project(tmp_path / "a", "A"), _project(tmp_path / "b", "B")
    _with_scene_only_in(b, a, "only_a")
    result = _mesh(a, "polish", str(b / WORLD))
    assert result.returncode == 1, result.stdout[-2000:]
    assert "Scene 'only_a' path not found" in result.stdout and "World validation FAILED" in result.stdout


def test_polish_in_the_worlds_own_project_is_unchanged(game: Path) -> None:
    ref = _with_scene_only_in(game, game, "extra")
    assert _mesh(game, "polish", WORLD).returncode == 0
    (game / ref).unlink()
    result = _mesh(game, "polish", WORLD)
    assert result.returncode == 1 and "Scene 'extra' path not found" in result.stdout, result.stdout[-2000:]


def test_the_roots_scope_puts_back_what_was_there(game: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(game)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    paths.reset_path_caches()
    before = paths.get_content_roots()
    other = tmp_path / "other"
    with pytest.raises(RuntimeError), paths.using_content_roots([other]):
        assert paths.get_content_roots() == [other] and paths.resolve_path("x.json") == other / "x.json"
        raise RuntimeError
    assert paths.get_content_roots() == before and paths.resolve_path("x.json") == before[0] / "x.json"
    paths.reset_path_caches()


# ------------------------------------------------- a plan's undo record stays with the project it changes (S9-D4)
def test_edit_scene_from_a_on_bs_scene_is_refused_with_nothing_written(tmp_path: Path) -> None:
    a, b = _project(tmp_path / "a", "A"), _project(tmp_path / "b", "B")
    before_a, before_b = _snapshot(a), _snapshot(b)
    result = _mesh(a, "edit-scene", str(b / START), "--add-transition", f"{SCENES}/annex.json", "--at", "5,6")
    assert result.returncode == 1, result.stdout[-1500:]
    assert f"is in the project {b.resolve()}" in result.stdout and f"run it from {b.resolve()}" in result.stdout
    assert _snapshot(a) == before_a and _snapshot(b) == before_b  # (no change in B, no backup or history in A)


def test_edit_scene_in_its_own_project_still_keeps_its_undo_record_there(game: Path) -> None:
    result = _mesh(game, "edit-scene", START, "--add-transition", f"{SCENES}/annex.json", "--at", "5,6")
    assert result.returncode == 0 and "Successfully updated" in result.stdout, result.stdout[-1500:]
    assert any((game / ".mesh" / "plan_backups").iterdir()) and any((game / ".mesh" / "plan_history").iterdir())
    undo = _mesh(game, "undo-last-plan")
    assert undo.returncode == 0, undo.stdout[-1500:]


def test_edit_scene_from_a_folder_in_no_project_on_bs_scene_is_refused(tmp_path: Path) -> None:
    b, loose = _project(tmp_path / "b", "B"), tmp_path / "loose"
    loose.mkdir()
    before_b = _snapshot(b)
    result = _mesh(loose, "edit-scene", str(b / START), "--add-transition", f"{SCENES}/annex.json", "--at", "5,6")
    assert result.returncode == 1, result.stdout[-1500:]
    assert "the current folder, which is in no project" in result.stdout, result.stdout[-1500:]
    assert _snapshot(b) == before_b and not any(loose.iterdir())  # (B as it was; no backup or history anywhere)


# ----------------------------------------- polish's validator reads the world's project, not the current folder's
@pytest.mark.parametrize("missing_in", ["a", "b"])
def test_polish_from_a_checks_the_events_of_the_worlds_project(tmp_path: Path, missing_in: str) -> None:
    """The world's events catalogue is read in its own project (the validator's root): one only B lacks refuses, one
    only A lacks doesn't."""
    a, b = _project(tmp_path / "a", "A"), _project(tmp_path / "b", "B")
    lacking = a if missing_in == "a" else b
    (lacking / "assets/data/events.json").unlink()
    result = _mesh(a, "polish", str(b / WORLD))
    if missing_in == "a":
        assert result.returncode == 0 and "Events catalog not found" not in result.stdout, result.stdout[-2000:]
    else:
        assert result.returncode == 1, result.stdout[-2000:]
        missing = json.dumps(f"Events catalog not found at {b.resolve() / 'assets/data/events.json'}")[1:-1]
        assert missing in result.stdout, result.stdout[-2000:]  # (in the report's JSON lines)
