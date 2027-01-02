"""``look_at_room``: an AI sees the room it is building, in a real hidden Mesh Studio, 2D and HD-2D. What a player arriving there
sees at the play-test's start is what the picture shows; the same room gives the same picture; unsaved changes are in it; the
camera goes where it is told; and the person's Studio is exactly as it was. GL-gated: set MESH_GL_SMOKE=1."""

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
from tests.test_runtime_look_gpu import COLOURS, _picture, _where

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
    monkeypatch.setattr(studio_ai, "LOOK_EVERY", 0.0)
    opened: list[Any] = []

    def open_(kind: str) -> Any:
        project = tmp_path / f"game{len(opened)}"
        create_project(project, "Rooms", kind)
        for name, colour in COLOURS.items():
            Image.new("RGBA", (24, 32), (*colour, 255)).save(project / "assets" / f"{name}.png")
        driver = StudioDriver(project)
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


def _look(driver: Any, room: str = "", at: str = "", **how: Any) -> dict[str, Any]:
    return pack(driver.studio.ai.look_at_room(room, at, True), **how)


@pytest.mark.parametrize("kind", ["starter", "hd2d_rpg"])
def test_it_is_what_the_play_test_begins_with_and_the_same_every_time(studio: Callable[[str], Any], kind: str) -> None:
    from engine.game_runtime.tick import draw_world
    from engine.runtime_look import look

    driver = studio(kind)
    first, again = _look(driver), _look(driver)
    assert first == again and first["ok"] is True and first["at"] == "player_start"
    picture, rows = _picture(first), {row["id"]: row for row in first["on_screen"]}
    for name in ("cyan", "green", "blue"):
        assert all(abs(a - b) <= 2 for a, b in zip(rows[f"{name}_1"]["box"], _where(picture, COLOURS[name]))), rows[f"{name}_1"]
    assert any(row.get("player") for row in first["on_screen"]) and "screen" not in first
    driver.studio.play()
    driver.advance()
    played = pack(look(driver.window, draw=draw_world, said=False))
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
