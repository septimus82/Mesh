"""An AI-safe plan changes only the files its ``inputs.meta.touches`` lists and never replaces a room; both are refused
before anything is written (owner, 2026-12-22). A plan run without ``--ai-safe`` is as it was.

``touches`` was compared with the paths in the actions' arguments only, so auto-wire, which finds its rooms in the world,
changed rooms nobody had listed. Now the plan's own actions run ahead on the real project with their writes kept in
memory, and what they would write is compared.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine.paths import using_content_roots
from engine.tooling.plan_executor import PlanExecutor
from engine.tooling.plan_types import Action, Plan
from mesh_cli import ai
from tests.test_plan_undo_one_entry_per_file import (
    AUTO_WIRE,
    CAVE,
    HALL,
    WORLD,
    _case_sensitive_folder,
    _link_folder,
    _npc,
    _project,
    _region_plan,
    _tree,
)

REPO = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integration  # (filesystem, cwd)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "game"
    _project(path)
    monkeypatch.chdir(path)
    with using_content_roots([path]):
        yield path


def _everything(root: Path) -> dict[str, bytes]:
    """The whole folder, Mesh's own records too; the lock file is there for as long as a command runs."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != "owner.lock"}


def _apply(root: Path, actions: list[Action], touches: list[str], *, ai_safe: bool = True, dry_run: bool = False) -> int:
    """``mesh apply-plan [--ai-safe]``."""
    plan = root.parent / "plan.json"
    plan.write_text(json.dumps({"wizard": "t", "version": 1, "inputs": {"meta": {"touches": touches}},
                                "actions": [vars(action) for action in actions]}), encoding="utf-8")
    return ai._handle_apply_plan(argparse.Namespace(plan_path=str(plan), from_triage=False, no_lint=False,
                                                    dry_run=dry_run, run_tests=False, ai_safe=ai_safe))


def _execute(actions: list[Action], touches: list[str]) -> None:
    PlanExecutor().execute(Plan("t", 1, {"meta": {"touches": touches}}, actions), ai_safe=True)


def _targets(actions: list[Action]) -> list[str]:
    return sorted(PlanExecutor()._collect_action_targets(Plan("t", 1, {}, actions)))


def _unlisted(message: str) -> list[str]:
    found = re.search(r"doesn't list: (.*)\. List them", message)
    assert found, message
    return [Path(name).as_posix() for name in found[1].split(", ")]


def _create(path: str) -> Action:
    return Action("create_scene", {"path": path, "template": "empty"}, f"makes {path}")


# --------------------------------------------------------------------------------------- undeclared changes
def test_auto_wire_changing_an_unlisted_room_is_refused_and_writes_nothing(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _everything(root)
    assert _apply(root, [_create("scenes/new.json"), AUTO_WIRE], ["scenes/new.json", WORLD]) == 1
    out = capsys.readouterr().out
    assert "nothing was changed" in out and _unlisted(out) == [CAVE]
    assert _everything(root) == before
    assert _apply(root, [_create("scenes/new.json"), AUTO_WIRE], ["scenes/new.json", WORLD, CAVE]) == 0
    after = _tree(root)
    assert {k for k in after if after[k] != before.get(k)} == {"scenes/new.json", CAVE}


def test_a_dry_run_says_what_the_real_run_would_say(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _apply(root, [AUTO_WIRE], [WORLD], dry_run=True) == 1
    assert _unlisted(capsys.readouterr().out) == [CAVE]


def test_without_ai_safe_the_same_plan_still_runs(root: Path) -> None:
    before = _tree(root)
    assert _apply(root, [AUTO_WIRE], [WORLD], ai_safe=False) == 0
    after = _tree(root)
    assert {k for k in after if after[k] != before[k]} == {CAVE}


@pytest.mark.parametrize("spelling", ["{root}/scenes/cave.json", "./scenes/cave.json", "scenes/../scenes/cave.json"])
def test_a_listed_file_is_that_file_whatever_its_spelling(root: Path, spelling: str) -> None:
    before = _tree(root)
    _execute([AUTO_WIRE], [WORLD, spelling.format(root=root.as_posix())])
    assert _tree(root)[CAVE] != before[CAVE]


def _in_a_content_root(root: Path) -> None:
    (root / "packs/core/scenes").mkdir(parents=True)
    (root / CAVE).rename(root / "packs/core/scenes/cave.json")


def _by_absolute_path(root: Path) -> None:
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["cave"]["path"] = (root / CAVE).as_posix()
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")


def _through_a_link(root: Path) -> None:
    _link_folder(root)
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["cave"]["path"] = "rooms/cave.json"
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    hall = (root / HALL).read_text(encoding="utf-8").replace(CAVE, "rooms/cave.json")
    (root / HALL).write_text(hall, encoding="utf-8")


@pytest.mark.parametrize("where", ["as it is", _in_a_content_root, _by_absolute_path, _through_a_link],
                         ids=lambda where: where if isinstance(where, str) else where.__name__.strip("_"))
@pytest.mark.parametrize("plan", ["auto-wire", "region"])
def test_what_is_refused_is_exactly_what_the_run_changes(root: Path, where: Any, plan: str) -> None:
    """The look-ahead's list is the real run's, wherever the world finds its rooms: list what it names, and the run
    changes those files and no other."""
    if callable(where):
        where(root)
    actions = _region_plan(root) if plan == "region" else [AUTO_WIRE]
    before = _everything(root)
    with using_content_roots([root / "packs/core", root]):
        with pytest.raises(ValueError, match="doesn't list") as refused:
            _execute(actions, _targets(actions))
        assert _everything(root) == before
        unlisted = _unlisted(str(refused.value))
        assert [Path(name).name for name in unlisted] == ["cave.json"]
        _execute(actions, _targets(actions) + unlisted)
    after = _tree(root)
    changed = {k for k in after if after[k] != before.get(k) and not k.startswith("rooms/")}  # (the link's second view)
    assert set(unlisted) <= changed <= {*_targets(actions), *unlisted}
    if plan == "region":  # (the region's own rooms, wired in memory before they were on disk)
        assert len(changed) == 6


def test_a_room_the_plan_makes_and_wires_changes_the_room_it_leads_to(root: Path) -> None:
    """Only in memory, and found through the second content root: missing it would miss the way back in the hall."""
    actions = [_create("scenes/new.json"),
               Action("add_transition", {"scene_path": "scenes/new.json", "target_scene": HALL, "x": 1, "y": 1}, "a door"),
               Action("wire_world", {"world_path": WORLD, "scene_id": "new", "scene_path": "scenes/new.json"}, "wire"), AUTO_WIRE]
    before = _everything(root)
    with using_content_roots([root / "packs/core", root]):
        with pytest.raises(ValueError) as refused:
            _execute(actions, _targets(actions))
        assert _unlisted(str(refused.value)) == [CAVE, HALL] and _everything(root) == before
        _execute(actions, [*_targets(actions), CAVE, HALL])
    after = _tree(root)
    assert {k for k in after if after[k] != before.get(k)} == {"scenes/new.json", WORLD, CAVE, HALL}


def test_a_room_outside_the_project_is_refused_before_anything_is_written(root: Path, tmp_path: Path) -> None:
    from engine import project_ownership

    far = tmp_path / "far.json"
    far.write_text((root / CAVE).read_text(encoding="utf-8"), encoding="utf-8")
    for file in (WORLD, HALL):
        (root / file).write_text((root / file).read_text(encoding="utf-8").replace(CAVE, far.as_posix()), encoding="utf-8")
    before, outside = _everything(root), far.read_bytes()
    actions = [_create("scenes/new.json"), AUTO_WIRE]
    with project_ownership.acquire(root, project_ownership.AUTHORING) as held:
        with pytest.raises(PermissionError, match="isn't in the project"):
            PlanExecutor(owner=held).execute(
                Plan("t", 1, {"meta": {"touches": [*_targets(actions), far.as_posix()]}}, actions), ai_safe=True)
    assert _everything(root) == before and far.read_bytes() == outside


@pytest.mark.skipif(os.name != "nt", reason="case-sensitive folders on Windows; the Windows lane runs this on Windows")
def test_listing_a_room_doesnt_list_the_one_whose_name_differs_only_in_letter_case(root: Path) -> None:
    lower, upper = _case_sensitive_folder(root, "a.json", "A.json")
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["cave"]["path"] = upper
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    (root / HALL).write_text((root / HALL).read_text(encoding="utf-8").replace(CAVE, upper), encoding="utf-8")
    before = _everything(root)
    with pytest.raises(ValueError) as refused:
        _execute([_npc(lower, "One"), AUTO_WIRE], [lower, WORLD])
    assert _unlisted(str(refused.value)) == [upper] and _everything(root) == before


@pytest.mark.skipif(os.name != "nt", reason="one file under two letter cases; the Windows lane runs this on Windows")
def test_a_new_room_named_in_two_letter_cases_is_refused_not_missed(root: Path) -> None:
    """Neither is on disk yet, so whether auto-wire would find the room can't be told: it could miss a file."""
    actions = [_create("scenes/New_hub.json"), Action("wire_world", {
        "world_path": WORLD, "scene_id": "New_hub", "scene_path": "scenes/new_hub.json"}, "wire"), AUTO_WIRE]
    before = _everything(root)
    with pytest.raises(ValueError, match="use one spelling"):
        _execute(actions, _targets(actions))
    assert _everything(root) == before


def test_an_action_that_cant_be_done_stops_the_plan_before_the_first_write(root: Path) -> None:
    before = _everything(root)
    with pytest.raises(FileNotFoundError):
        _execute([_npc(CAVE, "Miner"), _npc("scenes/nowhere.json", "Nobody")], [CAVE, "scenes/nowhere.json"])
    assert _everything(root) == before


def test_a_new_pack_lists_the_file_it_writes_not_its_folder(root: Path) -> None:
    pack = Action("init_pack", {"path": "packs/mine", "id": "mine"}, "make a pack")
    with pytest.raises(ValueError, match="packs/mine/manifest.json"):
        _execute([pack], ["packs/mine"])
    assert not (root / "packs").exists()
    _execute([pack], ["packs/mine/manifest.json"])
    assert (root / "packs/mine/manifest.json").is_file()


# --------------------------------------------------------------------------------------- the real run's backstop
def test_a_write_the_look_ahead_missed_stops_before_that_file(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    monkeypatch.setattr(PlanExecutor, "_look_ahead", lambda self, plan: None)
    with pytest.raises(PermissionError, match="doesn't list it"):
        _execute([_create("scenes/new.json"), AUTO_WIRE], ["scenes/new.json", WORLD])
    assert (root / CAVE).read_bytes() == before[CAVE]
    stopped = next(line for line in capsys.readouterr().out.splitlines() if "half applied" in line)
    assert "new.json" in stopped and "cave.json" not in stopped
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def test_a_listed_room_the_plan_renames_by_letter_case_stays_listed(root: Path) -> None:
    other = "scenes/CAVE.json" if os.name == "nt" else CAVE
    _execute([_npc(CAVE, "One"), _npc(other, "Two"), _npc(CAVE, "Three")], [CAVE, other])
    assert len(json.loads((root / CAVE).read_text(encoding="utf-8"))["entities"]) == 3


# --------------------------------------------------------------------------------------- replacing a room
@pytest.mark.parametrize("dry_run", [False, True])
def test_replacing_a_room_is_refused_and_writes_nothing(root: Path, dry_run: bool,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    before = _everything(root)
    assert _apply(root, [_npc(HALL, "Porter"), _create(CAVE)], [HALL, CAVE], dry_run=dry_run) == 1
    out = capsys.readouterr().out
    assert "cave.json' already exists" in out and "can't replace it" in out
    assert _everything(root) == before


def test_without_ai_safe_a_room_is_still_replaced(root: Path) -> None:
    before = (root / CAVE).read_bytes()
    assert _apply(root, [_create(CAVE)], [CAVE], ai_safe=False) == 0
    assert (root / CAVE).read_bytes() != before


def test_a_room_the_same_plan_made_isnt_replaced_either(root: Path) -> None:
    before = _everything(root)
    with pytest.raises(FileExistsError, match="already exists"):
        _execute([_create("scenes/new.json"), _npc("scenes/new.json", "Porter"), _create("scenes/new.json")],
                 ["scenes/new.json"])
    assert _everything(root) == before


# --------------------------------------------------------------------------------------- the look-ahead never writes
LOOK_AHEAD_PROBE = '''
import json, os, sys
from pathlib import Path
from engine.paths import set_content_roots
from engine.tooling.plan_executor import PlanExecutor
from engine.tooling.plan_types import Action, Plan

root, how = Path.cwd(), sys.argv[1]
set_content_roots([root])
actions = [Action(**a) for a in json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))]
seen, watching = [], False
CHANGES = {"os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.link", "os.symlink", "os.truncate", "os.utime", "os.chmod",
           "os.chown", "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.move", "shutil.rmtree",
           "tempfile.mkstemp", "tempfile.mkdtemp", "subprocess.Popen", "os.system", "sqlite3.connect"}
WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

def hook(event, args):
    if watching and (event in CHANGES or event == "open" and (any(c in (args[1] or "") for c in "wax+") or args[2] & WRITING)):
        seen.append(f"{event} {args[0]}")

sys.addaudithook(hook)
run_action = PlanExecutor._run_action
def paused(self, action):
    run_action(self, action)
    if how == "killed" and action is actions[-1]:
        print("everything looked ahead at", file=sys.__stdout__, flush=True)
        sys.stdin.read()  # (until the test kills this process)
PlanExecutor._run_action = paused
executor = PlanExecutor()
executor._listed = set()
watching = True
try:
    executor._look_ahead(Plan("t", 1, {}, actions))
    raised = "nothing"
except Exception as error:
    raised = type(error).__name__
watching = False
print(json.dumps({"raised": raised, "changes": seen}))
'''


def _every_action() -> list[Action]:
    """One of each kind a plan has, each on what the ones before it would have written."""
    from engine.tooling.plan_linter import ACTION_SCHEMAS

    new = "scenes/fresh/new.json"
    actions = [Action("init_pack", {"path": "packs/mine", "id": "mine"}, ""), _create(new), _npc(new, "One"),
               Action("add_npc_dialogue", {"scene_path": new, "npc_name": "One", "lines": ["Hello."]}, ""),
               Action("add_transition", {"scene_path": new, "target_scene": HALL}, ""),
               Action("add_puzzle_switch_door", {"scene_path": CAVE, "id_prefix": "p"}, ""),
               Action("create_quest", {"path": "assets/more/quests.json", "id": "q", "title": "Q", "type": "fetch"}, ""),
               Action("wire_world", {"world_path": WORLD, "scene_id": "new", "scene_path": new}, ""), AUTO_WIRE,
               Action("polish_scene", {"path": new}, ""), Action("validate", {"scene_path": new}, "")]
    assert {action.type for action in actions} == set(ACTION_SCHEMAS)  # (a new kind of action is watched here too)
    return actions


def _on_disk(root: Path) -> dict[str, tuple[int, int, bytes]]:
    """Every file and folder: when it was written, its mode and its bytes."""
    return {p.relative_to(root).as_posix(): (p.stat().st_mtime_ns, p.stat().st_mode, p.read_bytes() if p.is_file() else b"")
            for p in [root, *sorted(root.rglob("*"))]}


@pytest.mark.parametrize("how", ["refused", "failed", "killed"])
def test_the_look_ahead_never_touches_the_disk(root: Path, tmp_path: Path, how: str) -> None:
    """Asked of Python itself: every open for writing, new folder, rename, delete or time change is reported to an audit
    hook. None happens, whether the look-ahead refuses the plan, an action fails in it, or it is killed at the end."""
    actions = _every_action() + ([_npc("scenes/nowhere.json", "Nobody")] if how == "failed" else [])
    (tmp_path / "probe.py").write_text(LOOK_AHEAD_PROBE, encoding="utf-8")
    (tmp_path / "actions.json").write_text(json.dumps([vars(action) for action in actions]), encoding="utf-8")
    before = _on_disk(root)
    probe = subprocess.Popen([sys.executable, str(tmp_path / "probe.py"), how, str(tmp_path / "actions.json")], cwd=root,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert probe.stdin and probe.stdout
    try:
        if how == "killed":
            assert probe.stdout.readline().strip() == "everything looked ahead at"
        else:
            probe.stdin.close()
            told = json.loads(probe.stdout.read().splitlines()[-1])
            assert told == {"raised": {"refused": "ValueError", "failed": "FileNotFoundError"}[how], "changes": []}
    finally:
        probe.kill()
        probe.wait(30)
        probe.stdout.close()
        probe.stdin.close()
    assert _on_disk(root) == before


def test_a_command_killed_in_the_look_ahead_leaves_no_lock_and_no_backup(root: Path, tmp_path: Path) -> None:
    """``mesh apply-plan --ai-safe`` holds the project while it looks ahead; killed there, the next command gets it."""
    from engine import project_ownership

    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"wizard": "t", "version": 1, "inputs": {"meta": {"touches": [WORLD, CAVE]}},
                                "actions": [vars(AUTO_WIRE)]}), encoding="utf-8")
    code = ("import sys; from engine.tooling.plan_executor import PlanExecutor as P\n"
            "P._look_ahead = lambda self, plan, real=P._look_ahead: (real(self, plan), "
            "print('looked ahead', file=sys.__stdout__, flush=True), sys.stdin.read())\n"
            "from mesh_cli.main import main; main(['apply-plan', '--ai-safe', sys.argv[1]])")
    before = _on_disk(root)
    command = subprocess.Popen([sys.executable, "-c", code, str(plan)], cwd=root, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert command.stdin and command.stdout
    try:
        assert any(line.strip() == "looked ahead" for line in command.stdout)
        assert project_ownership.owned(root) is not None
    finally:
        command.kill()
        command.wait(30)
        command.stdout.close()
        command.stdin.close()
    assert project_ownership.owned(root) is None
    after = _on_disk(root)
    # (the lock's file is every writing command's, and stays: what holds the project is the lock on it, gone above)
    assert after.keys() - before.keys() == {".mesh", ".mesh/owner.lock"}
    assert all(after[name] == before[name] for name in before if name != ".")
