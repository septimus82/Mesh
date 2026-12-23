"""``mesh undo-last-plan`` puts every file back to before the plan, whatever spelling the plan's actions used for it.

Auto-wire names a room by its absolute path and every other action by the plan's relative one, so one room got two
backup entries, the second a copy taken halfway through the plan. The undo restored that copy last: rooms the plan had
created came back, edits it had made stayed, and the command still said "Undo successful". Now one file has one entry,
its first state, and an undo is only called successful once every file has been checked.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine.paths import using_content_roots
from engine.tooling.plan_executor import BackupManager, PlanExecutor
from engine.tooling.plan_types import Action, Plan

pytestmark = pytest.mark.integration  # (filesystem, cwd)

WORLD, HALL, CAVE = "worlds/main.json", "scenes/hall.json", "scenes/cave.json"
AUTO_WIRE = Action("auto_wire_transitions", {"world_path": WORLD}, "wire the rooms")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project with a hall that leads to a cave, and no way back: auto-wire changes the cave."""
    path = tmp_path / "game"
    _project(path)
    monkeypatch.chdir(path)
    with using_content_roots([path]):
        yield path


def _project(path: Path) -> None:
    door = {"name": "To the cave", "x": 1, "y": 1, "behaviours": ["SceneTransition"],
            "behaviour_config": {"SceneTransition": {"target_scene": CAVE}}}
    for rel, data in {
        "config.json": {"start_scene": HALL, "world_file": WORLD},
        HALL: {"name": "hall", "settings": {}, "layers": [], "entities": [door]},
        CAVE: {"name": "cave", "settings": {}, "layers": [], "entities": []},
        WORLD: {"id": "main", "start_scene": "hall", "scenes": {"hall": {"path": HALL}, "cave": {"path": CAVE}}, "links": []},
        "assets/data/quests.json": {"quests": []},
    }.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(json.dumps(data), encoding="utf-8")


def _link_folder(root: Path) -> None:
    """``rooms``: another way to ``scenes``."""
    if os.name == "nt":  # (a junction: a folder link needs a privilege)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "rooms"), str(root / "scenes")], check=True,
                       capture_output=True)
    else:
        (root / "rooms").symlink_to(root / "scenes", target_is_directory=True)


def _npc(scene: str, name: str) -> Action:
    return Action("add_npc", {"scene_path": scene, "role": "villager", "name": name}, f"adds {name}")


def _execute(*actions: Action) -> PlanExecutor:
    executor = PlanExecutor()
    executor.execute(Plan(wizard="t", version=1, inputs={}, actions=list(actions)))
    return executor


def _tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but Mesh's own records."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and ".mesh" not in p.relative_to(root).parts}


def _manifest(root: Path) -> dict[str, Any]:
    newest = sorted((root / ".mesh/plan_backups").glob("*/manifest.json"))[-1]
    return dict(json.loads(newest.read_text(encoding="utf-8")))


def _region_plan(root: Path) -> list[Action]:
    """The actions ``mesh wizard new-region`` writes, into this project's world, auto-wiring all of it."""
    import argparse

    from engine.tooling import wizard_command

    parser = argparse.ArgumentParser()
    wizard_command.add_wizard_arguments(parser)
    out = root.parent / "region.json"
    assert wizard_command.wizard_command(parser.parse_args(
        ["new-region", "--name-prefix", "demo", "--into-world", WORLD, "--plan", str(out)])) == 0
    actions = [Action(**a) for a in json.loads(out.read_text(encoding="utf-8"))["actions"]]
    for action in actions:
        action.args.pop("scene_ids", None)  # (auto-wire the whole world, as a plan may, not only the region's rooms)
    assert "auto_wire_transitions" in [a.type for a in actions]
    return actions


# --------------------------------------------------------------------------------------- the reproduction
def test_undoing_a_region_plan_restores_the_whole_project(root: Path) -> None:
    before = _tree(root)
    _execute(*_region_plan(root))
    after = _tree(root)
    assert after.keys() - before.keys() == {"scenes/demo_hub.json", "scenes/demo_interior.json", "scenes/demo_dungeon.json"}
    assert after[CAVE] != before[CAVE]  # (a room the project already had, wired too)
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def test_a_room_changed_before_it_is_auto_wired_goes_back_to_before_the_plan(root: Path) -> None:
    before = _tree(root)
    _execute(_npc(CAVE, "Miner"), AUTO_WIRE)
    assert len(json.loads((root / CAVE).read_text(encoding="utf-8"))["entities"]) == 2
    manifest = _manifest(root)
    assert sorted(Path(e).as_posix() for e in manifest["modified"]) == [CAVE, WORLD]  # (one entry each, relative)
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


# --------------------------------------------------------------------------------------- every spelling
SPELLINGS = {"absolute": "{root}/scenes/cave.json", "dotdot": "scenes/../scenes/cave.json", "through_a_link": "rooms/cave.json"}
if os.name == "nt":  # (elsewhere these name other files)
    SPELLINGS |= {"backslashes": "scenes\\cave.json", "case": "Scenes/CAVE.json"}


@pytest.mark.parametrize("spelling", SPELLINGS)
@pytest.mark.parametrize("first", ["plain", "other"])
def test_a_file_has_one_entry_whatever_the_spelling(root: Path, spelling: str, first: str) -> None:
    other = SPELLINGS[spelling].format(root=root)
    _link_folder(root)
    before = _tree(root)
    names = [CAVE, other] if first == "plain" else [other, CAVE]
    _execute(_npc(names[0], "One"), _npc(names[1], "Two"))
    manifest = _manifest(root)
    assert [Path(e).as_posix() for e in manifest["modified"]] == [CAVE] and manifest["created"] == []
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def test_a_created_file_named_two_ways_is_gone_after_the_undo(root: Path) -> None:
    before = _tree(root)
    _execute(Action("create_scene", {"path": "scenes/new.json", "template": "empty"}, "make"),
             _npc(str(root / "scenes/new.json"), "One"))
    assert _manifest(root)["modified"] == []
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name == "nt", reason="a file link needs a privilege on Windows; the Linux lane runs this on Linux")
def test_a_link_to_a_file_and_that_file_stay_two_entries(root: Path) -> None:
    """A plan's write replaces the link, not what it points to, so each has its own state from before the plan."""
    (root / "scenes/alias.json").symlink_to(root / CAVE)
    before = _tree(root)
    _execute(_npc("scenes/alias.json", "One"), _npc(CAVE, "Two"))
    assert len(_manifest(root)["modified"]) == 2
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name != "nt", reason="the Windows path length limit; the Windows lane runs this on Windows")
def test_auto_wire_in_a_deep_project_doesnt_repeat_its_path_in_the_backup(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deep = tmp_path / ("d" * max(1, 150 - len(str(tmp_path))))
    _project(deep)
    monkeypatch.chdir(deep)
    before = _tree(deep)
    with using_content_roots([deep]):
        _execute(AUTO_WIRE)  # (the room's absolute path inside the backup folder would be over 260 characters)
    assert _tree(deep)[CAVE] != before[CAVE]
    assert PlanExecutor().undo_last() is True
    assert _tree(deep) == before


# --------------------------------------------------------------------------------------- two files, not one
LOOKALIKES = {"kelvin": ("k", "\u212a"), "ohm": ("\u03c9", "\u2126"), "angstrom": ("\u00e5", "\u212b")}


@pytest.mark.parametrize("letters", LOOKALIKES)
@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("second_is", ["there", "created"])
def test_names_python_folds_together_but_the_file_system_doesnt_are_two_files(
        root: Path, letters: str, first: int, second_is: str) -> None:
    one, two = (f"scenes/{letter}.json" for letter in (LOOKALIKES[letters] if first == 0 else LOOKALIKES[letters][::-1]))
    (root / one).write_text('{"name": "one", "entities": []}', encoding="utf-8")
    make = [Action("create_scene", {"path": two, "template": "empty"}, "make")]
    if second_is == "there":
        (root / two).write_text('{"name": "two", "entities": []}', encoding="utf-8")
        make = []
    before = _tree(root)
    _execute(_npc(one, "One"), *make, _npc(two, "Two"))
    manifest = _manifest(root)
    assert len(manifest["modified"]) + len(manifest["created"]) == 2
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def test_two_hard_linked_names_are_two_files(root: Path) -> None:
    """The same file to ``samefile``, but a plan's write replaces one name and leaves the other."""
    os.link(root / CAVE, root / "scenes/twin.json")
    before = _tree(root)
    manager = BackupManager()
    manager.start_backup("t")
    for name in (CAVE, "scenes/twin.json"):  # (both asked about while they are linked: the first write parts them)
        manager.backup_file(Path(name))
    for name in (CAVE, "scenes/twin.json"):
        PlanExecutor()._write_file(Path(name), f'{{"changed": "{name}"}}')
    manager.finish_backup()
    assert len(_manifest(root)["modified"]) == 2
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name != "nt", reason="short 8.3 names; the Windows lane runs this on Windows")
def test_a_file_named_by_its_short_name_is_written_under_its_own(root: Path) -> None:
    import ctypes

    room = root / "scenes/a room with a long name.json"
    room.write_text('{"name": "long", "entities": []}', encoding="utf-8")
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(room), buffer, 1024)
    if "~" not in Path(buffer.value).name:
        pytest.skip("this drive makes no short 8.3 names")
    before = _tree(root)
    _execute(_npc(f"scenes/{Path(buffer.value).name}", "One"), _npc("scenes/a room with a long name.json", "Two"))
    assert _tree(root).keys() == before.keys()  # (no second file under the short name)
    assert len(json.loads(room.read_text(encoding="utf-8"))["entities"]) == 2
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def _case_sensitive_folder(root: Path, *names: str) -> list[str]:
    """``rooms`` with one room per name, in a folder where letter case tells files apart (WSL makes such folders)."""
    folder = root / "rooms"
    folder.mkdir()
    subprocess.run(["fsutil", "file", "setCaseSensitiveInfo", str(folder), "enable"], check=True, capture_output=True)
    for name in names:
        (folder / name).write_text(json.dumps({"name": f"was {name}", "entities": []}), encoding="utf-8")
    assert sorted(os.listdir(folder)) == sorted(names)
    return [f"rooms/{name}" for name in names]


@pytest.mark.skipif(os.name != "nt", reason="case-sensitive folders on Windows; the Windows lane runs this on Windows")
def test_two_files_whose_copies_would_share_a_place_are_both_restored(root: Path) -> None:
    lower, upper = _case_sensitive_folder(root, "a.json", "A.json")
    before = _tree(root)
    _execute(_npc(lower, "One"), _npc(upper, "Two"))
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name != "nt", reason="case-sensitive folders on Windows; the Windows lane runs this on Windows")
def test_they_are_both_restored_in_a_project_opened_through_a_link(
        root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lower, upper = _case_sensitive_folder(root, "a.json", "A.json")
    before = _tree(root)
    link = tmp_path / "elsewhere" / "opened here"  # (in another folder, under another name: ``..`` from it isn't root's)
    link.parent.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(root)], check=True, capture_output=True)
    monkeypatch.chdir(link)
    _execute(_npc(lower, "One"), _npc(upper, "Two"))
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name != "nt", reason="case-sensitive folders on Windows; the Windows lane runs this on Windows")
def test_a_copy_with_no_place_of_its_own_stops_the_plan_and_overwrites_none(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rooms = _case_sensitive_folder(root, "ab.json", "aB.json", "Ab.json")
    before = _tree(root)
    with pytest.raises(FileExistsError, match="another file's copy"):
        _execute(*(_npc(room, "One") for room in rooms))
    assert _tree(root)[rooms[2]] == before[rooms[2]]  # (the third isn't written)
    assert "half applied" in capsys.readouterr().out
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name != "nt", reason="case-sensitive folders on Windows; the Windows lane runs this on Windows")
def test_an_old_backup_with_one_copy_for_two_files_is_refused(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lower, upper = _case_sensitive_folder(root, "a.json", "A.json")
    _old_backup(root, [], [(lower, "{}"), (upper, "{}")])
    changed = _tree(root)
    assert PlanExecutor().undo_last() is False
    assert "one copy for both" in capsys.readouterr().out and _tree(root) == changed


def test_a_file_that_went_missing_isnt_made_again_under_other_letters(root: Path) -> None:
    """Neither is there, so the file system can't say if they are one file: refused, never guessed."""
    manager = BackupManager()
    manager.start_backup("t")
    manager.backup_file(Path(CAVE))
    copy = (root / CAVE).read_bytes()
    (root / CAVE).unlink()
    if os.name == "nt":
        with pytest.raises(FileNotFoundError, match="the same file"):
            manager.backup_file(Path("scenes/CAVE.json"))
    manager.backup_file(Path(CAVE))  # (its own name: known, its first state kept)
    assert manager.manifest == {"modified": [str(Path(CAVE))], "created": []}
    manager.finish_backup()
    assert PlanExecutor().undo_last() is True and (root / CAVE).read_bytes() == copy


# --------------------------------------------------------------------------------------- an undo that can't finish
def _three_files(root: Path) -> dict[str, bytes]:
    """A plan that makes one room and changes two; the project before it."""
    before = _tree(root)
    _execute(Action("create_scene", {"path": "scenes/new.json", "template": "empty"}, "make"), _npc(CAVE, "One"),
             _npc(HALL, "Two"))
    return before


def test_a_read_only_file_refuses_the_undo_before_anything_changes(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _three_files(root)
    after = _tree(root)
    (root / HALL).chmod(0o444)
    try:
        assert PlanExecutor().undo_last() is False
        out = capsys.readouterr().out
        assert "Not restored: nothing was changed" in out and "hall.json (it is read-only" in out and "cave.json" not in out
        assert _tree(root) == after
    finally:
        (root / HALL).chmod(0o644)
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


@pytest.mark.skipif(os.name != "nt", reason="an open file blocks a delete only there; the Windows lane runs this on Windows")
@pytest.mark.parametrize("held", ["scenes/new.json", HALL])
def test_a_file_held_open_refuses_the_undo_before_anything_changes(
        root: Path, held: str, capsys: pytest.CaptureFixture[str]) -> None:
    before = _three_files(root)
    after = _tree(root)
    with (root / held).open("rb"):
        assert PlanExecutor().undo_last() is False
        out = capsys.readouterr().out
        assert "nothing was changed" in out and Path(held).name + " (it is read-only or open" in out
        assert _tree(root) == after
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def _stop_the_undo_at_the_hall(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    real = shutil.copy2

    def full(src: Any, dst: Any) -> Any:
        if "hall" in Path(dst).name:
            Path(dst).write_text("half", encoding="utf-8")
            raise OSError(28, "No space left on device")
        return real(src, dst)

    with monkeypatch.context() as patched:
        patched.setattr(shutil, "copy2", full)
        assert PlanExecutor().undo_last() is False


def test_an_undo_that_stopped_partway_says_so_and_carries_on(
        root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    before = _three_files(root)
    after = _tree(root)
    _stop_the_undo_at_the_hall(monkeypatch)
    out = capsys.readouterr().out
    stopped = next(line for line in out.splitlines() if "stopped partway" in line)
    assert "hall.json" in stopped and "cave.json" not in stopped and "undo-last-plan again" in stopped
    assert _tree(root) == {**before, HALL: after[HALL]}  # (the hall whole, as the plan left it; no temporary file)
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before and "carrying on" in capsys.readouterr().out
    assert PlanExecutor().undo_last() is False  # (finished: the same backup is never undone again)
    assert _tree(root) == before


@pytest.mark.parametrize("edited", ["scenes/new.json", CAVE, HALL])
def test_work_done_after_an_undo_stopped_partway_is_never_erased(
        root: Path, monkeypatch: pytest.MonkeyPatch, edited: str) -> None:
    _three_files(root)
    _stop_the_undo_at_the_hall(monkeypatch)
    (root / edited).write_text('{"made since": true}', encoding="utf-8")
    now = _tree(root)
    assert PlanExecutor().undo_last() is False
    assert _tree(root) == now


# --------------------------------------------------------------------------------------- a plan that stops
def test_a_plan_that_stops_says_it_is_half_applied_and_the_undo_restores_it(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    with pytest.raises(FileNotFoundError):
        _execute(Action("create_scene", {"path": "scenes/new.json", "template": "empty"}, "make"), _npc(CAVE, "Miner"),
                 AUTO_WIRE, _npc("scenes/nowhere.json", "Nobody"))
    out = capsys.readouterr().out
    stopped = next(line for line in out.splitlines() if "half applied" in line)
    assert "cave.json" in stopped and "new.json" in stopped and "mesh undo-last-plan" in stopped
    assert "nowhere.json" not in stopped and "main.json" not in stopped  # (never written: not said to be changed)
    assert "Attempting rollback" not in out
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before


def test_a_plan_that_stops_before_it_writes_says_nothing_changed(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    with pytest.raises(FileNotFoundError):
        _execute(_npc("scenes/nowhere.json", "Nobody"))
    out = capsys.readouterr().out
    assert "before it changed any file" in out and "half applied" not in out
    assert _tree(root) == before


def test_a_plan_that_stops_in_the_sandbox_never_says_the_project_is_half_applied(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from engine.tooling.plan_tester import PlanTester

    with pytest.raises(FileNotFoundError):
        PlanTester(root).run_ai_tests(Plan("t", 1, {}, [_npc(CAVE, "Miner"), _npc("scenes/nowhere.json", "Nobody")]))
    assert "half applied" not in capsys.readouterr().out


# --------------------------------------------------------------------------------------- backups already on disk
def _old_backup(root: Path, created: list[str], modified: list[tuple[str, str]]) -> None:
    """A backup as the old recorder left it: entries in the order they were recorded, each with its copy."""
    backup = root / ".mesh/plan_backups/2000_old"
    for entry, copy in modified:
        dest = backup / "files" / entry
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(copy, encoding="utf-8")
    entries = [*created, *(entry for entry, _ in modified)]
    (backup / "manifest.json").write_text(json.dumps({
        "version": 2, "completed": True, "created": created, "modified": [entry for entry, _ in modified],
        "after": {entry: BackupManager.fingerprint(Path(entry)) for entry in entries}}), encoding="utf-8")


def test_an_old_backup_with_a_file_twice_restores_the_state_recorded_first(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _link_folder(root)
    before = _tree(root)
    halfway = '{"halfway": true}'
    first = (root / CAVE).read_text(encoding="utf-8")
    (root / CAVE).write_text('{"after": true}', encoding="utf-8")
    (root / "scenes/new.json").write_text('{"after": true}', encoding="utf-8")
    _old_backup(root, ["scenes/new.json"],
                [(CAVE, first), ("rooms/cave.json", halfway), ("rooms/new.json", halfway)])
    assert PlanExecutor().undo_last() is True
    assert _tree(root) == before
    assert "recorded 2 file(s) twice" in capsys.readouterr().out


def test_an_old_backup_whose_first_copy_was_overwritten_is_refused(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Two spellings that share one place in the backup: the later copy replaced the first, so the state from before
    the plan is lost."""
    (root / CAVE).write_text('{"after": true}', encoding="utf-8")
    _old_backup(root, [], [(CAVE, '{"halfway": true}'), ("scenes/../scenes/cave.json", '{"halfway": true}')])
    changed = _tree(root)
    assert PlanExecutor().undo_last() is False
    out = capsys.readouterr().out
    assert "Not restored: nothing was changed" in out and "cave.json" in out and "partway through the plan" in out
    assert "The copies it does have are in" in out
    assert _tree(root) == changed


# --------------------------------------------------------------------------------------- success is checked
def test_an_undo_that_left_a_file_wrong_never_says_it_succeeded(
        root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import shutil

    _execute(_npc(CAVE, "Miner"))
    monkeypatch.setattr(shutil, "copy2", lambda _src, dst: Path(dst).write_text("{}", encoding="utf-8"))
    assert PlanExecutor().undo_last() is False
    out = capsys.readouterr().out
    assert "cave.json" in out and "Restore complete" not in out and "Not fully restored" in out
