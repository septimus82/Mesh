"""Step mode (``engine.runtime_play``: ``wait``, ``until``, ``hold``): in a real hidden Mesh Studio, 2D and HD-2D. The person gets
the game back at once, whichever way they take it, and it stays theirs; their own play-test is never held; the game stepped
with long stops between is the game played straight through; each ``until`` stops in the frame it names. GL-gated: set
MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator

import pytest

from engine import optional_arcade, runtime_play

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
KINDS = ("starter", "hd2d_rpg")
ARCHER = {"id": "archer", "name": "Archer", "sprite": "assets/placeholder.png", "layer": "entities", "behaviours": ["RangedAttackAI"],
          "behaviour_config": {"RangedAttackAI": {"attack_range": 400.0, "attack_cooldown": 0.5}}}


@pytest.fixture(scope="module")
def open_studio(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Callable[[str], Any]]:
    """A hidden Mesh Studio on a project of this kind, an archer by its player; kept until the other kind is asked for (two
    windows at once share no GL context)."""
    from hd2d_studio_demo import StudioDriver

    from engine.project_scaffold import create_project

    opened: dict[str, Any] = {}
    root = tmp_path_factory.mktemp("step")

    def open_(kind: str) -> Any:
        if kind not in opened:
            while opened:
                opened.popitem()[1].close()
            project = root / f"{kind}{len(list(root.iterdir()))}"
            create_project(project, "Step", kind)
            room = next(p for p in project.rglob("start.json") if p.parent.name == "scenes")
            doc = json.loads(room.read_text(encoding="utf-8"))
            player = next(e for e in doc["entities"] if "player" in e["id"])
            doc["entities"].append({**ARCHER, "x": player["x"] + 60, "y": player["y"] + 90})
            room.write_text(json.dumps(doc), encoding="utf-8")
            opened[kind] = StudioDriver(project)
            opened[kind].window.audio.set_muted(True)
            opened[kind].project = project
        return opened[kind]

    with pytest.MonkeyPatch.context() as env:
        env.setenv("MESH_RUNTIME_SETTINGS_PATH", str(root / "user_settings.json"))
        env.setenv("MESH_SAVE_DIR", str(root / "saves"))
        env.delenv("MESH_STUDIO_NO_AI_BRIDGE", raising=False)
        try:
            yield open_
        finally:
            for driver in opened.values():
                driver.close()


@pytest.fixture
def play(open_studio: Callable[[str], Any]) -> Iterator[Callable[..., Any]]:
    """``play(kind, by="ai")``: a new play-test, past its fade; stopped after the test."""
    used: list[Any] = []

    def play_(kind: str = "starter", by: str = "ai") -> Any:
        driver = open_studio(kind)
        if driver.studio.mode == "play":
            driver.studio.stop()
        driver.studio.ai.gameplay_control = True
        random.seed(7)
        driver.studio.play(by=by)
        used.append(driver)
        driver.advance(40)
        return driver

    yield play_
    for driver in used:
        if driver.studio.mode == "play":
            driver.studio.stop()


def _updates(driver: Any) -> int:
    return int(driver.window.perf_stats._frame_index)


def _act(driver: Any, **request: Any) -> dict[str, Any]:
    """An action, run to its end and read, as the MCP side does it."""
    started = driver.studio.ai.debug_act(request)
    assert started["ok"] is True, started
    for _ in range(700):
        status = driver.studio.ai.debug_act_status(started["action_id"])
        if status["status"] != "running":
            return dict(status)
        driver.advance()
    raise AssertionError("the action didn't end")


def _held(driver: Any) -> Any:
    """A play-test the AI holds still now: that no update comes is seen here."""
    done = _act(driver, action="wait", frames=5, hold=True)
    assert done["held"] is True and done["frames"] == 5
    before = _updates(driver)
    driver.advance(30)
    assert _updates(driver) == before
    return driver


def _pad(monkeypatch: pytest.MonkeyPatch) -> Any:
    pad = SimpleNamespace(leftx=0.0, lefty=0.0, button_a=False)
    monkeypatch.setattr(optional_arcade.arcade, "get_game_controllers", lambda: [pad], raising=False)
    return pad


def _take(driver: Any, way: str, pad: Any) -> None:
    """The person takes the game: by a key, a click in the game, or the pad."""
    if way == "key":
        driver.window.dispatch_event("on_key_press", optional_arcade.arcade.key.RIGHT, 0)
    elif way == "click":
        driver.window.dispatch_event("on_mouse_press", 30, 30, optional_arcade.arcade.MOUSE_BUTTON_LEFT, 0)
    elif way == "pad":
        pad.leftx = 1.0
    else:
        pad.button_a = True


def _let_go(driver: Any, pad: Any) -> None:
    pad.leftx, pad.button_a = 0.0, False
    driver.window.dispatch_event("on_key_release", optional_arcade.arcade.key.RIGHT, 0)


def _talk(driver: Any) -> None:
    assert driver.window.show_dialogue([{"speaker": "Guide", "text": "Hello."}, {"speaker": "Guide", "text": "Bye."}], owner="test")


# ------------------------------------------------------------------ the person is never locked out

@pytest.mark.parametrize("screen", ["the game", "a conversation", "the bag"])
@pytest.mark.parametrize("way", ["key", "click", "pad"])
def test_the_person_takes_the_game_and_it_is_theirs(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, way: str, screen: str) -> None:
    pad = _pad(monkeypatch)
    driver = play()
    if screen == "a conversation":
        _talk(driver)
    elif screen == "the bag":
        driver.window.toggle_inventory_overlay()
    _held(driver)
    before, at = _updates(driver), driver.game.player().center_x
    _take(driver, way, pad)
    driver.advance(3)
    assert _updates(driver) == before + 3
    if screen == "the game" and way != "click":
        assert driver.game.player().center_x > at  # (the key that took it already counts)
    _let_go(driver, pad)
    driver.advance(3)
    refused = driver.studio.ai.debug_act({"action": "wait", "frames": 5, "hold": True})
    assert refused["ok"] is False and refused["reason"] == "person_playing"
    before = _updates(driver)
    driver.advance(5)
    assert _updates(driver) == before + 5
    _act(driver, action="wait", frames=5)  # (without hold: as always)
    back = next(w for w in driver.studio.play_ui.walk_widgets() if getattr(w, "text", "") == "Let the AI go on")
    driver.click(back.rect.center_x, back.rect.center_y)
    assert not any(getattr(w, "text", "") == "Let the AI go on" for w in driver.studio.play_ui.walk_widgets())
    _held(driver)


@pytest.mark.parametrize("game", ["held", "in an action that would hold", "running"])
@pytest.mark.parametrize("way", ["key", "button"])
def test_the_press_that_takes_the_game_reaches_it_once(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, game: str, way: str) -> None:
    """Studio reads the gamepad in a frame and so does the game's own update: one press all the same."""
    pad = _pad(monkeypatch)
    driver, pressed = play(), []
    action = "interact" if way == "button" else "move_right"
    manager = driver.window.input_controller.manager
    real = driver.window.scene_controller.update
    monkeypatch.setattr(driver.window.scene_controller, "update", lambda dt: (pressed.append(manager.was_action_pressed(action)), real(dt))[1])
    if game == "held":
        _held(driver)
    elif game == "in an action that would hold":
        driver.studio.ai.debug_act({"action": "wait", "frames": 100, "hold": True})
    driver.advance(3)
    pressed.clear()
    _take(driver, way, pad)
    driver.advance(5)
    _let_go(driver, pad)
    driver.advance(5)
    assert pressed == [True] + [False] * 9 and driver.studio.ai.play.persons


def test_the_gamepad_of_the_play_test_before_doesnt_count(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """The person stops their own play-test with the stick still pushed, and lets go: the AI's next one is the AI's."""
    pad = _pad(monkeypatch)
    driver = play(by="person")
    pad.leftx = 1.0
    driver.advance(3)
    driver.studio.stop()
    pad.leftx = 0.0
    _held(play())


@pytest.mark.parametrize("way", ["key", "click", "pad", "button"])
def test_the_persons_key_ends_an_action_that_would_hold(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    pad = _pad(monkeypatch)
    driver = play()
    started = driver.studio.ai.debug_act({"action": "move", "direction": "up", "frames": 100, "hold": True})
    driver.advance(5)
    _take(driver, way, pad)
    before = _updates(driver)
    driver.advance(4)
    done = driver.studio.ai.debug_act_status(started["action_id"])
    assert (done["status"], done["reason"], done["held"]) == ("cancelled", "cancelled", False) and "person" in done["message"]
    down = driver.window.input_controller.manager.get_keys_down()
    assert down == ({optional_arcade.arcade.key.RIGHT} if way == "key" else set())  # (the AI's key let go, theirs kept)
    assert _updates(driver) == before + 4
    _let_go(driver, pad)


@pytest.mark.parametrize("way", ["esc", "menu button", "f4", "ai may play", "ai panel", "five minutes", "nobody reads", "studio closes",
                                 "the ai stops it", "a new play-test"])
def test_every_other_way_out(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    key = optional_arcade.arcade.key
    driver = play()
    studio, host = driver.studio, driver.studio.ai
    if way == "five minutes":
        monkeypatch.setattr(runtime_play, "HOLD_SECONDS", 0.5)
    if way == "nobody reads":
        monkeypatch.setattr(runtime_play, "UNREAD_SECONDS", 0.5)
        assert host.debug_act({"action": "wait", "frames": 5, "hold": True})["ok"] is True
        driver.advance(10)
        assert host.play.held_until is not None
    else:
        _act(driver, action="wait", frames=5, hold=True)
    before = _updates(driver)
    driver.advance()
    assert _updates(driver) == before

    def bar(text: str) -> None:
        widget = next(w for w in studio.play_ui.walk_widgets() if getattr(w, "text", "") == text)
        driver.click(widget.rect.center_x, widget.rect.center_y)

    if way in ("esc", "menu button"):
        driver.window.dispatch_event("on_key_press", key.ESCAPE, 0) if way == "esc" else bar("Menu (Esc)")
        driver.advance(2)
        assert driver.window.paused and host.play.held_until is None and _updates(driver) > before
        driver.window.dispatch_event("on_key_press", key.ESCAPE, 0)
        driver.advance(2)
        assert not driver.window.paused
    elif way in ("f4", "the ai stops it", "a new play-test"):
        host.playtest_control = True
        driver.window.dispatch_event("on_key_press", key.F4, 0) if way != "the ai stops it" else host.debug_stop_playtest()
        assert studio.mode == "edit" and host.play.held_until is None
        if way == "a new play-test":
            studio.play()
            driver.advance(3)
            assert host.play.held_until is None and host.play.persons
        host.playtest_control = False
        return
    elif way == "ai may play":
        bar("AI may play")
        assert host.gameplay_control is False
    elif way == "ai panel":
        studio.toggle_ai_gameplay_control()
    elif way == "studio closes":
        host.play.cancel("Mesh Studio is closing")  # (what StudioAIHost.stop does first)
    else:
        time.sleep(0.6)
    assert host.play.held_until is None or way in ("five minutes", "nobody reads")
    before = _updates(driver)
    driver.advance(3)
    assert _updates(driver) == before + 3 and host.play.held_until is None


@pytest.mark.parametrize("way", ["f4", "stop button", "let the ai go on"])
def test_a_game_the_person_took_isnt_stopped_by_the_ai(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    """Else it had the game back without them, by starting a new one."""
    driver = _held(play())
    studio, key = driver.studio, optional_arcade.arcade.key
    monkeypatch.setattr(studio.ai, "playtest_control", True)
    driver.window.dispatch_event("on_key_press", key.RIGHT, 0)
    driver.window.dispatch_event("on_key_release", key.RIGHT, 0)
    for _ in range(2):
        refused = studio.ai.debug_stop_playtest()
        assert refused["ok"] is False and refused["reason"] == "person_playing" and "Let the AI go on" in refused["message"]
        driver.advance(2)
    assert studio.mode == "play"
    if way == "f4":
        driver.window.dispatch_event("on_key_press", key.F4, 0)
    else:
        text = "Stop (F4)" if way == "stop button" else "Let the AI go on"
        button = next(w for w in studio.play_ui.walk_widgets() if getattr(w, "text", "") == text)
        driver.click(button.rect.center_x, button.rect.center_y)
    if way == "let the ai go on":
        assert studio.ai.debug_stop_playtest()["status"] == "stopped"
    assert studio.mode == "edit"


def test_the_ai_may_stop_a_play_test_the_person_started(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    driver = play(by="person")
    monkeypatch.setattr(driver.studio.ai, "playtest_control", True)
    assert driver.studio.ai.debug_stop_playtest()["status"] == "stopped" and driver.studio.mode == "edit"


@pytest.mark.parametrize("use", ["an action", "guard_key", "heavy_key"])
def test_ctrl_takes_the_game_when_the_game_uses_it(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, use: str) -> None:
    from engine.behaviours.auto_attack import AutoAttack

    key = optional_arcade.arcade.key
    driver = play()
    if use == "an action":
        monkeypatch.setitem(driver.window.input_controller.manager._actions, "attack", {key.LCTRL})
    else:
        player = driver.game.player()
        monkeypatch.setattr(player, "mesh_behaviours_runtime", [*player.mesh_behaviours_runtime, AutoAttack(player, driver.window, **{use: "LCTRL"})])
    _held(driver)
    before = _updates(driver)
    driver.window.dispatch_event("on_key_press", key.RCTRL, 0)
    driver.advance(2)
    assert _updates(driver) == before and not driver.studio.ai.play.persons
    driver.window.dispatch_event("on_key_press", key.LCTRL, 0)
    driver.advance(2)
    assert _updates(driver) == before + 2 and driver.studio.ai.play.persons
    for ctrl in (key.LCTRL, key.RCTRL):
        driver.window.dispatch_event("on_key_release", ctrl, 0)


def test_closing_the_session_ends_a_hold(play: Callable[..., Any]) -> None:
    driver = _held(play())
    host, before = driver.studio.ai, _updates(driver)
    host.stop()
    try:
        driver.advance(3)
        assert _updates(driver) == before + 3
    finally:
        host.start()


def test_leaving_the_window_changes_nothing(play: Callable[..., Any]) -> None:
    """Alt+Tab: Alt goes down, the window loses the keyboard. (Nobody took the game.)"""
    driver = _held(play())
    before, key = _updates(driver), optional_arcade.arcade.key
    for alone in (key.LALT, key.RALT, key.LCTRL, key.RCTRL, key.LWINDOWS, key.RWINDOWS, key.PRINT):
        driver.window.dispatch_event("on_key_press", alone, 0)
    driver.window.dispatch_event("on_deactivate")
    driver.window.dispatch_event("on_activate")
    driver.window.dispatch_event("on_mouse_motion", 300, 300, 5, 5)
    driver.advance(3)
    assert _updates(driver) == before and not driver.studio.ai.play.persons


def test_a_finished_game_is_never_held(play: Callable[..., Any]) -> None:
    """The action's last update ends the game: its screen has to answer."""
    driver = play()
    started = driver.studio.ai.debug_act({"action": "wait", "frames": 5, "hold": True})
    driver.advance(5)
    driver.window.game_over = True
    try:
        driver.advance(2)
        done = driver.studio.ai.debug_act_status(started["action_id"])
        assert done["status"] == "cancelled" and done["held"] is False and driver.studio.ai.play.held_until is None
    finally:
        driver.window.game_over = False


def test_only_reading_how_it_went_keeps_a_hold_and_once(play: Callable[..., Any]) -> None:
    driver = play()
    act, status = driver.studio.ai.debug_act, driver.studio.ai.debug_act_status
    before = _act(driver, action="wait", frames=1, hold=True)["action_id"]
    until = driver.studio.ai.play.held_until
    assert status(before)["status"] == "done" and driver.studio.ai.play.held_until == until
    act({"action": "wait", "frames": 1, "hold": True})
    driver.advance(3)
    until = driver.studio.ai.play.held_until
    assert status(before)["status"] == "done" and driver.studio.ai.play.held_until == until <= time.monotonic() + runtime_play.UNREAD_SECONDS


def test_a_cutscene_can_be_waited_for(play: Callable[..., Any]) -> None:
    driver = play()
    driver.window.input_controller.lock_player_input(owner="test")
    try:
        assert driver.studio.ai.debug_act({"action": "interact"})["reason"] == "input_locked"
        done = _act(driver, action="wait", frames=10, hold=True)
    finally:
        driver.window.input_controller.unlock_player_input(owner="test")
    assert (done["status"], done["frames"], done["held"]) == ("done", 10, True)


@pytest.mark.parametrize("request_", [{"action": "wait", "until": ["hitt"]}, {"action": "wait", "until": "hit"}, {"action": "interact", "until": ["hit"]},
                                      {"action": "wait", "hold": "yes"}, {"action": "wait", "frames": 601}, {"action": "wait", "frames": 0}])
def test_a_request_nobody_can_mean_is_refused(play: Callable[..., Any], request_: dict[str, Any]) -> None:
    refused = play().studio.ai.debug_act(request_)
    assert refused["ok"] is False and refused["reason"] == "invalid_action"


def test_a_paused_game_is_never_held(play: Callable[..., Any]) -> None:
    """The game pauses itself (a battle, a menu of its own): it stands still anyway, and its menu has to answer."""
    from engine.window_pause import set_paused

    driver = play()
    started = driver.studio.ai.debug_act({"action": "wait", "frames": 50, "hold": True})
    driver.advance(5)
    set_paused(driver.window, True, "test")
    driver.advance(2)
    done = driver.studio.ai.debug_act_status(started["action_id"])
    assert done["status"] == "cancelled" and done["held"] is False
    before = _updates(driver)
    driver.advance(3)
    assert _updates(driver) == before + 3
    assert driver.studio.ai.debug_act({"action": "wait", "frames": 5, "hold": True})["reason"] == "game_paused"
    set_paused(driver.window, False, "test")


def test_the_persons_own_play_test_is_never_held(play: Callable[..., Any]) -> None:
    driver = play(by="person")
    for action in ({"action": "wait"}, {"action": "move", "direction": "left", "frames": 5}, {"action": "interact"}):
        before = _updates(driver)
        refused = driver.studio.ai.debug_act({**action, "hold": True})
        assert refused["ok"] is False and refused["reason"] == "person_playing"
        driver.advance(5)
        assert _updates(driver) == before + 5 and driver.window.input_controller.manager.get_keys_down() == set()
    assert "held" not in _act(driver, action="wait", frames=5)
    driver.studio.let_ai_go_on()
    _held(driver)


def test_a_key_before_the_first_hold_makes_it_the_persons(play: Callable[..., Any]) -> None:
    driver = play()
    driver.window.dispatch_event("on_key_press", optional_arcade.arcade.key.RIGHT, 0)
    driver.advance(2)
    assert driver.studio.ai.debug_act({"action": "wait", "hold": True})["reason"] == "person_playing"
    driver.window.dispatch_event("on_key_release", optional_arcade.arcade.key.RIGHT, 0)


def test_the_person_reads_why_the_game_stands_still(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """And the music goes on: a fade between two songs doesn't stop half way."""
    from engine.studio_ui import C_RAISED

    drawn: list[str] = []
    heard: list[float] = []
    real = optional_arcade.arcade.Text
    driver = play()
    monkeypatch.setattr(optional_arcade.arcade, "Text", lambda text, *a, **kw: (drawn.append(text), real(text, *a, **kw))[1])
    driver.advance()
    assert not any("stands still" in text for text in drawn)
    _held(driver)
    monkeypatch.setattr(driver.window.audio, "update", heard.append)
    driver.advance(3)
    assert len(heard) == 3
    strips: list[Any] = []
    monkeypatch.setattr(optional_arcade.arcade, "draw_lrbt_rectangle_filled", lambda *a: strips.append(a))
    driver.advance()
    assert [a[3] < driver.window.height - 36 for a in strips if a[4] == C_RAISED] == [True]  # (behind it, and under the bar)
    assert any("The AI is thinking: the game stands still. Press any key" in text for text in drawn)
    driver.studio.ai.look_shown = 2
    drawn.clear()
    driver.advance(3)
    assert drawn and not any("An AI looked" in text for text in drawn)  # (both together would cover the HUD in a small window)
    driver.studio.ai.play.cancel("")
    drawn.clear()
    driver.advance(3)
    assert len([text for text in drawn if "An AI looked" in text]) == 2  # (said once the game runs on, its whole time)


# ------------------------------------------------------------------ the same game

def _journal(driver: Any, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The world after every update of the game, and the keys that came before it."""
    from engine.save_runtime.digest import compute_world_digest_from_scene

    window, rows, keys = driver.window, [], []
    real, real_event = type(window).on_update, window.dispatch_event

    def update(dt: float) -> None:
        pressed = list(keys)
        keys.clear()
        real(window, dt)
        environment = window.scene_controller
        state = window.game_state_controller.export_state()
        state.pop("playtime_seconds", None)
        places = sorted((str(s.mesh_id), s.center_x, s.center_y) for s in environment.all_sprites)
        rows.append((pressed, compute_world_digest_from_scene(environment, window.quest_manager, len(rows)),
                     json.dumps(state, sort_keys=True, default=str), places, window.event_bus.emitted - first, random.getstate()))

    def event(name: str, *args: Any) -> Any:
        if name in ("on_key_press", "on_key_release"):
            keys.append((name, *args))
        return real_event(name, *args)

    first = window.event_bus.emitted
    monkeypatch.setattr(window, "on_update", update)
    monkeypatch.setattr(window, "dispatch_event", event)
    return rows


@pytest.mark.parametrize("kind", KINDS)
def test_a_stepped_game_is_the_same_game(play: Callable[..., Any], kind: str) -> None:
    """An AI walks and waits, with long stops and looks between; then the same keys are pressed, before the same updates, straight
    through: the world after every single update is the same, the archer's shots too."""
    driver, shots = play(kind), []
    off = driver.window.event_bus.subscribe("projectile_fired", lambda *_a, **_k: shots.append(1))
    with pytest.MonkeyPatch.context() as patch:
        stepped = _journal(driver, patch)
        for request in ({"action": "move", "direction": "right", "frames": 20}, {"action": "wait", "frames": 30},
                        {"action": "move", "direction": "up", "frames": 15}, {"action": "attack"},
                        {"action": "move", "direction": "left", "frames": 25}, {"action": "interact"}, {"action": "wait", "frames": 40}):
            _act(driver, hold=True, **request)
            for _ in range(20):
                driver.window.dispatch_event("on_update", 0.25)  # (slow frames while it's held)
            driver.studio.ai.debug_look(True)
    off()
    fired, shots[:] = len(shots), []
    driver = play(kind)
    off = driver.window.event_bus.subscribe("projectile_fired", lambda *_a, **_k: shots.append(1))
    with pytest.MonkeyPatch.context() as patch:
        straight = _journal(driver, patch)
        for keys, *_ in list(stepped):
            for name, *args in keys:
                driver.window.dispatch_event(name, *args)
            driver.window.on_update(1 / 60)
    off()
    assert len(stepped) == len(straight) == 20 + 4 + 30 + 15 + 4 + 2 + 4 + 25 + 4 + 2 + 4 + 40
    for frame, (one, other) in enumerate(zip(stepped, straight)):
        assert one == other, frame
    assert fired == len(shots) >= 3 and len({str(row[3]) for row in stepped}) > 30


def test_a_held_actions_frames_are_a_sixtieth_and_others_as_long_as_they_took(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    driver, steps = play(), []
    real = driver.window.scene_controller.update
    monkeypatch.setattr(driver.window.scene_controller, "update", lambda dt: (steps.append(dt), real(dt))[1])
    for hold in (True, False):
        driver.studio.ai.debug_act({"action": "wait", "frames": 3, "hold": hold})
        for _ in range(5):
            driver.window.dispatch_event("on_update", 0.04)
    assert steps == [1 / 60] * 3 + [0.04] * 5


# ------------------------------------------------------------------ until

def _in_update(driver: Any, monkeypatch: pytest.MonkeyPatch, number: int, happens: Callable[[], Any]) -> None:
    """``happens`` inside the game's ``number``-th update from now."""
    real, count = driver.window.scene_controller.update, [0]

    def update(dt: float) -> Any:
        count[0] += 1
        if count[0] == number:
            happens()
        return real(dt)

    monkeypatch.setattr(driver.window.scene_controller, "update", update)


@pytest.mark.parametrize("what", ["hit", "talk"])
@pytest.mark.parametrize("request_", [{"action": "wait", "frames": 60}, {"action": "move", "direction": "up", "frames": 60}])
def test_it_stops_in_the_frame_it_happens(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, what: str, request_: dict[str, Any]) -> None:
    from engine.behaviours.health import Health

    driver = play()
    player = driver.game.player()
    health = next((b for b in player.mesh_behaviours_runtime if isinstance(b, Health)), None) or Health(player, driver.window, max_hp=50)

    def hit() -> None:  # (the game's log keeps 50 events)
        health.apply_damage(3)
        for _ in range(60):
            driver.window.event_bus.emit("noise")

    _in_update(driver, monkeypatch, 17, hit if what == "hit" else (lambda: _talk(driver)))
    listening = len(driver.window.event_bus.listeners("damage_applied"))
    done = _act(driver, **request_, until=["room", "hit", "talk"], hold=True)
    assert (done["status"], done["stopped_by"], done["frames"], done["held"]) == ("done", what, 17, True), done
    assert driver.window.input_controller.manager.get_keys_down() == set()
    assert len(driver.window.event_bus.listeners("damage_applied")) == listening
    if what == "hit":
        assert done["event"]["type"] == "damage_applied" and done["event"]["payload"]["amount"] > 0
    else:
        assert done["dialogue"]["open"] is True
        again = _act(driver, action="wait", frames=10, until=["talk"])  # (it was open already: none opened)
        assert again["stopped_by"] == "time" and again["frames"] == 10


@pytest.mark.parametrize("late", ["", "the old room fades", "the new room fades in"])
def test_another_room_is_there_when_its_fade_is_over(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch, late: str) -> None:
    """Also when the door was gone through in the action before (``late``): the wait ends with the new room in sight."""
    driver = play("hd2d_rpg")
    for name, value in (("scene_fade_enabled", True), ("scene_fade_out_s", 0.3), ("scene_fade_in_s", 0.3)):
        monkeypatch.setattr(driver.window.engine_config, name, value)
    first = driver.window.scene_controller.current_scene_path
    door = next(s for s in driver.window.scene_controller.all_sprites if "door" in str(s.mesh_id))
    player = driver.game.player()
    player.center_x, player.center_y = door.center_x, door.center_y
    player.mesh_entity_data["elevation"] = door.mesh_entity_data.get("elevation", 0.0)
    for _ in range(100):
        there = driver.window.scene_controller.current_scene_path != first
        if not late or (runtime_play.room_is_changing(driver.window) and there == ("new" in late)):
            break
        _act(driver, action="wait", frames=1, hold=True)
    assert not late or runtime_play.room_is_changing(driver.window)
    done = _act(driver, action="wait", frames=600, until=["room"], hold=True)
    assert done["stopped_by"] == "room" and done["after"]["scene"] != first and (5 if "new" in late else 20) < done["frames"] < 60, done
    assert not runtime_play.room_is_changing(driver.window)


# ------------------------------------------------------------------ the whole way

def _ask(driver: Any, **arguments: Any) -> dict[str, Any]:
    """``debug_play_action`` on another thread, as the server calls it, while Studio keeps running."""
    from engine.mcp_server import tools

    box: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: box.update(tools.debug_play_action(root=str(driver.project), **arguments)))
    thread.start()
    for _ in range(2000):
        if not thread.is_alive():
            return box
        driver.advance()
    raise AssertionError("debug_play_action didn't come back")


def test_from_the_tool_through_the_live_session(play: Callable[..., Any]) -> None:
    driver = play()
    answer = _ask(driver, action="wait", frames=20, until=["talk"], hold=True)
    assert answer["ok"] is True and answer["action"]["action"] == {"action": "wait", "frames": 20, "until": ["talk"], "hold": True}
    assert (answer["action"]["stopped_by"], answer["action"]["held"], answer["action"]["frames"]) == ("time", True, 20)
    before = _updates(driver)
    driver.advance(20)
    assert _updates(driver) == before and answer["snapshot"]["status"] == "playing"
    assert driver.studio.ai.play.held_until - time.monotonic() > runtime_play.UNREAD_SECONDS  # (the answer was read: five minutes)
    plain = _ask(driver, action="move", direction="left", frames=5)
    assert plain["action"]["action"] == {"action": "move", "direction": "left", "frames": 5}
    assert set(plain["action"]) == {"ok", "mode", "request_state", "action_id", "status", "action", "frames", "before", "after", "dialogue"}
    assert set(plain) == {"ok", "mode", "action", "snapshot"} and driver.studio.ai.play.held_until is None


def test_an_action_with_look_answers_with_the_moment_it_holds(play: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Twice in a row (the second has to wait for its picture), and with pictures turned off: the words, and why."""
    driver = play()
    frames = []
    for _ in range(2):
        answer = _ask(driver, action="wait", frames=5, hold=True, look=True)
        assert set(answer) == {"ok", "mode", "action", "look", "picture"} and answer["action"]["held"] is True, answer
        assert answer["look"]["ok"] is True and answer["look"]["on_screen"] and "no_picture" not in answer["look"]
        assert len(answer["picture"]["data"]) > 1000
        frames.append(_updates(driver))
    assert frames[1] == frames[0] + 5
    monkeypatch.setattr(type(driver.studio.ai), "pictures_allowed", lambda _self: False)
    answer = _ask(driver, action="move", direction="left", frames=5, hold=True, look=True)
    assert "picture" not in answer and answer["look"]["ok"] is True and answer["look"]["on_screen"]
    assert answer["look"]["no_picture"] == driver.studio.ai.may_look()["message"]
    monkeypatch.undo()
    driver.studio.ai._look_again = time.monotonic() + 30  # (after look_at_room in a large room: nobody waits that long)
    asked = time.monotonic()
    answer = _ask(driver, action="move", direction="left", frames=5, hold=True, look=True)
    assert time.monotonic() - asked < 10 and answer["action"]["frames"] == 9  # (its five, and four to settle)
    assert "picture" not in answer and answer["look"]["on_screen"] and "Look again in" in answer["look"]["no_picture"]
    driver.studio.ai._look_again = 0.0
    assert _ask(driver, action="jump", look=True)["reason"] == "invalid_action"  # (refused: nothing to see)
