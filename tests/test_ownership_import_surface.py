"""TD3-T1a: the lock and the live bridge live outside the legacy editor; the old paths are the same module objects."""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest

pytestmark = [pytest.mark.fast]

MOVED = ("project_ownership", "live_session_bridge")


@pytest.mark.parametrize("name", MOVED)
def test_old_path_is_the_same_module(name: str) -> None:
    new = importlib.import_module(f"engine.{name}")
    old = importlib.import_module(f"engine.editor.{name}")
    assert old is new
    for public in (n for n in vars(new) if not n.startswith("_")):
        assert getattr(old, public) is getattr(new, public)


def test_old_from_import_exposes_the_lock_api() -> None:
    from engine.editor import project_ownership as old  # the form external game scripts use

    for attr in ("ownership_root", "acquire", "AUTHORING"):
        assert hasattr(old, attr)


def test_moved_modules_load_no_legacy_editor_module() -> None:
    code = (
        "import sys\n"
        "import engine.project_ownership, engine.live_session_bridge, engine.authoring_session\n"
        "bad = sorted(m for m in sys.modules if m == 'engine.editor' or m.startswith('engine.editor.'))\n"
        "print(bad)\n"
        "sys.exit(1 if bad else 0)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
