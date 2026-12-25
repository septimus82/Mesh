"""TD4-L-d: the CLI's JSON helpers moved from mesh_cli.legacy_impl to their owners; the old names still reach them."""

from __future__ import annotations

import importlib

import pytest

import mesh_cli

pytestmark = [pytest.mark.fast]

# mesh_cli.legacy_impl name -> the module that owns it now
HELPERS = {
    "_configure_stdout_newline_for_json": "mesh_cli.common",
    "_normalize_path_for_json": "engine.path_norm",
    "_single_line_error": "engine.log_utils",
}


def test_the_json_helpers_are_the_same_objects() -> None:
    legacy = importlib.import_module("mesh_cli.legacy_impl")
    common = importlib.import_module("mesh_cli.common")
    for name, owner in HELPERS.items():
        assert getattr(common, name).__module__ == owner
        assert getattr(mesh_cli, name) is getattr(legacy, name) is getattr(common, name), name
