"""The world commands write the world's own project (S9b, owner decision 2026-12-09 on S9-D3).

``polish --compact-scenes``, ``auto-wire-transitions --apply`` and ``world link-scenes`` resolve a world's scene
references in the project that owns the world, through that project's content roots: run from inside project A
against project B's world, with the same scene names in both, they write B's scenes and leave A alone. An open Studio
in B refuses them before anything changes. A reference that can't be placed in the world's project is refused,
named, with nothing written: never resolved from the current folder instead.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import mesh_cli
from engine.editor import project_ownership as po
from engine.paths import reset_path_caches, set_content_roots
from engine.project_scaffold import create_project
from engine.tooling.auto_wire import AutoWireController
from engine.tooling.world_scenes import WorldSceneError, world_scene_files
from mesh_cli import write_guard
from mesh_cli.legacy.dispatch import build_parser

pytestmark = pytest.mark.integration  # (subprocesses, OS locks)

REPO = Path(__file__).resolve().parents[1]
SCENES = "packs/core_regions/scenes"
WORLD = "packs/core_regions/worlds/main.json"
HOLDER = ("import sys, time; sys.path.insert(0, sys.argv[1]); from engine.editor import project_ownership as o; "
          "h = o.acquire(sys.argv[2], o.STUDIO); print('held', flush=True); time.sleep(120)")
LINK = ["--from-key", "start", "--to-key", "annex", "--from-scene", f"{SCENES}/start.json", "--to-scene",
        f"{SCENES}/annex.json", "--from-x", "10", "--from-y", "10", "--to-x", "20", "--to-y", "20", "--from-spawn",
        "s_start", "--to-spawn", "s_annex", "--bidirectional"]
COMMANDS = {
    "polish": lambda world: ["polish", str(world), "--compact-scenes"],
    "auto-wire": lambda world: ["auto-wire-transitions", str(world), "--apply"],
    "link-scenes": lambda world: ["world", "link-scenes", str(world), *LINK],
}


def _project(root: Path, title: str) -> Path:
    """start + annex at the same paths in every project: start has a door to annex, annex none back, both have a
    spawn point and are written un-compact (so polish changes them); the world lists both and has links."""
    create_project(root, title, template_id="blank")
    start = json.loads((root / SCENES / "start.json").read_text(encoding="utf-8"))
    annex = json.loads(json.dumps(start))
    start["entities"] += [
        {"id": "door_to_annex", "x": 8.0, "y": 8.0, "behaviour_config": {
            "SceneTransition": {"target_scene": f"{SCENES}/annex.json", "spawn_id": "default"}}},
        {"id": "spawn_start", "type": "SpawnPoint", "spawn_id": "s_start", "x": 48.0, "y": 48.0}]
    annex["entities"].append({"id": "spawn_annex", "type": "SpawnPoint", "spawn_id": "s_annex", "x": 48.0, "y": 48.0})
    (root / SCENES / "start.json").write_text(json.dumps(start, indent=5), encoding="utf-8")
    (root / SCENES / "annex.json").write_text(json.dumps(annex, indent=5), encoding="utf-8")
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["annex"] = {"path": f"{SCENES}/annex.json"}
    world["links"] = []
    (root / WORLD).write_text(json.dumps(world, indent=2), encoding="utf-8")
    return root


@pytest.fixture
def ab(tmp_path: Path) -> tuple[Path, Path]:
    return _project(tmp_path / "a", "A"), _project(tmp_path / "b", "B")


@pytest.fixture
def in_a(ab: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    """In-process, the current folder in A, A's content roots the global ones."""
    monkeypatch.chdir(ab[0])
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    reset_path_caches()
    yield ab
    monkeypatch.undo()
    reset_path_caches()


def _files(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.relative_to(root).as_posix() != ".mesh/owner.lock"}


def _changed(before: dict[str, str], root: Path) -> set[str]:
    after = _files(root)
    return {k for k in set(before) | set(after) if before.get(k) != after.get(k)}


def _mesh(cwd: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    return subprocess.run([sys.executable, "-m", "mesh_cli", *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=300, env={**env, "PYTHONPATH": str(REPO)})


@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_run_from_a_the_command_writes_b_and_leaves_a_alone(ab: tuple[Path, Path], name: str) -> None:
    a, b = ab
    before_a, before_b = _files(a), _files(b)
    result = _mesh(a, COMMANDS[name](b / WORLD))
    assert "Error" not in result.stdout and "nothing was changed" not in result.stdout, result.stdout[-1500:]
    assert _changed(before_a, a) == set()
    assert _changed(before_b, b) and _changed(before_b, b) <= {f"{SCENES}/start.json", f"{SCENES}/annex.json"}
    assert not po.lock_path(a).exists() and po.owned(b) is None


@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_an_open_studio_in_b_refuses_it_before_anything_changes(ab: tuple[Path, Path], name: str) -> None:
    a, b = ab
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(REPO), str(b)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        before_a, before_b = _files(a), _files(b)
        result = _mesh(a, COMMANDS[name](b / WORLD))
    finally:
        holder.kill()
        holder.wait()
        assert holder.stdout is not None
        holder.stdout.close()
    assert result.returncode == 1 and "nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()
    assert not po.lock_path(a).exists()


def test_auto_wire_writes_the_target_relative_to_the_world_project(in_a: tuple[Path, Path]) -> None:
    a, b = in_a
    mesh_cli.main(COMMANDS["auto-wire"](b / WORLD))
    annex = json.loads((b / SCENES / "annex.json").read_text(encoding="utf-8"))
    targets = [e["behaviour_config"]["SceneTransition"]["target_scene"] for e in annex["entities"]
               if "auto_wired" in e.get("tags", [])]
    assert targets == [f"{SCENES}/start.json"]  # (B's own content path, not an absolute path or A's)


# ------------------------------------------------------------- what can't be placed is refused, named
def _unplaceable(kind: str, a: Path, b: Path, tmp_path: Path) -> tuple[Path, str, str]:
    """A world whose scene can't be placed in its project, the reference the refusal names, and its reason."""
    world = json.loads((b / WORLD).read_text(encoding="utf-8"))
    if kind == "world-in-no-project":
        loose = tmp_path / "loose"
        loose.mkdir()
        (loose / "w.json").write_text(json.dumps(world), encoding="utf-8")
        return loose / "w.json", str((loose / "w.json").resolve()), "isn't inside a Mesh project"
    if kind == "missing-in-world-project":  # (the current folder, A, has it: not a fallback)
        ref, reason = f"{SCENES}/ghost.json", "which isn't in its project"
        (a / ref).write_text((a / SCENES / "annex.json").read_text(encoding="utf-8"), encoding="utf-8")
    else:
        ref, reason = str(a / SCENES / "start.json"), "which resolves outside its project"
    world["scenes"]["start"]["path"] = ref
    (b / WORLD).write_text(json.dumps(world), encoding="utf-8")
    return b / WORLD, repr(ref), reason


@pytest.mark.parametrize("kind", ["world-in-no-project", "missing-in-world-project", "outside-world-project"])
@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_a_scene_that_cant_be_placed_in_the_world_project_is_refused_and_named(
        in_a: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str, kind: str) -> None:
    a, b = in_a
    world, named, reason = _unplaceable(kind, a, b, tmp_path)
    argv = COMMANDS[name](world)
    if name == "link-scenes" and kind != "world-in-no-project":
        argv[argv.index("--from-scene") + 1] = json.loads(world.read_text(encoding="utf-8"))["scenes"]["start"]["path"]
    before_a, before_b = _files(a), _files(b)
    rc = mesh_cli.main(argv)
    out = capsys.readouterr().out
    assert rc != 0 and named in out and reason in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()


@pytest.mark.parametrize("name", ["polish", "auto-wire"])
def test_a_bad_reference_listed_last_still_refuses_before_any_scene_is_written(
        in_a: tuple[Path, Path], capsys: pytest.CaptureFixture[str], name: str) -> None:
    """Every reference is placed before the first write: start and annex (both writable) come first, the scene B
    doesn't have comes last, so a command that wrote scene by scene would already have changed B ("nothing was
    changed" must stay true)."""
    a, b = in_a
    ghost = f"{SCENES}/ghost.json"
    (a / ghost).write_text((a / SCENES / "annex.json").read_text(encoding="utf-8"), encoding="utf-8")
    world = json.loads((b / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["zz_ghost"] = {"path": ghost}
    (b / WORLD).write_text(json.dumps(world), encoding="utf-8")
    before_a, before_b = _files(a), _files(b)
    rc = mesh_cli.main(COMMANDS[name](b / WORLD))
    out = capsys.readouterr().out
    assert rc != 0 and repr(ghost) in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()


# ------------------------------------------------------------- one resolution, shared by the guard (#892)
def test_the_world_project_resolves_through_its_own_content_roots(in_a: tuple[Path, Path]) -> None:
    """B's content roots from B's config.json: not the current folder's, not roots set globally."""
    a, b = in_a
    (b / "content" / SCENES).mkdir(parents=True)
    for scene in ("start", "annex"):
        (b / SCENES / f"{scene}.json").rename(b / "content" / SCENES / f"{scene}.json")
    config = json.loads((b / "config.json").read_text(encoding="utf-8"))
    config["content_roots"] = ["content"]
    (b / "config.json").write_text(json.dumps(config), encoding="utf-8")
    set_content_roots([a])
    assert world_scene_files(b / WORLD) == {"start": (b / "content" / SCENES / "start.json").resolve(),
                                            "annex": (b / "content" / SCENES / "annex.json").resolve()}
    with pytest.raises(WorldSceneError, match="ghost"):
        world_scene_files(b / WORLD, {"scenes": {"x": {"path": "ghost.json"}}})


@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_the_guard_owns_the_scenes_the_command_writes(in_a: tuple[Path, Path], name: str) -> None:
    a, b = in_a
    argv = COMMANDS[name](b / WORLD)
    guarded = {p.resolve() for p in write_guard.destinations(build_parser().parse_args(argv))} - {(b / WORLD).resolve()}
    controller = AutoWireController(str(b / WORLD), in_world_project=True)  # (what the commands resolve)
    controller.load()
    scenes = {(b / SCENES / "start.json").resolve(), (b / SCENES / "annex.json").resolve()}
    assert guarded == {p.resolve() for p in controller.scene_paths.values()} == scenes
    before_b = _files(b)
    mesh_cli.main(argv)
    assert {(b / rel).resolve() for rel in _changed(before_b, b)} <= guarded


# ------------------------------------------------------------- the guard lets go of what it took (#892 review)
@pytest.mark.parametrize("second", ["owned-elsewhere", "interrupted"])
def test_the_guard_releases_taken_locks_when_a_later_project_fails(
        ab: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, second: str) -> None:
    a, b = ab
    released: list[Path] = []

    class Held:
        def __init__(self, root: Path) -> None:
            self.root = root

        def release(self) -> None:
            released.append(self.root)

    def acquire(root: Path, kind: str, *, wait: float = 0.0) -> Any:
        if Path(root).resolve() == a.resolve():  # (the second: place-npc owns its scene's project, then here)
            if second == "interrupted":
                raise KeyboardInterrupt
            raise po.OwnedElsewhere(Path(root), {"kind": po.STUDIO})
        return Held(Path(root))

    monkeypatch.chdir(a)
    monkeypatch.setattr(po, "acquire", acquire)
    args = build_parser().parse_args(["place-npc", "guard", "--into", str(b / SCENES / "start.json")])
    if second == "interrupted":
        with pytest.raises(KeyboardInterrupt):
            write_guard.own_for_write(args)
    else:
        assert write_guard.own_for_write(args) == (False, [])
    assert released == [b.resolve()]


@pytest.mark.parametrize("entry", ["world link-scenes", "legacy_impl handler"])
def test_link_scenes_never_resolves_from_the_current_folder(
        in_a: tuple[Path, Path], capsys: pytest.CaptureFixture[str], entry: str) -> None:
    """The command, and the legacy handler it shares with room scaffold (S9c), refuse a scene of B's world that only
    A has: no caller resolves it through the current content roots."""
    from mesh_cli import legacy_impl

    a, b = in_a
    only_a = f"{SCENES}/only_a.json"
    (a / only_a).write_text((a / SCENES / "annex.json").read_text(encoding="utf-8"), encoding="utf-8")
    world = json.loads((b / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["annex"]["path"] = only_a
    (b / WORLD).write_text(json.dumps(world), encoding="utf-8")
    argv = COMMANDS["link-scenes"](b / WORLD)
    argv[argv.index("--to-scene") + 1] = only_a
    before_a, before_b = _files(a), _files(b)
    if entry == "world link-scenes":
        rc = mesh_cli.main(argv)
    else:
        rc = legacy_impl._handle_world_link_scenes(build_parser().parse_args(argv))
    out = capsys.readouterr().out
    assert rc != 0 and repr(only_a) in out and "which isn't in its project" in out, out[-1500:]
    assert _changed(before_a, a) == set() and _changed(before_b, b) == set()
