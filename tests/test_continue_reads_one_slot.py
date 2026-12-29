"""Which save the title menu's Continue loads is found by loading one slot, not all of them; it is the one that loading
them all gives (that way is kept here, as the oracle). Counts and folders of real slots, no clock."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

import pytest

from engine.save_runtime import io as save_io
from engine.save_runtime.restore_policy import SLOT_POLICY
from engine.save_runtime.save_diagnostics import SaveDiagnosticsAggregator
from tests._save_store_worker import Window

pytestmark = pytest.mark.fast


def _old_way(manager: Any) -> str | None:
    best = None
    for slot in manager.list_saves():
        path = manager._load_path(slot)
        ok, data, _ = save_io.load_and_validate_payload(path, source=str(path), strict_schema=SLOT_POLICY.strict_schema,
                                                        aggregator=SaveDiagnosticsAggregator(), policy=SLOT_POLICY)
        if not ok or not isinstance(data, dict) or manager._missing_room(data) is not None:
            continue
        meta = data.get("meta")
        key = (str(meta.get("timestamp") or "") if isinstance(meta, dict) else "", path.stat().st_mtime_ns)
        if best is None or key > best[0]:
            best = (key, slot)
    return best[1] if best else None


@pytest.fixture
def saves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "saves"
    folder.mkdir()
    monkeypatch.setenv("MESH_SAVEGAME_PATH", str(folder / "save_1.json"))
    window = Window(folder)
    assert window.save_manager.save_game("made")
    (folder / "made.json").rename(tmp_path / "made.json")
    return folder


def _spoiled(rng: random.Random, data: dict[str, Any]) -> bytes:
    """A slot as it may be found: written by the game, by hand, by a newer version, half gone ..."""
    how = rng.randrange(12)
    if how == 0:
        data["save_schema_version"] = 999
    if how == 1:
        data["meta"]["scene_path"] = ""
    if how == 2:
        data["meta"]["timestamp"] = rng.choice((None, 5, ["2027"], {"a": {"b": 1}}))
    if how == 3:
        del data["meta"]
    if how == 4:  # (a text that looks like the meta, and an inner one)
        data["game_state"]["values"] = {"note": '\n  "meta": {"timestamp": "2099"}\n  }', "meta": {"timestamp": "2098"}}
    if how == 9:  # (written again by another tool: an inner "meta" two spaces in)
        return json.dumps({"aaa": {"meta": {"timestamp": "1970"}}, **data}, indent=1).encode()
    text = json.dumps(data, indent=2 if how != 5 else rng.choice((None, 1, 4)), sort_keys=how != 6)
    raw = text.encode()
    if how == 10:  # (merged by hand: the last "meta" counts)
        raw = raw.replace(b'{\n  "', b'{\n  "meta": {\n    "timestamp": "1970"\n  },\n  "', 1)
    if how == 11:
        raw = raw.replace(b'"timestamp": ', b'"deep": ' + b"[" * 100_000 + b"]" * 100_000 + b', "timestamp": ')
    if how == 7:
        raw = raw.replace(b"\n", b"\r\n")
    return raw[:rng.randrange(len(raw))] if how == 8 else raw


def test_continue_is_the_slot_that_loading_every_one_gives(saves: Path) -> None:
    good = (saves.parent / "made.json").read_text(encoding="utf-8")
    found = set()
    for seed in range(120):
        rng = random.Random(seed)
        for old in saves.glob("*.json"):
            old.unlink()
        for number in range(rng.randrange(6)):
            data = json.loads(good)
            data["meta"]["timestamp"] = f"2026-12-0{rng.randrange(1, 5)}T10:00:00"
            path = saves / f"slot_{number}.json"
            path.write_bytes(_spoiled(rng, data) if rng.random() < 0.6 else (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())
            seconds = 1_700_000_000 + rng.randrange(3)
            os.utime(path, (seconds, seconds))
        manager = Window(saves).save_manager
        assert manager.continue_save() == _old_way(manager), seed
        found.add(manager.continue_save())
    assert len(found) > 4, "none, the first, a later one ..."


def test_with_one_time_inside_two_slots_the_files_own_time_decides(saves: Path) -> None:
    good = (saves.parent / "made.json").read_bytes()
    for newer in ("slot_a", "slot_b"):
        for slot in ("slot_a", "slot_b"):
            (saves / f"{slot}.json").write_bytes(good)  # (a slot file copied)
            seconds = 1_700_000_000 + (slot == newer)
            os.utime(saves / f"{slot}.json", (seconds, seconds))
        assert Window(saves).save_manager.continue_save() == newer


@pytest.mark.parametrize("how", ["inner meta", "two metas", "very deep"])
def test_a_slot_not_written_as_the_game_does_is_loaded_to_know_its_time(saves: Path, how: str) -> None:
    good = (saves.parent / "made.json").read_text(encoding="utf-8")
    time = json.loads(good)["meta"]["timestamp"]
    (saves / "older.json").write_text(good.replace(time, "2026-12-01"), encoding="utf-8", newline="\n")
    newest = good.replace(time, "2026-12-09")
    if how == "inner meta":
        newest = json.dumps({"aaa": {"meta": {"timestamp": "1970"}}, **json.loads(newest)}, indent=1)
    elif how == "two metas":
        newest = newest.replace('{\n  "', '{\n  "meta": {\n    "timestamp": "1970"\n  },\n  "', 1)
    else:  # (it can't be loaded: passed over)
        newest = newest.replace('"timestamp": ', '"deep": ' + "[" * 100_000 + "]" * 100_000 + ', "timestamp": ')
    (saves / "newest.json").write_text(newest, encoding="utf-8", newline="\n")
    manager = Window(saves).save_manager
    assert manager.continue_save() == _old_way(manager) == ("older" if how == "very deep" else "newest")


def test_only_the_slot_it_gives_is_loaded(saves: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = (saves.parent / "made.json").read_text(encoding="utf-8")
    for number in range(10):
        (saves / f"slot_{number}.json").write_text(good.replace(json.loads(good)["meta"]["timestamp"], f"2026-12-{10 + number}"),
                                                   encoding="utf-8", newline="\n")
    loaded: list[str] = []
    load = save_io.load_and_validate_payload
    monkeypatch.setattr(save_io, "load_and_validate_payload", lambda path, **k: (loaded.append(path.stem), load(path, **k))[1])
    manager = Window(saves).save_manager
    assert manager.continue_save() == "slot_9" and loaded == ["slot_9"]
    (saves / "slot_9.json").write_text("{", encoding="utf-8")
    loaded.clear()
    assert manager.continue_save() == "slot_8" and loaded == ["slot_9", "slot_8"]
