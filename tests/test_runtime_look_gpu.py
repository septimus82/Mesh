"""``debug_look``: an AI sees the play-test as the player does. In a real hidden Mesh Studio, 2D and HD-2D: the objects' boxes
are where their colours are in the picture; looking changes nothing (the same game with and without it); nothing of Studio is
in it; the whole way from the MCP tool through the live session; the refusals; an error inside never ends the play-test; a
window without a drawing area. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import base64
import io
import json
import os
import random
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
COLOURS = {"cyan": (0, 255, 255), "green": (0, 255, 0), "blue": (0, 0, 255), "pink": (255, 0, 255)}


@pytest.fixture
def studio(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], Any]]:
    """``studio("starter" | "hd2d_rpg")``: a hidden Mesh Studio on a new project of that kind, play-testing."""
    from hd2d_studio_demo import StudioDriver

    from engine import studio_ai
    from engine.project_scaffold import create_project

    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "user_settings.json"))
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.delenv("MESH_STUDIO_NO_AI_BRIDGE", raising=False)
    monkeypatch.setattr(studio_ai, "LOOK_EVERY", 0.0)
    opened: list[Any] = []

    def open_(kind: str) -> Any:
        project = tmp_path / f"game{len(opened)}"
        create_project(project, "Look", kind)
        opened.append(StudioDriver(project))
        opened[-1].window.audio.set_muted(True)
        opened[-1].project = project
        opened[-1].studio.play()
        opened[-1].advance(40)  # (past the room's fade-in)
        return opened[-1]

    try:
        yield open_
    finally:
        for driver in opened:
            driver.close()


def _ask(driver: Any, tool: Callable[..., dict[str, Any]] | None = None, **arguments: Any) -> dict[str, Any]:
    """The MCP tool's function (``debug_look`` unless given) on another thread, as the server calls it, while Studio keeps running."""
    from engine.mcp_server import tools

    box: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: box.update((tool or tools.debug_look)(root=str(driver.project), **arguments)))
    thread.start()
    for _ in range(600):
        if not thread.is_alive():
            return box
        driver.advance()
    raise AssertionError("debug_look didn't come back")


def _picture(answer: dict[str, Any]) -> Any:
    from PIL import Image

    assert answer["ok"] is True and answer["picture"]["mime_type"] == "image/png", answer
    picture = Image.open(io.BytesIO(base64.b64decode(answer["picture"]["data"]))).convert("RGB")
    assert list(picture.size) == answer["size"]
    return picture


def _painted(driver: Any) -> dict[str, Any]:
    """Four objects in plain colours that the room's light dims but doesn't mix, each on its own free spot by the player."""
    from PIL import Image

    window, arcade = driver.window, optional_arcade.arcade
    player = driver.game.player()
    made = {}
    for i, (name, colour) in enumerate(COLOURS.items()):
        sprite = window.scene_controller._create_sprite({
            "id": f"{name}_1", "name": f"The {name} one", "mesh_name": name, "x": 0, "y": 0, "sprite": "assets/placeholder.png",
            "layer": "entities"})
        window.scene_controller.add_sprite_to_layer(sprite, "entities")
        sprite.texture = arcade.Texture(Image.new("RGBA", (20 + 6 * i, 30), (*colour, 255)))
        sprite.sync_hit_box_to_texture()
        sprite.center_x, sprite.center_y = player.center_x + 60 * (i - 1.5) - 10, player.center_y - 50 - 20 * (i % 2)
        sprite.mesh_entity_data["elevation"] = player.mesh_entity_data.get("elevation", 0.0)
        made[name] = sprite
    driver.advance(2)
    return made


def _where(picture: Any, colour: tuple[int, int, int]) -> tuple[int, int, int, int]:
    """The box round the pixels that have this colour alone, however dim."""
    lit = [i for i, v in enumerate(colour) if v]
    data, found = picture.load(), []
    for y in range(picture.height):
        for x in range(picture.width):
            p = data[x, y]
            if min(p[i] for i in lit) > 45 and all(p[i] <= 6 for i in range(3) if i not in lit):
                found.append((x, y))
    assert len(found) > 100, colour
    xs, ys = [x for x, _ in found], [y for _, y in found]
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_every_objects_box_is_where_its_colour_is(studio: Callable[[str], Any], kind: str) -> None:
    driver = studio(kind)
    made = _painted(driver)
    made["pink"].visible = False
    for arguments in ({}, {"width": 640}, {"width": 1280}, {"box": [180, 135, 740, 500]}):
        answer = _ask(driver, **arguments)
        picture, rows = _picture(answer), {row["id"]: row for row in answer["on_screen"]}
        assert picture.width <= arguments.get("width", 960) and "pink_1" not in rows, "what isn't shown isn't told of"
        for name in ("cyan", "green", "blue"):
            row = rows[f"{name}_1"]
            assert row["name"] == f"The {name} one" and row["game_name"] == name
            assert all(abs(told - seen) <= 2 for told, seen in zip(row["box"], _where(picture, COLOURS[name]))), (arguments, name, row)
        assert answer["on_screen_total"] >= len(answer["on_screen"]) and answer["game"]["paused"] is False


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_looking_changes_nothing_in_the_game(studio: Callable[[str], Any], kind: str) -> None:
    """The same play-test twice, the player walking, with a look at every third frame and with none."""
    key, ends = optional_arcade.arcade.key, []
    for looks in (False, True):
        driver = studio(kind)
        driver.studio.ai.look_shown = -10_000  # (Studio's own note isn't the game's)
        random.seed(7)
        seen = []
        for frame in range(90):
            if frame == 10:
                driver.window.dispatch_event("on_key_press", key.RIGHT, 0)
            if frame == 60:
                driver.window.dispatch_event("on_key_release", key.RIGHT, 0)
            if looks and frame % 3 == 0:
                assert driver.studio.ai.debug_look(True)["ok"] is True
                driver.studio.ai.look_shown = 0
            driver.advance()
            if frame % 15 == 14:
                seen.append(driver.frame().convert("RGB").tobytes())
        state = driver.window.game_state_controller.export_state()
        state.pop("playtime_seconds", None)
        places = sorted((str(s.mesh_id), s.center_x, s.center_y) for s in driver.window.scene_controller.all_sprites)
        ends.append((json.dumps(state, sort_keys=True, default=str), places, random.getstate(), driver.window.event_bus.emitted, seen))
        driver.close()
    assert ends[0][:4] == ends[1][:4] and len(set(ends[0][4])) > 2
    assert ends[0][4] == ends[1][4], "frame by frame"


def test_only_the_game_is_in_it_and_the_person_sees_that_an_ai_looked(studio: Callable[[str], Any]) -> None:
    driver = studio("hd2d_rpg")
    files = sorted((p, p.stat().st_mtime_ns) for p in driver.project.rglob("*") if p.is_file())
    bar = driver.frame().convert("RGB")
    answer = _ask(driver, width=1280)
    picture = _picture(answer)
    assert driver.studio.ai.looks == 1 and driver.studio.ai.look_shown > 0
    noted = driver.frame().convert("RGB")
    under = (400, 50, 880, 76)
    assert noted.crop(under).tobytes() != bar.crop(under).tobytes(), "the note under the play bar"
    driver.studio.play_ui.draw, driver.studio.ai.look_shown = (lambda: None), 0
    alone = driver.frame().convert("RGB")
    top = (0, 0, 1280, 90)
    assert picture.crop(top).tobytes() == alone.crop(top).tobytes() != bar.crop(top).tobytes(), "no bar, no note"
    assert files == sorted((p, p.stat().st_mtime_ns) for p in driver.project.rglob("*") if p.is_file())
    assert driver.studio.ai.bridge._requests == {}, "nothing kept"


def test_the_screen_in_words_the_note_the_count_and_the_wait(studio: Callable[[str], Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_ai

    driver = studio("starter")
    host, window = driver.studio.ai, driver.window
    first = _ask(driver, picture=False)
    assert first["scene"]["room"]["key"] == driver.studio.project.current and first["screen"]["panels"] == []
    assert first["screen"]["dialogue"]["open"] is False and host.looks == host.look_shown == 0, "words alone are no look"
    before = host.frames
    driver.advance(10)
    assert host.frames == before + 10 and _ask(driver, picture=False)["frame_number"] > before + 10
    window.show_dialogue([{"speaker": "Guide", "text": "Look at me"}], owner="test")
    assert _ask(driver, picture=False)["screen"]["dialogue"]["speaker"] == "Guide"
    window.close_dialogue(owner="test")
    window.toggle_inventory_overlay()
    assert [p["panel"] for p in _ask(driver, picture=False)["screen"]["panels"]] == ["the bag"]
    window.toggle_inventory_overlay()

    monkeypatch.setattr(studio_ai, "LOOK_SHOWN", 12)
    assert host.debug_look(True)["ok"] is True and host.look_shown == 12
    driver.advance(12)
    assert host.look_shown == 0, "the note goes by itself"
    host.debug_look(True)
    driver.studio.stop()
    assert host.look_shown == 0, "and with its play-test"

    said: list[str] = []
    label = type(driver.studio)._label
    monkeypatch.setattr(type(driver.studio), "_label", lambda self, text, *a, **k: (said.append(text), label(self, text, *a, **k))[1])
    driver.button("AI")
    assert any("looked at: 2." in text for text in said)
    waits: list[Any] = []
    monkeypatch.setattr(host.bridge, "_enqueue", lambda _func, *, wait=None, **_k: waits.append(wait) or {"ok": False, "reason": "stub"})
    import urllib.request

    info = host.bridge.info
    request = urllib.request.Request(f"http://{info.host}:{info.port}/live/debug/look", headers={
        "Authorization": f"Bearer {info.token}", "X-Mesh-Wait": "1.5"})
    assert json.loads(urllib.request.urlopen(request, timeout=5).read())["reason"] == "stub" and waits == [1.5]


def test_the_refusals_and_the_one_place_that_says_whether_it_may(studio: Callable[[str], Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_ai

    driver = studio("starter")
    host = driver.studio.ai
    assert _ask(driver, box=[1, 2, 3])["reason"] == _ask(driver, box=[500, 300, 200, 100])["reason"] == "invalid_box"
    monkeypatch.setattr(host, "may_look", lambda: {"ok": False, "reason": "not_allowed", "message": "no"})
    assert _ask(driver)["reason"] == "not_allowed"
    words = _ask(driver, picture=False)
    assert words["ok"] is True and "picture" not in words and words["on_screen"], "words alone are no picture"
    monkeypatch.undo()
    monkeypatch.setattr(studio_ai, "LOOK_EVERY", 60.0)
    host._look_again = 0.0
    assert _ask(driver, picture=False)["ok"] is True, "(words alone cost no wait)"
    assert _ask(driver)["ok"] is True and _ask(driver)["reason"] == "too_soon"
    driver.studio.stop()
    assert _ask(driver)["reason"] == "not_playing"


def test_an_error_inside_is_told_and_the_play_test_goes_on(studio: Callable[[str], Any], monkeypatch: pytest.MonkeyPatch) -> None:
    driver = studio("hd2d_rpg")
    before = driver.frame().tobytes()

    def broken(_self: Any) -> None:
        raise RuntimeError("the picture broke")

    with monkeypatch.context() as patch:
        patch.setattr(type(driver.window), "on_draw", broken)
        answer = driver.studio.ai.debug_look(True)
    assert answer["ok"] is True and "the picture broke" in answer["picture_failed"] and "frame" not in answer and answer["on_screen"]
    with monkeypatch.context() as patch:
        patch.setattr(driver.window, "player_hud", None)
        answer = driver.studio.ai.debug_look(True)
    assert answer["screen"]["available"] is False and answer["game"]["cutscene"] is None and "frame" in answer
    with monkeypatch.context() as patch:  # (an error nobody thought of: the live session answers it)
        patch.setattr(type(driver.window), "on_draw", lambda _self: (_ for _ in ()).throw(AssertionError("unheard of")))
        host, answers = driver.studio.ai, []
        thread = threading.Thread(target=lambda: answers.append(host.bridge._enqueue(lambda: host.debug_look(True))))
        thread.start()
        while thread.is_alive():
            host.drain()
    assert answers[0]["reason"] == "exception" and "unheard of" in json.dumps(answers[0])
    driver.advance()
    with monkeypatch.context() as patch:  # (a driver that doesn't take what is drawn)
        patch.setattr(type(driver.window.ctx.screen), "clear", lambda *_args, **_kwargs: None)
        answer = driver.studio.ai.debug_look(True)
    assert answer["ok"] is False and answer["reason"] == "not_drawn" and "minimised" in answer["message"]
    driver.studio.ai.look_shown = 0
    assert driver.studio.mode == "play" and len(driver.frame().tobytes()) == len(before)
    assert _ask(driver)["ok"] is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own way to minimise: the gpu lane runs this on Windows")
def test_a_window_without_a_drawing_area_gives_a_true_picture_or_says_so(studio: Callable[[str], Any]) -> None:
    """Minimised as Windows does it (the flag, an empty drawing area, its message), but for showing the window."""
    import ctypes

    driver = studio("hd2d_rpg")
    made, user32, handle = _painted(driver), ctypes.WinDLL("user32"), driver.window._hwnd
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW(handle, -16, user32.GetWindowLongPtrW(handle, -16) | 0x20000000)
    user32.SetWindowPos(handle, None, -32000, -32000, 160, 28, 0x0010 | 0x0004 | 0x0020)
    user32.SendMessageW(handle, 0x0005, 1, 0)
    assert user32.IsIconic(handle) and not user32.IsWindowVisible(handle)
    made["cyan"].center_x += 40  # (an old picture would show it where it was)
    driver.advance()
    answer = _ask(driver)
    if answer["ok"] is not True:
        assert answer["reason"] == "not_drawn"
        return
    row = next(row for row in answer["on_screen"] if row["id"] == "cyan_1")
    assert all(abs(a - b) <= 2 for a, b in zip(row["box"], _where(_picture(answer), COLOURS["cyan"])))
