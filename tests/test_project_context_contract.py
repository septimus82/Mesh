"""TD3-T2a-1: which project is selected is written in one place, ``engine/project_context.py``.

A code-built contract (an AST scan of the checkout, so it follows the code and not a list of names):

- no raw write of ``MESH_REPO_ROOT`` (an ``os.environ`` store, ``pop``, ``setdefault``, ``update``, ``putenv``, or a
  dict naming it as an environment to hand on) and no use of ``_LAUNCHED_PROJECT_ROOT`` outside
  ``engine/project_context.py``: a selection goes through ``project_context.select`` / ``selected`` / ``deselect``;
- no ``chdir`` (``os.chdir``, ``contextlib.chdir``) outside it, except the named rows of ``ALLOWED`` below, each with its
  reason. Code that must run in a project's folder uses ``project_context.working_in``.

It fails on a new site and on a stale row (a row whose count is no longer true), so the allowlist only shrinks. The
scanner is also proved on small sources (below), so the contract can't pass by scanning nothing.
Readers of the selection are not here: only ``project_context.selection`` reads ``MESH_REPO_ROOT``; the tooling
scripts that strip it from a child's environment name it in a ``not in (...)`` test, a subprocess boundary.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
OWNER = "engine/project_context.py"
SCANNED = ("engine", "mesh_cli", "mesh_net", "tooling")  # (and the *.py beside them: main.py, web_main.py...)
NAME = "MESH_REPO_ROOT"
CONST = "SELECTION_ENV"  # (project_context's name for it: a write through it is a write)
PRELUDE = (NAME, CONST, "_LAUNCHED_PROJECT_ROOT", "chdir")

ENV_WRITE = "environment write"
LAUNCH_STATE = "launch pin"
CHDIR = "chdir"

# (file, kind) -> (sites, why it may stay). A count too high is a new site; too low (or a file that no longer has it) is
# a stale row: lower it here.
_DEMO = "a developer script that runs a demo project as the current folder"
ALLOWED: dict[tuple[str, str], tuple[int, str]] = {
    ("mesh_cli/release_check_pipeline.py", CHDIR): (1, "release-check's step runs git/pytest in the repo being checked"),
    ("mesh_cli/verify_reuse.py", CHDIR): (1, "provenance asks git in the repo being verified (contextlib.chdir)"),
    ("mesh_net/scene_room.py", CHDIR): (1, "the headless server's disposable room runs as its own current folder (it selects "
                                          "the project through project_context.selected, so only the chdir is left)"),
    ("tooling/audio_smoke.py", CHDIR): (2, _DEMO),
    ("tooling/hd2d_demo.py", CHDIR): (2, _DEMO),
    ("tooling/hd2d_m1b_scene.py", CHDIR): (1, _DEMO),
    ("tooling/indoor_weather_demo.py", CHDIR): (4, _DEMO),
    ("tooling/m23d_start_music_studio.py", CHDIR): (5, _DEMO),
    ("tooling/occlusion_demo.py", CHDIR): (3, _DEMO),
    ("tooling/scene_snapshot.py", CHDIR): (1, "snapshots a scene in its own project folder"),
    ("tooling/settings_ui_check.py", CHDIR): (1, _DEMO),
    ("tooling/soundscape_studio.py", CHDIR): (3, _DEMO),
}


def _is_environ(node: ast.expr) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (isinstance(node, ast.Name) and node.id == "environ")


def findings(source: str) -> dict[str, int]:
    """The raw writes in ``source``: kind -> sites."""
    tree = ast.parse(source)
    named = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
             and n.value.value == NAME for t in n.targets if isinstance(t, ast.Name)}

    def is_name(node: ast.expr | None) -> bool:
        return (isinstance(node, ast.Constant) and node.value == NAME) or \
            (isinstance(node, ast.Name) and (node.id in named or node.id == CONST)) or \
            (isinstance(node, ast.Attribute) and node.attr == CONST)  # (``project_context.SELECTION_ENV``)

    found = {ENV_WRITE: 0, LAUNCH_STATE: 0, CHDIR: 0}
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del) and _is_environ(node.value) \
                and is_name(node.slice):
            found[ENV_WRITE] += 1
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            on_environ = _is_environ(node.func.value)
            if (on_environ and node.func.attr in ("pop", "setdefault", "update", "__setitem__") and node.args
                    and is_name(node.args[0])) or (node.func.attr == "putenv" and node.args and is_name(node.args[0])):
                found[ENV_WRITE] += 1
            elif node.func.attr == "chdir":
                found[CHDIR] += 1
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "chdir":
            found[CHDIR] += 1
        elif isinstance(node, ast.Dict) and any(is_name(key) for key in node.keys):
            found[ENV_WRITE] += 1  # (an environment handed on: ``{..., "MESH_REPO_ROOT": "."}``)
        if isinstance(node, ast.Call) and any(kw.arg == NAME for kw in node.keywords):
            found[ENV_WRITE] += 1  # (``os.environ.update(MESH_REPO_ROOT=...)``, ``dict(os.environ, MESH_REPO_ROOT=...)``)
        if (isinstance(node, ast.Name) and node.id == "_LAUNCHED_PROJECT_ROOT") or \
                (isinstance(node, ast.Attribute) and node.attr == "_LAUNCHED_PROJECT_ROOT"):
            found[LAUNCH_STATE] += 1
    return {kind: count for kind, count in found.items() if count}


def scan() -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    files = [path for folder in SCANNED for path in (REPO / folder).rglob("*.py")] + list(REPO.glob("*.py"))
    for path in files:
        rel = path.relative_to(REPO).as_posix()
        if rel == OWNER:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if not any(word in text for word in PRELUDE):  # (parse only what can match)
            continue
        for kind, count in findings(text).items():
            out[(rel, kind)] = count
    return out


def problems(actual: dict[tuple[str, str], int], allowed: dict[tuple[str, str], tuple[int, str]]) -> list[str]:
    bad = []
    for key, count in sorted(actual.items()):
        if key not in allowed:
            bad.append(f"{key[0]}: {count} new {key[1]} site(s): select the project with project_context "
                       f"(select / selected / deselect / working_in)")
        elif count > allowed[key][0]:
            bad.append(f"{key[0]}: {count} {key[1]} sites, {allowed[key][0]} allowed")
    for key, (count, _why) in sorted(allowed.items()):
        if actual.get(key, 0) < count:
            bad.append(f"{key[0]}: stale allowlist row for {key[1]} ({actual.get(key, 0)} site(s) now, {count} listed)")
    return bad


def test_selection_and_chdir_go_through_project_context() -> None:
    assert not problems(scan(), ALLOWED)


def test_allowlist_rows_give_a_reason() -> None:
    assert all(why.strip() and count > 0 for count, why in ALLOWED.values())


def test_a_raw_write_is_found() -> None:
    for source, kind in (
        ('import os\nos.environ["MESH_REPO_ROOT"] = "x"\n', ENV_WRITE),
        ('import os\nos.environ.pop("MESH_REPO_ROOT", None)\n', ENV_WRITE),
        ('import os\nos.environ.setdefault("MESH_REPO_ROOT", ".")\n', ENV_WRITE),
        ('import os\nkey = "MESH_REPO_ROOT"\nos.environ[key] = "x"\n', ENV_WRITE),
        ('import os\nenv = {"A": "1", "MESH_REPO_ROOT": "."}\n', ENV_WRITE),
        ('import os\nos.environ.update(MESH_REPO_ROOT="x")\n', ENV_WRITE),
        ('import os\nenv = dict(os.environ, MESH_REPO_ROOT="x")\n', ENV_WRITE),
        ('import os\nfrom engine.project_context import SELECTION_ENV\nos.environ[SELECTION_ENV] = "x"\n', ENV_WRITE),
        ('import os\nfrom engine import project_context\nos.environ[project_context.SELECTION_ENV] = "x"\n', ENV_WRITE),
        ('import os\nfrom engine.project_context import SELECTION_ENV\nos.environ.pop(SELECTION_ENV, None)\n', ENV_WRITE),
        ('import os\nos.putenv("MESH_REPO_ROOT", "x")\n', ENV_WRITE),
        ("_LAUNCHED_PROJECT_ROOT = None\n", LAUNCH_STATE),
        ("from engine import repo_root\nrepo_root._LAUNCHED_PROJECT_ROOT\n", LAUNCH_STATE),
        ("import os\nos.chdir('x')\n", CHDIR),
        ("import contextlib\nwith contextlib.chdir('x'):\n    pass\n", CHDIR),
        ("from contextlib import chdir\nwith chdir('x'):\n    pass\n", CHDIR),
    ):
        assert findings(source) == {kind: 1}, source


def test_reads_are_not_writes() -> None:
    assert findings('import os\nx = os.environ.get("MESH_REPO_ROOT")\ny = os.environ["MESH_REPO_ROOT"]\n') == {}
    assert findings('import os\nenv = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "MESH_REPO_ROOT")}\n') == {}
    assert findings('import os\nos.environ["OTHER"] = "x"\n') == {}


def test_a_new_site_and_a_stale_row_both_fail() -> None:
    rel = "tooling/new_script.py"
    assert problems({(rel, CHDIR): 1}, {}) and "new chdir" in problems({(rel, CHDIR): 1}, {})[0]
    allowed = {(rel, CHDIR): (2, "why")}
    assert problems({(rel, CHDIR): 2}, allowed) == []
    assert "stale" in problems({(rel, CHDIR): 1}, allowed)[0]  # (one fewer than listed)
    assert "stale" in problems({}, allowed)[0]  # (the file no longer has it)
    assert "allowed" in problems({(rel, CHDIR): 3}, allowed)[0]  # (one more)
