"""A damaged save whose version is an infinity is refused or read as an old one: it never ends Load or Continue."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.persistence_io import migrate_save_payload
from engine.savegame import load_savegame

pytestmark = [pytest.mark.fast]


def test_a_save_file_with_an_infinite_version_is_refused_not_raised(tmp_path: Path) -> None:
    path = tmp_path / "save_1.json"
    path.write_text('{"version": Infinity, "scene_path": "scenes/a.json", "player": {"x": 1, "y": 2}}', encoding="utf-8")
    assert load_savegame(path) is None


def test_migrating_a_payload_with_an_infinite_format_version_does_not_raise() -> None:
    migrated = migrate_save_payload(json.loads('{"save_format_version": Infinity}'))
    assert migrated["save_format_version"] == 1
