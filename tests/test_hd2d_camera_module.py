"""TD3-T3b PR2: the HD-2D camera's GL-free maths live in engine.hd2d.camera; the renderer only re-exports them.

Each of the 17 names stays importable from engine.hd2d.renderer as the very same object (through TD4), the renderer
defines none of them itself, and importing the camera loads no GL, imaging or windowing library.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from engine.hd2d import camera, renderer
from tests._shared_python import run_python

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
NAMES = ("Camera", "window_fov", "room_fit_fov", "body_corners", "fit_view", "keep_shown", "KEEP_MARGIN",
         "HORIZON_MARGIN", "VIEW_SCALE_LINES", "VIEW_SCALE_ASPECT", "ROOM_FIT_MARGIN", "_perspective", "_orthographic",
         "_look_at", "_mul", "_shows", "_fit_floor")


@pytest.mark.parametrize("name", NAMES)
def test_the_renderer_s_old_name_is_the_camera_s_object(name: str) -> None:
    assert getattr(renderer, name) is getattr(camera, name)


def _top_level_names(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                names |= {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}
    return names


def test_the_camera_maths_are_defined_once_in_the_camera_module() -> None:
    assert _top_level_names(REPO / "engine/hd2d/renderer.py") & set(NAMES) == set()
    assert set(NAMES) <= _top_level_names(REPO / "engine/hd2d/camera.py")
    assert {getattr(camera, n).__module__ for n in NAMES if callable(getattr(camera, n))} == {"engine.hd2d.camera"}


FORBIDDEN = ("PIL", "pyglet", "arcade", "moderngl", "numpy", "engine.hd2d.renderer")


def test_the_camera_loads_no_gl_imaging_or_windowing_library() -> None:
    # (watched: an interpreter that already holds one of them, or the camera, gives way to a fresh one)
    out = run_python("import json, sys\nbefore = set(sys.modules)\nimport engine.hd2d.camera\n"
                     f"print(json.dumps(sorted(m for m in set(sys.modules) - before if m.split('.')[0] in {FORBIDDEN!r}"
                     " or m == 'engine.hd2d.renderer')))", watch=("engine.hd2d.camera", *FORBIDDEN))
    assert json.loads(out) == []
