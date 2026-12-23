"""The legacy editor's keymap.json: a file it can't read is named, never taken for an empty one and written over (the rule of
#1004). Before, it was ignored without a word, and the key-binding panel's "Apply & Save" replaced it."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.editor import editor_keybinds_controller, editor_keymap_controller
from engine.editor.editor_keybinds_controller import EditorKeybindsController
from engine.editor.editor_keymap_controller import EditorKeymapController

pytestmark = [pytest.mark.fast]

DAMAGED = [
    (b'{\n  "undo": "Ctrl+Z",\n  "redo": \n}', "isn't valid JSON", "line 4"),
    ('{"undo": "Ctrl+é"}'.encode("latin-1"), "isn't UTF-8 text", "byte"),
    (b'"Ctrl+Z"', "isn't a JSON object or list", ""),
]
IDS = ["cut off", "not UTF-8", "just a text"]


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """An editor of the project in ``tmp_path``; ``said``: what it tells its user."""
    monkeypatch.setattr(editor_keybinds_controller, "get_repo_root", lambda: tmp_path)
    monkeypatch.delenv("PYGBAG", raising=False)
    said: list[str] = []
    return SimpleNamespace(_repo_root_override=tmp_path, _get_repo_root=lambda: tmp_path, _keymap_overrides={}, window=None,
                           feedback=SimpleNamespace(error=said.append), said=said)


def _apply_and_save(editor: Any) -> None:
    editor._keymap_overrides = {("global", "undo"): "Ctrl+U"}
    EditorKeybindsController(editor).apply_changes()


@pytest.mark.parametrize(("content", "wrong", "where"), DAMAGED, ids=IDS)
def test_saving_leaves_a_damaged_file_alone_and_says_why(content: bytes, wrong: str, where: str, editor: Any, tmp_path: Path) -> None:
    path = tmp_path / "keymap.json"
    path.write_bytes(content)
    _apply_and_save(editor)
    assert path.read_bytes() == content
    (said,) = editor.said
    assert "not saved" in said and str(path) in said and wrong in said and where in said
    assert editor._keymap_overrides == {("global", "undo"): "Ctrl+U"}  # (used until the editor closes)


@pytest.mark.parametrize(("content", "wrong", "where"), DAMAGED, ids=IDS)
def test_loading_a_damaged_file_says_so(
    content: bytes, wrong: str, where: str, editor: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "keymap.json").write_bytes(content)
    logged: list[str] = []
    monkeypatch.setattr(editor_keymap_controller.logger, "warning", lambda text, *args: logged.append(text % args))
    keymap = EditorKeymapController(editor)
    keymap.load_overrides()
    assert keymap.keymap_overrides == {}
    (said,) = logged
    assert wrong in said and where in said and str(tmp_path / "keymap.json") in said


@pytest.mark.parametrize("before", [None, b"{}", b"\xef\xbb\xbf[]", b'{"redo": "Ctrl+R"}'], ids=["no file", "{}", "BOM", "good"])
def test_a_good_file_is_saved_and_read_back(before: bytes | None, editor: Any, tmp_path: Path) -> None:
    path = tmp_path / "keymap.json"
    if before is not None:
        path.write_bytes(before)
    _apply_and_save(editor)
    assert editor.said == [] and json.loads(path.read_text(encoding="utf-8")) == [
        {"scope": "global", "action_id": "undo", "shortcut": "Ctrl+U"}]
    keymap = EditorKeymapController(editor)
    keymap.load_overrides()
    assert keymap.keymap_overrides == {("global", "undo"): "Ctrl+U"}


def test_a_shortcut_named_twice_is_used_but_not_saved_over(editor: Any, tmp_path: Path) -> None:
    """Reading takes the last, as before; saving would lose the first."""
    path = tmp_path / "keymap.json"
    path.write_text('{"undo": "Ctrl+A", "undo": "Ctrl+B"}', encoding="utf-8")
    keymap = EditorKeymapController(editor)
    keymap.load_overrides()
    assert keymap.keymap_overrides == {("global", "undo"): "Ctrl+B"}
    _apply_and_save(editor)
    assert "Ctrl+A" in path.read_text(encoding="utf-8") and "twice" in editor.said[0]
