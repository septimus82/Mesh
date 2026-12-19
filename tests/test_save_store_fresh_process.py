"""D2 across processes (each step its own process: tests/_save_store_worker.py, a headless window with the real game
state, SaveManager and title menu): Continue restores what Save wrote, the newest save, and a save killed mid-write
leaves the previous one whole and still the one Continue loads."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._save_store_worker import run_step

pytestmark = pytest.mark.integration  # (subprocesses)


def test_continue_restores_what_save_wrote(tmp_path: Path) -> None:
    saves = str(tmp_path / "saves")
    assert run_step("save", saves, "quicksave", "7") == (0, {"saved": True})
    code, out = run_step("continue", saves)
    assert code == 0 and out["items"][0] == "continue", out
    assert out["scene_changes"] == [str(tmp_path / "saves" / "quicksave.json")]
    assert (out["gold"], out["flag"], out["menu_open"]) == (7, True, False)


def test_continue_restores_the_newest_save(tmp_path: Path) -> None:
    saves = str(tmp_path / "saves")
    for slot, gold in (("save_20261201_100000", "1"), ("quicksave", "2"), ("save_20261201_100000", "3")):
        assert run_step("save", saves, slot, gold)[0] == 0
        code, out = run_step("continue", saves)
        assert code == 0 and out["gold"] == int(gold), out


@pytest.mark.parametrize("where", ["write", "replace"], ids=["half written", "written, not yet in place"])
def test_a_save_killed_mid_write_leaves_the_previous_one_whole(tmp_path: Path, where: str) -> None:
    saves = tmp_path / "saves"
    assert run_step("save", str(saves), "quicksave", "5")[0] == 0
    before = (saves / "quicksave.json").read_bytes()
    code, out = run_step("crash", str(saves), "quicksave", "9", where)
    assert code == 17 and out.get("saved") is None, (code, out)  # (killed: it never got to say)
    assert (saves / "quicksave.json").read_bytes() == before
    leftovers = [p.name for p in saves.iterdir() if p.name.endswith(".tmp")]
    assert len(leftovers) == 1, leftovers  # (the interrupted write's own file, beside it)
    code, out = run_step("continue", str(saves))
    assert code == 0 and out["items"][0] == "continue" and out["gold"] == 5, out
