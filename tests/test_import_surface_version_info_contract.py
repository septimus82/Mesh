"""TD3-T3f A-09: the version reader moved to engine.version_info; mesh_cli.version_info keeps its names as the same objects."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

NAMES = ("get_tool_version", "get_version_file_path", "read_tool_version")


def test_mesh_cli_version_info_reexports_the_engine_reader_as_the_same_objects() -> None:
    cli = importlib.import_module("mesh_cli.version_info")
    owner = importlib.import_module("engine.version_info")
    for name in NAMES:
        assert getattr(owner, name).__module__ == "engine.version_info", name
        assert getattr(cli, name, None) is getattr(owner, name), f"mesh_cli.version_info.{name} drifted"


def test_the_reader_still_reads_engine_version_py() -> None:
    owner = importlib.import_module("engine.version_info")
    engine_dir = Path(importlib.import_module("engine").__file__).resolve().parent
    assert owner.get_version_file_path() == engine_dir / "version.py"
