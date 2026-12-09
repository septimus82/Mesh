"""Legacy CLI writers own the project or refuse (#462 A-04).

``place-npc``, ``new-npc``, ``new-scene``, ``scene ...`` and the other commands that write a project's files in place
used to write behind an open Mesh Studio. Now ``mesh_cli.write_guard`` owns the project for each of them (one guard in
``dispatch``). A second process holds the project's Studio lock here (the real OS lock, not a mock); the command runs
as a subprocess and must exit non-zero with the standard message and leave every file byte-identical.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.editor import project_ownership
from engine.project_scaffold import create_project
from mesh_cli import write_guard
from mesh_cli.legacy.dispatch import build_parser
from tests.test_studio_project_ownership import REPO, ROOM

pytestmark = pytest.mark.integration  # (F13-A: subprocesses, OS locks)

HOLDER = ("import sys, time; sys.path.insert(0, sys.argv[1]); from engine.editor import project_ownership as o; "
          "h = o.acquire(sys.argv[2], o.STUDIO); print('held', flush=True); time.sleep(120)")
FAMILIES = {
    "place-npc": ["place-npc", "guard", "--into", ROOM],
    "new-npc": ["new-npc", "guard", "--into", ROOM],
    "new-scene": ["new-scene", "annex"],
    "new-behaviour": ["new-behaviour", "annex_behaviour"],
    "scene-create": ["scene", "create", "scenes/annex.json", "--width", "4", "--height", "4", "--tile-w", "16",
                     "--tile-h", "16", "--layer", "ground:0"],
    "scene-add-placeholder": ["scene", "add-placeholder", ROOM, "--x", "32", "--y", "32"],
    "tidy-scene": ["tidy-scene", ROOM],
    "polish": ["polish", ROOM],
    "assets-import-sprites": ["assets", "import-sprites"],
}
CHANGES_NOTHING = {"tidy-scene", "polish"}  # (an already compact scene is rewritten identically)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "game"
    create_project(path, "Game", template_id="blank")
    (path / "assets/sprites").mkdir(parents=True, exist_ok=True)
    (path / "assets/sprites/annex.png").write_bytes(bytes([0x89]) + b"PNG")
    return path


@pytest.fixture
def studio_lock(root: Path) -> Iterator[None]:
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(REPO), str(root)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        yield
    finally:
        holder.kill()
        holder.wait()
        assert holder.stdout is not None
        holder.stdout.close()


def _files(root: Path) -> dict[str, str]:
    skip = {".mesh/owner.lock"}
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.relative_to(root).as_posix() not in skip}


def _mesh(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "mesh_cli", *args], cwd=cwd, capture_output=True, text=True,
                          timeout=300, env={**os.environ, "PYTHONPATH": str(REPO)})


@pytest.mark.parametrize("name", sorted(FAMILIES))
def test_command_is_refused_while_studio_has_the_project(root: Path, studio_lock: None, name: str) -> None:
    before = _files(root)
    result = _mesh(root, *FAMILIES[name])
    assert result.returncode == 1, result.stdout[-1500:]
    assert f"{FAMILIES[name][0]}: nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _files(root) == before


def test_a_scene_path_in_the_project_is_refused_from_any_folder(root: Path, studio_lock: None, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    before = _files(root)
    result = _mesh(elsewhere, "scene", "add-placeholder", str(root / ROOM), "--x", "1", "--y", "1")
    assert result.returncode == 1 and "nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _files(root) == before


def test_dry_runs_and_readers_still_work_while_studio_has_the_project(root: Path, studio_lock: None) -> None:
    before = _files(root)
    assert _mesh(root, "schema-fix-ids", "--dry-run").returncode == 0
    assert _mesh(root, "assets", "import-sprites", "--dry-run").returncode == 0
    assert _mesh(root, "list-scenes").returncode == 0
    assert _files(root) == before


@pytest.mark.parametrize("name", sorted(FAMILIES))
def test_command_still_works_with_no_owner_and_lets_the_project_go(root: Path, name: str) -> None:
    before = _files(root)
    result = _mesh(root, *FAMILIES[name])
    assert result.returncode == 0, result.stdout[-1500:]
    if name not in CHANGES_NOTHING:
        assert _files(root) != before
    assert project_ownership.owned(root) is None  # released: Studio can open it now


def test_writes_project_classifies_commands() -> None:
    parse = build_parser().parse_args
    assert write_guard.writes_project(parse(["place-npc", "guard", "--into", ROOM]))
    assert write_guard.writes_project(parse(["schema-fix-ids"]))
    assert not write_guard.writes_project(parse(["schema-fix-ids", "--dry-run"]))
    assert not write_guard.writes_project(parse(["list-scenes"]))
    assert write_guard.writes_project(parse(["assets", "import-sprites"]))
    assert not write_guard.writes_project(parse(["assets", "import-sprites", "--dry-run"]))
    assert write_guard.writes_project(parse(["assets", "fix-missing"]))
    assert write_guard.writes_project(parse(["lock-packs"]))
    assert not write_guard.writes_project(parse(["content", "episode", "new", "--id", "e", "--title", "t",
                                                  "--out-dir", ".", "--dry-run"]))
    assert not write_guard.writes_project(argparse.Namespace(command=None))


# ------------------------------------------------------------- the project actually written (#887)
# Run from inside project A, a command that writes a file of project B owns B, not A: before #887 the guard owned the
# project of the first path argument (resolved from the current folder), so these wrote B behind an open Studio.
WORLD = "packs/core_regions/worlds/main.json"
PREFAB_SCENE = {"name": "T", "entities": [{"id": "ent1", "prefab_id": "p_wall", "x": 1.0, "y": 2.0,
                                           "sprite": "override.png"}]}


def _prefab_scene(b: Path) -> None:
    (b / "assets/prefabs.json").write_text(json.dumps([{"id": "p_wall", "display_name": "Wall", "tags": ["wall"],
                                                        "entity": {"sprite": "base.png"}}]), encoding="utf-8")
    (b / "scenes").mkdir(exist_ok=True)
    (b / "scenes/t.json").write_text(json.dumps(PREFAB_SCENE), encoding="utf-8")


def _aseprite(b: Path) -> None:
    (b / "art").mkdir()
    (b / "art/hero.png").write_bytes((b / "assets/sprites/door.png").read_bytes())
    (b / "art/hero.json").write_text(json.dumps({"frames": [{"frame": {"x": 0, "y": 0, "w": 16, "h": 16}, "duration": 100}], "meta": {
        "image": "hero.png", "size": {"w": 16, "h": 16}, "frameTags": [{"name": "idle", "from": 0, "to": 0}]}}),
        encoding="utf-8")


def _named_entity(b: Path) -> None:
    scene = json.loads((b / ROOM).read_text(encoding="utf-8"))
    scene["entities"].append({"id": "crate1", "name": "Crate", "prefab_id": "player", "x": 32.0, "y": 32.0})
    (b / ROOM).write_text(json.dumps(scene), encoding="utf-8")


ELSEWHERE = {  # name: (argv with {B}, extra environment, setup of B)
    "world-add-scene": (["world", "add-scene", "{B}/" + WORLD, "--key", "annex", "--path", "scenes/annex.json"], {},
                        None),
    "prefab-reset-content-root": (["scene", "prefab-reset", "--scene", "scenes/t.json", "--entity", "ent1", "--all"],
                                  {"MESH_REPO_ROOT": "{B}"}, _prefab_scene),
    "import-aseprite-out": (["sprite", "import-aseprite", "{B}/art/hero.json", "--prefab-id", "hero", "--out",
                             "{B}/assets/prefabs.json"], {}, _aseprite),
    "new-quest-target": (["new-quest", "q1", "--target", "{B}/assets/data/quests.json"], {}, None),
    "add-placeholder-content-root": (["scene", "add-placeholder", ROOM, "--x", "3", "--y", "3"],
                                     {"MESH_REPO_ROOT": "{B}"}, None),
    "new-prefab-remove-source": (["new-prefab", "--prefab-id", "crate", "--from-scene", "{B}/" + ROOM,
                                  "--entity-name", "Crate", "--remove-source"], {}, _named_entity),  # (+ A's prefabs)
}
WRITES_HERE_TOO = {"new-prefab-remove-source"}  # (the prefab goes in the current folder's assets/prefabs.json)


def _elsewhere(name: str, b: Path, tmp_path: Path) -> tuple[Path, list[str], dict[str, str]]:
    argv, env, setup = ELSEWHERE[name]
    if setup is not None:
        setup(b)
    here = tmp_path / "here"
    create_project(here, "Here", template_id="blank")
    return here, [x.replace("{B}", str(b)) for x in argv], {k: v.replace("{B}", str(b)) for k, v in env.items()}


def _mesh_env(cwd: Path, argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    return subprocess.run([sys.executable, "-m", "mesh_cli", *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=300, env={**base, "PYTHONPATH": str(REPO), **env})


@pytest.mark.parametrize("name", sorted(ELSEWHERE))
def test_a_command_run_from_another_project_is_refused_when_its_target_is_owned(
        root: Path, studio_lock: None, tmp_path: Path, name: str) -> None:
    here, argv, env = _elsewhere(name, root, tmp_path)
    before, before_here = _files(root), _files(here)
    result = _mesh_env(here, argv, env)
    assert result.returncode == 1, result.stdout[-1500:]
    assert "nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _files(root) == before and _files(here) == before_here
    assert not project_ownership.lock_path(here).exists()  # (never touched: the target was refused first)


@pytest.mark.parametrize("name", sorted(ELSEWHERE))
def test_a_command_run_from_another_project_owns_its_target_and_only_while_it_writes(
        root: Path, tmp_path: Path, name: str) -> None:
    here, argv, env = _elsewhere(name, root, tmp_path)
    before = _files(root)
    result = _mesh_env(here, argv, env)
    assert result.returncode == 0, result.stdout[-1500:]
    assert _files(root) != before
    assert project_ownership.lock_path(root).exists() and project_ownership.owned(root) is None
    assert project_ownership.lock_path(here).exists() == (name in WRITES_HERE_TOO)
    assert project_ownership.owned(here) is None


def test_a_writer_of_two_projects_is_refused_when_either_is_owned(root: Path, tmp_path: Path) -> None:
    """``place-npc`` writes the scene it names and its plan backup in the current folder's .mesh: it owns both."""
    here = tmp_path / "here"
    create_project(here, "Here", template_id="blank")
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(REPO), str(here)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        before, before_here = _files(root), _files(here)
        result = _mesh_env(here, ["place-npc", "guard", "--into", str(root / ROOM)], {})
    finally:
        holder.kill()
        holder.wait()
        assert holder.stdout is not None
        holder.stdout.close()
    assert result.returncode == 1 and "nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _files(root) == before and _files(here) == before_here
    assert project_ownership.owned(root) is None  # (taken first, let go when the second was refused)


def test_every_writer_has_a_destination_rule() -> None:
    covered = set(write_guard.DESTINATIONS)
    assert {c for c in write_guard.WRITE_COMMANDS if c not in covered} == set()
    assert {f"{c} {s}" for c, s in write_guard.WRITE_SUBCOMMANDS} - covered == set()
    assert {"assets import-sprites", "golden-slice", "content", "schema-fix-ids", "migrate",
            "auto-wire-transitions"} - covered == set()
    parse = build_parser().parse_args
    with pytest.raises(KeyError, match="no DESTINATIONS rule"):
        write_guard.destinations(argparse.Namespace(command="not-a-writer"))
    assert write_guard.destinations(parse(["scene", "tilemap", "paint", ROOM, "--layer-id", "ground", "--x", "0",
                                           "--y", "0", "--tile", "1"])) == [write_guard._found(ROOM)[0]]


DESTINATION_CASES = {  # argv (from inside A, "{B}" = project B) -> the projects owned, in order
    "world add-scene": (["world", "add-scene", "{B}/" + WORLD, "--key", "k", "--path", "scenes/x.json"], "B"),
    "world link-scenes": (["world", "link-scenes", "{B}/" + WORLD, "--from-key", "a", "--to-key", "b",
                           "--from-scene", "{B}/s1.json", "--to-scene", "{B}/s2.json", "--from-x", "0", "--from-y",
                           "0", "--to-x", "0", "--to-y", "0", "--from-spawn", "s", "--to-spawn", "t"], "B"),
    "room scaffold": (["room", "scaffold", "--world", "{B}/" + WORLD, "--from-scene", "{B}/s1.json", "--door-macro",
                       "m.json", "--to-scene", "{B}/s2.json", "--to-stamp", "st.json", "--grid", "4x4", "--layers",
                       "ground", "--tile", "16x16"], "B"),
    "prefab-reset": (["scene", "prefab-reset", "--scene", "{B}/s.json", "--entity", "e", "--all"], "B"),
    "import-aseprite": (["sprite", "import-aseprite", "x.json", "--prefab-id", "p", "--out", "{B}/p.json"], "B"),
    "import-sheet": (["sprite", "import-sheet", "x.png", "--prefab-id", "p", "--frame-w", "1", "--frame-h", "1",
                      "--anim", "a:0-0:1", "--out", "{B}/p.json"], "B"),
    "new-quest": (["new-quest", "q", "--target", "{B}/quests.json"], "B"),
    "new-quest default": (["new-quest", "q"], "A"),
    "new-npc": (["new-npc", "guard", "--into", "{B}/s.json"], "B"),
    "place-npc": (["place-npc", "guard", "--into", "{B}/s.json"], "BA"),
    "add-puzzle": (["add-puzzle", "--scene-path", "{B}/s.json", "--prefix", "p", "--switch-x", "0", "--switch-y", "0",
                    "--door-x", "0", "--door-y", "0", "--reward-x", "0", "--reward-y", "0", "--item", "i"], "BA"),
    "edit-scene": (["edit-scene", "{B}/s.json", "--budget", "1"], "BA"),
    "new-scene": (["new-scene", "{B}/scenes/n"], "BA"),
    "new-prefab": (["new-prefab", "--prefab-id", "p", "--from-scene", "{B}/s.json", "--entity-name", "E"], "A"),
    "new-prefab --remove-source": (["new-prefab", "--prefab-id", "p", "--from-scene", "{B}/s.json", "--entity-name",
                                    "E", "--remove-source"], "BA"),
    "place-prefab": (["place-prefab", "--prefab-id", "p", "--into", "{B}/s.json", "--x", "0", "--y", "0"], "B"),
    "polish": (["polish", "{B}/s.json"], "B"),
    "polish --update-lock-audit": (["polish", "{B}/s.json", "--update-lock-audit"], "BA"),
    "lock-packs": (["lock-packs", "--out", "{B}/content.lock.json"], "B"),
    "assets fix-missing": (["assets", "fix-missing", "--out", "{B}/report.json"], "BA"),
    "content episode new": (["content", "episode", "new", "--id", "e", "--title", "t", "--out-dir", "{B}"], "B"),
    "migrate": (["migrate", "{B}/s.json", "--write"], "B"),
    "tidy-scene": (["tidy-scene", "{B}/s.json"], "B"),
    "scene add-placeholder": (["scene", "add-placeholder", "{B}/s.json", "--x", "0", "--y", "0"], "B"),
    "new-behaviour": (["new-behaviour", "b"], "A"),
}


@pytest.mark.parametrize("name", sorted(DESTINATION_CASES))
def test_destinations_are_the_files_the_command_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       name: str) -> None:
    projects = {"A": tmp_path / "a", "B": tmp_path / "b"}
    for path in projects.values():
        path.mkdir()
        (path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(projects["A"])
    argv, expected = DESTINATION_CASES[name]
    args = build_parser().parse_args([x.replace("{B}", str(projects["B"])) for x in argv])
    assert write_guard.writes_project(args)
    owned = list(dict.fromkeys(project_ownership.project_root(p) for p in write_guard.destinations(args)))
    assert owned == [projects[k].resolve() for k in expected]
