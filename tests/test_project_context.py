"""TD3-T2a-1: ``engine/project_context.py`` is the one answer to "which project", and the old resolvers are its aliases.

What is measured: the precedence it documents (override, then the selection, then the folder walk-up, then the current
folder); that a selection is written only by ``select`` / ``selected`` / ``deselect``; that every old resolver is a
one-call alias (so a wrapper that grew its own rule fails here); and carried item (a): an explicit ``"."`` is the current
folder's project for the live-session lookup, files and lock alike, whatever ``MESH_REPO_ROOT`` says.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine import project_context
from engine.project_scaffold import create_project

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    project_context.deselect()
    yield
    project_context.deselect()


@pytest.fixture
def two(tmp_path: Path) -> tuple[Path, Path]:
    first, second = tmp_path / "first", tmp_path / "second"
    create_project(first, "First", template_id="blank")
    create_project(second, "Second", template_id="blank")
    return first.resolve(), second.resolve()


@pytest.mark.fast
def test_precedence_override_selection_walkup_cwd(clean: None, two: tuple[Path, Path], tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = two
    inside = first / "a_folder"
    inside.mkdir()
    monkeypatch.chdir(inside)
    assert project_context.current() == first  # (3: the folder walk-up from the current folder)
    project_context.select(second, source="switch")
    assert project_context.current() == second  # (2: a selection beats the walk-up)
    assert project_context.current(override=first) == first  # (1: an explicit folder beats the selection)
    assert project_context.nearest_project_root(inside) == first  # (a folder a caller names never meets the selection)
    assert project_context.project_of(inside) == first
    project_context.deselect()
    bare = tmp_path / "bare"
    bare.mkdir()
    monkeypatch.chdir(bare)
    assert project_context.find() is None and project_context.base() == bare.resolve()  # (4: the current folder)


@pytest.mark.fast
def test_select_sources(clean: None, two: tuple[Path, Path]) -> None:
    first, second = two
    assert project_context.get_launched() is None
    assert project_context.select(first, source="launch") == first
    assert project_context.get_launched() == first and os.environ["MESH_REPO_ROOT"] == str(first)  # (children inherit it)
    assert project_context.blocks_switch(str(second)) and not project_context.blocks_switch(str(first))
    project_context.select(second, source="switch")
    assert os.environ["MESH_REPO_ROOT"] == str(second) and project_context.get_launched() == first  # (a switch is no pin)
    project_context.select(first, source="default")
    assert os.environ["MESH_REPO_ROOT"] == str(second)  # (a default never replaces a selection)
    with project_context.selected(first):
        assert project_context.current() == first
    assert os.environ["MESH_REPO_ROOT"] == str(second)
    project_context.deselect()
    assert project_context.get_launched() is None and "MESH_REPO_ROOT" not in os.environ
    with pytest.raises(ValueError):
        project_context.select(first, source="nonsense")


@pytest.mark.fast
def test_the_pinned_config_comes_first_for_base(clean: None, two: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import paths
    from engine.config import load_config

    first, second = two
    project_context.select(second, source="switch")
    monkeypatch.setattr(paths, "_CACHED_CONFIG", load_config(str(first / "config.json")))
    monkeypatch.setattr(paths, "_CONFIG_PINNED", True)
    assert paths.project_root() == first  # (the pin beats the selection)
    assert project_context.current() == second  # (and is not part of "the project being worked on")
    monkeypatch.setattr(paths, "_CONFIG_PINNED", False)
    assert paths.project_root() == second == project_context.base()


@pytest.mark.fast
def test_the_editing_context(tmp_path: Path) -> None:
    from engine import project_ops

    assert project_context.editing_root() is None
    with project_ops.in_project(tmp_path):
        assert project_context.editing_root() == tmp_path
    assert project_context.editing_root() is None


@pytest.mark.fast
def test_working_in_restores_the_folder(tmp_path: Path) -> None:
    before = Path.cwd()
    with project_context.working_in(tmp_path):
        assert Path.cwd().resolve() == tmp_path.resolve()
    assert Path.cwd() == before
    with pytest.raises(RuntimeError), project_context.working_in(tmp_path):
        raise RuntimeError("inside")
    assert Path.cwd() == before


# every old "which project" function: where it lives, its name, and what it must call. Each is a docstring and one
# return of a call into project_context (or a one-line method): it holds no rule of its own.
ALIASES = {
    "engine/repo_root.py": ("is_project_root", "project_of", "nearest_project_root", "get_repo_root", "find_repo_root",
                            "get_launched_project_root", "launched_project_root_blocks_switch", "clear_launched_project_root"),
    "engine/paths.py": ("project_root",),
    "engine/project_ownership.py": ("project_root", "owner_of", "ownership_root"),
    "engine/game_launch.py": ("resolve_project_root",),
}


@pytest.mark.fast
@pytest.mark.parametrize(("path", "name"), [(p, n) for p, names in ALIASES.items() for n in names])
def test_old_resolvers_are_one_call_aliases(path: str, name: str) -> None:
    tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    doc = ast.get_docstring(fn) or ""
    assert doc.startswith("Alias"), f"{path}::{name}: its docstring should say it is an alias"
    body = [n for n in fn.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert len(body) == 1 and isinstance(body[0], ast.Return | ast.Expr), f"{path}::{name} holds more than one statement"
    call = body[0].value
    assert isinstance(call, ast.Call), f"{path}::{name} does not end in a call"
    target = ast.unparse(call.func)
    assert target.startswith(("project_context.", "deselect")), f"{path}::{name} calls {target}, not project_context"
    assert not _bent_arguments(fn, call), f"{path}::{name} changes an argument: that is a rule of its own"


def _bent_arguments(fn: ast.FunctionDef, call: ast.Call) -> list[str]:
    """What an alias does to its arguments other than pass them on: anything but its own parameters, unchanged, the
    engine's bad-selection reporter, and (engine.paths.project_root) the pinned config's folder."""
    params = {a.arg for a in (*fn.args.args, *fn.args.kwonlyargs)}
    passed = [*call.args, *(kw.value for kw in call.keywords)]
    bent = [ast.unparse(a) for a in passed
            if not ((isinstance(a, ast.Name) and (a.id in params or a.id == "report_bad_selection"))
                    or (isinstance(a, ast.Call) and ast.unparse(a) == "_pinned_base()"))]
    dropped = sorted(params - {a.id for a in passed if isinstance(a, ast.Name)})
    return bent + [f"drops {name}" for name in dropped]


@pytest.mark.fast
def test_an_alias_that_changes_an_argument_is_found() -> None:
    def parse(source: str) -> tuple[ast.FunctionDef, ast.Call]:
        fn = ast.parse(source).body[0]
        assert isinstance(fn, ast.FunctionDef)
        ret = fn.body[-1]
        assert isinstance(ret, ast.Return) and isinstance(ret.value, ast.Call)
        return fn, ret.value

    assert _bent_arguments(*parse("def f(start, strict=False):\n    return project_context.current(start, strict=strict)")) == []
    assert _bent_arguments(*parse("def f(start):\n    return project_context.current(start or Path.home())")) != []
    assert _bent_arguments(*parse("def f(start, strict):\n    return project_context.current(start)")) == ["drops strict"]


# --- carried item (a): an explicit "." is the current folder's project, not "not given"
_PROBE = (
    "import json, sys; sys.path.insert(0, sys.argv[1])\n"
    "from engine import authoring_session, project_ownership\n"
    "from engine.mcp_server.live_session_client import resolved_discovery_root\n"
    "from pathlib import Path\n"
    "out = {'state': authoring_session.studio_state('.')['state'], 'discovery': resolved_discovery_root('.'),\n"
    "       'lock': str(project_ownership.ownership_root(Path('.'))), 'cwd': str(Path.cwd().resolve())}\n"
    "print(json.dumps(out))\n"
)


def _probe(cwd: Path, selected: Path) -> dict[str, str]:
    env = {**os.environ, "MESH_REPO_ROOT": str(selected), "PYTHONPATH": str(REPO)}
    done = subprocess.run([sys.executable, "-c", _PROBE, str(REPO)], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.integration
def test_an_explicit_dot_beats_the_environment_for_content_files_and_lock(two: tuple[Path, Path]) -> None:
    """A tool run in ``first`` with ``MESH_REPO_ROOT`` naming ``second``: root ``"."`` is ``first`` (the files it reads
    and writes, the lock it takes), so the session lookup is ``first``'s too. At base it looked at ``second``: a leftover
    record there refused work on ``first`` and, with a live Studio on ``second``, would have been sent ``first``'s edits."""
    first, second = two
    from engine.live_session_bridge import session_file_path

    record = session_file_path(second)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("{ not a session", encoding="utf-8")  # (second has a record that can't be verified)
    before = record.read_bytes()
    seen = _probe(first, second)
    assert seen["cwd"] == str(first)
    assert seen["discovery"] == str(first) and seen["lock"] == str(first)  # (content, files and lock: first)
    assert seen["state"] == "none"  # (first has no editor; second's record is none of its business)
    assert record.read_bytes() == before  # (and nothing was written there)


# --- TD3-T2a-2, P3-2: an empty root ("not given") refuses when the session lookup and the files/lock disagree
_CHANGES = [{"op": "place_prefab", "prefab": "person", "x": 320, "y": 224},
            {"op": "rename_entity", "entity_id": "@0", "name": "Sexton"}]


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.integration
def test_an_empty_root_refuses_when_the_selection_and_the_folder_disagree(two: tuple[Path, Path],
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import authoring_session

    first, second = two
    monkeypatch.chdir(first)
    monkeypatch.setenv("MESH_REPO_ROOT", str(second))
    before = (_tree(first), _tree(second))
    for call in (lambda: authoring_session.apply("", _CHANGES), lambda: authoring_session.propose("", _CHANGES),
                 lambda: authoring_session.read_project("")):
        refused = call()
        assert refused["ok"] is False and refused["reason"] == "root_mismatch", refused
        assert str(first) in refused["message"] and str(second) in refused["message"]
    from engine.mcp_server import live_session_client

    assert live_session_client.live_read_scene(root="")["reason"] == "root_mismatch"
    assert (_tree(first), _tree(second)) == before  # (byte-identical: nothing written, in either project)
    # an explicit root, "." included, is never refused for it: it is the folder's own project; a real write goes to it
    assert authoring_session.apply(".", _CHANGES, dry_run=True)["ok"] is True
    assert (_tree(first), _tree(second)) == before
    written = authoring_session.apply(".", _CHANGES)
    assert written["ok"] is True, written
    room = "packs/core_regions/scenes/start.json"  # (A's room file itself: the lock file alone is not a write)
    assert "Sexton" in (first / room).read_text(encoding="utf-8")
    assert "Sexton" not in (second / room).read_text(encoding="utf-8") and _tree(second) == before[1]  # (nothing in B)
    monkeypatch.setenv("MESH_REPO_ROOT", str(first))  # (they agree: not given means the one project)
    assert authoring_session.apply("", _CHANGES, dry_run=True)["ok"] is True
    monkeypatch.delenv("MESH_REPO_ROOT")
    assert authoring_session.apply("", _CHANGES, dry_run=True)["ok"] is True
