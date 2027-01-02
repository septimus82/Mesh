"""``look_at_room``: an AI sees the room it is building, in a real hidden Mesh Studio, 2D and HD-2D. What a player arriving there
sees at the play-test's start is what the picture shows; the same room gives the same picture; unsaved changes are in it; the
camera goes where it is told; the person's Studio is exactly as it was; and the person decides, for each project, whether an
AI gets pictures at all. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from engine import authoring, optional_arcade
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.runtime_look import pack
from tests.test_runtime_look_gpu import COLOURS, _ask, _picture, _where

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], Any]]:
    """``studio("starter" | "hd2d_rpg")``: a hidden Mesh Studio editing a new project with three coloured objects (pictures
    in files, unsaved), and a second room."""
    from hd2d_studio_demo import StudioDriver
    from PIL import Image

    from engine import studio_ai
    from engine.project_scaffold import create_project

    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "user_settings.json"))
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.delenv("MESH_STUDIO_NO_AI_BRIDGE", raising=False)
    monkeypatch.setattr(studio_ai, "LOOK_EVERY", 0.0)
    monkeypatch.setattr(studio_ai, "LOOK_REST", 0.0)
    opened: list[Any] = []

    def open_(kind: str, **config: Any) -> Any:
        project = tmp_path / f"game{len(opened)}"
        create_project(project, "Rooms", kind)
        _configure(project, **config)
        for name, colour in COLOURS.items():
            Image.new("RGBA", (24, 32), (*colour, 255)).save(project / "assets" / f"{name}.png")
        driver = StudioDriver(project)
        driver.project = project
        opened.append(driver)
        driver.window.audio.set_muted(True)
        doc = driver.studio.project.scene()
        player = next(e for e in doc["entities"] if e.get("tag") == "player" or e.get("prefab_id") == "player")
        room = driver.studio.project._room(driver.studio.project.current)
        for i, name in enumerate(("cyan", "green", "blue")):
            room["entities"].append({"id": f"{name}_1", "name": f"The {name} one", "sprite": f"assets/{name}.png",
                                     "x": player["x"] + 60 * (i - 1), "y": player["y"] - 60, "elevation": player.get("elevation", 0)})
        driver.studio.project._views.clear()
        driver.studio._reload()
        driver.studio._rebuild()
        driver.advance(2)
        return driver

    try:
        yield open_
    finally:
        for driver in opened:
            driver.close()


def _configure(project: Path, **config: Any) -> dict[str, Any]:
    path = project / "config.json"
    told = {**json.loads(path.read_text(encoding="utf-8")), **config}
    path.write_text(json.dumps(told, indent=2), encoding="utf-8")
    return told


def _change(driver: Any, *changes: dict[str, Any]) -> None:
    authoring.apply(driver.studio.project, list(changes))
    driver.studio._reload()


def _look(driver: Any, room: str = "", at: str = "", **how: Any) -> dict[str, Any]:
    return pack(driver.studio.ai.look_at_room(room, at, True), **how)


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_it_is_what_the_play_test_begins_with_and_the_same_every_time(studio: Callable[[str], Any], kind: str) -> None:
    from engine.game_runtime.tick import draw_world
    from engine.runtime_look import SEEN, look

    driver = studio(kind)
    first, again = _look(driver), _look(driver)
    assert first == again and first["ok"] is True and first["at"] == "player_start"
    picture, rows = _picture(first), {row["id"]: row for row in first["on_screen"]}
    for name in ("cyan", "green", "blue"):
        assert all(abs(a - b) <= 2 for a, b in zip(rows[f"{name}_1"]["box"], _where(picture, COLOURS[name]))), rows[f"{name}_1"]
    assert any(row.get("player") for row in first["on_screen"]) and "screen" not in first
    driver.studio.play()
    driver.advance()
    played = pack(look(driver.window, draw=draw_world, parts=SEEN))
    there = {row["id"]: row["box"] for row in played["on_screen"]}
    assert set(there) == set(rows)
    assert all(abs(a - b) <= 3 for name in ("cyan_1", "green_1", "blue_1") for a, b in zip(rows[name]["box"], there[name]))


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_the_persons_studio_is_as_it_was(studio: Callable[[str], Any], kind: str) -> None:
    driver = studio(kind)
    project = driver.studio.project
    other = project.add_room("Cellar")
    driver.studio.selected = "green_1"
    driver.studio._rebuild()
    driver.advance(3)

    def everything() -> tuple[Any, ...]:
        return (copy.deepcopy(project.documents()), project.revision, project.is_dirty, project.current, driver.studio.mode,
                driver.studio.selected, driver.studio.zoom, tuple(driver.studio.cam), driver.window.paused,
                json.dumps(driver.window.game_state_controller.export_state(), sort_keys=True, default=str),
                {p: p.stat().st_mtime_ns for p in Path(project.root).rglob("*") if p.is_file() and ".mesh" not in p.parts})

    rect = (0, 60, driver.window.width, driver.window.height - 40)  # (all but the status line, which says an AI looked)
    before, picture = everything(), driver.frame().convert("RGB").crop(rect).tobytes()
    for room in ("", other, "Cellar"):
        assert _look(driver, room)["ok"] is True
    assert driver.studio.ai.looks == 3
    driver.advance(1)
    assert everything() == before
    assert driver.frame().convert("RGB").crop(rect).tobytes() == picture


def test_the_camera_goes_where_it_is_told(studio: Callable[[str], Any]) -> None:
    for kind in ("starter", "hd2d_rpg"):
        driver = studio(kind)
        window = driver.window
        edge = _look(driver, at="blue_1")
        box = next(row["box"] for row in edge["on_screen"] if row["id"] == "blue_1")
        home = next(row["box"] for row in _look(driver)["on_screen"] if row["id"] == "blue_1")
        middle = edge["size"][0] / 2
        assert abs((box[0] + box[2]) / 2 - middle) <= abs((home[0] + home[2]) / 2 - middle), kind
        named, spot = _look(driver, at="The blue one"), driver.studio.project.scene()["entities"][-1]
        assert named["picture"] == edge["picture"] and window is driver.window
        by_place = _look(driver, at=f"{spot['x']},{spot['y'] - (16 if kind == 'hd2d_rpg' else 0)}")
        assert by_place["ok"] is True
        refused = _look(driver, at="nobody")
        assert refused["reason"] == "unknown_place" and "'nobody'" in refused["message"]
        driver.close()


def test_a_spot_far_from_the_player_is_in_the_middle(studio: Callable[[str], Any]) -> None:
    driver = studio("starter")
    room = driver.studio.project._room(driver.studio.project.current)
    room["settings"] = {**room.get("settings", {}), "camera": {"bounds": {"left": 0, "right": 9000, "bottom": 0, "top": 9000}}}
    room["entities"][-1].update(x=5000, y=4000)
    driver.studio.project._views.clear()
    for at in ("blue_1", "5000,4000"):
        answer = _look(driver, at=at)
        box = next(row["box"] for row in answer["on_screen"] if row["id"] == "blue_1")
        assert abs(box[0] + box[2] - answer["size"][0]) <= 3 and abs(box[1] + box[3] - answer["size"][1]) <= 3, at


def test_a_structure_moved_and_not_saved_is_seen_where_it_is_now(studio: Callable[[str], Any]) -> None:
    driver = studio("hd2d_rpg")
    project = driver.studio.project
    shop = next(s for s in project.scene()["settings"]["hd2d"]["structures"] if s["id"] == "shop")
    before = _look(driver, at="shop")
    done = authoring.apply(project, [{"op": "set_structure", "structure_id": "shop", "rotation": 180.0}])
    driver.studio._reload()
    after = _look(driver, at="shop")
    assert before["ok"] is after["ok"] is True and after["unsaved_changes"] is True and after["revision"] == project.revision
    assert before["picture"] != after["picture"] and done is not None
    from PIL import Image, ImageChops

    def changed() -> tuple[int, int, int, int]:
        found = ImageChops.difference(_picture(before), _picture(after)).getbbox()
        assert found is not None
        return found

    told = next(row for row in after["structures"] if row["id"] == "shop")
    left, top, right, bottom = told["box"]
    x0, y0, x1, y1 = changed()
    assert told["model"].endswith("shop.glb") and right - left > 100 and Image is not None
    assert left - 60 <= x0 and y0 >= top - 60 and x0 < (left + right) / 2 < x1 + 60 and y0 < (top + bottom) / 2 < y1, "what changed is the shop"
    spot = _look(driver, at=f"{shop['x']},{shop['y']}")
    assert spot["picture"] == after["picture"], "the same spot by its place"
    assert PIXELS_PER_METRE == 32


def test_what_the_flags_hide_at_the_start_is_hidden_and_a_bad_room_says_why(studio: Callable[[str], Any]) -> None:
    driver = studio("hd2d_rpg")
    project = driver.studio.project
    entity = project._room(project.current)["entities"][-1]
    entity["require_flags"] = ["late"]
    project._views.clear()
    driver.studio._reload()
    driver.advance()
    assert "blue_1" not in {row["id"] for row in _look(driver)["on_screen"]}
    assert any(getattr(s, "mesh_id", "") == "blue_1" for s in driver.window.scene_controller.all_sprites), "still there to edit"
    assert _look(driver, "nowhere")["reason"] == "unknown_room"
    entity["feet_up"] = "wrong"
    project._views.clear()
    refused = _look(driver)
    assert refused["reason"] == "room_refused" and "feet_up" in refused["message"] and driver.studio.mode == "edit"
    del entity["feet_up"]
    project._views.clear()
    assert _look(driver)["ok"] is True
    driver.studio.modal = object()
    assert _look(driver)["reason"] == "studio_busy"
    driver.studio.modal = None
    driver.studio.play()
    assert _look(driver)["reason"] == "playing"

@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_what_the_game_hides_at_its_start_is_in_neither_picture_nor_words(studio: Callable[[str], Any], kind: str) -> None:
    """Rain (and an HD-2D room's shop) shown only once a flag is set: as the room without them, and as the play-test."""
    driver = studio(kind)
    late = {"require_flags": ["late"]}
    _change(driver, {"op": "set_weather", "preset": "rain", "strength": "heavy"})
    raining = _look(driver)["picture"]
    _change(driver, {"op": "set_weather", "preset": "rain", "show_when": late})
    dry = _look(driver)
    _change(driver, {"op": "set_weather", "preset": "rain", "strength": "none"})
    assert _look(driver)["picture"] == dry["picture"] != raining
    if kind == "starter":
        return
    assert "shop" in {row["id"] for row in dry["structures"]}
    _change(driver, {"op": "set_structure", "structure_id": "shop", "show_when": late})
    without = _look(driver, at="shop")
    assert "shop" not in {row["id"] for row in without["structures"]} and without["picture"] != _look(driver, at="0,0")["picture"]
    assert driver.studio.mode == "edit" and "shop" not in driver.renderer.hidden, "still there to edit"
    driver.studio.play()
    assert "shop" in driver.window.hd2d_renderer.hidden


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_a_room_that_moves_gives_the_same_picture_too(studio: Callable[[str], Any], kind: str) -> None:
    driver = studio(kind, lighting_enabled=True)
    spot = driver.studio.project.scene()["entities"][-1]
    _change(driver, {"op": "add_light", "x": spot["x"], "y": spot["y"]}, {"op": "set_light", "index": 0, "flicker": "torch"},
            *([{"op": "set_campfire", "entity_id": "cyan_1"}] if kind == "hd2d_rpg" else []))
    driver.advance(7)
    first, time = _look(driver), driver.window.environment.time
    assert driver.window.environment.time == time > 0, "the person's own clock goes on from where it was"
    driver.advance(60)
    assert _look(driver) == first


def test_the_persons_day_and_night_is_not_moved(studio: Callable[[str], Any]) -> None:
    """A room with an hour of its own is looked at from one that has none (the project's 21)."""
    driver = studio("starter", lighting_enabled=True)
    project, clock = driver.studio.project, driver.window.day_night
    night = project.add_room("Night")
    for key, hour in ((project.current, {}), (night, {"time_of_day_hour": 2})):
        project._room(key).setdefault("settings", {}).update({"day_night_enabled": True, **hour})
    project._views.clear()
    driver.studio._reload()
    clock.set_hour(20.0)  # (a play-test's, say, left standing)
    clock.held = True
    driver.advance()
    rect = (0, 60, driver.window.width, driver.window.height - 40)  # (all but the status line)
    mine, view = (clock.hour, clock.held, driver.window.lighting.ambient_color), driver.frame().convert("RGB").crop(rect).tobytes()
    first = _look(driver)
    assert _look(driver, night)["ok"] is True and (clock.hour, clock.held, driver.window.lighting.ambient_color) == mine
    assert driver.frame().convert("RGB").crop(rect).tobytes() == view
    clock.set_hour(3.0)
    assert _look(driver) == first, "as a new game begins, whatever the hour is here"


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_the_words_alone_are_those_beside_the_picture(studio: Callable[[str], Any], kind: str) -> None:
    driver = studio(kind)
    if kind == "hd2d_rpg":  # (a window taller than 720 shows more of such a room: another lens)
        driver.studio.project._room(driver.studio.project.current)["settings"]["hd2d"]["camera"]["view_scale"] = "window"
        driver.studio.project._views.clear()
        driver.window.set_size(1280, 900)
        driver.advance(2)
        assert driver.window.ctx.screen.size[1] == 900
    both = _look(driver)
    words = pack(driver.studio.ai.look_at_room("", "", False))
    assert both.pop("picture") and "picture" not in words
    assert words == both and words["on_screen"] and bool(words["structures"]) is (kind == "hd2d_rpg")
    assert driver.studio.ai.looks == 1, "words alone are no look"


def test_the_places_it_can_look_at(studio: Callable[[str], Any]) -> None:
    driver = studio("hd2d_rpg")
    window, project = driver.window, driver.studio.project
    room, seen = project._room(project.current), []

    def place(at: str) -> Any:
        """The answer, and where the camera was told to look (px)."""
        answer = _look(driver, at=at)
        return answer, seen[-1] if answer["ok"] else None

    from engine import studio_look

    aim = studio_look._aim

    def watched(window_: Any, at: str) -> Any:
        refused = aim(window_, at)
        seen.append(tuple(window_.hd2d_renderer.look) if window_.hd2d_renderer.look else None)
        return refused

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(studio_look, "_aim", watched)
        cyan, blue = room["entities"][-3], room["entities"][-1]
        cyan["name"] = "blue_1"
        project._views.clear()
        answer, where = place("blue_1")
        assert answer["ok"] is True and where[0] == blue["x"], "an id before a name"
        cyan["name"] = "The blue one"
        project._views.clear()
        answer, _where_ = place("The blue one")
        assert answer["reason"] == "unknown_place" and "2 objects are called 'The blue one'" in answer["message"]
        for nowhere in ("nan,20", "20,inf"):
            assert place(nowhere)[0]["reason"] == "unknown_place", nowhere
        def floor(spot: tuple[int, int]) -> float:
            return window.hd2d_renderer.floor_at(spot[0] / PIXELS_PER_METRE, spot[1] / PIXELS_PER_METRE, 0.0) * PIXELS_PER_METRE

        cyan["elevation"] = 64
        shop = next(s for s in room["settings"]["hd2d"]["structures"] if s["id"] == "shop")
        shop["elevation"] = 48
        project._views.clear()
        assert place("cyan_1")[1][2] == 64 and place("shop")[1][2] == 48, "as high as it stands"

        high = max(((x, y) for x in range(100, 1200, 25) for y in range(100, 900, 25)), key=floor)
        assert floor(high) > 1, "a template with something raised"
        answer, where = place(f"{high[0]},{high[1]}")
        assert where[:3] == pytest.approx((*high, floor(high)))
        player = next(e for e in room["entities"] if e.get("prefab_id") == "player" or e.get("tag") == "player")
        room["entities"].remove(player)
        project._views.clear()
        answer, where = place("player_start")
        ground = window.hd2d_renderer.settings.ground
        assert where[0] == pytest.approx((ground.lo[0] + ground.hi[0]) / 2) and where[1] == pytest.approx((ground.lo[1] + ground.hi[1]) / 2)
    assert _look(driver, project.path(project.current))["room"]["key"] == project.current, "the room by its file"


def test_the_structures_are_told_nearest_first(studio: Callable[[str], Any]) -> None:
    driver = studio("hd2d_rpg")
    answer = _look(driver, width=1280)
    window, renderer = driver.window, driver.window.hd2d_renderer
    rows = [row["id"] for row in answer["structures"]]
    south = {st.id: st.y for st in renderer.settings.structures}
    assert len(rows) > 5 and window is not None
    assert south[rows[0]] < south[rows[-1]], "the camera looks north: the nearest stand south"
    half = len(rows) // 2
    assert sum(south[i] for i in rows[:half]) / half < sum(south[i] for i in rows[half:]) / (len(rows) - half)


def test_a_camera_that_zooms_has_arrived(studio: Callable[[str], Any]) -> None:
    """The player at the room's edge, its camera's zoom 2: as the play-test has it once it came to rest."""
    from engine.game_runtime.tick import draw_world
    from engine.runtime_look import SEEN, look

    driver = studio("starter")
    project = driver.studio.project
    if project.player is not None:
        project.player["behaviour_config"]["CameraFollow"]["zoom"] = 2.0
    for entity in project._room(project.current)["entities"]:
        if entity.get("prefab_id") == "player" or entity.get("tag") == "player":
            entity["x"], entity["y"] = 40.0, 60.0
            (entity.get("behaviour_config") or {}).get("CameraFollow", {})["zoom"] = 2.0
    project._views.clear()
    driver.studio._reload()
    told = {row["id"]: row["box"] for row in _look(driver)["on_screen"]}
    assert driver.studio.window is driver.window
    driver.studio.play()
    driver.advance(400)
    assert driver.window.camera_controller.zoom_state.target == 2.0
    there = {row["id"]: row["box"] for row in pack(look(driver.window, draw=draw_world, parts=SEEN))["on_screen"]}
    mine = next(key for key in told if key in there)
    assert set(told) == set(there) and all(abs(a - b) <= 3 for a, b in zip(told[mine], there[mine])), (told, there)


def test_a_broken_model_and_a_broken_drawing_say_so(studio: Callable[[str], Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_look

    driver = studio("hd2d_rpg")
    whole = _look(driver)

    def broken(_window: Any) -> None:
        raise RuntimeError("the picture broke")

    with monkeypatch.context() as patch:
        patch.setattr(studio_look, "draw_world", broken)
        answer = _look(driver)
    assert "the picture broke" in answer["picture_failed"] and "picture" not in answer and "hd2d_error" not in answer
    assert answer["on_screen"] == whole["on_screen"] and answer["structures"] == whole["structures"], "the words are kept"
    model = next(s for s in driver.studio.project.scene()["settings"]["hd2d"]["structures"] if s["id"] == "shop")["model"]
    (driver.project / model).write_bytes(b"not a model")
    _change(driver, {"op": "set_structure", "structure_id": "shop", "rotation": 90.0})
    flat = _look(driver)
    assert flat["ok"] is True and flat["structures"] == [] and "glb" in flat["hd2d_error"].lower()
    assert str(driver.project) not in json.dumps(flat) and driver.project.as_posix() not in json.dumps(flat)


def test_a_look_waits_ten_times_what_the_last_one_took_also_after_an_error(studio: Callable[[str], Any],
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_ai

    driver = studio("starter")
    host, now = driver.studio.ai, [100.0]
    monkeypatch.setattr(studio_ai, "LOOK_REST", 10.0)
    monkeypatch.setattr(studio_ai.time, "monotonic", lambda: now[0])

    def slow(*_a: Any, **_k: Any) -> dict[str, Any]:
        now[0] += 0.4
        return {"ok": True}

    def failing(*_a: Any, **_k: Any) -> dict[str, Any]:
        slow()
        raise RuntimeError("the room broke")

    for look in (slow, failing):
        monkeypatch.setattr(driver.studio, "look_at_room", look)
        try:
            assert host.look_at_room("", "", True)["ok"] is True
        except RuntimeError:
            assert look is failing
        now[0] += 3.9
        again = host.look_at_room("", "", False)
        assert again["reason"] == "too_soon" and 0.1 <= again["wait_s"] <= 0.2 and f"{again['wait_s']} s" in again["message"]
        now[0] += 0.2
    monkeypatch.setattr(driver.studio, "look_at_room", slow)
    driver.studio.keys.add(optional_arcade.arcade.key.RIGHT)
    assert host.look_at_room("", "", True)["reason"] == "studio_busy", "the person is moving the view"
    driver.studio.keys.clear()
    assert host.look_at_room("", "", True)["ok"] is True


def test_the_person_sees_a_note_and_still_reads_what_went_wrong(studio: Callable[[str], Any]) -> None:
    driver = studio("starter")
    own = driver.studio.project.label(driver.studio.project.current)
    _look(driver)
    assert driver.studio.message == f"An AI looked at {own}. Nothing was changed." and driver.studio.message_ok
    driver.studio._say("That wasn't done: no such thing.", ok=False)
    driver.studio.hd2d.weather_asks = "rain"
    for _ in range(3):
        _look(driver)
    assert driver.studio.message == f"That wasn't done: no such thing. An AI looked at {own}. Nothing was changed."
    assert not driver.studio.message_ok and driver.studio._status_label.text == driver.studio.message
    assert driver.studio.hd2d.weather_asks == "rain", "the question is still asked"


def test_the_whole_way_from_the_tool(studio: Callable[[str], Any]) -> None:
    from engine.mcp_server import tools

    driver = studio("starter")
    key = driver.studio.project.add_room("Cellar")
    driver.studio._reload()
    spot = driver.studio.project.scene()["entities"][-1]
    answer = _ask(driver, tools.look_at_room, at=[spot["x"], spot["y"]], width=640)
    assert answer["at"] == f"{spot['x']:g},{spot['y']:g}" and answer["size"][0] == 640 and answer["unsaved_changes"] is True
    here = pack(driver.studio.ai.look_at_room("", answer["at"], True), width=640)
    assert here["picture"] == answer["picture"]
    other = _ask(driver, tools.look_at_room, room="Cellar", picture=False)
    assert other["room"]["key"] == key and "picture" not in other and driver.studio.ai.looks == 2


def test_a_project_can_say_no_and_only_a_person_can_take_it_back(studio: Callable[[str], Any]) -> None:
    from engine.mcp_server import tools

    driver = studio("starter")
    host, config = driver.studio.ai, driver.project / "config.json"
    before = json.loads(config.read_text(encoding="utf-8"))
    assert "ai_pictures" not in before and _look(driver)["ok"] is True, "on unless someone says otherwise"
    driver.button("AI")
    driver.button("AI helpers may see pictures of this game: On")
    assert json.loads(config.read_text(encoding="utf-8")) == {**before, "ai_pictures": False}
    refused = _look(driver)
    assert refused["reason"] == "pictures_off" and "picture=False" in refused["message"]
    assert pack(host.look_at_room("", "", False))["on_screen"], "the words still work"

    _configure(driver.project, ai_pictures=True)  # (an agent with the files)
    assert _look(driver)["reason"] == "pictures_off"
    assert "ai_pictures" not in json.dumps(tools.authoring_operations(), default=str) + json.dumps(tools.list_op_types(), default=str)

    driver.studio.play()
    assert host.debug_look(True)["reason"] == "pictures_off" and host.debug_look(False)["ok"] is True
    driver.studio.stop()
    host._look_again = 0.0
    driver.button("AI helpers may see pictures of this game: Off")
    assert json.loads(config.read_text(encoding="utf-8")) == before and _look(driver)["ok"] is True, "as an older Mesh knows it"
    for no in (False, "no", 0, None):  # (the person, by hand)
        _configure(driver.project, ai_pictures=no)
        assert _look(driver)["reason"] == "pictures_off", no
        for text in (json.dumps({**before, "ai_pictures": True}), json.dumps(before), None):  # (and someone else after them)
            config.unlink() if text is None else config.write_text(text, encoding="utf-8")
            assert _look(driver)["reason"] == "pictures_off", (no, text)
        config.write_text(json.dumps(before), encoding="utf-8")
        driver.studio.toggle_ai_pictures()
        assert _look(driver)["ok"] is True, "a click takes it back"

    def locked(*_a: Any, **_k: Any) -> None:
        raise PermissionError("the file is read-only")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("engine.studio.json_io.write_json_atomic", locked)
        driver.studio.toggle_ai_pictures()
        assert "read-only" in driver.studio.message and "until Mesh Studio closes" in driver.studio.message
        assert _look(driver)["reason"] == "pictures_off", "No counts, kept or not"
        driver.studio.toggle_ai_pictures()
        assert not driver.studio.message_ok and _look(driver)["reason"] == "pictures_off", "a Yes only if it is kept"
    driver.close()
    assert studio("starter", ai_pictures=False).studio.ai.may_look()["reason"] == "pictures_off", "kept with the project"
