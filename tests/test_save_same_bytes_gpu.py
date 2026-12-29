"""A save does its work once now; its file is byte for byte the one it wrote when it copied the whole room, tidied everything
twice and read the room's file and the old slot each time (that way is kept here, as the oracle). Over random 2D and HD-2D
rooms and states with odd values, compact or not, entered, played, loaded from a save, open in Studio, their file broken or
gone. A real hidden window. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import copy
import gc
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.save_manager import SaveManager
from engine.save_runtime import io as save_io
from engine.save_runtime import normalize, payloads
from tests import _save_scenarios as scenarios
from tests._b01_arena import close_window, make_window

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


# ------------------------------------------------------------------------------------------- the old way
def _old_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _old_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_old_copy(item) for item in value]
    return value


def _old_normalize(payload: Any, *, source: str, own: bool = False) -> tuple[dict[str, Any], list[Any]]:
    """What the parts of a save were made into: everything copied, then each part again (its diagnostics left out)."""
    data = {str(k): _old_copy(v) for k, v in payload.items()}
    if not normalize._is_save_payload(payload):
        return data, []
    if "scene" in data:
        value = data.pop("scene")
        data.setdefault("scene_path", value)
    for key, default in normalize._DEFAULTS.items():
        data.setdefault(key, _old_copy(default))
    entities = data["saved_entities"] = {str(k): _old_copy(v) for k, v in data["saved_entities"].items()}
    records = entities.get("entities")
    if isinstance(records, list) and all(isinstance(r, Mapping) for r in records):
        pairs = [({str(k): _old_copy(v) for k, v in r.items()}, i) for i, r in enumerate(records)]
        entities["entities"] = [r for r, i in sorted(pairs, key=lambda pair: normalize._entity_sort_key(pair[0], pair[1]))]
    return data, []


@pytest.fixture
def old_way(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``old_way()``: a context in which saving works as it did."""
    from contextlib import contextmanager

    from engine.scene_controller_core import SceneController

    whole = SceneController.build_scene_snapshot

    @contextmanager
    def patched() -> Iterator[None]:
        with monkeypatch.context() as patch:
            patch.setattr(payloads, "normalize_save_payload", _old_normalize)
            patch.setattr(save_io, "normalize_save_payload", _old_normalize)
            patch.setattr(payloads, "_readable", lambda loader, room: loader.saved_room(room, warn=False) is not None)
            patch.setattr(SceneController, "build_scene_snapshot", lambda self, compact=False, *, for_save=False: whole(self, compact=compact))
            yield

    return patched


@pytest.fixture
def window(tmp_path: Path) -> Iterator[Any]:
    it = make_window()
    try:
        yield it
    finally:
        close_window(it)


@pytest.fixture(scope="module")
def village(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Any, dict[str, Any]]]:
    import hd2d_demo

    from engine.project_scaffold import create_project

    with pytest.MonkeyPatch.context() as env:
        base = tmp_path_factory.mktemp("save_village")
        env.setenv("MESH_SAVE_DIR", str(base / "saves"))
        env.delenv("MESH_REPO_ROOT", raising=False)
        root = base / "game"
        create_project(root, "Saves", "hd2d_rpg")
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        config.update(width=320, height=200, vsync=False, master_volume=0.0, tour_completed=True)
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        game = hd2d_demo.HiddenGame(root, (320, 200))
        try:
            yield game.window, json.loads((root / config["start_scene"]).read_text(encoding="utf-8"))
        finally:
            game.close()


def _state(window: Any) -> str:
    """Everything of the running game a save reads, written out (its nested parts, not only the outer ones)."""
    controller = window.scene_controller
    state = window.game_state_controller.state
    return repr((state.snapshot(), [(s.__dict__.get("mesh_entity_data"), getattr(s, "mesh_behaviour_configs", None), s.center_x, s.center_y)
                                  for s in controller.all_sprites], controller._loaded_scene_source_data, controller._loaded_from_save))


def _same(window: Any, root: Path, seed: int, base: dict[str, Any] | None, old_way: Any) -> set[str]:
    seen, sizes = set(), set()
    for what, compact in scenarios.moments(window, root, seed, base):
        manager = window.save_manager
        path = manager.get_save_path("slot")
        window.game_state_controller.export_state()  # (the first ever makes the empty quest list it is about to write)
        with old_way():
            assert manager.save_game("slot", compact=compact, quiet=True)
            old = path.read_bytes()
        before = _state(window)
        assert manager.save_game("slot", compact=compact, quiet=True)
        assert path.read_bytes() == old, (seed, what, compact)
        assert _state(window) == before, "saving changed the game"
        assert manager.save_game("slot", compact=compact, quiet=True) and path.read_bytes() == old, "and once more, over its own file"
        seen.add(what)
        sizes.add(len(old))
    assert len(sizes) > 4, "the moments differ"
    return seen


@pytest.mark.parametrize("seed", range(1, 9))
def test_a_2d_rooms_save_is_the_same_file(window: Any, tmp_path: Path, seed: int, old_way: Any) -> None:
    assert len(_same(window, tmp_path, seed, None, old_way)) == 11


@pytest.mark.parametrize("seed", range(21, 24))
def test_an_hd2d_rooms_save_is_the_same_file(village: tuple[Any, dict[str, Any]], tmp_path: Path, seed: int, old_way: Any) -> None:
    window, base = village
    window.game_state_controller.state.values.clear()
    assert len(_same(window, tmp_path, seed, base, old_way)) == 11


@pytest.mark.parametrize("on_the_object", [True, False], ids=["on the controller", "on its class"])
def test_a_games_own_snapshot_function_saves_as_it_always_did(window: Any, tmp_path: Path, on_the_object: bool,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Written before ``for_save``: it takes ``compact`` alone, and what it changes is in the file."""
    next(scenarios.moments(window, tmp_path, 9, None))
    controller = window.scene_controller
    engines = controller.build_scene_snapshot

    def own(*_self: Any, compact: bool = False) -> dict[str, Any]:
        return {**engines(compact=compact), "name": "The game's own"}

    monkeypatch.setattr(controller if on_the_object else type(controller), "build_scene_snapshot", own)
    assert window.save_manager.save_game("slot", quiet=True)
    saved = json.loads(window.save_manager.get_save_path("slot").read_text(encoding="utf-8"))
    assert saved["name"] == "The game's own" and "tilemap" not in saved and "lights" not in saved


def test_a_save_shares_nothing_with_the_running_game(window: Any, tmp_path: Path) -> None:
    for what, compact in scenarios.moments(window, tmp_path, 4, None):
        built, _room = payloads.build_slot_payload(window, "slot", compact=compact, timestamp="t")
        kept, game = copy.deepcopy(built), _state(window)
        _spoil(built)
        assert _state(window) == game, what
        built, _room = payloads.build_slot_payload(window, "slot", compact=compact, timestamp="t")
        assert repr(built) == repr(kept)
        for value in (window.game_state_controller.state.values, *(s.mesh_entity_data for s in window.scene_controller.all_sprites
                                                                   if isinstance(getattr(s, "mesh_entity_data", None), dict))):
            for part in [v for v in value.values() if isinstance(v, (dict, list))]:
                part.clear()
        assert repr(built) == repr(kept), what
        return


def _spoil(value: Any) -> None:
    for part in list(value.values()) if isinstance(value, dict) else list(value) if isinstance(value, list) else []:
        _spoil(part)
    if isinstance(value, (dict, list)):
        value.clear()


def test_the_rooms_file_and_the_old_slot_are_read_only_when_they_changed(window: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    steps = scenarios.moments(window, tmp_path, 5, None)
    next(steps)
    manager, room = window.save_manager, tmp_path / "room_5.json"
    read: list[str] = []
    for owner, name in ((type(window.scene_loader), "saved_room"), (save_io, "_slot_schema_version")):
        original = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda *a, _o=original, _n=name, **k: (read.append(_n), _o(*a, **k))[1])
    assert all(manager.save_game("slot", quiet=True) for _ in range(4))
    assert read == ["saved_room"], "the slot holds what this game wrote itself"
    room.write_text(room.read_text(encoding="utf-8") + " ", encoding="utf-8")
    again = SaveManager(window, save_dir=manager.save_dir)  # (the game started again)
    assert all(again.save_game("slot", quiet=True) for _ in range(2))
    assert read[1:] == ["saved_room", "_slot_schema_version"], "a changed room; a slot from another run of the game"


def test_a_newer_versions_save_put_in_the_slot_is_never_written_over(window: Any, tmp_path: Path) -> None:
    """By another program, right after this game's own save: the same file, the same size, the same time to the nanosecond."""
    next(scenarios.moments(window, tmp_path, 6, None))
    manager = window.save_manager
    assert manager.save_game("slot", quiet=True)
    path = manager.get_save_path("slot")
    ours, times = path.read_bytes(), path.stat()
    newer = ours.replace(b'"save_schema_version": 3', b'"save_schema_version": 9')
    assert len(newer) == len(ours) and newer != ours
    path.write_bytes(newer)
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert not manager.save_game("slot", quiet=True)
    assert path.read_bytes() == newer and "newer game version" in " ".join(window.player_hud.active_toasts())
    path.write_bytes(ours)
    assert manager.save_game("slot", quiet=True)


@pytest.mark.parametrize("on", [True, False], ids=["collecting", "a game that collects by itself"])
def test_garbage_collection_waits_for_the_save_and_is_then_as_it_was(window: Any, tmp_path: Path, on: bool,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    next(scenarios.moments(window, tmp_path, 7, None))
    manager, during = window.save_manager, []
    write = save_io.write_json_pretty_atomic

    def noted(*args: Any, **kwargs: Any) -> Any:
        during.append(gc.isenabled())
        if len(during) == 2:
            raise OSError(28, "No space left on device")
        return write(*args, **kwargs)

    monkeypatch.setattr(save_io, "write_json_pretty_atomic", noted)
    was = gc.isenabled()
    try:
        (gc.enable if on else gc.disable)()
        for saved in (True, False, True):
            assert manager.save_game("slot", quiet=True) is saved and gc.isenabled() is on
        assert during == [False] * 3
    finally:
        (gc.enable if was else gc.disable)()
