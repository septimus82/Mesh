from __future__ import annotations

import sys
import types

import pytest

from engine.editor.editor_draw_controller import EditorDrawController
from engine.swallowed_exceptions import (
    format_swallowed_summary,
    get_and_reset_counts,
    read_counts,
    read_sites,
    record_swallowed,
    reset,
    should_log,
)

pytestmark = [pytest.mark.fast]


def test_record_swallowed_increments() -> None:
    reset()
    record_swallowed("test.site", RuntimeError("boom"))
    record_swallowed("test.site", RuntimeError("boom2"))
    counts = read_counts()
    assert counts.get("test.site") == 2
    sites = read_sites()
    assert sites["test.site"].count == 2
    assert sites["test.site"].first_seen_ts <= sites["test.site"].last_seen_ts
    assert (sites["test.site"].last_type, sites["test.site"].last_message) == ("RuntimeError", "boom2")  # the newest
    summary = format_swallowed_summary(limit=10)
    assert "swallowed_exceptions summary:" in summary
    assert "test.site: count=2" in summary
    reset()


def test_record_swallowed_keeps_a_long_message_to_200_characters_on_one_line() -> None:
    reset()
    record_swallowed("test.long", ValueError("line one\nline two " + "x" * 500))
    stats = read_sites()["test.long"]
    reset()
    assert stats.last_type == "ValueError"
    assert len(stats.last_message) == 200 and stats.last_message.startswith("line one line two x")
    assert stats.last_message.endswith("...")


def test_record_swallowed_keeps_the_message_not_a_note_added_to_it() -> None:
    """(#893 review) ``traceback`` puts ``add_note`` notes after the message line: the message is the line naming the
    exception, not the last one."""
    reset()
    exc = ValueError("the real message")
    exc.add_note("a note added on the way up")
    record_swallowed("test.note", exc)
    stats = read_sites()["test.note"]
    reset()
    assert stats.last_message == "the real message"


def test_record_swallowed_keeps_a_syntax_errors_file_and_line() -> None:
    """(#893 review) As ``str()`` says it: ``traceback`` puts the file and line on lines of their own."""
    reset()
    try:
        compile("x = (", "rooms/broken.py", "exec")
    except SyntaxError as exc:
        record_swallowed("test.syntax", exc)
    stats = read_sites()["test.syntax"]
    reset()
    assert stats.last_type == "SyntaxError"
    assert stats.last_message == "'(' was never closed (rooms/broken.py, line 1)"


def test_should_log_samples_per_site(monkeypatch: pytest.MonkeyPatch) -> None:
    reset()
    now = {"value": 100.0}

    def _fake_time() -> float:
        return now["value"]

    import engine.swallowed_exceptions as mod

    monkeypatch.setattr(mod.time, "time", _fake_time)
    assert should_log("site.alpha", sample_seconds=5.0) is True
    assert should_log("site.alpha", sample_seconds=5.0) is False
    now["value"] += 5.1
    assert should_log("site.alpha", sample_seconds=5.0) is True
    reset()


def test_tick_restore_records_swallow(monkeypatch: pytest.MonkeyPatch) -> None:
    reset()
    module_name = "engine.editor.editor_sprite_ghosting"
    monkeypatch.setitem(sys.modules, module_name, types.SimpleNamespace())
    EditorDrawController(types.SimpleNamespace()).restore_sprite_ghosting([object()], {})
    counts = read_counts()
    assert counts.get("engine.editor.editor_draw_controller.restore_sprite_ghosting", 0) >= 1
    get_and_reset_counts()
