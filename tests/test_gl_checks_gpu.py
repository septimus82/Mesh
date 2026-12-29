"""engine.gl_checks with a real driver, as a player's game runs (without the tests' every check), in processes of their own:
what the driver refuses raises where it did, a wrong call elsewhere doesn't, and is not blamed on the next good one; and
tests of effects a driver refuses pass that way too. Hidden windows only. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine import gl_checks, optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]
ASK = """
import json, logging, sys
import pyglet
pyglet.options["audio"] = ("silent",)
from tooling.hidden_windows import no_activate
no_activate()
from engine import gl_checks, optional_arcade
lines = []
handler = logging.Handler(); handler.emit = lambda record: lines.append(record.getMessage())
logging.getLogger("engine.gl_checks").addHandler(handler)
window = optional_arcade.arcade.Window(160, 90, "checks", visible=False)
assert not window.visible
from pyglet import gl
ctx, out = window.ctx, {}
gl_checks.earlier_calls()
def ask(name, call):
    try:
        call(); out[name] = "made"
    except Exception as exc:
        out[name] = type(exc).__name__
def buffer_of(size):
    ctx.buffer(reserve=16); gl.glBufferData(gl.GL_ARRAY_BUFFER, size, None, gl.GL_STATIC_DRAW)
void = "#version 330\\nvoid main() { %s }"
ask("a good texture", lambda: ctx.texture((4, 4), components=4))
ask("a texture too wide", lambda: ctx.texture((ctx.info.MAX_TEXTURE_SIZE * 4, 1), components=4))
ask("a buffer of 2**60 bytes", lambda: buffer_of(1 << 60))
ask("a shader with a mistake", lambda: ctx.program(vertex_shader=void % "oops", fragment_shader=void % ""))
before = len(lines)
ask("a wrong call", lambda: gl.glEnable(0x1234))
ask("a good texture after it", lambda: ctx.texture((4, 4), components=4))
out["said"] = [line for line in lines[before:] if "earlier OpenGL call" in line]
out["left"] = gl.glGetError()
print(json.dumps(out))
"""


def _env(switch: str) -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(REPO), gl_checks.SWITCH: switch}


def _ask(switch: str, *flags: str) -> dict:
    done = subprocess.run([sys.executable, *flags, "-c", ASK], cwd=REPO, env=_env(switch), capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr[-3000:]
    return dict(json.loads(done.stdout.splitlines()[-1]))


REFUSED = {"a good texture": "made", "a texture too wide": "GLException", "a buffer of 2**60 bytes": "GLException",
           "a shader with a mistake": "ShaderException"}


@pytest.mark.parametrize("flags", [(), ("-O",)], ids=["a game", "python -O"])
def test_a_refusal_raises_where_it_did_and_a_wrong_call_harms_nothing_after_it(flags: tuple[str, ...]) -> None:
    said = _ask("0", *flags)
    assert {k: said[k] for k in REFUSED} == REFUSED
    assert said["a wrong call"] == "made" and said["a good texture after it"] == "made" and said["left"] == 0
    assert len(said["said"]) == 1 and "0x0500" in said["said"][0]


def test_with_the_switch_the_wrong_call_itself_raises() -> None:
    said = _ask("1")
    assert {k: said[k] for k in REFUSED} == REFUSED and said["a wrong call"] == "GLException" and said["said"] == []


def test_effects_a_driver_refuses_go_off_alone_without_the_other_checks_too(tmp_path: Path) -> None:
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 't'}", "-o", "addopts=",
                           "tests/test_gl_refused_draws_gpu.py", "tests/test_hd2d_backdrop_gpu.py", "tests/test_env_robustness_gpu.py",
                           "tests/test_shadow_corners_gpu.py"],
                          cwd=REPO, env=_env("0"), capture_output=True, text=True, timeout=600)
    assert done.returncode == 0 and " passed" in done.stdout and "failed" not in done.stdout, done.stdout[-3000:]
