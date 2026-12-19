"""TD3-T3a ratchets for the scene controller's structure. Each bound may only fall: lower it with the change that
earns it, never raise it.

- no module replaces itself in ``sys.modules`` (go-to-definition and mypy see real modules),
- ``window.load_scene`` reaches ``SceneController.load_scene`` in at most three Python frames,
- how many scene-controller files hide from mypy with ``# mypy: ignore-errors``.
"""

from __future__ import annotations

import ast
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.fast]

_ENGINE = Path(__file__).resolve().parents[1] / "engine"

MAX_SYS_MODULES_SWAPS = 0
MAX_LOAD_SCENE_FRAMES = 3  # GameWindow.load_scene -> PersistenceService.load_scene -> SceneController.load_scene
MAX_MYPY_IGNORED_FILES = 9  # of the scene_controller*.py files and scene_controller_parts/*.py (11 at base)


def _controller_files() -> list[Path]:
    return sorted([*_ENGINE.glob("scene_controller*.py"), *(_ENGINE / "scene_controller_parts").glob("*.py")])


def _swaps(source: str) -> int:
    """Uses of ``<anything>.modules`` (``sys.modules[...] = x``, ``.update(...)``, ``.setdefault(...)``, ``__setitem__``):
    nothing in these files has a reason to touch the module table, so any mention counts."""
    return sum(1 for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute) and node.attr == "modules")


def test_swap_counter_sees_every_form() -> None:
    for form in ("sys.modules[__name__] = x", "import sys as s\ns.modules.update({'a': 1})", "s.modules.setdefault('a', x)",
                 "s.modules.__setitem__('a', x)"):
        assert _swaps(form) == 1, form
    assert _swaps("x = 1") == 0


def test_no_scene_controller_module_replaces_itself_in_sys_modules() -> None:
    swaps = {p.name: _swaps(p.read_text(encoding="utf-8-sig")) for p in _controller_files()}
    assert sum(swaps.values()) <= MAX_SYS_MODULES_SWAPS, {k: v for k, v in swaps.items() if v}


def test_mypy_ignored_scene_controller_files_only_fall() -> None:
    ignored = [p.name for p in _controller_files() if "# mypy: ignore-errors" in p.read_text(encoding="utf-8-sig")]
    assert len(ignored) <= MAX_MYPY_IGNORED_FILES, ignored


def test_window_load_scene_reaches_the_scene_controller_in_few_frames() -> None:
    from engine.game_parts import state_facade
    from engine.scene_controller_core import SceneController
    from engine.scene_lifecycle_controller import load_scene as lifecycle_load_scene
    from engine.services.persistence_service import build_persistence_service

    # SceneController.load_scene IS the transactional room entry, not a forwarder to it.
    assert SceneController.load_scene is lifecycle_load_scene

    seen: dict[str, Any] = {}

    def entry(path: str, *, strict: bool = True) -> dict[str, Any]:
        seen["frames"] = [f.name for f in traceback.extract_stack()]
        seen["path"] = path
        return {"ok": True}

    window: Any = SimpleNamespace(
        persistence_service=build_persistence_service(), scene_controller=SimpleNamespace(load_scene=entry)
    )
    base = len(traceback.extract_stack())  # up to and including this function
    assert state_facade.load_scene(window, "room.json") == {"ok": True}
    assert seen["path"] == "room.json"
    frames = len(seen["frames"]) - base  # state_facade.load_scene .. entry
    assert frames <= MAX_LOAD_SCENE_FRAMES, seen["frames"][-6:]
