"""Run by tests/test_checkout_ignored_writes_guard.py in a pytest session of its own (never collected otherwise: the
name has no test_ prefix). Asserts what the session's conftest made of inherited MESH_* variables (TD3-T0a)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration


def test_the_session_has_private_save_and_user_folders(tmp_path_factory: pytest.TempPathFactory) -> None:
    base = Path(tmp_path_factory.getbasetemp()).resolve()
    assert "MESH_REPO_ROOT" not in os.environ
    for name in ("MESH_SAVE_DIR", "MESH_USER_DIR"):
        assert Path(os.environ[name]).resolve().is_relative_to(base), (name, os.environ[name])
