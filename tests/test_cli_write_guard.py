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
    "index": ["index"],  # (#917 T1c)
}
# Writers that need more than a blank project to run to the end: only refused here, with nothing changed (T1c); the
# lock each takes when nothing holds the project is in tests/test_ownership_matrix.py.
REFUSED_ONLY = {
    "dist": ["dist", "--profile", "p", "--world", "worlds/main_world.json"],
    "doctor-assets": ["doctor-assets", "--fix"],
    "demo": ["demo", "scaffold-objective", "--start-scene", ROOM, "--speaker-id", "s", "--choice-id", "c", "--choice-text",
             "t", "--interior-scene", ROOM, "--interior-x", "0", "--interior-y", "0", "--interior-radius", "1",
             "--cellar-scene", ROOM, "--cellar-x", "0", "--cellar-y", "0", "--cellar-radius", "1", "--flag-started", "a",
             "--flag-mid", "b", "--flag-done", "d"],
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


@pytest.mark.slow  # (Extended; `index` above is the default-tier case)
@pytest.mark.parametrize("name", sorted(REFUSED_ONLY))
def test_t1c_writers_are_refused_while_studio_has_the_project(root: Path, studio_lock: None, name: str) -> None:
    """Failed at the base: ``dist``, ``doctor-assets --fix`` and ``demo scaffold-objective`` took no lock, so they ran
    (and rewrote scenes) behind an open Studio."""
    before = _files(root)
    result = _mesh(root, *REFUSED_ONLY[name])
    assert result.returncode == 1, result.stdout[-1500:]
    assert f"{REFUSED_ONLY[name][0]}: nothing was changed. Mesh Studio has this project open" in result.stdout
    assert _files(root) == before


def test_t1c_readers_and_artifact_writers_are_not_behind_the_lock() -> None:
    """``doctor-assets`` without ``--fix`` only reads; ``wizard`` and the doctor/explain failure report write only
    ``.mesh/`` plan and report files (engine artifacts, git-ignored: ``git check-ignore .mesh/x``), so they are not
    behind the lock (T1c). ``wizard --run`` reaches ``apply-plan``, which takes the lock itself: guarding it here as well
    would refuse it for holding its own project."""
    parse = build_parser().parse_args
    assert not write_guard.writes_project(parse(["doctor-assets"]))
    assert not write_guard.writes_project(parse(["wizard", "new-puzzle", "--dry-run"]))
    assert not write_guard.writes_project(parse(["doctor"]))
    assert not write_guard.writes_project(parse(["explain"]))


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
    if name == "new-behaviour":  # (it writes into Mesh's own engine/behaviours; in a game it now fails, G3 item 25)
        (root / "engine" / "behaviours").mkdir(parents=True)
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
    "init-content-pack-absolute-id": (["init-content-pack", "{B}/packs/evilpack"], {}, None),
    "init-content-pack-dotdot-id": (["init-content-pack", "../game/packs/evilpack"], {}, None),  # (here/../game = B)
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


def _every_command() -> Iterator[argparse.Namespace]:
    """One namespace per command the parser has, from its defaults, in each way ``writes_project`` can take it: its
    flags off, then each one on (``--write``, ``--apply``, ...)."""
    def walk(parser: argparse.ArgumentParser, chosen: dict[str, object]) -> Iterator[argparse.Namespace]:
        chosen = {**chosen, **parser._defaults}
        sub = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is not None:
            for name, child in sub.choices.items():
                yield from walk(child, {**chosen, sub.dest: name})
            return
        base = {**{a.dest: a.default for a in parser._actions if a.dest != "help"}, **chosen}
        yield argparse.Namespace(**base)
        for flag in (a.dest for a in parser._actions if isinstance(a, argparse._StoreTrueAction)):
            yield argparse.Namespace(**{**base, flag: True})

    yield from walk(build_parser(), {})


def test_every_writer_has_a_destination_rule() -> None:
    writers = [args for args in _every_command() if write_guard.writes_project(args)]
    assert len({(a.command, getattr(getattr(a, "func", None), "__name__", "")) for a in writers}) > 40
    for args in writers:  # (a writer with no rule would raise KeyError before writing anything)
        rule = write_guard.destination_rule(args)
        if rule is write_guard._scene_file:
            assert hasattr(args, "scene_path"), args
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


# Relative paths with the content roots in B (MESH_REPO_ROOT=B), the current folder in A: a path the command opens as
# given is A's, one it looks up in the content roots is B's. (Absolute paths can't tell the two rules apart.)
RELATIVE_CASES = {
    "tidy-scene": (["tidy-scene", "s.json"], "A"),
    "migrate": (["migrate", "s.json", "--write"], "A"),
    "new-npc": (["new-npc", "guard", "--into", "s.json"], "A"),
    "place-npc": (["place-npc", "guard", "--into", "s.json"], "A"),
    "place-prefab": (["place-prefab", "--prefab-id", "p", "--into", "s.json", "--x", "0", "--y", "0"], "A"),
    "add-puzzle": (["add-puzzle", "--scene-path", "s.json", "--prefix", "p", "--switch-x", "0", "--switch-y", "0",
                    "--door-x", "0", "--door-y", "0", "--reward-x", "0", "--reward-y", "0", "--item", "i"], "A"),
    "edit-scene": (["edit-scene", "s.json", "--budget", "1"], "A"),
    "new-scene": (["new-scene", "n"], "A"),
    "new-quest": (["new-quest", "q", "--target", "quests.json"], "A"),
    "polish": (["polish", "s.json"], "A"),
    "lock-packs": (["lock-packs", "--out", "content.lock.json"], "A"),
    "import-sheet": (["sprite", "import-sheet", "x.png", "--prefab-id", "p", "--frame-w", "1", "--frame-h", "1",
                      "--anim", "a:0-0:1", "--out", "p.json"], "A"),
    "import-aseprite": (["sprite", "import-aseprite", "x.json", "--prefab-id", "p", "--out", "p.json"], "A"),
    "content episode new": (["content", "episode", "new", "--id", "e", "--title", "t", "--out-dir", "ep"], "A"),
    "new-prefab --remove-source": (["new-prefab", "--prefab-id", "p", "--from-scene", "s.json", "--entity-name", "E",
                                    "--remove-source"], "A"),
    "assets fix-missing": (["assets", "fix-missing", "--out", "r.json"], "A"),
    # looked up in the content roots
    "world add-scene": (["world", "add-scene", "w.json", "--key", "k", "--path", "s.json"], "B"),
    "prefab-reset": (["scene", "prefab-reset", "--scene", "s.json", "--entity", "e", "--all"], "B"),
    "scene add-placeholder": (["scene", "add-placeholder", "s.json", "--x", "0", "--y", "0"], "B"),
    "assets import-sprites": (["assets", "import-sprites"], "B"),
    "init-content-pack": (["init-content-pack", "newpack"], "B"),
    "world link-scenes": (["world", "link-scenes", "w.json", "--from-key", "a", "--to-key", "b", "--from-scene",
                           "s1.json", "--to-scene", "s2.json", "--from-x", "0", "--from-y", "0", "--to-x", "0",
                           "--to-y", "0", "--from-spawn", "s", "--to-spawn", "t"], "B"),
}


@pytest.mark.parametrize("name", [f"absolute:{n}" for n in sorted(DESTINATION_CASES)]
                         + [f"relative:{n}" for n in sorted(RELATIVE_CASES)])
def test_destinations_are_the_files_the_command_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       name: str) -> None:
    from engine.paths import reset_path_caches  # noqa: PLC0415

    projects = {"A": tmp_path / "a", "B": tmp_path / "b"}
    for path in projects.values():
        path.mkdir()
        (path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(projects["A"])
    kind, _, case = name.partition(":")
    argv, expected = (DESTINATION_CASES if kind == "absolute" else RELATIVE_CASES)[case]
    if kind == "relative":
        monkeypatch.setenv("MESH_REPO_ROOT", str(projects["B"]))
    reset_path_caches()  # (the content roots follow the current folder and MESH_REPO_ROOT now)
    try:
        args = build_parser().parse_args([x.replace("{B}", str(projects["B"])) for x in argv])
        assert write_guard.writes_project(args)
        owned = list(dict.fromkeys(project_ownership.project_root(p) for p in write_guard.destinations(args)))
    finally:
        monkeypatch.undo()
        reset_path_caches()
    assert owned == [projects[k].resolve() for k in expected]
