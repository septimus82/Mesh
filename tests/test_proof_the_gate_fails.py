"""PROOF, taken out again: CI must turn red on this file (one failure on Windows, one GL failure on Linux)."""

from __future__ import annotations

import os
import sys

import pytest

pytestmark = [pytest.mark.integration]


def test_injected_failure_on_windows() -> None:
    assert sys.platform != "win32", "injected: the Windows fan-ins must be red"


@pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1", reason="GL test is opt-in (set MESH_GL_SMOKE=1)")
def test_injected_gl_failure_on_linux() -> None:
    assert sys.platform == "win32", "injected: Linux gpu fan-in must be red"
