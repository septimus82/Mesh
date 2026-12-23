"""#721: a main-menu project switch resets the game state (#716), but
the new project's start room only loads once the editor closes (the editor holds scene loads). A quicksave taken
meanwhile recorded the previous project's room objects in the new project's save. And if the editor had unsaved
changes and the creator picked Cancel, the start-room request was dropped and the previous room kept playing.

Now, until a room of the switched-to project loads, saving and loading are refused with a toast (the switch says so
too). The previous room's collected objects stay out of the fresh game's room memory (the reset began a new session,
which room memory already respects; pinned here).

Since #917 T1c-2 (owner D-8) the switch is refused while the legacy editor is open, so the editor-open scenarios (the
start room waiting for the editor to close; the cancelled start room) can't happen: they are pinned as refusals, and the
save guard is pinned on the switch that remains (editor closed, no launched project).

Real (hidden) GameWindows, the current folder left at project A.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.action_runtime.registry import dispatch_action
from tests.test_quests_follow_project_switch_real_window import _dispose
from tests.test_quests_follow_project_switch_real_window import _launch as launch_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


def _press(window: Any, name: str) -> None:
    key = getattr(optional_arcade.arcade.key, name)
    window.dispatch_event("on_key_press", key, 0)
    window.dispatch_event("on_key_release", key, 0)


def _close(window: Any) -> None:
    _dispose(window)


def _launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, editor: bool) -> tuple[Any, Path, Path]:
    """A launch on A, A's crate collected in its room. ``editor``: the legacy editor open (F4); else closed, with no project
    pinned as the launched one (the state in which the main menu's project browser switches projects)."""
    window, a, b = launch_window(tmp_path, monkeypatch, editor=editor)
    try:
        crate = next(s for s in window.scene_controller.all_sprites if getattr(s, "mesh_id", None) == "crate_a")
        crate.remove_from_sprite_lists()  # (collected in A's room: room memory would record it on leaving)
    except BaseException:
        _dispose(window)
        raise
    return window, a, b


def _room_ids(window: Any) -> list[str]:
    return [e["id"] for e in window.scene_controller._loaded_scene_data["entities"]]


def _settle(window: Any) -> None:
    for _ in range(240):  # (a start room loads after its fade)
        window.on_update(1 / 60)
        if _room_ids(window) == ["crate_b"]:
            return


def _assert_refused_while_a_room_is_built(window: Any, b: Path) -> None:
    assert window.switch_room_pending is True and _room_ids(window) == ["crate_a"]
    _press(window, "F5")  # (the quicksave key: it has no editor gate)
    assert window.save_manager.save_game("quicksave") is False
    assert window.save_manager.load_game("quicksave") is False
    # (#723) the snapshot actions, invoked directly whichever hotkey system wins: nothing written, nothing loaded
    assert dispatch_action(window, "quick_save") and dispatch_action(window, "quick_load")
    assert window.switch_room_pending is True and _room_ids(window) == ["crate_a"]
    assert not (b / "saves" / "quicksave.json").exists() and not (b / "saves" / "quick.json").exists()
    assert not any("snapshot" in toast.lower() for toast in window.player_hud.active_toasts())  # (neither one ran)
    assert any("room hasn't loaded yet" in toast for toast in window.player_hud.active_toasts())


def _assert_saves_b_only(window: Any, b: Path) -> None:
    assert window.switch_room_pending is False and _room_ids(window) == ["crate_b"]
    assert window.save_manager.save_game("quicksave") is True
    saved = (b / "saves" / "quicksave.json").read_text(encoding="utf-8")
    assert "crate_a" not in saved and "crate_b" in saved
    assert "crate_a" not in json.dumps(window.game_state_controller.state.values)  # (no room memory of A's room)


def _assert_a_untouched_and_saves_a(window: Any, a: Path, b: Path) -> None:
    """After a refused switch: nothing pending, A's room and state in place, and a quicksave is A's, with A's room."""
    assert window.switch_room_pending is False and _room_ids(window) == ["crate_a"]
    assert Path(window.engine_config._config_base_dir).resolve() == a
    assert window.save_manager.save_game("quicksave") is True
    assert (a / "saves" / "quicksave.json").is_file() and not (b / "saves").exists()
    assert "crate_b" not in (a / "saves" / "quicksave.json").read_text(encoding="utf-8")


def test_saving_waits_for_the_switched_to_projects_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The switch that remains (editor closed, no launched project). The editor-open steps are gone: the switch is refused
    then (D-8), so the "loads when the editor closes" toast and the F4 that let the room load can't happen; the room loads
    by itself after its fade."""
    window, _a, b = _launch(tmp_path, monkeypatch, editor=False)
    try:
        assert window.main_menu_overlay._apply_project_root(str(b)) is True
        _assert_refused_while_a_room_is_built(window, b)
        _settle(window)
        _assert_saves_b_only(window, b)
    finally:
        _close(window)


def test_the_editor_open_switch_is_refused_and_saving_stays_a_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the editor open (what the first test used to do) the switch is refused: no pending room, no refused saves, no
    toast about the editor closing, A's room kept, and a quicksave is A's."""
    window, a, b = _launch(tmp_path, monkeypatch, editor=True)
    try:
        assert window.main_menu_overlay._apply_project_root(str(b)) is False
        assert "close the editor to open another project" in window.main_menu_overlay._project_error
        assert window.editor_controller.active is True
        assert not any("loads when the editor closes" in toast for toast in window.player_hud.active_toasts())
        _assert_a_untouched_and_saves_a(window, a, b)
    finally:
        _close(window)


def test_a_start_room_that_never_loads_keeps_saving_refused_until_a_room_of_the_project_loads(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the cancelled start room also pinned, reachable with the editor closed: B's start room never loads (here it is
    unreadable; the same state when B has no start scene or ``_reset_session`` fails). The guard must hold across frames with
    A's room still built; New Game then loads a room of B, which clears it, and the save is B's only."""
    window, _a, b = _launch(tmp_path, monkeypatch, editor=False)
    try:
        good = (b / "scenes" / "start.json").read_text(encoding="utf-8")
        (b / "scenes" / "start.json").write_text("{ not json", encoding="utf-8")
        assert window.main_menu_overlay._apply_project_root(str(b)) is True
        _assert_refused_while_a_room_is_built(window, b)
        _settle(window)  # (the start room is asked for and fails: nothing of B is loaded)
        _assert_refused_while_a_room_is_built(window, b)  # (still pending, still A's room, still refused)
        (b / "scenes" / "start.json").write_text(good, encoding="utf-8")
        window.main_menu_overlay._handle_start_game_impl()  # (New Game: B's start room)
        _settle(window)
        _assert_saves_b_only(window, b)
    finally:
        _close(window)


def test_a_cancelled_start_room_cant_happen_the_switch_is_refused_before_it_asks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The cancelled start room (Save / Discard / Cancel on unsaved editor changes, then the request dropped) needed the
    editor open during a switch. D-8 refuses that switch first, so no confirm opens, the unsaved changes stay as they were
    and nothing is pending: converted to that refusal, not deleted."""
    window, a, b = _launch(tmp_path, monkeypatch, editor=True)
    editor = window.editor_controller
    try:
        editor.dirty_state.is_dirty = True  # (unsaved editor changes)
        assert window.main_menu_overlay._apply_project_root(str(b)) is False
        assert editor.unsaved_confirm.is_open is False  # (no Save / Discard / Cancel was asked)
        assert editor.dirty_state.is_dirty is True  # (nothing saved or discarded behind the person)
        editor.dirty_state.is_dirty = False
        _assert_a_untouched_and_saves_a(window, a, b)
    finally:
        _close(window)


def test_plain_f5_writes_the_quicksave_and_says_so_when_it_cant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F5 has one way to save: the window's SaveManager. A mod can take that away; F5 then says so and doesn't raise."""
    window, a, _b = _launch(tmp_path, monkeypatch, editor=False)
    saved = a / "saves" / "quicksave.json"
    try:
        assert not saved.exists()
        _press(window, "F5")
        assert json.loads(saved.read_text(encoding="utf-8")), "F5 wrote no quicksave"
        assert not (a / "saves" / "save_1.json").exists()  # (the older format)
        saved.unlink()
        window.save_manager = None
        _press(window, "F5")
        assert any("Couldn't save the game" in toast for toast in window.player_hud.active_toasts())
        assert not saved.exists() and not (a / "saves" / "save_1.json").exists()
    finally:
        _close(window)
