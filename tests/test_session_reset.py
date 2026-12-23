"""One session-reset seam (TD0 C-06, C-07 / #790): ``game_state_controller.reset_session(window)``.

New Game (both main menus), a project switch and Studio's Play and Stop start a new game session. Before it, each
reset the game state only (``replace_state({})``), and the window kept the last session's shown-once hints and
toasts, a running cutscene, a scene fade (which blocks input until it ends) and keys held down. A New Game whose state
couldn't be cleared went on with the old game (MAIN-001). Studio's Play and Stop are in
test_session_reset_studio_real_window.py.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.game_state_controller as gsc
import engine.optional_arcade as optional_arcade
from engine.cutscene_controller import CutsceneController
from engine.game_state_controller import GameStateController
from engine.input import InputManager
from engine.session_state import SessionState
from engine.ui_overlays import hud
from engine.ui_overlays.transition_fade import TransitionFadeOverlay
from tests._typing import as_any

pytestmark = pytest.mark.fast

BOSS = {"id": "slime_king", "name": "Slime King", "tags": ["boss"]}
START = "scenes/start.json"


class _Window(SimpleNamespace):
    """The parts of a game window a session touches."""

    @property
    def game_state(self) -> Any:  # (as GameWindow's: what the quest manager reads)
        return self.game_state_controller.state

    def get_flag(self, name: str, default: bool = False) -> bool:
        return self.game_state_controller.get_flag(name, default)

    def set_flag(self, name: str, value: bool = True) -> None:
        self.game_state_controller.set_flag(name, value)

    def request_scene_change(self, scene_path: str) -> None:
        self.scene_changes.append(str(scene_path))


def _window() -> Any:
    toasts: list[str] = []
    window = _Window(toasts=toasts, scene_changes=[], width=800, height=600, paused=False, engine_config=SimpleNamespace(
        start_scene=START, auto_open_quest_log=True), world_controller=None,
        player_hud=SimpleNamespace(enqueue_toast=lambda message, seconds=4.0: toasts.append(str(message))))
    window.game_state_controller = GameStateController(as_any(window))
    window.cutscene_controller = CutsceneController(window)
    window.cutscene_controller.register_cutscenes([{"id": "intro", "steps": [{"type": "wait", "seconds": 5.0}]}])
    window.transition_fade_overlay = TransitionFadeOverlay(window)
    window.input = InputManager()
    return window


def _menu(window: Any) -> Any:
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    menu = MainMenuOverlay(as_any(window))
    menu.visible, menu.state = True, "main"
    return menu


def _title_screen(menu: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the menu draws (its draw(): the title screen's card menu, rows and footer), over the HUD and its toasts
    with an opaque backdrop, so the player sees only this."""
    import engine.ui_overlays.main_menu_overlay as overlay

    cards: list[dict[str, Any]] = []
    monkeypatch.setattr(overlay, "_draw_rectangle_filled", lambda **_k: None)
    monkeypatch.setattr(menu, "_draw_card_menu", lambda **kwargs: cards.append(kwargs))
    menu.draw()
    assert menu.state == "main" and len(cards) == 1
    return [*(label for label, _ in cards[0]["rows"]), cards[0]["footer"]]


REFUSED = "Couldn't start a new game"


def _demo_hint(window: Any) -> bool:
    window.set_flag("demo.objective_started", True)
    return hud.maybe_enqueue_demo_interior_hint(window, dt=10.0, seconds=1.0)


# ------------------------------------------------------------- what a new session no longer inherits (C-06, C-07)
def test_a_running_cutscene_stops() -> None:
    window = _window()
    assert window.cutscene_controller.play_cutscene("intro") and window.cutscene_controller.is_running
    gsc.reset_session(window)
    assert not window.cutscene_controller.is_running


def test_a_fade_left_running_no_longer_blocks_input_or_loads_its_room() -> None:
    """#790: a fade-out (0.4 s out, 0.4 s in) cut off by Stop blocked input for 25-41 frames of the next play-test."""
    window = _window()
    loads: list[str] = []
    overlay = window.transition_fade_overlay
    overlay.start_fade_out(0.4, on_complete=lambda: loads.append("door room"))
    overlay.update(0.2)
    assert overlay.blocks_input
    gsc.reset_session(window)
    assert not overlay.blocks_input and overlay.alpha == 0.0  # (frame 1 of the next session takes input)
    overlay.update(1.0)
    assert loads == [] and not overlay.blocks_input


def _leaves(part: Any) -> list[tuple[Any, str]]:
    """Every value of a ``SessionState``, its parts' included: found by itself, so a field added later is checked too."""
    out: list[tuple[Any, str]] = []
    for field in dataclasses.fields(part):
        value = getattr(part, field.name)
        out += _leaves(value) if dataclasses.is_dataclass(value) else [(part, field.name)]
    return out


def test_every_session_attribute_is_reset() -> None:
    window = _window()
    window.session_state = SessionState()
    leaves = _leaves(window.session_state)
    for part, name in leaves:
        setattr(part, name, "from the last session")
    gsc.reset_session(window)
    assert [(type(part).__name__, name) for part, name in _leaves(window.session_state)
            if getattr(part, name) == "from the last session"] == []
    assert leaves and window.session_state == SessionState()  # (each back to its starting value)


def test_the_old_rooms_events_dont_reach_the_new_game_but_its_quests_start_events_do() -> None:
    from engine.quests import QuestManager

    window = _window()
    window._mesh_event_queue = [("old_room_event", {})]
    window.emit_signal = lambda event_type, **payload: window._mesh_event_queue.append((event_type, payload))
    quests = QuestManager(window)
    quest = quests._normalize_quest({"id": "q", "title": "Q", "auto_start": True, "stages": [{"id": "s", "title": "S"}]})
    assert quest is not None
    quests._definitions = {"q": quest}
    quests._rebuild_stage_lookup()
    window.game_state_controller.quests = quests
    gsc.reset_session(window)
    assert [event_type for event_type, _ in window._mesh_event_queue] == ["quest_stage_started"]


def test_keys_held_at_the_end_are_not_held_in_the_next_session() -> None:
    window = _window()
    space = optional_arcade.arcade.key.SPACE
    window.input.press(space)
    assert window.input.is_key_down(space)
    gsc.reset_session(window)
    assert not window.input.is_key_down(space)


def _new_game(window: Any, path: str) -> None:
    if path == "main menu":
        _menu(window)._handle_start_game_impl()
    else:
        from engine.behaviours.main_menu import MainMenuBehaviour

        MainMenuBehaviour(SimpleNamespace(), as_any(window))._start_new_game_impl()
    assert window.scene_changes == [START]


@pytest.mark.parametrize("path", ["main menu", "menu behaviour"])
@pytest.mark.parametrize("seen", ["boss toast", "auto-opened quest log", "demo interior hint"])
def test_a_shown_once_hint_or_toast_shows_again_in_a_new_game(monkeypatch: pytest.MonkeyPatch, seen: str,
                                                              path: str) -> None:
    window = _window()
    opened: list[str] = []
    monkeypatch.setattr("engine.actions.dispatch_action", lambda _w, action: opened.append(action) or True)
    quests = SimpleNamespace(list_active_quests=lambda: [{"id": "q", "status": "active"}])

    def show() -> bool:
        if seen == "boss toast":
            return hud.maybe_enqueue_boss_spawn_toast(window, BOSS, START)
        if seen == "auto-opened quest log":
            window.set_flag = None  # (no flag setter: the window keeps it itself, its fallback store)
            return hud.maybe_auto_open_quest_log(window, quest_manager=quests)
        return _demo_hint(window)

    assert show() is True and show() is False  # (once per session)
    _new_game(window, path)
    assert show() is True


# ------------------------------------------------------------- New Game never goes on with the old game (MAIN-001)
def test_new_game_is_refused_with_a_message_when_the_old_state_cant_be_cleared(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import diagnostics

    window = _window()
    window.set_flag("old_game_flag", True)

    def broken(_data: dict[str, Any]) -> None:
        raise OSError("quests unreadable")

    monkeypatch.setattr(window.game_state_controller, "replace_state", broken)
    reported: list[str] = []
    monkeypatch.setattr(diagnostics, "error", lambda code, message, source, **_k: reported.append(code))
    menu = _menu(window)
    menu._handle_start_game_impl()
    assert window.scene_changes == [] and menu.visible  # (no "new" game with the old flags)
    assert window.get_flag("old_game_flag") is True
    assert reported == ["main_menu.new_game_refused"]
    shown = _title_screen(menu, monkeypatch)
    assert any(REFUSED in line for line in shown), shown
    assert any(REFUSED in line for line in menu.get_lines())  # (and in its text form)


def test_a_replace_that_fails_part_way_leaves_the_game_it_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """The quests can't be re-synced: the clean state was already swapped in. The game found stays, refused."""
    from engine import diagnostics

    window = _window()
    window.set_flag("old_game_flag", True)
    window._mesh_event_queue = ["the old room's event"]

    def broken() -> None:
        raise OSError("quest definitions unreadable")

    window.game_state_controller.quests = SimpleNamespace(reload_from_state=broken)
    monkeypatch.setattr(diagnostics, "error", lambda *_a, **_k: None)
    menu = _menu(window)
    menu._handle_start_game_impl()
    assert window.scene_changes == [] and window.get_flag("old_game_flag") is True
    assert window._mesh_event_queue == ["the old room's event"]
    assert any(REFUSED in line for line in _title_screen(menu, monkeypatch))


def test_the_behaviour_main_menu_refuses_too(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import diagnostics
    from engine.behaviours.main_menu import MainMenuBehaviour

    window = _window()
    monkeypatch.setattr(window.game_state_controller, "replace_state", lambda _d: (_ for _ in ()).throw(OSError("x")))
    reported: list[str] = []
    monkeypatch.setattr(diagnostics, "error", lambda code, message, source, **_k: reported.append(code))
    behaviour = MainMenuBehaviour(SimpleNamespace(), as_any(window))
    behaviour._start_new_game_impl()
    assert window.scene_changes == [] and reported == ["main_menu.new_game_refused"]
    from engine.behaviours.main_menu import MainMenuUI

    drawn: list[str] = []
    monkeypatch.setattr(optional_arcade.arcade, "draw_text", lambda text, *_a, **_k: drawn.append(str(text)))
    MainMenuUI(as_any(window), behaviour).draw()
    assert "New Game" in drawn and any(REFUSED in text for text in drawn), drawn


# ------------------------------------------------------------- every session start calls the seam, once
@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    seen: list[Any] = []
    real = gsc.reset_session
    monkeypatch.setattr(gsc, "reset_session", lambda window: (seen.append(window), real(window)))
    return seen


def test_each_new_game_path_resets_the_session_once(calls: list[Any]) -> None:
    from engine.behaviours.main_menu import MainMenuBehaviour

    window = _window()
    _menu(window)._handle_start_game_impl()
    assert calls == [window]
    MainMenuBehaviour(SimpleNamespace(), as_any(window))._start_new_game_impl()
    assert calls == [window, window]


@pytest.mark.parametrize("cleared", [True, False])
def test_a_project_switch_resets_the_session_once(calls: list[Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  cleared: bool) -> None:
    """Through the menu's switch, not again in GameWindow.on_project_switched (S2). A last game that can't be cleared
    never reaches the new project's start room (MAIN-001)."""
    from engine.paths import reset_path_caches
    from engine.project_scaffold import create_project

    a, b = create_project(tmp_path / "a", "A", template_id="blank"), tmp_path / "b"
    create_project(b, "B", template_id="blank")
    monkeypatch.chdir(tmp_path / "a")
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path / "a"))
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    del a
    window = _window()
    switched: list[str] = []
    window.on_project_switched = lambda: switched.append("switched")
    window.editor_controller = SimpleNamespace(active=False)
    if not cleared:
        monkeypatch.setattr(window.game_state_controller, "replace_state",
                            lambda _d: (_ for _ in ()).throw(OSError("x")))
    menu = _menu(window)
    menu.state = "project_browser"  # (where a project is chosen)
    try:
        menu._apply_project_root(str(b))
    finally:
        monkeypatch.undo()
        reset_path_caches()
    assert calls == [window] and switched == ["switched"]
    assert bool(window.scene_changes) is cleared, window.scene_changes
    if not cleared:
        assert any(REFUSED in line for line in _title_screen(menu, monkeypatch))


class _Hud:
    """The HUD's toast queue: ``enqueue_toast`` and ``clear_toasts`` (``engine.ui_overlays.hud.PlayerHUD``)."""

    def __init__(self) -> None:
        self.toasts: list[str] = []

    def enqueue_toast(self, message: str, seconds: float = 4.0) -> None:
        self.toasts.append(str(message))

    def clear_toasts(self) -> None:
        self.toasts.clear()


def test_the_last_games_toasts_are_not_shown_in_the_new_game() -> None:
    """S4-D3 (S12): the HUD's toast queue was left across New Game."""
    window = _window()
    window.player_hud = hud = _Hud()
    hud.enqueue_toast("Picked up the old key")
    _menu(window)._handle_start_game_impl()
    assert window.scene_changes == [START] and hud.toasts == []
    hud.enqueue_toast("Room not entered: start.json")  # (said after the reset, about the new game: kept)
    assert hud.toasts == ["Room not entered: start.json"]


def test_a_refused_new_game_keeps_the_toasts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The game found goes on (MAIN-001): its toasts, and one saying why the New Game was refused, stay."""
    from engine import diagnostics

    window = _window()
    window.player_hud = hud = _Hud()
    hud.enqueue_toast("Picked up the old key")

    def broken(_data: dict[str, Any]) -> None:
        raise OSError("quests unreadable")

    monkeypatch.setattr(window.game_state_controller, "replace_state", broken)
    monkeypatch.setattr(diagnostics, "error", lambda *_a, **_k: None)
    _menu(window)._handle_start_game_impl()
    assert window.scene_changes == [] and hud.toasts == ["Picked up the old key"]
