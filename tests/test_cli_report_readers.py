"""What the reports of `mesh` share (TD4 X-b): the reader of the artifact files they are made from (mesh_cli.artifact_io), and
how they print a path and an error."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from engine.log_utils import single_line_error
from engine.path_norm import normalize_path_for_json
from mesh_cli import (
    artifact_io,
    artifacts_diff,
    debug_report,
    health_report,
    release_notes,
    release_preflight,
    trends_report,
    trends_update,
    verify_report,
)

pytestmark = [pytest.mark.fast]


def test_every_report_uses_it() -> None:
    for module in (release_notes, trends_report, trends_update, artifacts_diff, verify_report, debug_report, health_report):
        assert module._safe_read_json is artifact_io._safe_read_json
    for module in (release_preflight, trends_update):
        assert module._safe_read_toml is artifact_io._safe_read_toml


def test_it_needs_no_engine() -> None:
    """artifacts_diff and verify_report say they run without the engine: the reader they share imports the stdlib only."""
    tree = ast.parse(Path(str(artifact_io.__file__)).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {str(n.module) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert {n.split(".")[0] for n in names} <= sys.stdlib_module_names


@pytest.mark.parametrize("content", [None, "", "{", "[1]", "3"], ids=["no file", "empty", "cut off", "a list", "a number"])
def test_what_is_no_object_is_no_data(content: str | None, tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert artifact_io._safe_read_json(path) is None
    assert artifact_io._safe_read_json(tmp_path) is None  # (a folder)


def test_it_reads_an_object_and_a_table(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "a.toml").write_text("[project]\nversion = '1'\n", encoding="utf-8")
    (tmp_path / "bad.toml").write_text("version = ", encoding="utf-8")
    assert artifact_io._safe_read_json(tmp_path / "a.json") == {"ok": True}
    assert artifact_io._safe_read_toml(tmp_path / "a.toml") == {"project": {"version": "1"}}
    assert artifact_io._safe_read_toml(tmp_path / "bad.toml") is None


def test_every_report_reads_a_file_as_the_game_does(tmp_path: Path) -> None:
    """A BOM is read past; a file that isn't UTF-8 is no data, where some reports crashed and others found nothing."""
    (tmp_path / "bom.json").write_bytes(b'\xef\xbb\xbf{"ok": true}')
    (tmp_path / "latin.json").write_bytes(b'{"ok": "\xe9"}')
    (tmp_path / "latin.toml").write_bytes(b'version = "\xe9"')
    for module in (release_notes, trends_report, trends_update, artifacts_diff, verify_report, debug_report, health_report):
        assert module._safe_read_json(tmp_path / "bom.json") == {"ok": True}, module.__name__
        assert module._safe_read_json(tmp_path / "latin.json") is None, module.__name__
    assert artifact_io._safe_read_toml(tmp_path / "latin.toml") is None


def test_a_reports_path_is_relative_to_the_repo_when_inside_it(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert normalize_path_for_json("assets/../art/a.png", repo_root=repo) == "art/a.png"
    assert normalize_path_for_json(repo / "art" / "a.png", repo_root=repo) == "art/a.png"
    outside = tmp_path / "other" / "a.png"
    assert normalize_path_for_json(outside, repo_root=repo) == outside.resolve().as_posix()
    assert normalize_path_for_json("a.png") == (Path.cwd() / "a.png").resolve().as_posix()


def test_an_errors_text_is_one_line() -> None:
    assert single_line_error(" cut\r\noff\tat  line\r2\n") == "cut off at line 2"
    assert single_line_error("") == ""
