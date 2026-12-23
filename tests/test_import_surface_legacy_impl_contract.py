"""TD4-L-d: the CLI helpers moved from mesh_cli.legacy_impl to their owners; the old names still reach them."""

from __future__ import annotations

import argparse
import importlib

import pytest

import mesh_cli

pytestmark = [pytest.mark.fast]

# mesh_cli.legacy_impl name -> the module that owns it now
COMMANDS = {
    "_handle_list_worlds": "mesh_cli.inventory",
    "_handle_list_encounter_presets": "mesh_cli.inventory",
    "_handle_lint_presets": "mesh_cli.inventory",
    "_handle_selftest": "mesh_cli.qa",
    "_handle_tilemap_validate": "mesh_cli.scene.tilemap",
    "_handle_dump_state": "mesh_cli.misc",
    "_handle_demo_scaffold_objective": "mesh_cli.demo",
}
HELPERS = {
    "_configure_stdout_newline_for_json": "mesh_cli.common",
    "_normalize_path_for_json": "engine.path_norm",
    "_single_line_error": "engine.log_utils",
}


@pytest.mark.parametrize("name", COMMANDS)
def test_the_old_name_runs_the_owner(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    args = argparse.Namespace()
    owner = importlib.import_module(COMMANDS[name])
    assert getattr(owner, name).__module__ == owner.__name__
    monkeypatch.setattr(owner, name, lambda a: 7 if a is args else 0)
    assert getattr(importlib.import_module("mesh_cli.legacy_impl"), name)(args) == 7


def test_the_json_helpers_are_the_same_objects() -> None:
    legacy = importlib.import_module("mesh_cli.legacy_impl")
    common = importlib.import_module("mesh_cli.common")
    for name, owner in HELPERS.items():
        assert getattr(common, name).__module__ == owner
        assert getattr(mesh_cli, name) is getattr(legacy, name) is getattr(common, name), name
