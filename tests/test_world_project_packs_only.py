"""The world commands write the world's own project when it is a packs/-only one (S13c, #910).

The world's project is the nearest folder above the world with a config.json or a packs/ (``repo_root.project_of``),
as for every other resolver since #913. A packs/-only Q inside a config.json P used to be taken for P: ``world
link-scenes``, ``room scaffold`` and ``auto-wire-transitions`` wrote P's rooms at Q's world's paths (the S9b check and
the S9c write guard compared against P too). A packs/-only Q in no other project was refused; now it is written, under
Q's own lock. Run from P or from Q, the same.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.editor import project_ownership as po
from tests.test_room_scaffold_target import WRITTEN, _argv, _held, _let_go, _scaffold_project
from tests.test_world_command_target import COMMANDS, SCENES, WORLD, _changed, _files, _mesh

pytestmark = pytest.mark.integration  # (subprocesses, OS locks)

ALL = {**COMMANDS, "room-scaffold": _argv}


def _packs_only(src: Path, dest: Path) -> Path:
    """A project like ``_scaffold_project``'s (start + annex, a stamp, a door macro) without its config.json."""
    _scaffold_project(src, "Q")
    (src / "config.json").unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))
    return dest


def _all(root: Path) -> dict[str, str]:
    """Every file, the lock file too (``_files`` leaves it out)."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _but(before: dict[str, str], root: Path, skip: str) -> set[str]:
    after = _all(root)
    return {k for k in set(before) | set(after) if before.get(k) != after.get(k) and not k.startswith(skip)}


def _ran(cwd: Path, name: str, q: Path) -> subprocess.CompletedProcess[str]:
    result = _mesh(cwd, ALL[name](q / WORLD))
    assert result.returncode == 0 and "nothing was changed" not in result.stdout, result.stdout[-1500:]
    return result


def _q_changed(before: dict[str, str], q: Path, name: str) -> None:
    changed = _changed(before, q)
    if name == "room-scaffold":
        assert changed == WRITTEN
    else:
        assert changed and changed <= {f"{SCENES}/start.json", f"{SCENES}/annex.json"}, changed


@pytest.mark.parametrize("where", ["p", "q"])
@pytest.mark.parametrize("name", sorted(ALL))
def test_a_packs_only_project_inside_another_has_its_own_rooms_written(tmp_path: Path, name: str, where: str) -> None:
    """The reviewer's reproduction: P (config.json) and Q (packs/ only, inside P) have rooms at the same paths."""
    p = _scaffold_project(tmp_path / "p", "P")
    q = _packs_only(tmp_path / "q_src", p / "sub" / "q")
    before_p, before_q = _all(p), _files(q)
    _ran(p if where == "p" else q, name, q)
    assert _but(before_p, p, "sub/") == {".mesh/owner.lock"}, "P's own files are never written for Q's world (only P's lock: Q is P's)"
    _q_changed(before_q, q, name)
    assert po.owned(p) is None and not po.lock_path(q).exists()  # (Q is P's by ownership: P's lock, let go)


@pytest.mark.parametrize("name", sorted(ALL))
def test_a_packs_only_project_on_its_own_is_written_not_refused(tmp_path: Path, name: str) -> None:
    p = _scaffold_project(tmp_path / "p", "P")
    q = _packs_only(tmp_path / "q_src", tmp_path / "q")
    before_p, before_q = _all(p), _files(q)
    _ran(p, name, q)
    assert _but(before_p, p, "") == set()
    _q_changed(before_q, q, name)
    assert po.lock_path(q).exists() and po.owned(q) is None and not po.lock_path(p).exists()  # (Q's own lock)


def test_an_open_studio_in_a_packs_only_project_refuses_it(tmp_path: Path) -> None:
    p = _scaffold_project(tmp_path / "p", "P")
    q = _packs_only(tmp_path / "q_src", tmp_path / "q")
    holder = _held(q)
    try:
        before_p, before_q = _files(p), _files(q)
        result = _mesh(p, ALL["link-scenes"](q / WORLD))
    finally:
        _let_go(holder)
    assert result.returncode == 1 and "nothing was changed. Mesh Studio has this project open" in result.stdout, \
        result.stdout[-1500:]
    assert _changed(before_p, p) == set() and _changed(before_q, q) == set()


def test_a_room_resolving_into_a_project_nested_in_the_world_s_is_refused(tmp_path: Path) -> None:
    """Q's world names a room of R, a config.json project inside Q: R's, not Q's, so refused, nothing written."""
    q = _packs_only(tmp_path / "q_src", tmp_path / "q")
    r = _scaffold_project(q / "inner", "R")
    world = json.loads((q / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["start"]["path"] = f"inner/{SCENES}/start.json"
    (q / WORLD).write_text(json.dumps(world), encoding="utf-8")
    before_q = _files(q)
    result = _mesh(q, ALL["auto-wire"](q / WORLD))
    assert result.returncode != 0 and "which resolves outside its project" in result.stdout, result.stdout[-1500:]
    assert _changed(before_q, q) == set() and not po.lock_path(r).exists()
