"""TD2-S1 / D3 (#791, TD0 C-01 and C-05): entering a room is transactional.

A room is read and strictly validated before anything of the room being left is taken down: a file that is missing,
isn't JSON or fails validation is refused, with a diagnostic naming it, and the room that was running keeps running
untouched (its sprites, its behaviours' event subscriptions). A room that fails while it is being built (a sprite, a
behaviour, the UI) leaves nothing behind: no queued spawns, no subscriptions, no stray room memory, the UI and fade
overlay registered again, the room paths back on the room that was left (so a save names it), input unlocked; and
the room that was left is entered again where that is possible (a door, New Game, Continue, a respawn: any route that
comes through ``load_scene``). Where it isn't (no room before it, or that room itself fails), the game is left in a
defined safe state: an empty, consistent room with the error reported. Mesh Studio's Play (F4) and an AI's play-test
over such a fault go back to editing through the normal Stop, with the error in the status line and the unsaved work
untouched; before this they ended the Studio process.

Real hidden GameWindows (tests/_b01_arena.make_window), real scene files and the production SaveManager throughout;
GL-gated (MESH_GL_SMOKE=1, the gpu lane).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import diagnostics, optional_arcade
from engine.save_manager import SaveManager
from engine.scene_lifecycle_controller import handle_pending_scene_change, handle_pending_scene_load
from engine.scene_runtime.reload_check import RoomEntryError
from tests._b01_arena import PIC, close_window, make_window

pytestmark = [pytest.mark.integration,  # (real hidden windows: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 100, "y": 100, "sprite": PIC,
        "behaviours": ["Health"], "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}}


def _thing(eid: str, x: float) -> dict[str, Any]:
    return {"id": eid, "name": eid.title(), "x": x, "y": 60, "sprite": PIC}


def _pinger(eid: str) -> dict[str, Any]:
    """An object whose behaviour counts every "ping" event (an event subscription the room owns)."""
    return {"id": eid, "name": "Pinger", "x": 30, "y": 30, "sprite": PIC, "behaviours": ["IncrementCounterOnEvent"],
            "behaviour_config": {"IncrementCounterOnEvent": {"event_type": "ping", "counter": "pings"}}}


def _scene(name: str, *entities: dict[str, Any], **top: Any) -> dict[str, Any]:
    return {"name": name, "schema_version": 1, "version": 1, "layers": [], "entities": list(entities), **top}


YARD = _scene("Yard", HERO, _thing("crate", 200), _pinger("yard_pinger"))
FIELD = _scene("Field", HERO, _thing("rock1", 40), _thing("rock2", 80), _pinger("field_pinger"), _thing("rock3", 120))
MEADOW = _scene("Meadow", HERO, *(_thing(f"barrel{i}", 40.0 * i) for i in range(1, 5)))  # 5 sprites


class Game:
    def __init__(self, window: Any, root: Path) -> None:
        self.window, self.root = window, root
        self.manager = SaveManager(window, save_dir=str(root / "saves"))
        window.save_manager = self.manager
        self.rooms = {}
        for key, scene in (("yard", YARD), ("field", FIELD), ("meadow", MEADOW)):
            self.rooms[key] = root / f"{key}.json"
            self.rooms[key].write_text(json.dumps(scene), encoding="utf-8")

    @property
    def controller(self) -> Any:
        return self.window.scene_controller

    def path(self, key: str) -> str:
        return str(self.rooms[key])

    def ids(self) -> list[str]:
        return sorted(str(getattr(s, "mesh_id", None)) for s in self.controller.all_sprites)

    def count(self) -> int:
        return sum(1 for _ in self.controller.all_sprites)

    def door(self, key: str) -> None:
        """Walk through a door (a gameplay room change, as a SceneExit asks for it), handled the next frame."""
        self.window.queue_scene_change(self.path(key))
        assert handle_pending_scene_change(self.controller) is True

    def request(self, key: str) -> None:
        """New Game, Continue, a menu, a respawn: a room asked for and loaded the next frame."""
        self.window.request_scene_change(self.path(key))
        assert handle_pending_scene_load(self.controller) is True

    def pings(self) -> float:
        before = self.window.game_state_controller.get_counter("pings")
        self.window.event_bus.emit("ping")
        return self.window.game_state_controller.get_counter("pings") - before

    def saved_room(self) -> str:
        assert self.manager.save_game("slot1", quiet=True)
        data = json.loads((self.root / "saves" / "slot1.json").read_text(encoding="utf-8"))
        return Path(data["meta"]["scene_path"]).name

    def fade_registered(self) -> bool:
        return self.window.transition_fade_overlay in self.window.ui_controller.ui_elements

    def input_free(self) -> bool:
        return not self.window.is_input_locked() and not self.window.ui_controller.input_blocked

    def toasts(self) -> list[str]:
        return list(self.window.player_hud.active_toasts())


@pytest.fixture()
def game(tmp_path: Path) -> Iterator[Game]:
    window = make_window()
    window.main_menu_overlay.close()  # (a started game)
    try:
        g = Game(window, tmp_path)
        window.scene_controller.load_scene(g.path("yard"))
        assert g.ids() == ["crate", "hero", "yard_pinger"]
        yield g
    finally:
        close_window(window)


# ------------------------------------------------------------------------------------------------ fault injection
def _fail_create_sprite(game: Game, monkeypatch: pytest.MonkeyPatch, on_call: int = 3) -> None:
    """#791's recipe: SceneController._create_sprite raises partway through the next room's objects (once)."""
    cls, calls = type(game.controller), {"n": 0}
    real = cls._create_sprite

    def faulty(self: Any, entity: dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] == on_call:
            raise RuntimeError("injected: _create_sprite failed")
        return real(self, entity)

    monkeypatch.setattr(cls, "_create_sprite", faulty)


def _fail_behaviour(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """The field's pinger behaviour is built (and subscribes) and then its construction raises, out of the behaviour
    step itself (as an error after the constructor does). Under the engine's strict mode (DEBUG_STRICT_EXCEPTIONS)
    that fails the room's build."""
    import engine.scene_controller_core as core

    real = core.create_behaviour

    def faulty(name: Any, entity: Any, window: Any, **kwargs: Any) -> Any:
        behaviour = real(name, entity, window, **kwargs)
        if getattr(entity, "mesh_id", None) == "field_pinger":
            raise RuntimeError("injected: behaviour construction failed")
        return behaviour

    monkeypatch.setattr(core, "create_behaviour", faulty)
    game.window.strict_mode = True


def _fail_ui(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """_rebuild_ui_for_scene raises at the end of the next room's build (once)."""
    cls, calls = type(game.controller), {"n": 0}
    real = cls._rebuild_ui_for_scene

    def faulty(self: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected: the UI couldn't be rebuilt")
        real(self)

    monkeypatch.setattr(cls, "_rebuild_ui_for_scene", faulty)


def _fail_lighting(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next room's lighting set-up raises (once): after the room left was taken down, before any object."""
    import engine.scene_lifecycle_controller as lifecycle

    real, calls = lifecycle.configure_scene_lighting, {"n": 0}

    def faulty(*args: Any, **kwargs: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected: the lighting couldn't be set up")
        real(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "configure_scene_lighting", faulty)


CONSTRUCTION = {"lighting": _fail_lighting, "sprite": _fail_create_sprite, "behaviour": _fail_behaviour,
                "ui": _fail_ui}


def _break_field(game: Game, how: str) -> None:
    path = game.rooms["field"]
    if how == "missing":
        path.unlink()
    elif how == "invalid_json":
        path.write_text('{"name": "Field", "entities": [', encoding="utf-8")
    else:  # passes the schema; the non-strict loader used to load an empty room in its place
        path.write_text(json.dumps(_scene("Field", HERO, settings={"world_width": "wide"})), encoding="utf-8")


REFUSED = ["missing", "invalid_json", "invalid_scene"]
ROUTES = {"door": Game.door, "request": Game.request}


# ---------------------------------------------------------------------------------------------- read before teardown
@pytest.mark.parametrize("route", list(ROUTES))
@pytest.mark.parametrize("how", REFUSED)
def test_a_room_that_cant_be_read_or_validated_is_refused_and_the_old_room_runs_on(game: Game, route: str,
                                                                                   how: str) -> None:
    diagnostics.clear_diagnostics()
    sprites = [id(s) for s in game.controller.all_sprites]
    _break_field(game, how)

    ROUTES[route](game, "field")

    assert [id(s) for s in game.controller.all_sprites] == sprites, "the yard's objects are the same ones, untouched"
    assert game.pings() == 1, "the yard's behaviours still react to events (their subscriptions weren't ended)"
    assert Path(game.controller.current_scene_path).name == "yard.json" and game.saved_room() == "yard.json"
    named = [d for d in diagnostics.get_diagnostics() if d.code == "scene.room_entry_refused"]
    assert named and "field.json" in named[0].message, [d.message for d in diagnostics.get_diagnostics()]
    assert any("field.json" in t for t in game.toasts()), game.toasts()
    assert game.fade_registered() and game.input_free()
    game.door("meadow")
    assert game.count() == 5 and Path(game.controller.current_scene_path).name == "meadow.json"


def test_a_refused_room_raises_for_a_direct_load_and_changes_nothing(game: Game) -> None:
    sprites = [id(s) for s in game.controller.all_sprites]
    _break_field(game, "invalid_scene")
    with pytest.raises(RoomEntryError) as raised:
        game.window.load_scene(game.path("field"))
    assert raised.value.stage == "preflight" and raised.value.recovered and "field.json" in str(raised.value)
    assert [id(s) for s in game.controller.all_sprites] == sprites and game.pings() == 1


# ------------------------------------------------------------------------------------------ construction after teardown
@pytest.mark.parametrize("route", list(ROUTES))
@pytest.mark.parametrize("stage", list(CONSTRUCTION))
def test_a_room_that_fails_while_built_leaves_nothing_behind_and_the_old_room_comes_back(
        game: Game, monkeypatch: pytest.MonkeyPatch, route: str, stage: str) -> None:
    diagnostics.clear_diagnostics()
    player = game.controller._find_player_sprite()
    player.center_x, player.center_y = 150.0, 140.0
    next(b for b in player.mesh_behaviours_runtime if type(b).__name__ == "Health").hp = 4.0
    game.window.lock_player_input(owner="cutscene")  # (the room being left had locked input: a cutscene, a dialogue)
    CONSTRUCTION[stage](game, monkeypatch)

    ROUTES[route](game, "field")

    assert game.ids() == ["crate", "hero", "yard_pinger"], "the yard was entered again, every object of it, only it"
    player = game.controller._find_player_sprite()
    assert (player.center_x, player.center_y) == (150.0, 140.0), "the player is back where they were"
    assert next(b for b in player.mesh_behaviours_runtime if type(b).__name__ == "Health").hp == 4.0, "and as hurt"
    assert not game.controller.entities._pending_ops, "no spawn of the failed room is still queued"
    assert game.pings() == 1, "one live counter: the yard's (no orphaned subscription of the failed room's)"
    assert game.fade_registered(), "the fade overlay (and the rest of the UI) is registered again"
    assert game.input_free(), "input isn't left blocked"
    assert Path(game.controller.current_scene_path).name == "yard.json" and game.saved_room() == "yard.json"
    failed = [d for d in diagnostics.get_diagnostics() if d.code == "scene.room_entry_failed"]
    assert failed and "field.json" in failed[0].message and "injected" in failed[0].message
    monkeypatch.undo()
    game.window.strict_mode = False
    game.door("meadow")
    assert game.count() == 5, f"the next valid room has exactly its own 5 sprites, not {game.ids()}"
    assert game.pings() == 0, "and nothing of the failed room still listens"


@pytest.mark.parametrize("stage", list(CONSTRUCTION))
def test_the_failed_room_is_not_remembered_as_emptied(game: Game, monkeypatch: pytest.MonkeyPatch,
                                                      stage: str) -> None:
    """Room memory: the failed room's unbuilt objects must not be recorded as collected or defeated when the game
    moves on (the failed room's ids used to stay as the room's, so leaving it marked them all removed)."""
    CONSTRUCTION[stage](game, monkeypatch)
    game.door("field")
    monkeypatch.undo()
    game.window.strict_mode = False
    game.door("meadow")
    game.door("field")
    assert game.ids() == ["field_pinger", "hero", "rock1", "rock2", "rock3"]


@pytest.mark.parametrize("failure", ["refused", "construction"])
def test_a_queued_spawn_point_and_a_saves_object_states_dont_reach_another_room(
        game: Game, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    """A respawn's spawn point, a Continue's saved object states: for the room that wasn't entered, never the next."""
    from engine.save_runtime.entity_state import PendingSavedEntities

    game.window.set_next_spawn_point("far_corner")
    game.controller._pending_saved_entities = PendingSavedEntities(
        records=[], scene_path=game.path("field"), source="slot")
    if failure == "refused":
        _break_field(game, "invalid_json")
    else:
        _fail_create_sprite(game, monkeypatch)
    game.request("field")
    assert game.window.get_next_spawn_point() is None and game.controller._pending_saved_entities is None


@pytest.mark.parametrize("stage", ["sprite", "ui"])
def test_with_no_room_to_go_back_to_the_game_is_left_empty_and_consistent(game: Game, monkeypatch: pytest.MonkeyPatch,
                                                                         stage: str) -> None:
    """The room that failed is the one being left (a reload, a New Game into the room behind the menu): it isn't
    tried again; the safe state is an empty room that names the room, the UI up, input free, nothing queued, nothing
    listening (the "ui" stage built every object, behaviours and subscriptions included, before it failed)."""
    game.window.lock_player_input(owner="cutscene")
    if stage == "sprite":
        _fail_create_sprite(game, monkeypatch, on_call=2)
    else:
        _fail_ui(game, monkeypatch)
    with pytest.raises(RoomEntryError) as raised:
        game.window.load_scene(game.path("yard"))
    assert raised.value.stage == "construction" and not raised.value.recovered
    assert game.count() == 0 and not game.controller.entities._pending_ops and game.pings() == 0
    assert game.fade_registered() and game.input_free()
    assert Path(game.controller.current_scene_path).name == "yard.json"
    monkeypatch.undo()
    game.door("meadow")
    assert game.count() == 5


def test_when_the_room_left_fails_too_the_game_waits_at_the_main_menu(game: Game,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """The defined safe state for a game: nothing half built, the paths on the room that was left (so a save can't
    name the failed room), the error on screen and the main menu open (there is no player to play)."""
    def always(self: Any, entity: dict[str, Any]) -> Any:
        raise RuntimeError("injected: every object fails")

    monkeypatch.setattr(type(game.controller), "_create_sprite", always)
    game.door("field")
    assert game.count() == 0 and game.pings() == 0 and not game.controller.entities._pending_ops
    assert Path(game.controller.current_scene_path).name == Path(game.controller.room_path).name == "yard.json"
    assert game.window.main_menu_overlay.visible, "the main menu is open"
    assert any("field.json" in t and "left empty" in t for t in game.toasts()), game.toasts()
    monkeypatch.undo()
    game.window.main_menu_overlay.close()
    game.door("meadow")
    assert game.count() == 5


def test_the_first_load_fails_explicitly(tmp_path: Path) -> None:
    """No room before it (a game starting): the error says which room, and the game is empty, not half built."""
    window = make_window()
    try:
        broken = tmp_path / "start.json"
        broken.write_text("{", encoding="utf-8")
        with pytest.raises(RoomEntryError, match="start.json"):
            window.load_scene(str(broken))
        assert window.scene_controller.current_scene_path is None
        assert sum(1 for _ in window.scene_controller.all_sprites) == 0
    finally:
        close_window(window)


def test_a_behaviour_that_fails_while_built_leaves_no_listener_behind(game: Game,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside strict mode a failing object is left out of the room (as always), and now so is every subscription its
    half-built behaviours made: they used to escape the room's tracking and react to events in every later room."""
    _fail_behaviour(game, monkeypatch)
    game.window.strict_mode = False
    game.door("field")
    assert game.ids() == ["hero", "rock1", "rock2", "rock3"] and game.pings() == 0
    monkeypatch.undo()
    game.door("meadow")
    assert game.pings() == 0


# ------------------------------------------------------------------------------------------------ Mesh Studio's Play
@pytest.fixture()
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio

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
        window.scene_controller.load_scene(start, strict=False)
        world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
        opened = open_studio(window, root, world, start)
        assert opened is not None
        # Unsaved work in progress: a crate added to the room, not saved.
        opened.project.edit_scene(lambda doc: {**doc, "entities": [*doc["entities"], _thing("crate", 200)]})
        assert opened.project.is_dirty
        yield opened
    finally:
        if opened is not None:
            opened.release_project()
        from tests._game_window_live import dispose_game_window

        dispose_game_window(window)
        clear_launched_project_root()


def _studio_state(studio: Any) -> tuple[Any, ...]:
    return (studio.project.is_dirty, json.dumps({str(k): v for k, v in studio.project.documents().items()},
                                                sort_keys=True))


def _invalid_room(studio: Any) -> None:
    """An unsaved change that makes the room fail validation: editing shows it (empty, to be fixed); a game won't."""
    studio.project.edit_scene(lambda doc: {**doc, "settings": {**doc.get("settings", {}), "world_width": "wide"}})
    studio._reload()


@pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")  # (the inspector's fields)
@pytest.mark.parametrize("fault", ["construction", "invalid_room"])
@pytest.mark.parametrize("by", ["person", "ai"])
def test_studio_play_over_a_room_that_cant_be_entered_goes_back_to_editing(studio: Any, monkeypatch: pytest.MonkeyPatch,
                                                                          fault: str, by: str) -> None:
    """Before D3 the error escaped Studio.play() and window.run(): the Studio process ended, the unsaved work lost."""
    if fault == "construction":
        cls, calls = type(studio.window.scene_controller), {"n": 0}
        real = cls._create_sprite

        def faulty(self: Any, entity: dict[str, Any]) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("injected: _create_sprite failed")
            return real(self, entity)

        monkeypatch.setattr(cls, "_create_sprite", faulty)
    else:
        _invalid_room(studio)
    studio.select("crate")
    assert studio.selected == "crate"
    before = _studio_state(studio)
    history = (len(studio.project._undo), len(studio.project._redo), studio.selected)

    if by == "ai":
        answer = studio.ai_start_playtest()
        assert answer["ok"] is False and answer["reason"] == "play_failed" and answer["message"] == studio.message
    else:
        studio.play()

    assert studio.mode == "edit" and studio.playtest is None and studio.ui._enabled
    assert _studio_state(studio) == before, "the rooms and their unsaved changes are untouched"
    assert (len(studio.project._undo), len(studio.project._redo), studio.selected) == history, \
        "the undo history and the selection too"
    expected = "RuntimeError: injected: _create_sprite failed" if fault == "construction" else "isn't a valid scene"
    assert studio.message_ok is False and expected in studio.message, studio.message
    assert not studio.window.is_input_locked() and not studio.window.ui_controller.input_blocked
    studio.window.dispatch_event("on_update", 1 / 60)  # (the loop carries on)
    if fault == "construction":
        monkeypatch.undo()
        studio.play()
        assert studio.mode == "play"
        studio.stop()


def test_a_failed_build_that_isnt_retried_still_names_the_room_that_was_left(game: Game,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Mesh Studio's editor load (``strict=False``) is never retried in another room: the paths alone decide where a
    save goes, so they must name the room that was left, never the room that failed."""
    _fail_create_sprite(game, monkeypatch)
    with pytest.raises(RoomEntryError) as raised:
        game.controller.load_scene(game.path("field"), strict=False)
    assert not raised.value.recovered and game.count() == 0
    assert Path(game.controller.current_scene_path).name == Path(game.controller.room_path).name == "yard.json"
    assert Path(game.controller.loaded_scene_file).name == "yard.json" and game.saved_room() == "yard.json"


# ----------------------------------------------------------------- round 2: another game's state, the room's own state
def _fields(game: Game, **top: Any) -> None:
    """The field with more of its own: a ``state`` block, settings, backgrounds."""
    game.rooms["field"].write_text(json.dumps({**FIELD, **top}), encoding="utf-8")


def _safe_state_names_no_room(game: Game) -> None:
    """Another game's room entry failed: nothing built, no room named, nothing a save could record, the main menu
    open with the error on screen."""
    assert game.count() == 0 and game.pings() == 0 and not game.controller.entities._pending_ops
    assert game.controller.current_scene_path is None and game.controller.room_path is None
    assert game.window.main_menu_overlay.visible, "the main menu is open (there is no player to play)"
    assert any("field.json" in t or "slot1.json" in t for t in game.toasts()), game.toasts()
    assert not game.manager.save_game("slot2", quiet=True), "no save can record a room with another game's state"
    assert not (game.root / "saves" / "slot2.json").exists()


@pytest.mark.parametrize("failure", ["construction", "refused"])
def test_a_loaded_save_whose_room_fails_is_never_mixed_with_the_room_left(game: Game, monkeypatch: pytest.MonkeyPatch,
                                                                         failure: str) -> None:
    """Load: the save's game state has replaced this game's before its room is built. Entering the room that was left
    again would put the save's state in it, and the next save would record that mix (the yard with the field's
    progress). The safe state names no room instead; loading again, once the room can be built, works. (A save whose
    room has been broken since is refused by SaveManager before any of it is applied: the yard runs on, as it was.)"""
    gsc = game.window.game_state_controller
    game.door("field")
    gsc.set_flag("saved_progress", True)
    assert game.manager.save_game("slot1", quiet=True)
    saved = (game.root / "saves" / "slot1.json").read_bytes()
    game.door("yard")
    gsc.set_flag("saved_progress", False)
    field = game.rooms["field"].read_bytes()
    if failure == "construction":
        _fail_create_sprite(game, monkeypatch)
    else:
        _break_field(game, "invalid_json")
        assert not game.manager.load_game("slot1")
        assert handle_pending_scene_load(game.controller) is False, "nothing asked for"
        assert game.ids() == ["crate", "hero", "yard_pinger"] and not gsc.get_flag("saved_progress")
        assert game.saved_room() == "yard.json"
        return

    assert game.manager.load_game("slot1")
    assert handle_pending_scene_load(game.controller) is True

    _safe_state_names_no_room(game)
    assert (game.root / "saves" / "slot1.json").read_bytes() == saved, "the save itself is untouched"
    monkeypatch.undo()
    game.rooms["field"].write_bytes(field)
    game.window.main_menu_overlay.close()
    assert game.manager.load_game("slot1")
    assert handle_pending_scene_load(game.controller) is True
    assert game.ids() == ["field_pinger", "hero", "rock1", "rock2", "rock3"] and gsc.get_flag("saved_progress")


@pytest.mark.parametrize("failure", ["construction", "refused"])
def test_a_new_game_whose_start_room_fails_is_never_mixed_with_the_room_left(game: Game, monkeypatch: pytest.MonkeyPatch,
                                                                            failure: str) -> None:
    """New Game (the main menu's own handler): the game state is new before its start room is built; the room the old
    game was in must not come back with it, nor run on with it when the start room is refused."""
    gsc = game.window.game_state_controller
    gsc.set_flag("old_game", True)
    monkeypatch.setattr(game.window, "world_controller", None)
    monkeypatch.setattr(game.window.engine_config, "start_scene", game.path("field"))
    if failure == "construction":
        _fail_create_sprite(game, monkeypatch)
    else:
        _break_field(game, "invalid_scene")

    game.window.main_menu_overlay._handle_start_game_impl()
    assert handle_pending_scene_load(game.controller) is True

    _safe_state_names_no_room(game)
    assert not gsc.get_flag("old_game"), "the new game's state, untouched by the old room"


def test_a_failed_rooms_state_block_is_undone(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """A room's top-level ``state`` replaces the flags and counters as it is built: a room that then fails leaves them
    as they were before the door."""
    gsc = game.window.game_state_controller
    gsc.set_flag("yard_flag", True)
    gsc.set_counter("coins", 7)
    before = gsc.export_state()
    _fields(game, state={"flags": {"from_field": True}, "counters": {"coins": 0}})
    _fail_create_sprite(game, monkeypatch)

    game.door("field")

    assert game.ids() == ["crate", "hero", "yard_pinger"]
    assert gsc.export_state() == before, (gsc.export_state(), before)


def _quest_view(quests: Any, quest_ids: list[str]) -> dict[str, tuple[str, Any]]:
    """Each quest's status and current stage, through the QuestManager's public API."""
    status = {view.id: view.state for view in quests.get_all_quests()}
    return {qid: (status.get(qid), (quests.get_current_stage(qid) or {}).get("id")) for qid in quest_ids}


def test_a_failed_rooms_state_block_puts_the_quests_back(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """A room's ``state`` block can carry ``quests`` (import_state hands them to the QuestManager): one quest the
    player has started, completed by the block; another, never started, started by it. The room fails: both are back as
    they were before the door, as the QuestManager itself reports them."""
    quests = game.window.game_state_controller.quests
    staged = [qid for qid, quest in quests._definitions.items() if len(quest.get("stages", [])) >= 2]
    status = {view.id: view.state for view in quests.get_all_quests()}
    untouched = next(qid for qid in staged if status.get(qid) == "inactive")
    started = next(qid for qid in staged if qid != untouched)
    if status.get(started) != "active":
        assert quests.request_progress(started, "start")
    before = _quest_view(quests, [started, untouched])
    assert before[started][0] == "active" and before[started][1] and before[untouched][0] != "active", before
    first = quests._definitions[untouched]["stages"][0]["id"]
    _fields(game, state={"quests": {
        started: {"status": "completed", "current_stage": None, "completed_stages": [
            s["id"] for s in quests._definitions[started]["stages"]]},
        untouched: {"status": "active", "current_stage": first, "completed_stages": []}}})
    during: dict[str, Any] = {}
    cls, calls = type(game.controller), {"n": 0}
    real = cls._create_sprite

    def faulty(self: Any, entity: dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] == 3:
            during.update(_quest_view(quests, [started, untouched]))  # (the block was applied by now)
            raise RuntimeError("injected: _create_sprite failed")
        return real(self, entity)

    monkeypatch.setattr(cls, "_create_sprite", faulty)

    game.door("field")

    assert during == {started: ("completed", None), untouched: ("active", first)}, during
    assert game.ids() == ["crate", "hero", "yard_pinger"]
    assert _quest_view(quests, [started, untouched]) == before


def _fake_music(monkeypatch: pytest.MonkeyPatch) -> None:
    """``arcade.Sound`` stand-in: every track plays (silently)."""
    from types import SimpleNamespace

    import engine.audio as audio_mod

    player = SimpleNamespace(volume=0.0, loop=False, pause=lambda: None)
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "Sound",
                        lambda path, streaming=False: SimpleNamespace(play=lambda volume=1.0, loop=False: player))
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "stop_sound", lambda _player: None)
    monkeypatch.setattr(audio_mod, "resolve_path", lambda p: p)


def test_the_room_left_gets_its_music_back_and_the_safe_state_is_silent(game: Game,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """The yard has no music of its own (the track from before plays on); the failed field had started its own."""
    _fake_music(monkeypatch)
    audio = game.window.audio
    audio.transition_music("music/yard_theme.ogg", fade_out_s=0.0, fade_in_s=0.0)
    _fields(game, settings={"music": "music/field_theme.ogg"})
    _fail_create_sprite(game, monkeypatch)
    game.door("field")
    assert game.ids() == ["crate", "hero", "yard_pinger"] and audio.music_path == "music/yard_theme.ogg"

    def always(self: Any, entity: dict[str, Any]) -> Any:
        raise RuntimeError("injected: every object fails")

    monkeypatch.setattr(type(game.controller), "_create_sprite", always)
    game.door("field")
    assert game.count() == 0 and audio.music_path is None, "the safe state plays no room's music"


def test_the_safe_state_keeps_none_of_the_failed_rooms_settings_or_backgrounds(game: Game,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    layer = {"path": PIC, "z": 0}
    _fields(game, settings={"world_width": 640, "shadows_enabled": False},
            background_layers=[{"id": "sky", **layer}], foreground_layers=[{"id": "canopy", **layer}])
    _fail_ui(game, monkeypatch)  # (the whole field built, then it fails)
    with pytest.raises(RoomEntryError):
        game.controller.load_scene(game.path("field"), strict=False)  # (not entered again: the safe state stays)
    controller = game.controller
    assert controller.scene_settings == {}
    assert controller._background_layers == [] and controller._foreground_layers == []


def _emit_then_fail(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    """The field's first object queues an event as it is made (a behaviour's on-spawn event), then its third fails."""
    cls, calls = type(game.controller), {"n": 0}
    real = cls._create_sprite

    def faulty(self: Any, entity: dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            game.window.event_bus.emit("field_built")
        if calls["n"] == 3:
            raise RuntimeError("injected: _create_sprite failed")
        return real(self, entity)

    monkeypatch.setattr(cls, "_create_sprite", faulty)


def _queued(game: Game) -> list[str]:
    return [str(e.type) for e in game.window._mesh_event_queue]


def test_events_the_failed_room_queued_are_dropped(game: Game, monkeypatch: pytest.MonkeyPatch) -> None:
    game.window._mesh_event_queue = []
    game.window.event_bus.emit("yard_tick")
    _emit_then_fail(game, monkeypatch)
    game.door("field")
    assert game.ids() == ["crate", "hero", "yard_pinger"]
    assert "field_built" not in _queued(game) and "yard_tick" in _queued(game), _queued(game)


def test_a_refused_room_keeps_the_running_rooms_queued_events(game: Game) -> None:
    """C-05a: a room asked for (New Game, Continue, a menu, a respawn) that is refused leaves the room that runs on
    its waiting events; they used to be dropped before the room was even read."""
    game.window._mesh_event_queue = []
    game.window.event_bus.emit("yard_tick")
    _break_field(game, "invalid_json")
    game.request("field")
    assert "yard_tick" in _queued(game), _queued(game)


@pytest.mark.parametrize("failure", ["missing", "invalid_json", "construction"])
def test_a_game_whose_start_room_cant_be_entered_stops_with_one_clear_line(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], failure: str) -> None:
    """main.py and a project's main.py (scene_flow.start_game), during the first load: there is no room before it to
    go back to, so the game stops (the installed product's contract, tests/test_wheel_bundles_engine_data.py): one
    line naming the room and why in the loader's own words, exit status 1, no traceback after it, no main menu, nothing built."""
    from types import SimpleNamespace

    from engine.game_runtime.scene_flow import start_game

    window = make_window()
    try:
        window.main_menu_overlay.close()
        monkeypatch.setattr(window, "world_controller", None)
        room = tmp_path / "start.json"
        if failure == "invalid_json":
            room.write_text("{", encoding="utf-8")
            expected = "isn't valid JSON"
        elif failure == "construction":
            room.write_text(json.dumps(YARD), encoding="utf-8")
            expected = "RuntimeError: injected: every object fails"

            def always(self: Any, entity: dict[str, Any]) -> Any:
                raise RuntimeError("injected: every object fails")

            monkeypatch.setattr(type(window.scene_controller), "_create_sprite", always)
        else:
            expected = f"Scene file not found: {room}"  # (as the loader names it)
        capsys.readouterr()

        with pytest.raises(SystemExit) as exited:
            start_game(window, SimpleNamespace(main_menu_scene=None, start_scene=str(room)))

        assert exited.value.code == 1
        said = capsys.readouterr().err
        ours = [line for line in said.splitlines() if line.startswith("[Mesh] The game couldn't start:")]
        assert len(ours) == 1 and "start.json" in ours[0] and expected in ours[0], said
        assert said.rstrip().splitlines()[-1] == ours[0], said  # (no exception escapes: nothing printed after it)
        # A refusal has no traceback at all; a build failure's cause keeps its traceback in the engine log, as in mesh play
        assert failure == "construction" or "Traceback" not in said, said
        assert not window.main_menu_overlay.visible and sum(1 for _ in window.scene_controller.all_sprites) == 0
    finally:
        close_window(window)


@pytest.mark.parametrize("failure", ["construction", "refused"])
def test_the_legacy_continue_whose_room_fails_is_never_mixed_with_the_room_left(game: Game, monkeypatch: pytest.MonkeyPatch,
                                                                               failure: str) -> None:
    """engine.savegame's older Continue applies its save's flags to this game, names its room, then asks for it: a
    save too, though its room is a real room path. Nothing of it is left for a later room either (refused, its room
    and position are never read by the build that would have consumed them)."""
    game.window.game_state_controller.set_flag("saved_progress", True)  # (as savegame.load applies its flags)
    game.window.session_state.older_save.scene_path = game.path("field")
    game.window.session_state.older_save.player_pos = (40.0, 40.0)
    if failure == "construction":
        _fail_create_sprite(game, monkeypatch)
    else:
        _break_field(game, "invalid_scene")

    game.request("field")

    assert game.count() == 0 and game.controller.current_scene_path is None
    assert game.window.session_state.older_save.scene_path is None
    assert game.window.session_state.older_save.player_pos is None
    assert not game.manager.save_game("slot2", quiet=True)
