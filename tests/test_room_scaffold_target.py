"""room scaffold writes the world's own project (S9c, owner decision 2026-12-09, extending S9-D3).

Every file it reads or writes (the from-scene, the new room, the stamp, the door macro) is found in the project that
owns the ``--world`` file, through that project's content roots, as ``world link-scenes`` finds its scenes (S9b):
run from inside project A against project B's world, with the same names in both, it writes B and leaves A alone.
The scenes it writes must be inside B; the stamp and door macro, only read, may be outside it (#900 F1); the stamp's
prefabs are B's (#900 F2). What can't be placed is refused, named, before anything is written; the write guard owns
the same project.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import mesh_cli
from engine.editor import project_ownership as po
from engine.paths import reset_path_caches
from mesh_cli import write_guard
from mesh_cli.legacy.dispatch import build_parser
from tests.test_world_command_target import HOLDER, REPO, SCENES, WORLD, _changed, _files, _mesh, _project

pytestmark = pytest.mark.integration  # (subprocesses, OS locks)

STAMP = {"id": "room_stamp", "width": 2, "height": 2, "entities": [],
         "tiles": [{"layer_id": "Ground", "x": 0, "y": 0, "w": 2, "h": 2, "tile": 5}]}
MACRO = {"id": "door", "type": "macro", "macro_id": "macro.door_transition",
         "defaults": {"anchor": "player", "target_scene": "IGNORED", "spawn_id": "IGNORED"}}
REFS = {"from-scene": f"{SCENES}/start.json", "door-macro": "macros/door.json", "to-scene": f"{SCENES}/room.json",
        "to-stamp": "stamps/room.json"}  # (argv order: the stamp is listed last)
WRITTEN = {WORLD, f"{SCENES}/start.json", f"{SCENES}/room.json"}


def _scaffold_project(root: Path, title: str) -> Path:
    _project(root, title)
    for rel, payload in (("stamps/room.json", STAMP), ("macros/door.json", MACRO)):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(json.dumps(payload), encoding="utf-8")
    return root


@pytest.fixture
def ab(tmp_path: Path) -> tuple[Path, Path]:  # (both projects with a stamp and a door macro)
    return _scaffold_project(tmp_path / "a", "A"), _scaffold_project(tmp_path / "b", "B")


@pytest.fixture
def in_a(ab: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    """In-process, the current folder in A, A's content roots the global ones (as tests.test_world_command_target)."""
    monkeypatch.chdir(ab[0])
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    reset_path_caches()
    yield ab
    monkeypatch.undo()
    reset_path_caches()


def _argv(world: Path, **refs: str) -> list[str]:
    chosen = {**REFS, **{k.replace("_", "-"): v for k, v in refs.items()}}
    return ["room", "scaffold", "--world", str(world), *(x for k, v in chosen.items() for x in (f"--{k}", v)),
            "--grid", "8x6", "--tile", "16x16", "--layers", "Ground:0", "--spawn-id", "entry", "--anchor", "cursor"]


def _held(root: Path) -> subprocess.Popen[str]:
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(REPO), str(root)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    return holder


def _let_go(holder: subprocess.Popen[str]) -> None:
    holder.kill()
    holder.wait()
    assert holder.stdout is not None
    holder.stdout.close()


def test_run_from_a_it_writes_b_and_leaves_a_alone(ab: tuple[Path, Path]) -> None:
    a, b = ab
    before_a, before_b = _files(a), _files(b)
    result = _mesh(a, _argv(b / WORLD))
    assert result.returncode == 0 and "ROOM_SCAFFOLD ok created_scene=y wrote=3" in result.stdout, result.stdout[-1500:]
    assert _changed(before_a, a) == set()
    assert _changed(before_b, b) == WRITTEN
    world = json.loads((b / WORLD).read_text(encoding="utf-8"))
    assert world["scenes"]["room"] == {"path": REFS["to-scene"]}  # (B's own content path, as given)
    start = json.loads((b / SCENES / "start.json").read_text(encoding="utf-8"))
    assert any(e.get("behaviour_config", {}).get("SceneTransition", {}).get("target_scene") == "room"
               for e in start["entities"])
    assert not po.lock_path(a).exists() and po.owned(b) is None


# ------------------------------------------------------------- what can't be placed is refused, named, nothing written
@pytest.mark.parametrize("ref", ["from-scene", "door-macro", "to-stamp"])
def test_a_reference_missing_from_the_world_project_is_refused_before_any_write(
        in_a: tuple[Path, Path], capsys: pytest.CaptureFixture[str], ref: str) -> None:
    """B lacks it, A (the current folder) has it: not a fallback. The stamp is listed last and used third, so a
    command that checked step by step would already have made the new room."""
    a, b = in_a
    (b / REFS[ref]).unlink()
    before_a, before_b = _files(a), _files(b)
    rc = mesh_cli.main(_argv(b / WORLD))
    out = capsys.readouterr().out
    assert rc != 0 and repr(REFS[ref]) in out and "which isn't in its project" in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()


@pytest.mark.parametrize("ref", ["from-scene", "to-scene"])
def test_a_reference_outside_the_world_project_is_refused_before_any_write(
        in_a: tuple[Path, Path], capsys: pytest.CaptureFixture[str], ref: str) -> None:
    a, b = in_a
    outside = str(a / REFS[ref])  # (an absolute path into A; for the new room, one that doesn't exist yet)
    before_a, before_b = _files(a), _files(b)
    rc = mesh_cli.main(_argv(b / WORLD, **{ref: outside}))
    out = capsys.readouterr().out
    assert rc != 0 and repr(outside) in out and "which resolves outside its project" in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()


@pytest.mark.parametrize("to_scene", ["../b_outside/room.json", "sub/room.json"], ids=["sibling", "nested project"])
def test_a_new_room_that_would_land_outside_the_project_is_refused(
        in_a: tuple[Path, Path], capsys: pytest.CaptureFixture[str], to_scene: str) -> None:
    """Relative, through B's own root: a sibling folder whose name starts with B's, and a folder of B holding its own
    config.json (another project). Neither is B: a prefix comparison of the paths would take both (#900 F3)."""
    a, b = in_a
    (b / "sub").mkdir()
    (b / "sub" / "config.json").write_text("{}\n", encoding="utf-8")
    (a.parent / "b_outside").mkdir()
    before_a, before_b, before_out = _files(a), _files(b), _files(a.parent / "b_outside")
    rc = mesh_cli.main(_argv(b / WORLD, to_scene=to_scene))
    out = capsys.readouterr().out
    assert rc != 0 and repr(to_scene) in out and "which resolves outside its project" in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()
    assert _changed(before_out, a.parent / "b_outside") == set()


# ------------------------------------------------------------- the stamp and door macro are only read (#900 F1)
@pytest.mark.parametrize("ref", ["to-stamp", "door-macro"])
def test_a_stamp_or_door_macro_given_by_an_absolute_path_outside_the_project_is_used(
        in_a: tuple[Path, Path], ref: str) -> None:
    """A shared library file (here A's) by absolute path: read, never written; B alone is written."""
    a, b = in_a
    (b / REFS[ref]).unlink()  # (B has none of its own)
    before_a, before_b = _files(a), _files(b)
    assert mesh_cli.main(_argv(b / WORLD, **{ref: str(a / REFS[ref])})) == 0
    assert _changed(before_a, a) == set() and _changed(before_b, b) == WRITTEN


def test_a_stamp_and_door_macro_in_an_external_content_root_are_used(in_a: tuple[Path, Path], tmp_path: Path) -> None:
    """B's ``content_roots: [".", "../shared"]``: B's own references resolve there, as the engine resolves them."""
    a, b = in_a
    shared = tmp_path / "shared"
    for rel in (REFS["to-stamp"], REFS["door-macro"]):
        (shared / rel).parent.mkdir(parents=True, exist_ok=True)
        (b / rel).replace(shared / rel)
    config = json.loads((b / "config.json").read_text(encoding="utf-8"))
    (b / "config.json").write_text(json.dumps({**config, "content_roots": [".", "../shared"]}, indent=2),
                                   encoding="utf-8")
    before_a, before_b, before_shared = _files(a), _files(b), _files(shared)
    assert mesh_cli.main(_argv(b / WORLD)) == 0
    assert _changed(before_a, a) == set() and _changed(before_b, b) == WRITTEN
    assert _changed(before_shared, shared) == set()


# ------------------------------------------------------------- the stamp's prefabs are the world's project's (#900 F2)
def _stamp_with_prefab(root: Path, prefab: str) -> None:
    stamp = {**STAMP, "entities": [{"prefab_id": prefab, "id_suffix": "p", "x": 0, "y": 0}]}
    (root / REFS["to-stamp"]).write_text(json.dumps(stamp), encoding="utf-8")


def _give_prefab(root: Path, prefab: str) -> None:
    (root / "assets" / "prefabs.json").write_text(json.dumps([{"id": prefab, "name": prefab}]), encoding="utf-8")


def test_a_prefab_only_the_world_project_has_is_placed(in_a: tuple[Path, Path]) -> None:
    a, b = in_a
    _stamp_with_prefab(b, "b_only")
    _give_prefab(b, "b_only")
    before_a, before_b = _files(a), _files(b)
    assert mesh_cli.main(_argv(b / WORLD)) == 0
    assert _changed(before_a, a) == set() and _changed(before_b, b) == WRITTEN
    room = json.loads((b / REFS["to-scene"]).read_text(encoding="utf-8"))
    assert [e.get("prefab_id") for e in room["entities"] if e.get("prefab_id")] == ["b_only"]


def test_a_prefab_only_the_current_folder_has_is_refused_before_any_write(
        in_a: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    """A (where it runs) has it, B doesn't: refused before the new room is made (it used to be made, then refused)."""
    a, b = in_a
    _stamp_with_prefab(b, "a_only")
    _give_prefab(a, "a_only")
    before_a, before_b = _files(a), _files(b)
    rc = mesh_cli.main(_argv(b / WORLD))
    out = capsys.readouterr().out
    assert rc != 0 and "prefab_id not found: a_only" in out and "nothing was changed" in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()
    assert not (b / REFS["to-scene"]).exists()


def test_a_world_in_no_project_is_refused_before_any_write(
        in_a: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a, b = in_a
    loose = tmp_path / "loose"
    loose.mkdir()
    (loose / "world.json").write_text((b / WORLD).read_text(encoding="utf-8"), encoding="utf-8")
    before_a, before_b, before_loose = _files(a), _files(b), _files(loose)
    rc = mesh_cli.main(_argv(loose / "world.json"))
    out = capsys.readouterr().out
    assert rc != 0 and str((loose / "world.json").resolve()) in out and "isn't inside a Mesh project" in out, out
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set() and _changed(before_loose, loose) == set()


# ------------------------------------------------------------- the guard owns the world's project, and only that
def test_an_open_studio_in_b_refuses_it_before_anything_changes(ab: tuple[Path, Path]) -> None:
    a, b = ab
    holder = _held(b)
    try:
        before_a, before_b = _files(a), _files(b)
        result = _mesh(a, _argv(b / WORLD))
    finally:
        _let_go(holder)
    assert result.returncode == 1 and "nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()
    assert not po.lock_path(a).exists()


def test_an_open_studio_in_a_doesnt_stop_it_writing_b(ab: tuple[Path, Path]) -> None:
    """A, where it runs, is not a destination: the guard finds the files where the command finds them."""
    a, b = ab
    holder = _held(a)
    try:
        before_a, before_b = _files(a), _files(b)
        result = _mesh(a, _argv(b / WORLD))
    finally:
        _let_go(holder)
    assert result.returncode == 0, result.stdout[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == WRITTEN


def test_the_guard_owns_the_files_the_command_writes(in_a: tuple[Path, Path]) -> None:
    a, b = in_a
    argv = _argv(b / WORLD)
    guarded = {p.resolve() for p in write_guard.destinations(build_parser().parse_args(argv))}
    assert guarded == {(b / rel).resolve() for rel in WRITTEN}
    before_b = _files(b)
    assert mesh_cli.main(argv) == 0
    assert {(b / rel).resolve() for rel in _changed(before_b, b)} == guarded
