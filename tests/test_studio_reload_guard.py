"""TD2-S1b / D3 (D-7): Mesh Studio's edit-mode reloads survive a room that can't be shown.

Every edit-mode reload goes through ``Studio._reload``: opening Studio, an edit (and undo, redo), switching room, adding
a map, resizing it, importing a tileset, and Stop. A room refused by the loader (a document the scene format refuses)
or one that fails while it is built (#891's transactional entry undoes it) used to escape the reload: the error went
out of the click's handler and ``window.run()``, and the Studio process ended with the unsaved work.

Now Studio stays open and usable, with the room and the error in the status line (and in every later message, until
the room can be shown again); the documents, their unsaved changes, the undo history and the selection are untouched.
Switching room goes back to the room that was being edited. Elsewhere the map is empty (nothing of the failed room,
nor of a play-test, is left: no objects, queued spawns or input locks) and an undo, an edit or a further reload shows
the room again. Save writes the documents, never what was built.

Real hidden GameWindows and real projects (tests/test_room_entry_transactional's ``studio`` fixture); GL-gated
(MESH_GL_SMOKE=1, the gpu lane).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from engine import diagnostics, optional_arcade
from engine.schema_validation import SchemaValidationError
from tests import test_room_entry_transactional as s1
from tests.test_room_entry_transactional import _studio_state, _thing

pytestmark = [pytest.mark.integration,  # (real hidden windows: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

studio = s1.studio  # (S1's fixture: a Studio over a fresh project, an unsaved crate added)

FAULTS = ("construction", "refused")
EXPECTED = {"construction": "RuntimeError: injected: _create_sprite failed",
            "refused": "/name: injected: not a scene"}


def _arm(studio: Any, monkeypatch: pytest.MonkeyPatch, fault: str, times: int | None = 1) -> None:
    """The next ``times`` room loads (None: every one) fail: while the room is built (its first object), or refused
    when it is read (as the loader refuses a document the scene format doesn't accept)."""
    calls = {"n": 0}

    def due() -> bool:
        calls["n"] += 1
        return times is None or calls["n"] <= times

    if fault == "construction":
        cls = type(studio.window.scene_controller)
        real_create = cls._create_sprite

        def create(self: Any, entity: dict[str, Any]) -> Any:
            if due():
                raise RuntimeError("injected: _create_sprite failed")
            return real_create(self, entity)

        monkeypatch.setattr(cls, "_create_sprite", create)
    else:
        loader = studio.window.scene_loader
        real_load = loader.load_scene

        def load(scene_path: str, **kwargs: Any) -> Any:
            if due():
                raise SchemaValidationError(file_path=scene_path, json_pointer="/name", message="injected: not a scene",
                                            schema_name="scene.schema.json")
            return real_load(scene_path, **kwargs)

        monkeypatch.setattr(loader, "load_scene", load)


def _sprites(studio: Any) -> list[str]:
    return sorted(str((getattr(s, "mesh_entity_data", None) or {}).get("id")) for s in studio.window.scene_controller.all_sprites)


def _shows_the_error(studio: Any, fault: str, room: str = "Start") -> None:
    assert studio.message_ok is False and EXPECTED[fault] in studio.message and room in studio.message, studio.message


def _reported(since: int, fault: str) -> list[str]:
    """What was reported since diagnostic number ``since`` about a room that couldn't be entered (the diagnostics an
    AI reads: engine.runtime_debug's ``reported``, the MCP diagnostics)."""
    code = "scene.room_entry_failed" if fault == "construction" else "scene.room_entry_refused"
    return [item.message for item in diagnostics.get_sink().since(since) if item.code == code]


def _usable(studio: Any) -> None:
    """Studio carries on: editing mode, its UI and input working, the loop running, panels and the AI answering."""
    window = studio.window
    assert studio.mode == "edit" and studio.ui._enabled
    assert not window.is_input_locked() and not window.ui_controller.input_blocked
    assert not window.scene_controller.entities._pending_ops, "nothing of the failed room is queued"
    window.dispatch_event("on_update", 1 / 60)
    window.dispatch_event("on_draw")
    studio.open_ai()
    assert studio.panel == "ai"
    studio.panel = "inspect"
    studio._rebuild()


def _empty(studio: Any) -> None:
    assert _sprites(studio) == [], "nothing of the room that couldn't be shown (or of a play-test) is left"


@pytest.mark.parametrize("fault", FAULTS)
def test_an_edit_whose_room_cant_be_shown_keeps_the_edit_and_studio(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                                     fault: str) -> None:
    studio.select("crate")
    undo_steps, refusals, seq = len(studio.project._undo), studio._refusals, diagnostics.get_sink().seq
    _arm(studio, monkeypatch, fault)

    assert studio._edit(lambda doc: {**doc, "entities": [*doc["entities"], _thing("barrel", 300)]}, "Added a barrel.")
    assert studio._refusals == refusals, "the edit was taken: a field that made it isn't held as refused, nor Save"

    assert "barrel" in {e["id"] for e in studio.project.scene()["entities"]}, "the edit is kept"
    assert studio.project.is_dirty and len(studio.project._undo) == undo_steps + 1 and studio.selected == "crate"
    _shows_the_error(studio, fault)
    assert _reported(seq, fault) == [studio.room_error]
    _empty(studio)
    _usable(studio)
    studio.select("crate")  # (the inspector over a room that isn't shown)
    assert studio.selected == "crate"
    studio.undo()  # the room is shown again, the edit undone
    assert "barrel" not in _sprites(studio) and "crate" in _sprites(studio) and studio.message == "Undone."


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("step", ["undo", "redo"])
def test_undo_or_redo_into_a_room_that_cant_be_shown_keeps_the_history(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                                        fault: str, step: str) -> None:
    studio._edit(lambda doc: {**doc, "entities": [*doc["entities"], _thing("barrel", 300)]}, "Added a barrel.")
    if step == "redo":
        studio.undo()
    history = (len(studio.project._undo), len(studio.project._redo))
    _arm(studio, monkeypatch, fault)

    getattr(studio, step)()

    moved = (-1, 1) if step == "undo" else (1, -1)
    assert (len(studio.project._undo), len(studio.project._redo)) == (history[0] + moved[0], history[1] + moved[1])
    assert ("barrel" in {e["id"] for e in studio.project.scene()["entities"]}) is (step == "redo")
    _shows_the_error(studio, fault)
    _empty(studio)
    _usable(studio)
    # A further undo and redo still work, and show the room.
    studio.redo() if step == "undo" else studio.undo()
    assert ("barrel" in _sprites(studio)) is (step == "undo") and "crate" in _sprites(studio)
    getattr(studio, step)()
    assert ("barrel" in _sprites(studio)) is (step == "redo") and studio.message_ok


@pytest.mark.parametrize("fault", FAULTS)
def test_switching_to_a_room_that_cant_be_shown_goes_back_to_the_room_being_edited(studio: Any,
                                                                                   monkeypatch: pytest.MonkeyPatch,
                                                                                   fault: str) -> None:
    start = studio.project.current
    cellar = studio.project.add_room("Cellar")
    studio.select("crate")
    before = _studio_state(studio)
    _arm(studio, monkeypatch, fault)

    studio.switch_room(cellar)

    assert studio.project.current == start and studio.selected == "crate", "still editing the room it was in"
    assert "crate" in _sprites(studio), "the room being edited is shown again"
    assert _studio_state(studio) == before
    _shows_the_error(studio, fault, room="Cellar")
    assert "Start" in studio.message
    _usable(studio)
    monkeypatch.undo()
    studio.switch_room(cellar)
    assert studio.project.current == cellar and studio.message_ok


@pytest.mark.parametrize("fault", FAULTS)
def test_adding_or_resizing_a_map_whose_room_cant_be_shown(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                            fault: str) -> None:
    from engine import project_ops as ops

    studio.project.edit_scene(lambda doc: {k: v for k, v in doc.items() if k != "tilemap"})  # (a room with no map)
    studio._reload()
    _arm(studio, monkeypatch, fault)
    studio.add_map_here()
    assert ops.map_info(studio.project.scene()) is not None, "the map is added"
    _shows_the_error(studio, fault)
    _empty(studio)
    _usable(studio)

    monkeypatch.undo()
    _arm(studio, monkeypatch, fault, times=None)  # (both of resize's reloads fail)
    studio.resize_map("12", "9")
    info = ops.map_info(studio.project.scene())
    assert (info["width"], info["height"]) == (12, 9), "the map is resized"
    _shows_the_error(studio, fault)
    _empty(studio)
    _usable(studio)
    monkeypatch.undo()
    studio.undo()
    assert ops.map_info(studio.project.scene())["width"] != 12 and "crate" in _sprites(studio)


@pytest.mark.parametrize("fault", FAULTS)
def test_importing_a_tileset_whose_room_cant_be_shown(studio: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                       fault: str) -> None:
    from PIL import Image

    picture = tmp_path / "grass.png"
    Image.new("RGBA", (64, 32), (40, 160, 60, 255)).save(picture)
    studio.import_form = {"path": str(picture), "name": "Grass", "tile": "32"}
    _arm(studio, monkeypatch, fault)

    studio.import_tileset()

    assert (studio.project.root / "assets" / "tilesets" / "grass.png").is_file()
    assert any(t["name"] == "Grass" for t in studio.tilesets), "its tiles are on the left, to paint with"
    _shows_the_error(studio, fault)
    _empty(studio)
    _usable(studio)


@pytest.mark.parametrize("fault", FAULTS)
def test_stop_whose_room_cant_be_shown_leaves_nothing_of_the_play_test(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                                       fault: str) -> None:
    studio.select("crate")
    before = _studio_state(studio)
    studio.play()
    assert studio.mode == "play" and _sprites(studio)
    _arm(studio, monkeypatch, fault)

    studio.stop()

    assert _studio_state(studio) == before and studio.selected == "crate"
    _shows_the_error(studio, fault)
    _empty(studio)
    assert studio.window.scene_controller.current_scene_path is None, "no room is named as shown"
    _usable(studio)
    monkeypatch.undo()
    studio._reload()
    assert "crate" in _sprites(studio) and studio.message_ok is False  # (the last message stays until the next)


@pytest.mark.parametrize("fault", FAULTS)
def test_a_play_test_that_cant_start_is_reported(studio: Any, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    """Play (F4) over a room that can't be entered goes back to editing (S1); why is in the diagnostics too (#893's
    review: before, only the status line said it)."""
    seq = diagnostics.get_sink().seq
    _arm(studio, monkeypatch, fault)

    studio.play()

    assert studio.mode == "edit" and studio.message.startswith("The play-test couldn't start:")
    said = _reported(seq, fault)
    assert len(said) == 1 and said[0].startswith("The play-test couldn't start: Room not entered: start.json"), said
    assert EXPECTED[fault].split(": ")[-1] in said[0]


@pytest.mark.parametrize("fault", FAULTS)
def test_save_after_a_room_that_cant_be_shown_writes_the_documents(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                                    fault: str) -> None:
    """Ctrl+S writes the creator's rooms (the unsaved crate, the barrel just added), to this project: never what was
    built, nor nothing."""
    _arm(studio, monkeypatch, fault)
    studio._edit(lambda doc: {**doc, "entities": [*doc["entities"], _thing("barrel", 300)]}, "Added a barrel.")
    documents = {Path(path).resolve(): doc for path, doc in studio.project.documents().items()}

    assert studio.save() is True and not studio.project.is_dirty
    room = (studio.project.root / studio.project.path(studio.project.current)).resolve()
    saved = json.loads(room.read_text(encoding="utf-8"))
    assert {"crate", "barrel"} <= {e["id"] for e in saved["entities"]}
    assert saved == documents[room]
    _shows_the_error(studio, fault)  # (the room still can't be shown: said with the save's message)
    assert "Saved" in studio.message


@pytest.mark.parametrize("fault", FAULTS)
def test_studio_opens_on_a_room_that_cant_be_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=800, height=600, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
    opened = None
    try:
        window.audio.set_muted(True)
        start = "packs/core_regions/scenes/start.json"
        room = json.loads((root / start).read_text(encoding="utf-8"))
        room["entities"] = [*room["entities"], _thing("crate", 200)]  # (an object to build)
        (root / start).write_text(json.dumps(room), encoding="utf-8")
        window.scene_controller.load_scene(start, strict=False)
        world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
        _arm(type("Host", (), {"window": window})(), monkeypatch, fault)

        opened = open_studio(window, root, world, start)

        assert opened is not None and opened.mode == "edit"
        _shows_the_error(opened, fault)
        assert _sprites(opened) == [] and window.scene_controller.current_scene_path is None
        _usable(opened)
        monkeypatch.undo()
        opened._reload()
        assert _sprites(opened), "fixed: the room is shown"
    finally:
        if opened is not None:
            opened.release_project()
        dispose_game_window(window)
        clear_launched_project_root()


@pytest.mark.parametrize("fault", FAULTS)
def test_a_play_test_that_enters_its_room_doesnt_carry_an_edit_time_error(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                                          fault: str) -> None:
    """An edit-time failure that has passed (Play enters the room): the play-test's messages don't repeat it."""
    _arm(studio, monkeypatch, fault)
    studio._edit(lambda doc: {**doc, "entities": [*doc["entities"], _thing("barrel", 300)]}, "Added a barrel.")
    assert studio.room_error

    studio.play()

    assert studio.mode == "play" and studio.room_error is None
    studio._say("Saved the flags.")
    assert studio.message == "Saved the flags." and studio.message_ok
    studio.stop()
    assert studio.mode == "edit" and studio.room_error is None and "barrel" in _sprites(studio)


@pytest.mark.parametrize("fault", ["format", "construction"])
def test_mesh_edit_opens_studio_on_a_start_room_that_cant_be_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                   fault: str) -> None:
    """``mesh edit`` (engine.game_launch.launch_editor) loads the start room before Studio opens. A room saved broken
    (the scene format refuses it; nothing checks rooms on save) or one whose build fails used to stop the launch there
    ("Failed to load scene", exit 1): Studio never opened, so the room couldn't be fixed in it."""
    from engine import game_launch
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.scene_controller_core import SceneController
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    monkeypatch.setenv("MESH_STUDIO_WINDOWED", "1")
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    start = root / "packs" / "core_regions" / "scenes" / "start.json"
    room = json.loads(start.read_text(encoding="utf-8"))
    room["entities"] = [*room["entities"], _thing("crate", 200)]
    broken = {"on": True}
    if fault == "format":
        room["name"] = 5  # (the scene format wants text)
    else:
        real_create = SceneController._create_sprite

        def create(self: Any, entity: dict[str, Any]) -> Any:
            if broken["on"]:
                raise RuntimeError("injected: _create_sprite failed")
            return real_create(self, entity)

        monkeypatch.setattr(SceneController, "_create_sprite", create)
    start.write_text(json.dumps(room), encoding="utf-8")
    windows: list[Any] = []
    seen: dict[str, Any] = {}
    build_window = game_launch.GameWindow.__init__

    def capture(self: Any, *args: Any, **kwargs: Any) -> None:
        build_window(self, *args, **kwargs)
        self.audio.set_muted(True)
        windows.append(self)

    def run(self: Any) -> None:  # (the loop, never entered: what the person would find, then a fix and Ctrl+S)
        studio = self.studio
        seen.update(error=studio.room_error, sprites=_sprites(studio), mode=studio.mode)
        broken["on"] = False
        studio._edit(lambda doc: {**doc, "name": "Start"}, "Renamed the room.")
        seen.update(fixed=_sprites(studio), after=studio.room_error, saved=studio.save())
        seen["on_disk"] = json.loads(start.read_text(encoding="utf-8"))

    monkeypatch.setattr(game_launch.GameWindow, "__init__", capture)
    monkeypatch.setattr(game_launch.GameWindow, "run", run)
    try:
        assert game_launch.launch_editor(project_root=root, open_tile_paint=False) == 0
    finally:
        for window in windows:
            dispose_game_window(window)
        clear_launched_project_root()

    expected = "/name: " if fault == "format" else "RuntimeError: injected: _create_sprite failed"
    assert seen["mode"] == "edit" and seen["sprites"] == [] and expected in seen["error"], seen
    assert "crate" in seen["fixed"] and seen["after"] is None, "fixed in Studio: the room is shown"
    assert seen["saved"] is True and seen["on_disk"]["name"] == "Start" and "crate" in {
        e["id"] for e in seen["on_disk"]["entities"]}


def test_the_legacy_editor_still_refuses_a_start_room_that_cant_be_entered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """``MESH_LEGACY_EDITOR=1``: unchanged, the launch reports the room and exits with status 1."""
    from engine import game_launch
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")
    start = root / "packs" / "core_regions" / "scenes" / "start.json"
    start.write_text(json.dumps({**json.loads(start.read_text(encoding="utf-8")), "name": 5}), encoding="utf-8")
    windows: list[Any] = []
    build_window = game_launch.GameWindow.__init__

    def capture(self: Any, *args: Any, **kwargs: Any) -> None:
        build_window(self, *args, **kwargs)
        self.audio.set_muted(True)
        windows.append(self)

    monkeypatch.setattr(game_launch.GameWindow, "__init__", capture)
    monkeypatch.setattr(game_launch.GameWindow, "run", lambda self: pytest.fail("the legacy editor opened"))
    try:
        assert game_launch.launch_editor(project_root=root, open_tile_paint=False) == 1
    finally:
        for window in windows:
            dispose_game_window(window)
        clear_launched_project_root()
    assert "[Mesh][CLI] Failed to load scene 'packs/core_regions/scenes/start.json': Room not entered:" in capsys.readouterr().out


def _launch_editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scene_path: str | None, start_text: str | None,
                   run: Any) -> int:
    """``mesh edit`` through launch_editor, Mesh Studio, on a fresh blank project (``start_text``: the start room's
    file, as written), the loop replaced by ``run(window)``."""
    from engine import game_launch
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    monkeypatch.setenv("MESH_STUDIO_WINDOWED", "1")
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    if start_text is not None:
        (root / "packs" / "core_regions" / "scenes" / "start.json").write_text(start_text, encoding="utf-8")
    windows: list[Any] = []
    build_window = game_launch.GameWindow.__init__

    def capture(self: Any, *args: Any, **kwargs: Any) -> None:
        build_window(self, *args, **kwargs)
        self.audio.set_muted(True)
        windows.append(self)

    monkeypatch.setattr(game_launch.GameWindow, "__init__", capture)
    monkeypatch.setattr(game_launch.GameWindow, "run", run)
    try:
        return game_launch.launch_editor(project_root=root, scene_path=scene_path, open_tile_paint=False)
    finally:
        for window in windows:
            dispose_game_window(window)
        clear_launched_project_root()


def test_mesh_edit_with_a_mistyped_scene_fails_and_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """#895 follow-up (S12): a ``--scene`` that doesn't exist exits 1 naming it, as before TD2; Studio doesn't open
    silently on the start room instead (there is no room to fix)."""
    status = _launch_editor(tmp_path, monkeypatch, "packs/core_regions/scenes/strat.json", None,
                            lambda self: pytest.fail("Mesh Studio opened"))
    out = capsys.readouterr().out
    assert status == 1
    assert "[Mesh][CLI] Failed to load scene 'packs/core_regions/scenes/strat.json'" in out and "doesn't exist" in out


def test_mesh_edit_names_a_start_room_that_isnt_valid_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """#895 follow-up (S12): Studio can't open on a start room that isn't JSON, and the launch said only the parser's
    words ("Expecting value: line 1 ..."); it now names the room and why, before Studio's own failure."""
    status = _launch_editor(tmp_path, monkeypatch, None, "{not json", lambda self: pytest.fail("Mesh Studio opened"))
    captured = capsys.readouterr()
    assert status == 1 and "[Mesh][CLI] Mesh Studio failed to start" in captured.out
    assert "start.json isn't valid JSON (line 1" in captured.err, captured


def test_mesh_edit_on_a_start_room_that_cant_be_shown_says_so_and_which_room_it_opened(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """#895 follow-up (S12): the RoomEntryError caught at launch is said on stderr and in Studio's status line, with
    the room Studio opened."""
    from engine.project_scaffold import create_project

    template = tmp_path / "template"
    create_project(template, "Game", template_id="blank")
    room = json.loads((template / "packs" / "core_regions" / "scenes" / "start.json").read_text(encoding="utf-8"))
    seen: dict[str, Any] = {}

    def run(self: Any) -> None:
        seen.update(message=self.studio.message, ok=self.studio.message_ok)

    status = _launch_editor(tmp_path, monkeypatch, None, json.dumps({**room, "name": 5}), run)
    err = capsys.readouterr().err
    assert status == 0
    assert "Couldn't open packs/core_regions/scenes/start.json: Room not entered:" in err and "Mesh Studio opened" in err
    assert "Couldn't open packs/core_regions/scenes/start.json" in seen["message"] and seen["ok"] is False, seen
