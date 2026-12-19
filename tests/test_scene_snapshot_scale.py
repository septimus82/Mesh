"""D-S3-1 (TD2-S3): the scene snapshot (``build_scene_snapshot``) keeps an object's scale.

arcade 3's ``Sprite.scale`` is a tuple ``(x, y)``: ``float(sprite.scale)`` failed, the snapshot wrote every object's
scale as 1.0 and logged ``SWALLOW[scene_snapshot_float]`` (DEBUG until C-02 made a site's first error a WARNING). The
legacy editor's save (Ctrl+S) and the console's ``save_scene`` write that snapshot into the room's scene file (an
object authored at 2.0 was saved back at 1.0), and a game save is that snapshot. The snapshot now reads the x scale,
as ``engine/editor_runtime/state.py`` does (the schema holds one number: a non-uniform sprite keeps its x).

Real arcade sprites, not stand-ins (the stand-ins in tests/test_scene_save_roundtrip_contract.py have a float scale,
which is why this went unseen). The round trip is a generated project played through its own ``main.py`` in a hidden
window: saved in one run of the game, loaded in the next. (A load takes a room object's scale from the room file,
``saved_world.compose``: the save's own value matters for the objects only the save has.)
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import engine.optional_arcade as optional_arcade
from engine import swallowed_exceptions
from engine.scene_loader import SceneLoader
from engine.scene_runtime.persistence import build_scene_snapshot

needs_arcade = pytest.mark.skipif(not optional_arcade.has_arcade(),
                                  reason="needs real arcade sprites (each lane runs this on CI, which has arcade)")
SCENE = {"name": "Yard", "layers": [{"name": "entities"}],
         "entities": [{"id": "statue", "name": "Statue", "x": 100.0, "y": 80.0, "scale": 2.0, "sprite": "s.png"}]}


def _controller(sprite: Any, path: Path | None = None) -> SimpleNamespace:
    window = SimpleNamespace(
        camera_controller=SimpleNamespace(zoom_state=SimpleNamespace(current=1.0, target=1.0, speed=0.1, min_zoom=0.25,
                                                                     max_zoom=4.0)),
        game_state=SimpleNamespace(snapshot=lambda: {}), game_state_controller=SimpleNamespace(export_state=lambda: {}),
        scene_loader=SceneLoader())
    controller = SimpleNamespace(_loaded_scene_data=copy.deepcopy(SCENE), _loaded_scene_source_data=copy.deepcopy(SCENE),
                                 all_sprites=[sprite], layers={"entities": [sprite]}, tilemap_instance=None,
                                 window=window, current_scene_path=str(path) if path else None)
    controller.build_scene_snapshot = lambda compact=False: build_scene_snapshot(cast(Any, controller), compact=compact)
    return controller


def _sprite(scale: Any) -> Any:
    sprite = optional_arcade.arcade.Sprite()
    sprite.scale = scale
    sprite.center_x, sprite.center_y = 100.0, 80.0
    sprite.mesh_entity_data = copy.deepcopy(SCENE["entities"][0])
    return sprite


@needs_arcade
@pytest.mark.fast
@pytest.mark.parametrize(("live", "saved"), [(2.0, 2.0), (0.5, 0.5), ((2.0, 3.0), 2.0)])  # (non-uniform: its x)
def test_the_snapshot_keeps_the_sprites_scale_without_a_caught_error(live: Any, saved: float) -> None:
    swallowed_exceptions.reset()
    try:
        snapshot = build_scene_snapshot(cast(Any, _controller(_sprite(live))))
        fired = swallowed_exceptions.read_counts()
    finally:
        swallowed_exceptions.reset()
    assert "scene_snapshot_float" not in fired
    assert snapshot["entities"][0]["scale"] == saved and isinstance(snapshot["entities"][0]["scale"], float)


@needs_arcade
@pytest.mark.fast
def test_the_legacy_editors_save_keeps_the_authored_scale_in_the_scene_file(tmp_path: Path) -> None:
    """Ctrl+S in the legacy editor (``save_current_scene``) writes the snapshot over the room's scene file."""
    from engine.editor_runtime import ops

    path = tmp_path / "yard.json"
    path.write_text(json.dumps(SCENE), encoding="utf-8")
    editor = SimpleNamespace(active=True, window=SimpleNamespace(scene_controller=_controller(_sprite(2.0), path)),
                             scene_dirty=True)
    ops.save_current_scene(editor)
    assert json.loads(path.read_text(encoding="utf-8"))["entities"][0]["scale"] == 2.0


@needs_arcade
@pytest.mark.integration  # (a generated project in a temporary folder; hidden game windows)
def test_an_object_authored_at_scale_2_comes_back_at_2_after_save_then_load(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.save_manager import SaveManager
    from tests.test_project_scaffolding_data import START, _new, _play

    root = _new(tmp_path, "adventure")
    start = root / START
    scene = json.loads(start.read_text(encoding="utf-8"))
    next(e for e in scene["entities"] if e.get("name") == "Sign")["scale"] = 2.0
    start.write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")
    seen: dict[str, Any] = {}

    def signs_scale(game: Any) -> Any:
        return next(s for s in game.sc.all_sprites if getattr(s, "mesh_name", "") == "Sign").scale

    def first(game: Any) -> None:
        game.window.save_manager = SaveManager(game.window, save_dir=root / "saves")
        seen["playing"] = signs_scale(game)
        assert game.window.save_manager.save_game("scaled")

    def second(game: Any) -> None:
        game.window.save_manager = SaveManager(game.window, save_dir=root / "saves")
        assert game.window.save_manager.load_game("scaled")
        game.step(5)
        seen["after load"] = signs_scale(game)

    _play(root, monkeypatch, first)
    _play(root, monkeypatch, second)
    saved = [p for p in (root / "saves").rglob("*.json") if "scaled" in p.name]
    assert saved, "the save was written"
    signs = [e for e in json.loads(saved[0].read_text(encoding="utf-8")).get("entities", []) if e.get("name") == "Sign"]
    assert seen["playing"] == (2.0, 2.0)
    assert seen["after load"] == (2.0, 2.0), "the Sign comes back at its authored scale"
    assert [e.get("scale") for e in signs] == [2.0], "the save holds the Sign's scale"
