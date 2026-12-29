"""A draw the graphics driver refuses never leaves the screen black: a 2D room is lit without shadows, a 3D room's picture
goes without its colour grade, haze and blur. Refused by the driver itself (a primitive that doesn't exist), through the
game's own frame. Run here with the tests' every OpenGL check, and as a player's game runs (engine.gl_checks: the picture is
asked about in its first frame, a 3D one then now and then) by tests/test_gl_checks_gpu.py. Hidden windows only. GL-gated: set
MESH_GL_SMOKE=1."""

from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from engine import gl_checks, optional_arcade
from tests._b01_arena import PIC, close_window, make_window

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),  # (the game's own HUD prompt)
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


def _refusing(monkeypatch: pytest.MonkeyPatch, owner: type, name: str) -> Callable[[bool], None]:
    """From now on ``owner.name`` asks the driver to draw what doesn't exist, while told to (then as it did)."""
    from pyglet import gl

    draw, on = getattr(owner, name), [False]

    def asked(*args: Any, **kwargs: Any) -> Any:
        with pytest.MonkeyPatch.context() as patch:
            for call in ("glDrawArraysInstanced", "glDrawElementsInstanced") if on[0] else ():
                patch.setattr(gl, call, lambda _mode, *rest, _call=getattr(gl, call): _call(0x1234, *rest))
            return draw(*args, **kwargs)

    monkeypatch.setattr(owner, name, asked)
    return lambda refuse: on.__setitem__(0, refuse)


def _unasked(name: str, *args: Any) -> None:
    """The driver's own ``name``, asked about by nobody whichever checks are on: its error is left for who asks next."""
    from pyglet import gl

    call = getattr(gl, name)
    if hasattr(call, "mesh_checked"):
        call = inspect.getclosurevars(call).nonlocals["function"]
    driver = gl_checks._linked(call)
    asked = driver.errcheck
    if asked is not None:
        del driver.errcheck
    driver(*args)
    if asked is not None:
        driver.errcheck = asked


@pytest.fixture
def left_over(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """While it isn't empty, a wrong call somewhere else (a mod's, say) comes just before the draws that make the picture;
    it takes on one entry more for each."""
    calls: list[int] = []
    enter = gl_checks.Drawing.__enter__

    def entered(drawing: gl_checks.Drawing) -> None:
        if calls and (drawing._wait <= 0 or not gl_checks.every_call()):  # (with every check on, each draw asks by itself)
            _unasked("glEnable", 0x1234)
            calls.append(0x1234)
        enter(drawing)

    monkeypatch.setattr(gl_checks.Drawing, "__enter__", entered)
    return calls


def _picture(window: Any) -> Any:
    """One frame as the game draws it."""
    window.switch_to()
    window.on_draw()
    picture = optional_arcade.arcade.get_image(0, 0, *window.get_framebuffer_size()).convert("RGB")
    window.flip()
    return picture


@pytest.fixture
def lit_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.delenv("MESH_SHADOWS_MODE", raising=False)
    monkeypatch.delenv("MESH_SHADOWS_RENDERER", raising=False)
    hero = {"id": "hero", "name": "Hero", "tag": "player", "x": 100, "y": 100, "sprite": PIC}
    floor = {"id": "floor", "name": "Floor", "x": 160, "y": 100, "sprite": PIC, "scale": 30}
    room = tmp_path / "lit.json"
    room.write_text(json.dumps({
        "name": "Lit", "schema_version": 1, "version": 1, "layers": [], "entities": [floor, hero],
        "settings": {"lighting_shadows_mode": "hard", "ambient_light": [60, 60, 70]},
        "lights": [{"id": "lamp", "x": 200, "y": 160, "radius": 300, "color": "#ffcc88", "mode": "soft"}],
        "occluders": [{"id": "wall", "type": "rect", "x": 260, "y": 100, "width": 24, "height": 120}]}), encoding="utf-8")
    window = make_window()
    try:
        window.main_menu_overlay.close()
        window.scene_controller.load_scene(str(room))
        yield window
    finally:
        close_window(window)


def test_a_2d_room_whose_shadows_are_refused_is_lit_without_them(lit_room: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.lighting.light_compositor import LightCompositor

    refuse = _refusing(monkeypatch, LightCompositor, "render")
    lights = lit_room.lighting
    refuse(True)
    first = [_picture(lit_room) for _ in range(4)]
    refuse(False)
    shadows = _picture(lit_room)
    assert lights._last_lighting_stats["renderer"] == "per_light"
    lights.set_shadows_mode("none")
    plain = _picture(lit_room)
    lights.set_shadows_mode("hard")
    assert plain != shadows and max(plain.getextrema()[0]) > 60, "a lit room, and one with a shadow"
    assert all(picture == plain for picture in first), "from the first frame on"

    assert _picture(lit_room) == shadows
    refuse(True)  # (in the middle of a game)
    assert all(_picture(lit_room) == plain for _ in range(3)), "and as long as it is refused"
    refuse(False)
    assert _picture(lit_room) == shadows


def test_an_error_left_by_something_else_leaves_a_2d_room_its_shadows(lit_room: Any, left_over: list[int]) -> None:
    left_over.append(0)
    pictures = [_picture(lit_room) for _ in range(3)]
    assert len(left_over) == 4 and lit_room.lighting._last_lighting_stats["renderer"] == "per_light"
    left_over.clear()
    assert all(picture == _picture(lit_room) for picture in pictures)


def test_full_memory_that_refuses_a_whole_pictures_draw_reaches_the_player(lit_room: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from pyglet import gl

    from engine.lighting.light_compositor import LightCompositor

    shadows = _picture(lit_room)
    buffer, draw, full = lit_room.ctx.buffer(reserve=16), LightCompositor.render, [True]

    def drawn(*args: Any, **kwargs: Any) -> None:
        draw(*args, **kwargs)
        if full.pop():
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, buffer.glo)
            _unasked("glBufferData", gl.GL_ARRAY_BUFFER, 1 << 60, None, gl.GL_STATIC_DRAW)
        full.append(False)

    monkeypatch.setattr(LightCompositor, "render", drawn)
    assert _picture(lit_room) != shadows and lit_room.lighting._last_lighting_stats["renderer"] == "unshadowed"
    _picture(lit_room)
    assert "The graphics card is out of memory. Save your game, then start it again." in lit_room.player_hud.active_toasts()


@pytest.fixture
def village(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    import hd2d_demo

    from engine.project_scaffold import create_project

    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    root = tmp_path / "game"
    create_project(root, "Refused", "hd2d_rpg")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(width=480, height=270, vsync=False, master_volume=0.0, tour_completed=True)
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    game = hd2d_demo.HiddenGame(root, (480, 270))
    try:
        game.load(str(config["start_scene"]))
        game.step(3)
        yield game.window
    finally:
        game.close()


@pytest.mark.parametrize(("block", "refused", "then"), [
    ({"haze": {"preset": "evening"}}, "composite", "blit"),
    ({"depth_of_field": {"strength": 1.0}}, "dof", "blit"),
    ({"post": {"preset": "golden_hour"}, "depth_of_field": {"strength": 1.0}, "bloom": {"preset": "subtle"}}, "composite", "dof"),
], ids=["haze", "depth of field", "grade, blur and bloom"])
def test_a_3d_picture_that_is_refused_is_drawn_plain(village: Any, block: dict[str, Any], refused: str, then: str,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    import dataclasses

    from engine.hd2d.composite import FinalComposite
    from engine.hd2d.dof import DofPass
    from engine.hd2d.settings import parse_hd2d

    hd = village.hd2d_renderer
    hd.dof_allow_software = True
    off = {key: None for key in ("post", "haze", "bloom", "depth_of_field")}
    hd.settings = dataclasses.replace(hd.settings, **off)
    plain = _picture(village)
    assert hd.last_stage == "blit" and max(plain.getextrema()[1]) > 60
    parsed = parse_hd2d(block)
    refuse = _refusing(monkeypatch, DofPass if refused == "dof" else FinalComposite, "render")
    refuse(True)
    hd.settings = dataclasses.replace(hd.settings, **{key: getattr(parsed, key) for key in block})
    first, stage = _picture(village), hd.last_stage
    assert first == plain and stage == "blit"
    assert "refused" in str(hd.dof_unavailable if refused == "dof" else hd.composite_unavailable)
    for _ in range(3):  # (the blur, not refused, goes on by itself)
        later = _picture(village)
        assert hd.last_stage == then and (later == plain) is (then == "blit") and max(later.getextrema()[1]) > 60


def test_an_error_left_by_something_else_leaves_a_3d_picture_its_effects(village: Any, left_over: list[int]) -> None:
    import dataclasses

    from engine.hd2d.settings import parse_hd2d

    hd = village.hd2d_renderer
    hd.settings = dataclasses.replace(hd.settings, post=parse_hd2d({"post": {"preset": "golden_hour"}}).post)
    left_over.append(0)
    pictures = []
    for _ in range(gl_checks.ASK_EVERY + 1):  # (the first is asked about, and the last again)
        pictures.append(_picture(village))
        assert hd.last_stage == "composite" and not hd.composite_unavailable
    assert len(left_over) == 1 + (2 if gl_checks.every_call() else gl_checks.ASK_EVERY + 1)
    left_over.clear()
    good = _picture(village)
    assert pictures[0] == good and pictures[-1] == good


def test_a_3d_picture_refused_in_the_middle_of_a_game_is_plain_within_a_second(village: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import dataclasses

    from engine.hd2d.composite import FinalComposite
    from engine.hd2d.settings import parse_hd2d

    hd = village.hd2d_renderer
    refuse = _refusing(monkeypatch, FinalComposite, "render")
    hd.settings = dataclasses.replace(hd.settings, post=parse_hd2d({"post": {"preset": "golden_hour"}}).post)
    _picture(village)
    assert hd.last_stage == "composite"
    refuse(True)
    for _ in range(gl_checks.ASK_EVERY):
        late = _picture(village)
    assert hd.last_stage == "blit" and max(late.getextrema()[1]) > 60


def test_full_memory_noticed_only_by_the_frames_question_reaches_the_player(lit_room: Any) -> None:
    """Through GameWindow.on_draw: a call nobody asked about found no memory."""
    from pyglet import gl

    text = "The graphics card is out of memory. Save your game, then start it again."
    if gl_checks.every_call():
        gl.current_context.mesh_short_of_memory = True  # (every call is asked about: what the first of them found)
    else:
        unasked = inspect.getclosurevars(gl.glBufferData).nonlocals["function"]  # (the driver's own, under the question)
        unasked(gl.GL_ARRAY_BUFFER, 1 << 60, None, gl.GL_STATIC_DRAW)
    for _ in range(gl_checks.ASK_EVERY):
        _picture(lit_room)
    assert text in lit_room.player_hud.active_toasts()
