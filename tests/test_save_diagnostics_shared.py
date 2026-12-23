"""How saving and loading describe a problem, in one place (TD4 X-b): engine.save_runtime.save_diagnostics."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine import save_manager, savegame
from engine.diagnostics import DiagnosticLevel
from engine.save_runtime import entity_state, io, payloads, quest_state
from engine.save_runtime.save_diagnostics import save_context, save_error_code

pytestmark = [pytest.mark.fast]


@pytest.mark.parametrize(
    ("slot", "path", "number"),
    [
        (3, "saves/save_1.json", 3),
        (0, "saves/save_1.json", 0),
        ("slot12b3", "saves/save_1.json", 12),
        ("autosave", "saves/save_1.json", None),  # (the name is asked, not the file)
        (None, "saves/save_1.json", 1),
        (None, "slot9/quick.json", None),  # (nor the folder)
        (None, None, None),
    ],
)
def test_a_saves_slot_number(slot: int | str | None, path: str | None, number: int | None) -> None:
    assert save_context(operation="save", save_path=path, slot=slot).get("slot") == number


def test_a_context_names_the_file_with_slashes_and_adds_the_extras() -> None:
    context = save_context(operation="load", save_path="saves\\quick.json", pointer="$/meta", extra={"b": 1, "a": 2})
    assert list(context.items()) == [
        ("operation", "load"), ("pointer", "$/meta"), ("save_path", "saves/quick.json"), ("a", 2), ("b", 1)]
    assert save_context(operation="load", save_path=Path("saves") / "quick.json")["save_path"] == "saves/quick.json"


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (PermissionError(), "SAVE_IO_PERMISSION"),
        (OSError(), "SAVE_WRITE_FAILED"),
        (TypeError(), "SAVE_SERIALIZE_FAILED"),
        (UnicodeError(), "SAVE_SERIALIZE_FAILED"),
        (RuntimeError(), "SAVE_WRITE_FAILED"),
    ],
)
def test_every_failed_save_has_a_code_and_each_saver_its_hint(exc: Exception, code: str) -> None:
    assert save_error_code(exc) == code
    assert save_manager._SAVE_HINTS[code] and savegame._SAVE_HINTS[code]


@pytest.mark.parametrize("module", [entity_state, quest_state, payloads], ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_a_finding_is_one_line_and_says_where(module: object) -> None:
    found = module._diagnostic(  # type: ignore[attr-defined]
        level=DiagnosticLevel.WARN, code="C", message="restore failed: line 1\n  line 2", source="saves\\a.json", pointer="$/x",
        context_extra={"z": 1, "a": 2})
    assert found.message == "restore failed: line 1 line 2"
    assert found.context == {"source": "saves/a.json", "pointer": "$/x", "a": 2, "z": 1}


def test_a_finding_in_a_file_being_read_names_the_file() -> None:
    found = io._diagnostic(level=DiagnosticLevel.ERROR, code="C", message="cut off", file_label="slot.json")
    assert found.context == {"file": "slot.json", "pointer": "$"}


def test_what_a_player_is_told_when_a_save_fails() -> None:
    """The slots' hints are shown in the game ("Couldn't save the game: ..."), so their words are pinned; so are the other
    saver's, which the log and the diagnostics show."""
    assert save_manager._SAVE_HINTS == {
        "SAVE_IO_PERMISSION": "Check write permissions for the save directory.",
        "SAVE_SERIALIZE_FAILED": "The save payload is invalid. Retry after restarting the scene.",
        "SAVE_WRITE_FAILED": "Retry saving after checking disk space and write permissions.",
    }
    assert savegame._SAVE_HINTS == {
        "SAVE_IO_PERMISSION": "Check write permissions for the target save location.",
        "SAVE_SERIALIZE_FAILED": "The save payload is invalid and could not be serialized.",
        "SAVE_WRITE_FAILED": "Retry after checking disk space and permissions.",
    }
