"""A damaged number for a place in a save never ends the game: the object stands where the room has it.

JSON text can hold NaN, infinities and whole numbers no float can hold. As a place they ended the game at its next frame
("cannot convert float NaN to integer"); from then on nothing was drawn right, whatever was loaded. Every way a place
gets in, with the values a file can hold, in a 2D and an HD-2D project. Real (hidden) windows, real files. The height
on a terrace: tests/test_arrival_spot_floor_gpu.py."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.test_room_save_only_edits_real_window import (
    ROOM,
    Play,
    play,  # noqa: F401  # (a fixture)
    project,  # noqa: F401  # (a fixture)
)
from tests.test_room_save_only_edits_real_window import pytestmark as real_windows  # (integration, the gpu lane)

# (the game's own prompt draws with arcade.draw_text, which warns about its speed)
pytestmark = [*real_windows, pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function")]

OTHER = {"adventure": "house.json", "hd2d_rpg": "cottage.json"}
MISSING = object()
NO_NUMBERS = {"nan": math.nan, "inf": math.inf, "-inf": -math.inf, "400 digits": 10**400}
VALUES = {**NO_NUMBERS, "text": "abc", "null": None, "missing": MISSING}
SPARE = {"id": "summoned", "name": "Summoned", "sprite": "assets/placeholder.png", "layer": "entities"}


def _put(data: dict[str, Any], keys: tuple[str, ...], value: Any) -> None:
    for key in keys:
        if value is MISSING:
            data.pop(key, None)
        else:
            data[key] = value


def _scene(save: dict[str, Any], entity_id: str) -> dict[str, Any]:
    return next(e for e in save["entities"] if e.get("id") == entity_id)


def _record(save: dict[str, Any], entity_id: str) -> dict[str, Any]:
    return next(r for r in save["saved_entities"]["entities"] if r["mesh_id"] == entity_id)


def _loot(save: dict[str, Any]) -> list[dict[str, Any]]:
    memories = [save[block][key].get("room_memory") or {} for block in ("state", "game_state")
                for key in ("variables", "values") if isinstance(save.get(block, {}).get(key), dict)]
    found = [entry["facts"]["plain"]["DropTable"]["left"] for m in memories for entry in m.values() if "facts" in entry]
    assert found
    return found


class Saves:
    """The room with the player, a crab of the room's, a spawned object and loot on the ground, saved in every way."""

    def __init__(self, game: Play, kind: str) -> None:
        self.game, self.window, self.sc = game, game.window, game.sc
        self.other = str(Path(ROOM).with_name(OTHER[kind]).as_posix())
        self.start = self._where("PLAYER")
        self.crab = self._where("plain")
        player = self.sc._find_player_sprite()
        self.player_id = player.mesh_id
        self.sc.add_sprite_to_layer(self.sc.create_sprite({**SPARE, "x": 200.0, "y": 60.0}), "entities")
        from engine.scene_runtime import room_memory

        room_memory.write_fact(self.window, (room_memory.room_key(self.sc.room_path), "plain", None), "DropTable", "left",
                               {"x": 100.0, "y": 60.0, "elevation": 0.0, "items": {"healing_potion": 1}})
        player.center_x, player.center_y = self.start[0] + 24.0, self.start[1] + 8.0
        self.saved = (player.center_x, player.center_y)
        self.slot = game.slot("slot_1")
        self.path = Path(self.window.save_manager.get_save_path("slot_1"))
        older = game.root / "saves"
        older.mkdir(exist_ok=True)
        self.save_1 = older / "save_1.json"
        self.quick = self.window.save_manager.save_dir / "quick.json"
        from engine.savegame import save_quick_snapshot

        assert save_quick_snapshot(self.window, self.quick)
        self.quick_data = json.loads(self.quick.read_text(encoding="utf-8"))

    def _where(self, entity_id: str) -> tuple[float, float]:
        sprite = (self.sc._find_player_sprite() if entity_id == "PLAYER" else
                  next(s for s in self.sc.all_sprites if getattr(s, "mesh_id", None) == entity_id))
        return sprite.center_x, sprite.center_y

    def load(self, slot: str, came_from: str) -> bool:
        """Load ``slot`` from the room ``came_from``; the game runs on, everything in it at a place that is one."""
        self.window.game_state_controller.replace_state({})
        self.sc.load_scene(came_from)
        self.window.on_update(1 / 60)
        loaded = bool(self.window.save_manager.load_game(slot))
        for _ in range(3):
            self.window.on_update(1 / 60)
        self.window.on_draw()
        for sprite in self.sc.all_sprites:
            data = getattr(sprite, "mesh_entity_data", None) or {}
            assert all(map(math.isfinite, (sprite.center_x, sprite.center_y, data.get("elevation") or 0.0))), sprite.mesh_name
        assert self.sc._find_player_sprite() is not None, "the game is in a room"
        assert math.isfinite(self.window.camera_controller.zoom_state.current)
        return loaded

    def load_slot(self, change: Callable[[dict[str, Any]], None], came_from: str = ROOM) -> None:
        save = json.loads(json.dumps(self.slot))
        change(save)
        self.path.write_text(json.dumps(save), encoding="utf-8")
        assert self.load("slot_1", came_from)
        assert str(self.sc.current_scene_path).endswith(ROOM)


@pytest.fixture()
def saves(play: Play, request: Any) -> Saves:  # noqa: F811
    return Saves(play, request.node.callspec.params["project"])


def test_the_player_of_a_slot(saves: Saves) -> None:
    def scene(save: dict[str, Any], value: Any) -> None:
        _put(_scene(save, saves.player_id), ("x",), value)

    def record(save: dict[str, Any], value: Any) -> None:
        _put(_record(save, saves.player_id), ("x",), value)

    def both(save: dict[str, Any], value: Any) -> None:
        scene(save, value)
        record(save, value)

    for name, value in VALUES.items():
        for came_from in (ROOM, saves.other):
            for change, expected in ((scene, saves.saved), (record, saves.saved), (both, saves.start)):
                saves.load_slot(lambda save: change(save, value), came_from)
                assert saves._where("PLAYER") == pytest.approx(expected, abs=0.1), (name, came_from, change.__name__)


def test_the_height_and_the_other_objects_of_a_slot(saves: Saves) -> None:
    def crab(save: dict[str, Any], value: Any) -> None:
        _put(_scene(save, "plain"), ("x", "elevation"), value)
        _put(_record(save, "plain"), ("y",), value)

    def spawned(save: dict[str, Any], value: Any) -> None:
        _put(_scene(save, "summoned"), ("x", "y", "elevation"), value)

    def loot(save: dict[str, Any], value: Any) -> None:
        for left in _loot(save):
            _put(left, ("x", "elevation"), value)

    for name, value in VALUES.items():
        saves.load_slot(lambda save: _put(_scene(save, saves.player_id), ("elevation",), value))
        assert saves._where("PLAYER") == pytest.approx(saves.saved, abs=0.1), name
        saves.load_slot(lambda save: crab(save, value))
        assert saves._where("plain") == saves.crab, name
        saves.load_slot(lambda save: spawned(save, value))
        assert saves._where("summoned") == (200.0, 60.0), name
        saves.load_slot(lambda save: loot(save, value))
        assert [s for s in saves.sc.all_sprites if "PickupCollectible" in getattr(s, "mesh_behaviours", ())], name
        if name in NO_NUMBERS:  # (text or nothing there is refused, or read as no zoom, as before)
            saves.load_slot(lambda save: _put(save["settings"]["camera"]["zoom"], ("initial", "target"), value))


def test_the_older_saves(saves: Saves) -> None:
    for name, value in VALUES.items():
        old: dict[str, Any] = {"version": 1, "scene_path": ROOM, "flags": {}, "player": {"x": 150.0, "y": 120.0}}
        _put(old, ("player_x",), value)
        old["player_y"] = 120.0
        _put(old["player"], ("x",), value)
        saves.save_1.write_text(json.dumps(old), encoding="utf-8")
        quick = json.loads(json.dumps(saves.quick_data))
        _put(quick, ("gold",), value)
        for left in _loot(quick):
            _put(left, ("x", "y"), value)
        saves.quick.write_text(json.dumps(quick), encoding="utf-8")
        for came_from in (ROOM, saves.other):
            loaded = saves.load("older:save_1", came_from)
            assert loaded is (name not in ("400 digits", "text", "null")), name  # (no number at all: a damaged save)
            if loaded:
                assert str(saves.sc.current_scene_path).endswith(ROOM) and saves._where("PLAYER") == saves.start, name
            if name in NO_NUMBERS or value is MISSING:
                assert saves.load("older:quick", came_from) and saves._where("PLAYER") == saves.start, name
