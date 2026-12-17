"""S4-D4 (S12 item 7): a New Game from the main menu changes room through the queued room change (or a fade, when the
project fades between rooms). The room load emptied the event queue, the new game's own events with the old room's,
so its quests' ``quest_stage_started`` notifications never reached the game (Studio's Play, loading directly, kept
them). The events the session reset queues reach the new room; the old room's don't.

The fade path doesn't empty the queue at the load: the old room runs on through the fade-out and the frames consume
the events then (the new game's included: they reach the game, in the old room). Its behaviours get the new game's
events, and the new game the old room's (S12-D2, recorded, not changed here).

A real hidden GameWindow; GL-gated (MESH_GL_SMOKE=1, the gpu lane). Frames are ``window.on_update``: pyglet queues a
hidden window's ``dispatch_event`` outside its own loop."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration,  # (real hidden windows: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

START = "packs/core_regions/scenes/start.json"


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    win = GameWindow(width=800, height=600, title=config.title, vsync=False, config=config)
    try:
        win.audio.set_muted(True)
        win.scene_controller.load_scene(START)
        yield win
    finally:
        dispose_game_window(win)
        clear_launched_project_root()


def _new_game(window: Any, monkeypatch: pytest.MonkeyPatch, *, fade: bool) -> list[tuple[str, str]]:
    """New Game from the main menu, with an event the reset queues (as a quest that auto-starts: its stage started)
    and one the old room queued before and after. The events delivered, with the room each was delivered in."""
    from engine.events import MeshEvent
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    window.engine_config.scene_fade_enabled = fade
    controller = window.game_state_controller
    replace = controller.replace_state

    def replace_state(data: dict[str, Any]) -> None:
        replace(data)
        window.emit_event(MeshEvent(type="s12_new_game_event", payload={}))

    monkeypatch.setattr(controller, "replace_state", replace_state)
    delivered: list[tuple[str, str]] = []
    deliver = window.scene_controller._deliver_events_to_behaviours

    def record(events: list[Any]) -> None:
        delivered.extend((event.type, str(window.scene_controller.current_scene_path)) for event in events)
        deliver(events)

    monkeypatch.setattr(window.scene_controller, "_deliver_events_to_behaviours", record)
    window.emit_event(MeshEvent(type="s12_old_room_event", payload={}))  # (the room being left's, not yet consumed)
    window.scene_controller.current_scene_path = "the old room"  # (to tell where each event was delivered)
    menu = MainMenuOverlay(window)
    menu.visible, menu.state = True, "main"
    menu._handle_start_game_impl()
    window.emit_event(MeshEvent(type="s12_old_room_event", payload={}))  # (the old room, after the reset)
    for _ in range(90):  # (1.5 s: a fade's out and in)
        window.on_update(1 / 60)
    assert window.scene_controller.current_scene_path.replace("\\", "/").endswith(START)
    return delivered


def test_a_menu_new_games_own_events_reach_its_room_and_the_old_rooms_dont(
        window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    delivered = _new_game(window, monkeypatch, fade=False)
    assert "s12_old_room_event" not in [t for t, _ in delivered], delivered
    assert [d for d in delivered if d[0] == "s12_new_game_event"] == [
        ("s12_new_game_event", window.scene_controller.current_scene_path)], delivered


def test_a_menu_new_game_through_a_fade_still_gets_its_own_events(
        window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    delivered = _new_game(window, monkeypatch, fade=True)
    assert [t for t, _ in delivered].count("s12_new_game_event") == 1, delivered


def test_a_menu_new_game_fade_never_mixes_the_two_games_events(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """S12-D2 (TD3-T2a-3): through the fade-out the old room's events don't reach the new game and the new game's don't reach
    the old room: the queue is held until the room loads (the room load keeps the session reset's events, drops the old
    room's). At base the delivered list had both ``s12_new_game_event`` and ``s12_old_room_event`` in "the old room"."""
    delivered = _new_game(window, monkeypatch, fade=True)
    assert [d for d in delivered if d[1] == "the old room"] == [], delivered  # (nothing delivered in the room being left)
    assert "s12_old_room_event" not in [t for t, _ in delivered], delivered
    assert [d for d in delivered if d[0] == "s12_new_game_event"] == [
        ("s12_new_game_event", window.scene_controller.current_scene_path)], delivered


def test_a_door_fade_still_delivers_the_old_rooms_events_while_it_fades_out(
        window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A door is the same game: nothing is held through its fade-out (S12-D2 is a New Game's)."""
    from engine.events import MeshEvent
    from engine.scene_runtime.transitions import menu_fade_running, queue_scene_change

    window.engine_config.scene_fade_enabled = True
    delivered: list[tuple[str, str]] = []
    deliver = window.scene_controller._deliver_events_to_behaviours

    def record(events: list[Any]) -> None:
        delivered.extend((event.type, str(window.scene_controller.current_scene_path)) for event in events)
        deliver(events)

    monkeypatch.setattr(window.scene_controller, "_deliver_events_to_behaviours", record)
    window.scene_controller.current_scene_path = "the old room"
    queue_scene_change(window.scene_controller, START)
    assert window.transition_fade_overlay.is_fading_out and not menu_fade_running(window.scene_controller)
    window.emit_event(MeshEvent(type="s12_door_event", payload={}))
    window.on_update(1 / 60)
    assert ("s12_door_event", "the old room") in delivered, delivered


def test_a_respawn_through_a_fade_still_delivers_the_defeat_events(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """#934 review P1-1: the S12-D2 hold is a New Game's. A defeat's respawn is the same game: ``player_defeated`` and an
    event the old room emits during the fade-out reach the game state and the behaviours, as before. (With the hold keyed
    on every non-door fade, neither was ever delivered.)"""
    from engine.events import MeshEvent
    from engine.game_runtime.defeat import player_defeated

    window.engine_config.scene_fade_enabled = True
    window.engine_config.defeat_mode = "respawn"
    handled: list[str] = []
    behaviours: list[str] = []
    in_fade_out: list[str] = []  # (the events delivered while the fade-out runs, i.e. before the room loads)
    handle = window.game_state_controller.handle_event
    deliver = window.scene_controller._deliver_events_to_behaviours

    def record(events: list[Any]) -> None:
        behaviours.extend(e.type for e in events)
        if window.transition_fade_overlay.is_fading_out:
            in_fade_out.extend(e.type for e in events)
        deliver(events)

    monkeypatch.setattr(window.game_state_controller, "handle_event", lambda e: (handled.append(e.type), handle(e))[1])
    monkeypatch.setattr(window.scene_controller, "_deliver_events_to_behaviours", record)
    assert player_defeated(window) is True
    window.emit_event(MeshEvent(type="s12_died_in_the_fade", payload={}))
    for _ in range(90):
        window.on_update(1 / 60)
    for seen in (handled, behaviours):
        assert "player_defeated" in seen and "s12_died_in_the_fade" in seen, seen
    # (delivered in the old room during the fade-out, as at base: not held until the respawn room loads)
    assert "player_defeated" in in_fade_out and "s12_died_in_the_fade" in in_fade_out, in_fade_out


def test_a_new_game_fade_whose_room_is_refused_gives_the_old_room_its_events_back(
        window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """#934 review P2-1: the held events are the room that runs on's when the load is refused (as the queued path does)."""
    from engine.events import MeshEvent
    from engine.scene_runtime import transitions
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    window.engine_config.scene_fade_enabled = True
    seen: list[str] = []
    deliver = window.scene_controller._deliver_events_to_behaviours
    monkeypatch.setattr(window.scene_controller, "_deliver_events_to_behaviours",
                        lambda events: (seen.extend(e.type for e in events), deliver(events))[1])
    monkeypatch.setattr(transitions, "perform_scene_change", lambda *_a, **_k: False)  # (the load is refused)
    menu = MainMenuOverlay(window)
    menu.visible, menu.state = True, "main"
    menu._handle_start_game_impl()
    window.emit_event(MeshEvent(type="s12_old_room_event_kept", payload={}))
    for _ in range(90):
        window.on_update(1 / 60)
    assert "s12_old_room_event_kept" in seen, seen
