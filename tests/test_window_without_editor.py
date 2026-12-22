"""TD4-L-c: a game's window has no legacy editor (``editor_controller`` None): only an editor launch or MESH_LEGACY_EDITOR=1
installs it (engine.editor.extension), its overlays drawn where they always were. The frame, the input router and the debug
palette run without it, and what the closed editor used to do to a game is gone: its look from workspace.json in the
game's rooms, its flags keeping F11 tile painting dead in ``mesh play``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade
from engine.game_runtime import input_dispatch
from engine.ui_overlays import providers
from tests.test_capture_router_editor_input import _window as _stand_in_window

REPO = Path(__file__).resolve().parents[1]
KEY = optional_arcade.arcade.key
real_window = pytest.mark.skipif(
    os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
    reason="real-GPU window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")


@pytest.mark.fast
def test_the_input_router_runs_with_no_editor() -> None:
    window = _stand_in_window()
    window.editor_controller = None
    window.console_controller.active = False
    input_dispatch.on_text(window, "a")
    input_dispatch.on_mouse_motion(window, 5, 6, 1, 1)
    input_dispatch.on_mouse_drag(window, 7, 8, 1, 1, 1, 0)
    assert (window._mouse_x, window._mouse_y) == (7.0, 8.0)
    # The debug palette is the window's own: it opens, takes the text and closes with no editor.
    input_dispatch.on_key_press(window, KEY.F1, KEY.MOD_CTRL)
    input_dispatch.on_text(window, "go")
    assert (window.command_palette_enabled, window.command_palette_query) == (True, "go")
    input_dispatch.on_key_press(window, KEY.F1, KEY.MOD_CTRL)
    assert window.command_palette_enabled is False


@pytest.mark.fast
def test_a_window_with_no_debug_palette_ignores_its_keys_and_text() -> None:
    window = _stand_in_window()
    window.debug_command_palette = None  # (a game launch)
    input_dispatch.on_key_press(window, KEY.F1, KEY.MOD_CTRL)
    assert window.command_palette_enabled is False
    window.command_palette_enabled = True
    input_dispatch.on_text(window, "go")
    assert window.command_palette_query == ""


@pytest.mark.fast
@pytest.mark.parametrize("provider,state", [
    (providers.tile_paint_provider, "tile_paint_state"), (providers.entity_paint_provider, "entity_paint_state"),
    (providers.capture_provider, "capture_state"),
])
def test_a_debug_paint_overlay_that_is_off_only_says_so(provider: Any, state: str) -> None:
    """Every frame asks. These windows have nothing else to read, so an overlay that went on would raise."""
    for window in (SimpleNamespace(show_debug=True, **{state: SimpleNamespace(enabled=False)}),
                   SimpleNamespace(show_debug=False, **{state: SimpleNamespace(enabled=True)}),
                   SimpleNamespace(show_debug=True, **{state: None})):
        assert provider(window) == {"enabled": False}


@pytest.mark.fast
def test_the_replay_service_and_the_closed_debug_palette_load_no_editor() -> None:
    probe = ("import json, sys; from types import SimpleNamespace as N; from engine.services import build_replay_service; "
             "from engine.ui_overlays.providers import command_palette_provider as palette; build_replay_service(); "
             "shut = [palette(N(show_debug=d, command_palette_enabled=c)) for d, c in ((True, False), (False, True))]; "
             "print(json.dumps([shut, [m for m in sys.modules if m.startswith(('engine.editor', 'engine.command_palette'))]]))")
    done = subprocess.run([sys.executable, "-c", probe], cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)},
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    assert json.loads(done.stdout.splitlines()[-1]) == [[{"enabled": False}] * 2, []]


@pytest.mark.fast
def test_a_debug_bundle_is_still_the_editors() -> None:
    from engine.editor.debug_bundle import build_debug_bundle
    from engine.services import build_replay_service

    window = SimpleNamespace()
    asked = build_replay_service().build_debug_bundle(window, None, deterministic=True)
    assert asked == build_debug_bundle(window, None, deterministic=True)


def _make_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str | None, *, asked: bool = False,
                 **config: Any) -> Any:
    from engine.config import EngineConfig
    from engine.game import GameWindow

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    if asked:
        monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")
    cfg = EngineConfig(width=320, height=200, title="No editor", vsync=False, start_scene="", world_file=None,
                       main_menu_scene=None, **config)
    if mode is not None:
        setattr(cfg, "_mesh_launch_mode", mode)
    window = GameWindow(width=320, height=200, title=cfg.title, vsync=False, config=cfg)
    window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
    return window


@pytest.fixture()
def bare(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Any]:
    """A real hidden `mesh play` window."""
    from tests._game_window_live import dispose_game_window

    window = _make_window(monkeypatch, tmp_path, "play", lighting_enabled=request.param)
    try:
        yield window
    finally:
        dispose_game_window(window)


@pytest.mark.integration
@real_window
@pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function")
@pytest.mark.parametrize("bare", [False, True], indirect=True, ids=["unlit", "lit"])
def test_a_real_window_with_no_editor_draws_plays_and_saves(bare: Any, tmp_path: Path) -> None:
    window = bare
    assert window.editor_controller is None
    assert bool(window.lighting.enabled) is bool(window.engine_config.lighting_enabled)
    room = tmp_path / "room.json"
    room.write_text(json.dumps({"name": "Room", "schema_version": 1, "version": 1, "layers": [], "entities": [
        {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "behaviours": ["PlayerController"]}]}),
        encoding="utf-8")
    window.load_scene(str(room))
    if window.main_menu_overlay.visible:
        window.main_menu_overlay.close()

    def frame() -> None:
        window.switch_to()
        window.on_update(1 / 60)
        window.on_draw()

    frame()
    for symbol in (KEY.F4, KEY.F3, KEY.F1, KEY.F1, KEY.C, KEY.C, KEY.ESCAPE, KEY.ESCAPE):
        window.dispatch_event("on_key_press", symbol, 0)
        window.dispatch_event("on_key_release", symbol, 0)
        frame()
    window.dispatch_event("on_key_press", KEY.F3, KEY.MOD_SHIFT)
    window.dispatch_event("on_key_press", KEY.F1, KEY.MOD_CTRL)
    assert window.show_debug is True and window.command_palette_enabled is True
    window.dispatch_event("on_text", "g")
    frame()
    assert window.command_palette_query == "g"
    window.dispatch_event("on_key_press", KEY.F1, KEY.MOD_CTRL)
    window.dispatch_event("on_mouse_press", 60, 60, 1, 0)
    window.dispatch_event("on_mouse_drag", 70, 60, 10, 0, 1, 0)
    window.dispatch_event("on_mouse_release", 70, 60, 1, 0)
    assert window.save_manager.save_game("slot_1") is True and window.save_manager.load_game("slot_1") is True
    window.request_scene_change(str(room))
    frame()
    frame()
    assert window.scene_controller.current_scene_path == str(room)


EDITOR_OVERLAYS = 1 + 22 + 7  # (the groups below)


@pytest.mark.integration
@real_window
@pytest.mark.parametrize("mode,asked,editor,palette", [
    (None, False, False, False), ("play", False, False, True), ("editor", False, True, True), (None, True, True, True),
    ("play", True, True, True),
], ids=["game", "mesh play", "mesh edit", "game asked for it", "mesh play asked for it"])
def test_which_launch_gets_the_editor_and_the_debug_palette(
        mode: str | None, asked: bool, editor: bool, palette: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``asked``: MESH_LEGACY_EDITOR=1. The overlays the editor brings go in the three places they always had."""
    from tests._game_window_live import dispose_game_window

    window = _make_window(monkeypatch, tmp_path, mode, asked=asked)
    try:
        assert (window.debug_command_palette is not None) is palette
        at = {id(e): i for i, e in enumerate(window.ui_controller.ui_elements)}
        assert len(at) == len(window.ui_controller.ui_elements)  # (none twice)
        if not editor:
            assert window.editor_controller is None and not hasattr(window, "editor_shell_overlay")
            assert len(at) == 61 - EDITOR_OVERLAYS
            return
        assert window.editor_controller.active is False

        def runs_up_to(first: str, last: str, anchor: str, count: int) -> None:
            start, end, before = (at[id(getattr(window, name))] for name in (first, last, anchor))
            assert (end + 1 - start, before) == (count, end + 1), (first, start, end, before)

        runs_up_to("hd2d_preview_indicator_overlay", "hd2d_preview_indicator_overlay", "hot_reload_overlay", 1)
        runs_up_to("editor_command_palette_overlay", "find_everything_overlay", "interact_prompt_overlay", 22)
        runs_up_to("light_occluder_overlay", "editor_cursor_hint_overlay", "fog_overlay", 7)
    finally:
        dispose_game_window(window)


@pytest.fixture()
def village(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Any]:
    """The adventure template's village (it has a tile map), launched as ``request.param`` says, with an editor
    workspace.json that asks for a default HD-2D look."""
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.game_runtime.scene_flow import start_game
    from engine.project_scaffold import create_project
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="adventure")
    (root / "workspace.json").write_text(json.dumps({"hd2d_default_preset_id": "noir"}), encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    # (the editor reads its workspace in a test only when told which project it edits)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    config = load_config("config.json")
    config.vsync = False
    if request.param is not None:
        setattr(config, "_mesh_launch_mode", request.param)
    window = GameWindow(width=640, height=360, title="Village", vsync=False, config=config)
    try:
        window._allow_dispatch_event = True
        start_game(window, config)
        window.switch_to()
        window.on_update(1 / 60)
        yield window
    finally:
        dispose_game_window(window)


@pytest.mark.integration
@real_window
@pytest.mark.parametrize("village,filled_in", [(None, False), ("play", False), ("editor", True)], indirect=["village"],
                         ids=["game", "mesh play", "mesh edit"])
def test_the_editors_default_look_stays_in_the_editor(village: Any, filled_in: bool) -> None:
    """workspace.json is the editor's. Its look was filled into every room a game loaded, so a game being made ran with
    settings its export never had. An editor launch keeps it."""
    settings = village.scene_controller.loaded_scene_data.get("settings", {})
    assert ("depth_tint_enabled" in settings) is filled_in


@pytest.mark.integration
@real_window
@pytest.mark.parametrize("village", ["play"], indirect=True)
def test_f11_tile_painting_paints_in_mesh_play(village: Any) -> None:
    window = village
    window.dispatch_event("on_key_press", KEY.F3, KEY.MOD_SHIFT)
    window.dispatch_event("on_key_press", KEY.F11, 0)
    assert window.show_debug is True and window.tile_paint_state.enabled is True
    window.tile_paint_state.tile_id = 3
    assert window.scene_dirty is False
    window.dispatch_event("on_mouse_press", 300, 300, 1, 0)
    window.dispatch_event("on_mouse_drag", 340, 340, 40, 40, 1, 0)
    window.dispatch_event("on_mouse_release", 340, 340, 1, 0)
    assert window.scene_dirty is True


@pytest.mark.fast
@pytest.mark.parametrize("command", ["view.ghost_originals.toggle", "palette.reset_ui_layout"])
def test_a_palette_command_for_the_editors_view_says_there_is_no_editor(command: str) -> None:
    from engine.command_palette import build_default_commands

    spec = next(c for c in build_default_commands(object()) if c.id == command)
    assert spec.is_enabled(SimpleNamespace(editor_controller=None)) == (False, "no_editor")
    assert spec.is_enabled(SimpleNamespace(editor_controller=object())) == (True, "")
