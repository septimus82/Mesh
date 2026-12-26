"""A room's character size in the real game, in a hidden window and through the production SaveManager:

- an old save (made at the engine's size) taken under a 2 m bridge deck, loaded into the room after an update gave it
  ``body_scale`` 1.65 (a body 2.475 m tall: the deck is now too low), puts the player on the nearest free ground they can
  walk away from, with one log line; a save made elsewhere, or loaded at size 1, is exactly as it was;
- not on a normal room entry: a room that starts the player under the deck leaves them there (as today);
- a bad value plays as size 1 with one logged reason, the room still 3D.

Hidden windows only, audio at master 0. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.physics_model import entity_aabb

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]
SCENE = "packs/core_regions/scenes/start.json"
UNDER = (16.0 * 32.0, 12.0 * 32.0 + 18.0)  # the crossing's underpass, centre of the 2 m bridge deck above it
BESIDE = (16.0 * 32.0, 3.0 * 32.0 + 18.0)  # open ground south of the crossing
BIG = 1.65


def make_project(tmp: Path) -> Path:
    sys.path.insert(0, str(REPO / "tooling"))
    try:
        import hd2d_floors_demo
    finally:
        sys.path.remove(str(REPO / "tooling"))
    project = hd2d_floors_demo.build(tmp / "game")
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    (project / "config.json").write_text(json.dumps({**config, "master_volume": 0.0}), encoding="utf-8")  # (never heard)
    return project


def edit_room(project: Path, scale: Any = None, player_at: tuple[float, float] | None = None) -> None:
    """What an update does to the room's file: its character size, and where the player starts."""
    path = project / SCENE
    scene = json.loads(path.read_text(encoding="utf-8"))
    if scale is not None:
        scene["settings"]["hd2d"]["body_scale"] = scale
    if player_at is not None:
        player = next(e for e in scene["entities"] if e.get("prefab_id") == "player")
        player["x"], player["y"] = player_at
    path.write_text(json.dumps(scene), encoding="utf-8")


@pytest.fixture
def user_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name, rel in (("MESH_USER_DIR", "user"), ("MESH_RUNTIME_SETTINGS_PATH", "user/settings.json"),
                      ("MESH_PROJECTS_DIR", "projects"), ("MESH_PROJECTS_PATH", "user/projects.json"),
                      ("MESH_SAVE_DIR", "saves")):
        monkeypatch.setenv(name, str(tmp_path / rel))
    monkeypatch.syspath_prepend(str(REPO / "tooling"))
    return tmp_path


@pytest.fixture
def runtime_log() -> Iterator[list[logging.LogRecord]]:
    """What ``engine.hd2d.runtime`` logs (engine loggers don't propagate: caplog would miss them)."""
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger, keep = logging.getLogger("engine.hd2d.runtime"), Keep(logging.INFO)
    was = logger.level
    logger.addHandler(keep)
    logger.setLevel(logging.INFO)
    try:
        yield records
    finally:
        logger.removeHandler(keep)
        logger.setLevel(was)


def run(project: Path, steps: Any) -> Any:
    """Open the game on ``project`` (hidden), load the room, run ``steps(game)``, close; its result."""
    from hd2d_demo import HiddenGame

    game = HiddenGame(project)
    try:
        game.load(SCENE)
        game.step(3)
        assert game.window.hd2d_error is None and game.window.hd2d_world is not None
        return steps(game)
    finally:
        game.close()


def feet(game: Any) -> tuple[float, float, float]:
    box = entity_aabb(game.player())
    return box.x, box.y, float(game.player().mesh_entity_data.get("elevation", 0.0))


def fits(game: Any) -> bool:
    player, world = game.player(), game.window.hd2d_world
    box = entity_aabb(player)
    return world.stand(box.x / 32, box.y / 32, float(player.mesh_entity_data.get("elevation", 0.0)) / 32,
                       box.w / 2 / 32, box.h / 2 / 32) is not None


def put(game: Any, where: tuple[float, float]) -> None:
    player = game.player()
    player.center_x, player.center_y = where
    player.mesh_entity_data["elevation"] = 0.0
    game.step(2)


def test_an_old_save_under_a_deck_that_is_now_too_low_is_moved_out_once_and_never_otherwise(
        user_dirs: Path, runtime_log: list[logging.LogRecord]) -> None:
    project = make_project(user_dirs)

    def save_under(game: Any) -> tuple[float, float, float]:
        put(game, UNDER)
        assert fits(game), "under the 2 m deck at the engine's size: a 1.5 m body fits"
        assert game.window.save_manager.save_game("old")
        return feet(game)

    def save_beside(game: Any) -> tuple[float, float, float]:
        put(game, BESIDE)
        assert game.window.save_manager.save_game("beside")
        return feet(game)

    under, beside = run(project, save_under), run(project, save_beside)

    def load(slot: str) -> Any:
        def steps(game: Any) -> dict[str, Any]:
            runtime_log.clear()
            assert game.window.save_manager.load_game(slot)
            game.step(30)
            return {"feet": feet(game), "fits": fits(game), "scale": game.window.hd2d_world.scale,
                    "floor": getattr(game.player(), "mesh_hd2d_floor", None),
                    "said": [r.getMessage() for r in runtime_log if "saved player" in r.getMessage()]}
        return run(project, steps)

    # the update: no change of size. The save loads exactly as it was.
    same = load("old")
    assert same["scale"] == 1.0 and same["feet"] == pytest.approx(under, abs=0.01) and same["said"] == []

    edit_room(project, scale=BIG)  # the update gives the room a character size
    moved = load("old")
    assert moved["scale"] == BIG and moved["fits"], moved
    assert moved["feet"] != pytest.approx(under, abs=1.0), "they were put somewhere else"
    assert len(moved["said"]) == 1 and "1.65" in moved["said"][0], moved["said"]
    assert moved["floor"] == "ground"

    elsewhere = load("beside")  # saved where they still fit: untouched
    assert elsewhere["fits"] and elsewhere["feet"] == pytest.approx(beside, abs=0.01) and elsewhere["said"] == []


def test_a_room_entry_never_moves_the_player_only_a_loaded_save_does(user_dirs: Path,
                                                                     runtime_log: list[logging.LogRecord]) -> None:
    project = make_project(user_dirs)
    edit_room(project, scale=BIG, player_at=UNDER)  # the room itself starts the player under the deck

    def steps(game: Any) -> tuple[bool, tuple[float, float]]:
        player = game.player()
        return fits(game), (player.center_x, player.center_y)

    stuck, at = run(project, steps)
    assert stuck is False and at == pytest.approx(UNDER, abs=0.5), "left where the room put them, as today"
    assert not [r for r in runtime_log if "saved player" in r.getMessage()]


def test_a_bad_size_plays_as_one_with_one_reason_and_the_room_stays_3d(user_dirs: Path,
                                                                       runtime_log: list[logging.LogRecord]) -> None:
    project = make_project(user_dirs)
    edit_room(project, scale=9)

    def steps(game: Any) -> dict[str, Any]:
        window = game.window
        return {"scale": window.hd2d_world.scale, "error": window.hd2d_error, "renderer": window.hd2d_renderer is not None,
                "said": [r.getMessage() for r in runtime_log if "character size" in r.getMessage()]}

    got = run(project, steps)
    assert got["scale"] == 1.0 and got["error"] is None and got["renderer"], "never a 2D room"
    assert len(got["said"]) == 1 and "body_scale" in got["said"][0]
