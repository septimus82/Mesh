"""engine.gl_checks: the graphics driver is asked only after the calls it can refuse. The list of those holds every call of
arcade's, pyglet's and Mesh's that reserves memory; pyglet is as install() expects it; an earlier call's error is never
blamed on a good one. (With a real driver: tests/test_gl_checks_gpu.py. Every other test runs with all checks on.)"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import gl_checks
from engine.log_utils import reset_log_once_state

REPO = Path(__file__).resolve().parents[1]
# Not asked about, though their names say Data, Image or Storage: none of them reserves memory
WHY_NOT = {
    "glBufferSubData": "writes into a buffer that is there; many a frame",
    "glCopyBufferSubData": "copies between buffers that are there",
    "glCopyTexSubImage2D": "copies into a texture that is there",
    "glGetTexImage": "reads",
    "glBindImageTexture": "binds",
    "glTexImage": "(a name in a comment: no such call)",
    "glTexSubImage": "(a name in a comment: no such call)",
}


def _child(code: str, *flags: str, **env: str) -> Any:
    """``code``'s printed JSON, from a process without the tests' every check."""
    full = {**{k: v for k, v in os.environ.items() if k != gl_checks.SWITCH}, "PYTHONPATH": str(REPO), **env}
    done = subprocess.run([sys.executable, *flags, "-c", code], cwd=REPO, env=full, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.integration
def test_every_call_that_reserves_memory_is_asked_about() -> None:
    pytest.importorskip("arcade")
    import arcade
    import pyglet

    pyglet_root = Path(str(pyglet.__file__)).parent
    sources = [*Path(str(arcade.__file__)).parent.rglob("*.py"), *(REPO / "engine").rglob("*.py"), *(REPO / "mesh_net").rglob("*.py"),
               *(p for p in pyglet_root.rglob("*.py") if p.parent != pyglet_root / "gl" and "libs" not in p.parts)]
    used = {name for path in sources if path.name != "gl_checks.py"
            for name in re.findall(r"\bgl[A-Z]\w*", path.read_text(encoding="utf-8", errors="replace"))}
    assert {"glTexImage2D", "glBufferData", "glBufferSubData"} <= used and len(used) > 150, "the sources were read"
    reserving = {n for n in used if re.search(r"Storage|Image|Data|^glMap|^glGen|^glCreate", n) and not re.search(r"glShaderStorage", n)}
    assert reserving - gl_checks.CHECKED - WHY_NOT.keys() == set(), "ask about it, or say above why not"
    assert not gl_checks.CHECKED & WHY_NOT.keys()


LOOK = """
import json, sys
{before}
import engine.optional_arcade
from engine import gl_checks
import pyglet, pyglet.gl as gl, pyglet.image, pyglet.graphics.vertexbuffer as vb, arcade.gl.backends.opengl.texture as tex
seen = [gl_checks._linked(getattr(gl, n)) for n in dir(gl) if n.startswith("gl") and n != "glGetError"]
print(json.dumps({{"asked": [bool(getattr(f, "mesh_checked", False)) for f in
                            (globals().get("glTexImage2D", gl.glTexImage2D), gl.glBufferData, pyglet.image.glTexImage2D, vb.glBufferData, tex.gl.glTexImage2D)],
                   "every": any(f is not None and f.errcheck is not None for f in seen), "linked": sum(f is not None for f in seen),
                   "later": pyglet.gl.lib._debug_gl}}))
"""


@pytest.mark.integration
@pytest.mark.parametrize(("before", "flags"), [
    ("", ()), ("", ("-O",)), ("import pyglet; pyglet.options['debug_gl'] = False", ()), ("import pyglet.window, pyglet.graphics", ()),
    ("from pyglet.gl import *", ()),
], ids=["a game", "python -O", "a game that switches it off itself", "an older main.py: pyglet's window first", "one with GL of its own"])
def test_the_pyglet_mesh_is_tested_with_is_as_expected_whoever_loaded_it_first(before: str, flags: tuple[str, ...]) -> None:
    """If a new pyglet fails here, look at engine.gl_checks.install: until then every call is checked, and frames are slower."""
    pytest.importorskip("arcade")
    look = _child(LOOK.format(before=before), *flags)
    assert look["asked"] == [True] * 5 and look["every"] is False and look["later"] is False and look["linked"] > 20


@pytest.mark.integration
def test_the_switch_keeps_every_check_even_where_pyglet_has_none() -> None:
    pytest.importorskip("arcade")
    look = _child(LOOK.format(before="import pyglet; pyglet.options['debug_gl'] = False"), **{gl_checks.SWITCH: "1"})
    assert look == {"asked": [False] * 5, "every": True, "linked": look["linked"], "later": True}


@pytest.fixture
def logged() -> Iterator[list[str]]:
    """What engine.gl_checks logs (its own logger: another test may have stopped it passing its lines on)."""
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())  # type: ignore[method-assign]
    gl_checks.logger.addHandler(handler)
    yield lines
    gl_checks.logger.removeHandler(handler)


@pytest.mark.integration
def test_another_pyglet_is_left_as_it_is_and_said(monkeypatch: pytest.MonkeyPatch, logged: list[str]) -> None:
    pytest.importorskip("arcade")
    import pyglet.gl as gl
    from pyglet.gl import lib

    monkeypatch.delenv(gl_checks.SWITCH, raising=False)
    before = {name: getattr(gl, name) for name in dir(gl)}
    monkeypatch.delattr(lib, "_debug_gl")
    assert gl_checks.install() is False
    assert {name: getattr(gl, name) for name in dir(gl)} == before
    assert len(logged) == 1 and "every call is checked" in logged[0], "one line says so"


# ----------------------------------------------------------------------------------------------- errors nobody asked about
@pytest.fixture
def flags(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """What the driver answers next (then: no error)."""
    pytest.importorskip("arcade")
    import pyglet.gl as gl

    answers: list[int] = []
    monkeypatch.setattr(gl, "glGetError", lambda: answers.pop(0) if answers else 0)
    monkeypatch.setattr(gl, "current_context", SimpleNamespace())
    reset_log_once_state()
    return answers


@pytest.mark.integration
def test_an_earlier_calls_error_is_logged_once_and_never_blamed_on_a_good_call(flags: list[int], logged: list[str]) -> None:
    from pyglet.gl import GLException

    made = gl_checks._asking("glTexImage2D", lambda *args: ("made", args))
    for _ in range(3):
        flags[:] = [0x0500, 0x0502]  # (two left over)
        assert made(1, 2) == ("made", (1, 2))
    assert len(logged) == 2 and all(gl_checks.SWITCH in line for line in logged)

    refused = gl_checks._asking("glTexImage2D", lambda *_args: flags.append(0x0505))
    flags[:] = [0x0500]
    with pytest.raises(GLException, match="Out of memory"):
        refused(1)
    import pyglet.gl as gl

    assert not hasattr(gl.current_context, "mesh_short_of_memory"), "(what catches it says what is off)"


@pytest.mark.integration
def test_out_of_memory_while_drawing_is_told_to_the_player_once(flags: list[int]) -> None:
    said: list[str] = []
    hud = SimpleNamespace(enqueue_toast=lambda text, seconds: said.append(text))
    for _ in range(3):
        flags[:] = [0x0505]
        for _frame in range(gl_checks.ASK_EVERY):
            gl_checks.frame(hud)
    assert said == ["The graphics card is out of memory. Save your game, then start it again."]


@pytest.mark.integration
def test_without_a_window_nothing_is_asked(flags: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    import pyglet.gl as gl

    monkeypatch.setattr(gl, "current_context", None)
    flags[:] = [0x0502]
    gl_checks.earlier_calls()
    assert flags == [0x0502]
    with pytest.raises(gl.GLException, match="No GL context"):
        gl_checks._asking("glGenBuffers", lambda *_args: None)(1)


@pytest.mark.integration
def test_a_wrong_call_is_not_told_to_the_player(flags: list[int]) -> None:
    hud = SimpleNamespace(enqueue_toast=lambda *_a, **_k: pytest.fail("told"))
    flags[:] = [0x0500]
    for _frame in range(2 * gl_checks.ASK_EVERY):
        gl_checks.frame(hud)
    assert not flags
