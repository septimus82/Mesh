"""C1: native pixels in a real process with a real hidden window (Windows; GL-gated: MESH_GL_SMOKE=1).

DPI awareness is set once per process, so each case runs the repository's own ``main.py`` start-up (its DPI choice and
engine imports, not its ``main()``) in a fresh Python, then makes a hidden, muted GameWindow and reports what the engine
sees: the process's DPI awareness, pyglet's scaling, window and framebuffer sizes, the window's size on the screen in
the screen's own pixels, a mouse move as the window delivers it, a rectangle drawn through the UI camera read back from
a framebuffer, the 2D light layer's size, a world point picked and projected back, and a text's width.

On a scaled display (the owner's 125%) this checks the real thing: native pixels are not stretched by Windows, the
DPI-unaware default is. At 100% (CI) the same checks run; the stretch itself can't show there."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "win32",
                       reason="DPI awareness is a Windows matter: the gpu lane runs this on Windows"),
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]
W, H = 1280, 720

PROBE = r'''
import ctypes, json, os, runpy, sys
repo, variant, W, H = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
sys.argv = ["main.py"] + (["--edit"] if variant == "edit" else [])
runpy.run_path(os.path.join(repo, "main.py"), run_name="mesh_native_pixels_probe")  # main.py's start-up, not main()
sys.path.insert(0, repo)
from tooling.hidden_windows import no_activate
no_activate()
import pyglet, pyglet.window
_init = pyglet.window.Window.__init__
def _hidden(self, *args, **kwargs):
    kwargs["visible"] = False
    _init(self, *args, **kwargs)
pyglet.window.Window.__init__ = _hidden
from ctypes import wintypes
from engine import dpi_bootstrap, screen_pick
from engine.config import EngineConfig
from engine.game import GameWindow
import engine.optional_arcade as oa
arcade = oa.arcade
user32 = ctypes.windll.user32
user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
cfg = EngineConfig(width=W, height=H, title="probe", vsync=False, start_scene="", world_file=None,
                   main_menu_scene=None, master_volume=0.0)
w = GameWindow(width=W, height=H, title="probe", vsync=False, config=cfg)
w.audio.set_master_volume(0.0)
out = {"native": dpi_bootstrap.native_pixels_active(), "dpi_scaling": pyglet.options.dpi_scaling,
       "awareness": user32.GetAwarenessFromDpiAwarenessContext(user32.GetThreadDpiAwarenessContext()),
       "window_dpi": user32.GetDpiForWindow(w._hwnd), "size": list(w.get_size()),
       "framebuffer": list(w.get_framebuffer_size()), "pixel_ratio": w.get_pixel_ratio(), "scale": w.scale}
previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # (asked as a per-monitor aware thread: real pixels)
rect = wintypes.RECT()
user32.GetWindowRect(w._hwnd, ctypes.byref(rect))
user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))
out["screen_outer"] = [rect.right - rect.left, rect.bottom - rect.top]
user32.GetWindowRect(w._hwnd, ctypes.byref(rect))
out["process_outer"] = [rect.right - rect.left, rect.bottom - rect.top]
moves = []
w.push_handlers(on_mouse_motion=lambda x, y, dx, dy: moves.append([x, y]) or True)
w._event_mousemove(0x0200, 0, (300 << 16) | 200)  # (the window's own WM_MOUSEMOVE handler: client pixel 200, 300)
w.dispatch_pending_events()
out["mouse"] = moves[-1] if moves else None
ctx = w.ctx
fbo = ctx.framebuffer(color_attachments=[ctx.texture(tuple(w.get_framebuffer_size()), components=4)])
with fbo.activate():
    fbo.clear(color=(0, 0, 0, 255))
    w.camera_controller.gui_camera.use()
    arcade.draw_lrbt_rectangle_filled(100, 110, 50, 60, (255, 0, 0, 255))
    out["inside"] = list(fbo.read(viewport=(105, 55, 1, 1), components=3))
    out["outside"] = list(fbo.read(viewport=(112, 55, 1, 1), components=3))
out["gui_viewport"] = [round(v) for v in w.camera_controller.gui_camera.viewport.lbwh]
lighting = w.lighting
out["light_layer"] = [lighting._width, lighting._height]
world = w.camera_controller.screen_to_world(200.0, 420.0)
back = screen_pick._to_screen_2d(w, *world)
out["pick_round_trip"] = [round(back[0], 3), round(back[1], 3)] if back else None
out["text_width"] = arcade.Text("Native pixels 0123", 0, 0, font_size=20).content_width
fbo.delete()
w.close()
print("PROBE " + json.dumps(out))
'''


def _probe(tmp_path: Path, variant: str, native_env: str | None) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("MESH_NATIVE_PIXELS", "PYTHONPATH")}
    env["PYTHONPATH"] = str(REPO)
    if native_env is not None:
        env["MESH_NATIVE_PIXELS"] = native_env
    script = tmp_path / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    run = subprocess.run([sys.executable, str(script), str(REPO), variant, str(W), str(H)], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, timeout=180)
    line = next((ln for ln in run.stdout.splitlines() if ln.startswith("PROBE ")), None)
    assert line is not None, run.stdout[-2000:] + run.stderr[-4000:]
    return json.loads(line[len("PROBE "):])


@pytest.fixture(scope="module")
def probes(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    runs = {}
    for name, variant, env in (("native", "game", "1"), ("unaware", "game", None), ("editor", "edit", "1")):
        runs[name] = _probe(tmp_path_factory.mktemp(name), variant, env)
    print(json.dumps(runs, indent=1))
    return runs


def _same_everywhere(run: dict) -> None:
    """What the engine sees, whatever the DPI mode: a window the size of its framebuffer, mouse and drawing in it."""
    assert run["size"] == run["framebuffer"] == [W, H] and run["pixel_ratio"] == 1.0
    assert run["mouse"] == [200, H - 300]
    assert run["inside"] == [255, 0, 0] and run["outside"] == [0, 0, 0], "UI pixels land on the same framebuffer pixels"
    assert run["gui_viewport"] == [0, 0, W, H]
    assert run["light_layer"] == [W, H]
    assert run["pick_round_trip"] == [200.0, 420.0]


def test_a_native_pixels_game_is_per_monitor_aware_and_unstretched(probes: dict[str, dict]) -> None:
    native = probes["native"]
    assert native["native"] is True and native["dpi_scaling"] == "real" and native["awareness"] == 2
    assert native["scale"] == 1.0
    _same_everywhere(native)
    frame_w = native["process_outer"][0] - W  # (its own title bar and borders, already in screen pixels)
    assert native["screen_outer"][0] == W + frame_w, "on screen at its own size: Windows doesn't stretch it"


def test_the_default_game_stays_dpi_unaware_and_windows_stretches_it(probes: dict[str, dict]) -> None:
    unaware = probes["unaware"]
    assert unaware["native"] is False and unaware["dpi_scaling"] == "stretch" and unaware["awareness"] == 0
    _same_everywhere(unaware)
    scale = probes["native"]["window_dpi"] / 96.0  # (the screen's scale: 1.25 at 125%)
    assert abs(unaware["screen_outer"][0] - unaware["process_outer"][0] * scale) <= 2


def test_the_editor_stays_dpi_unaware_even_when_native_pixels_is_asked_for(probes: dict[str, dict]) -> None:
    editor = probes["editor"]
    assert editor["native"] is False and editor["dpi_scaling"] == "stretch" and editor["awareness"] == 0
    _same_everywhere(editor)


def test_text_is_the_same_number_of_pixels_in_every_mode(probes: dict[str, dict]) -> None:
    widths = {name: run["text_width"] for name, run in probes.items()}
    assert len(set(widths.values())) == 1, widths
