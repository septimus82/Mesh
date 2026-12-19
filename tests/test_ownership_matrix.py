"""One owner of every authored file, across surfaces and processes (TD3-T1b, #917, owner decisions D1 and D2).

Every writing surface runs its real entry (``tests/ownership_surface_probe.py``) in its own process, in one set of project
layouts, against the real operating-system lock; nothing is mocked. Each must take the lock of ``EXPECTED[start]`` and no
other, so that no two surfaces ever hold locks that both ``owns()`` one file, and a surface is refused whenever another
process holds that one project.

Layouts (``build_layout``): P a config.json project listing ``listed`` and ``../shared``; Q1 a packs/-only folder in it
that it doesn't list; Q2 one it lists; N a config.json project nested in it, with QN a packs/-only folder in that;
S a packs/-only folder outside it that it lists; R a standalone packs/-only project; RR a packs/-only folder holding
another packs/-only folder RQ.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from engine import project_ownership as po
from tests.test_studio_project_ownership import REPO

pytestmark = pytest.mark.integration  # (subprocesses, OS locks)

PROBE = REPO / "tests" / "ownership_surface_probe.py"
# start folder -> the folder whose lock every surface working from it takes (D1: the config.json project when there is
# one, else the nearest packs/ folder; D2: one unit for a standalone project, wherever inside it a writer starts)
EXPECTED = {
    "P": "P", "P/scenes": "P", "P/sub/q1": "P", "P/sub/q1/deep": "P", "P/listed": "P",
    "P/nested": "P/nested", "P/nested/qn": "P/nested",
    "shared": "shared",
    "R": "R", "R/sub/deeper": "R",
    "RR": "RR", "RR/RQ": "RR/RQ", "RR/RQ/x": "RR/RQ",
}
SURFACES = ["guard", "mcp", "apply_plan", "ai_job", "author_apply", "author_recover", "saves_import", "doctor_fix",
            "live_bridge", "studio_open",
            # T1c: writers that took no lock (CLI, through the write guard; the game's console and debug saves)
            "dist", "doctor_assets_fix", "index", "scaffold_objective", "console_scene_save", "console_saveconfig",
            "console_bind", "entity_persist", "capture_persist"]
# (``mesh new --force`` is not here: it deletes and recreates a config.json project, lock file included, so a lock file
# can't show its folder; tests/test_cli_new_force_safety.py holds it to the same lock)
CANT: set[tuple[str, str]] = set()


def _write(path: Path, doc: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(doc).encode("utf-8"))


def build_layout(base: Path) -> Path:
    for rel in ("P", "P/nested"):
        _write(base / rel / "config.json", {"title": rel, "content_roots": [".", "listed", "../shared"] if rel == "P" else ["."]})
    for rel in ("P/sub/q1", "P/listed", "P/nested/qn", "shared", "R", "RR", "RR/RQ"):
        (base / rel / "packs").mkdir(parents=True)
    for rel in ("P/sub/q1/deep", "R/sub/deeper", "RR/RQ/x", "P/scenes", "F/sub"):
        (base / rel).mkdir(parents=True, exist_ok=True)
    for rel in EXPECTED:  # (a world in each start, for the surfaces that start from one)
        _write(base / rel / "worlds" / "main_world.json", {"scenes": []})
    _write(base / "incoming_saves" / "slot1.json", {"slot": 1})
    return base


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "MESH_REPO_ROOT"}
    return {**env, "PYTHONPATH": str(REPO)}


def _run(surface: str, base: Path, starts: list[str], *, held: bool = False) -> dict[str, dict[str, object]]:
    done = subprocess.run([sys.executable, str(PROBE), *(["--held"] if held else []), surface, str(base), *starts], capture_output=True, text=True,
                          timeout=600, env=_env(), cwd=base)
    rows = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    assert len(rows) == len(starts), f"{surface}: {done.stdout}\n{done.stderr[-2000:]}"
    return {str(row["start"]): row for row in rows}


def _files(base: Path) -> dict[str, str]:
    return {p.relative_to(base).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(base.rglob("*")) if p.is_file() and p.name != "owner.lock"}


# The cost is the processes, so the whole matrix is ``slow`` (Extended runs it) except a slice that still fails if the fix
# is reverted: MCP (started in R/sub it took R/sub), ``saves import`` (given a nested folder it took that folder), and from
# T1c one CLI writer (``index`` took no lock) and one console writer (``scene save`` took none).
SLICE = {"mcp", "saves_import"}
# T1c's two default-tier surfaces run from a few representative starts (a config.json project, a nested packs/-only folder
# in it, a standalone packs/-only project, packs/ inside packs/); the slow tier runs them from every start.
FEW_SURFACES = {"index", "console_scene_save"}
FEW = ("P", "P/sub/q1", "R/sub/deeper", "RR/RQ/x")
BARE = ("F", "F/sub")  # a folder with no config.json and no packs/ above it: in no project, so no lock (T1c-2)
ALL = [(s, "all") if s in SLICE else pytest.param(s, "all", marks=pytest.mark.slow) for s in SURFACES if s not in FEW_SURFACES]
ALL += [(s, "few") for s in sorted(FEW_SURFACES)] + [pytest.param(s, "all", marks=pytest.mark.slow) for s in sorted(FEW_SURFACES)]
Free = Callable[..., list[object]]


def _starts(surface: str, scope: str) -> list[str]:
    return [s for s in (FEW if scope == "few" else BARE if scope == "bare" else EXPECTED) if (surface, s) not in CANT]


@pytest.fixture(scope="module")
def free(tmp_path_factory: pytest.TempPathFactory) -> Free:
    """``free(surface, start)``: the lock folders ``surface`` took working from ``start``, with nothing else holding
    anything. A surface runs once (in its own process, over every start) the first time it is asked about."""
    cache: dict[tuple[str, str], dict[str, dict[str, object]]] = {}

    def locks(surface: str, start: str, scope: str = "all") -> list[object]:
        if (surface, scope) not in cache:
            base = build_layout(tmp_path_factory.mktemp(surface))
            cache[surface, scope] = _run(surface, base, _starts(surface, scope))
        row = cache[surface, scope][start]
        assert "error" not in row, f"{surface} from {start}: {row}"
        locks = row["locks"]
        assert isinstance(locks, list)
        return locks

    return locks


@pytest.mark.parametrize(("surface", "scope"), ALL)
def test_every_surface_locks_the_one_owner(surface: str, scope: str, free: Free) -> None:
    got = {start: free(surface, start, scope) for start in _starts(surface, scope)}
    want = {start: [EXPECTED[start]] for start in got}
    assert got == want, f"{surface} takes another lock than the one owner of the folder it starts in"


def test_no_two_locks_own_one_file(tmp_path: Path) -> None:
    """D1/D2: whatever the surface, the folders locked are ``EXPECTED``'s values, and no file is owned by two of them."""
    base = build_layout(tmp_path)
    roots = sorted(set(EXPECTED.values()))
    files = [p for p in base.rglob("*") if p.is_file()]
    for path in files:
        owners = []
        for root in roots:
            with po.acquire(base / root, po.AUTHORING) as held:
                if held.owns(path):
                    owners.append(root)
        assert len(owners) <= 1, f"{path.relative_to(base)} is owned by {owners}"


def test_studio_lock_owns_the_files_of_its_project(tmp_path: Path) -> None:
    """A legitimate Studio save is never refused: whatever folder of a config.json project Studio is given, its lock owns
    every file of that project, packs/-only folders in it included (D3), and nothing of a nested project's."""
    base = build_layout(tmp_path)
    for given in ("P", "P/sub/q1", "P/listed", "P/sub/q1/deep"):
        with po.acquire(po.ownership_root(base / given), po.STUDIO) as held:
            assert held.root == (base / "P").resolve()
            assert held.owns(base / "P/scenes/a.json")
            assert held.owns(base / "P/sub/q1/scenes/a.json")
            assert held.owns(base / "P/listed/scenes/a.json")
            assert not held.owns(base / "P/nested/scenes/a.json")
            assert not held.owns(base / "shared/scenes/a.json")  # (S is its own: T1c decides whether P's Studio covers it)


@pytest.fixture(scope="module")
def held_layout(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A layout whose every project is held by one other process (a Studio-style hold), until the tests are done."""
    base = build_layout(tmp_path_factory.mktemp("held"))
    holder = subprocess.Popen([sys.executable, str(PROBE), "holder", str(base), *sorted(set(EXPECTED.values()))],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=_env(), cwd=base)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        yield base
    finally:
        assert holder.stdin is not None
        holder.stdin.close()
        holder.wait(timeout=30)
        assert holder.stdout is not None
        holder.stdout.close()


@pytest.mark.parametrize(("surface", "scope"), ALL)
def test_refused_while_another_process_holds_the_project(surface: str, scope: str, held_layout: Path) -> None:
    """D2: a Studio-style hold in another process refuses every surface starting inside that project, and changes no
    file: the layout is byte-identical afterwards. (Lock files are never deleted while the holder lives: on POSIX a
    deleted one is replaced by a new file its ``flock`` doesn't cover, and nothing would be refused.)"""
    starts = _starts(surface, scope)
    before = _files(held_layout)
    rows = _run(surface, held_layout, starts, held=True)
    assert {s: rows[s].get("refused") for s in starts} == {s: True for s in starts}, (surface, rows)
    assert _files(held_layout) == before


@pytest.mark.parametrize("surface", [s if s == "mcp" else pytest.param(s, marks=pytest.mark.slow)
                                     for s in ("mcp", "apply_plan", "ai_job")])
def test_a_folder_in_no_project_has_no_lock_on_any_surface(surface: str, free: Free) -> None:
    """Owner decision D-6 (T1c-2): no project, no lock. Failed at the base: a writer started at F locked F and one started at
    F/sub locked F/sub, and both owned F/sub/x. Now neither takes a lock, so none owns it (and none is refused)."""
    for start in BARE:
        assert free(surface, start, "bare") == [], (surface, start)


# ------------------------------------------------------------------ config.json projects keep their owner (D1)
def _old_ownership_root(folder: Path) -> Path:
    """The rule before TD3-T1b, written out: the nearest config.json's folder, else the folder itself."""
    folder = folder.resolve()
    return next((f for f in (folder, *folder.parents) if (f / "config.json").is_file()), folder)


def _folders(root: Path, *, deep: bool) -> list[Path]:
    if not deep:
        return [root, *sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))]
    return [Path(d) for d, _dirs, _files in os.walk(root)]


def test_config_json_projects_keep_their_lock_root(tmp_path: Path) -> None:
    """Every config.json project in the repo's samples, fixtures and templates, and every folder in it, takes the lock it
    took before (compared in this one test with the old rule), and a project's own root is its lock."""
    from engine.project_scaffold import create_project
    from engine.project_templates import list_templates

    roots = [(REPO, False)] + [(REPO / rel, True) for rel in (
        "examples/template_game/sample_project", "tests/fixtures/export_bundle", "tests/fixtures/export_bundle_bad")]
    for template in list_templates():
        made = tmp_path / template.id
        create_project(made, "Game", template_id=template.id)
        roots.append((made, True))
    checked = 0
    for root, deep in roots:
        assert (root / "config.json").is_file(), root
        assert po.ownership_root(root) == root.resolve()
        for folder in _folders(root, deep=deep):
            if (folder / "config.json").is_file() or _old_ownership_root(folder) == root.resolve():
                assert po.ownership_root(folder) == _old_ownership_root(folder), folder
                checked += 1
    assert checked > 50


# ------------------------------------------------------------------ sharing a lock never moves content or saves (D1)
def test_saves_import_into_a_nested_folder_writes_that_folders_saves_under_the_projects_lock(tmp_path: Path) -> None:
    base = build_layout(tmp_path)
    env = {k: v for k, v in _env().items() if k != "MESH_SAVE_DIR"}
    done = subprocess.run([sys.executable, "-m", "mesh_cli", "saves", "import", str(base / "incoming_saves"), "--project",
                           str(base / "P/sub/q1")], capture_output=True, text=True, timeout=300, env=env, cwd=base)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (base / "P/sub/q1/saves/slot1.json").read_bytes() == (base / "incoming_saves/slot1.json").read_bytes()
    assert not (base / "P/saves").exists()  # (P's save folder is P's: the shared lock didn't redirect the import into it)
    assert sorted(p.parent.parent.relative_to(base).as_posix() for p in base.rglob("owner.lock")) == ["P"]


def test_author_apply_into_a_nested_folder_opens_that_folder_not_the_project(tmp_path: Path) -> None:
    from engine import authoring_session

    base = build_layout(tmp_path)
    before = _files(base)
    result = authoring_session.apply(base / "P/sub/q1", [{"op": "probe"}])
    assert result["reason"] == "invalid_change"
    assert str((base / "P/sub/q1").resolve()) in result["message"]  # (it tried to open Q1, and said so)
    assert _files(base) == before
    assert sorted(p.parent.parent.relative_to(base).as_posix() for p in base.rglob("owner.lock")) == ["P"]


# ------------------------------------------------------------------ the audit's scenarios D1-D4 (C_ownership_writers.md §0.5)
def _locks(free: Free, surface: str, start: str) -> list[object]:
    return free(surface, start)


@pytest.mark.slow
def test_d1_a_standalone_packs_project_has_one_owner_wherever_a_writer_starts(
        free: Free, tmp_path: Path) -> None:
    """Failed at the base: the guard locked R, while MCP started in R/sub locked R/sub (and apply-plan R/sub/deeper)."""
    assert _locks(free, "guard", "R") == _locks(free, "mcp", "R/sub/deeper") == _locks(free, "apply_plan", "R/sub/deeper") == ["R"]
    base = build_layout(tmp_path)
    with po.acquire(base / "R", po.AUTHORING) as held:
        assert held.owns(base / "R/sub/deeper/room.json")


@pytest.mark.slow
def test_d2_packs_inside_packs_the_nearest_folder_owns(free: Free, tmp_path: Path) -> None:
    """Failed at the base: a lock on RR also owned RQ's files, while the guard locked RQ for them."""
    assert _locks(free, "guard", "RR/RQ/x") == _locks(free, "mcp", "RR/RQ/x") == ["RR/RQ"]
    assert _locks(free, "mcp", "RR") == ["RR"]
    base = build_layout(tmp_path)
    with po.acquire(base / "RR", po.AUTHORING) as outer, po.acquire(base / "RR/RQ", po.AUTHORING) as inner:
        assert outer.owns(base / "RR/room.json") and not outer.owns(base / "RR/RQ/x/room.json")
        assert inner.owns(base / "RR/RQ/x/room.json") and not inner.owns(base / "RR/room.json")


@pytest.mark.slow
def test_d3_asked_to_lock_a_nested_folder_every_surface_locks_its_project(
        free: Free) -> None:
    """Failed at the base: saves import, author apply/recover, the live bridge and open_studio locked Q1 itself, which
    neither the guard nor MCP (P) was refused by, and whose own saves a Studio-style lock refused."""
    for surface in ("saves_import", "author_apply", "author_recover", "live_bridge", "studio_open", "guard", "mcp"):
        assert _locks(free, surface, "P/sub/q1") == ["P"], surface


@pytest.mark.slow
def test_d4_a_shared_folder_outside_the_project_keeps_its_own_lock(
        free: Free, tmp_path: Path) -> None:
    """Unchanged by T1b (the master's decision: shared roots outside a project own themselves; whether Studio on P should
    also cover them is T1c). Every surface agrees on S, and P's lock does not own S's files."""
    for surface in SURFACES:
        assert _locks(free, surface, "shared") == ["shared"], surface
    base = build_layout(tmp_path)
    with po.acquire(base / "P", po.STUDIO) as studio:
        assert not studio.owns(base / "shared/scenes/room.json")
