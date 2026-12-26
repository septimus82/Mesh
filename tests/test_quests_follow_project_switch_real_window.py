"""#675: a main-menu project switch starts the new project's game afresh.

Item 3: the switch moved the saves, cutscenes and items to the new project (#623), but the quest manager kept the
previous project's quest definitions (read once, from an absolute path, when the window was made). Those kept driving
the quest state, which was then saved into the new project's saves. Now the switch reads the new project's quests.

#716's review: the switch also kept the whole game state, so project A's flags, values, inventory, room memory and
progress on a quest id both projects define (template-made projects share ids) went into B's quicksave. The switch now
resets the session as New Game does.

A real (hidden) GameWindow, with the current folder left at the first project throughout. Since #917 T1c-2 (owner D-8) the
main menu refuses a switch while the legacy editor is open; the editor-closed switch is the one that remains.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

SHARED = "quest_shared"  # (both projects define it, as projects made from one template do)


def _project(root: Path, tag: str) -> Path:
    (root / "scenes").mkdir(parents=True)
    (root / "assets" / "data").mkdir(parents=True)
    config = {"title": f"Game {tag}", "game_id": f"game-{tag}-0000", "start_scene": "scenes/start.json",
              "width": 320, "height": 200, "vsync": False, "fullscreen": False, "main_menu_scene": None}
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (root / "scenes" / "start.json").write_text(json.dumps(
        {"name": "Start", "schema_version": 1, "version": 1, "layers": [],
         "entities": [{"id": f"crate_{tag}", "x": 32.0, "y": 32.0}]}), encoding="utf-8")
    (root / "assets" / "data" / "quests.json").write_text(json.dumps({"quests": [
        {"id": f"quest_{tag}", "title": f"Quest {tag}", "stages": [{"id": "first", "title": "First"}]},
        {"id": SHARED, "title": f"Shared ({tag})", "stages": [{"id": "first", "title": "First"},
                                                             {"id": "second", "title": "Second"}]}]}),
        encoding="utf-8")
    (root / "assets" / "data" / "items.json").write_text(json.dumps(
        {"items": [{"id": f"gem_{tag}", "name": f"Gem {tag}"}]}), encoding="utf-8")
    return root.resolve()


def _launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, editor: bool) -> tuple[Any, Path, Path]:
    """A real (hidden) window on A, the current folder left at A. ``editor``: a developer launch with the legacy editor open
    (MESH_LEGACY_EDITOR=1, F4); else the editor is closed, where the main menu's project browser still switches."""
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.repo_root import clear_launched_project_root

    a, b = _project(tmp_path / "project_a", "a"), _project(tmp_path / "project_b", "b")
    monkeypatch.chdir(a)  # (as after ``mesh edit A``; it stays here)
    monkeypatch.delenv("MESH_SAVE_DIR", raising=False)
    if editor:
        monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")  # (a developer launch: F4 opens the editor)
    config = load_config(str(a / "config.json"))
    config.tour_completed = True  # (a returning user: the first-launch tour takes Enter)
    window = GameWindow(width=320, height=200, title=config.title, vsync=False, config=config)
    ready = False
    try:  # (a failure here must not leave the hidden window open)
        window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
        window.load_scene("scenes/start.json")
        if window.main_menu_overlay.visible:
            window.main_menu_overlay.close()
        # (the switch is reachable only when no project is pinned as the launched one: that is when ``MainMenuOverlay.
        # _should_show_project_browser`` shows the project browser (``GameWindow`` pins A here). Unpinned also for the editor
        # open, where the old editor exemption made the pin irrelevant: so a refusal there is D-8's, not the launch block's.)
        clear_launched_project_root()
        assert window.main_menu_overlay._should_show_project_browser() is True  # (editor open: always)
        if editor:
            key = optional_arcade.arcade.key
            window.dispatch_event("on_key_press", key.F4, 0)
            window.dispatch_event("on_key_release", key.F4, 0)
            assert window.editor_controller.active is True
        ready = True
    finally:
        if not ready:
            _dispose(window)
    return window, a, b


def _progress_in_a(window: Any) -> tuple[str, ...]:
    """Progress in A: quests, a flag, a value, an item, a room memory entry. Returns the marks only A's game has."""
    from engine.inventory import get_or_create_inventory

    state, quests = window.game_state_controller, window.quest_manager
    assert {q.id for q in quests.get_all_quests()} == {"quest_a", SHARED}
    assert quests.start_quest("quest_a") is True
    assert quests.start_quest(SHARED) is True and quests.complete_stage(SHARED, "first") is True
    state.set_flag("flag_from_a", True)
    state.set_var("value_from_a", 7)
    state.set_var("room_memory", {"scenes/start.json": {"removed": ["coin_from_a"]}})
    assert get_or_create_inventory(state.state.values).add_item("gem_a") is True
    return ("quest_a", "flag_from_a", "value_from_a", "coin_from_a", "gem_a", "crate_a")


def _dispose(window: Any) -> None:
    from engine.editor.live_bridge_lifecycle import stop_live_bridge
    from engine.repo_root import clear_launched_project_root

    clear_launched_project_root()  # (the switch may have pinned B)

    stop_live_bridge(window.editor_controller)
    dispose_game_window(window)


def test_a_main_menu_project_switch_with_the_editor_open_is_refused_and_a_stays_intact(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#917 T1c-2 (owner D-8): with the legacy editor open the switch is refused ("close the editor to open another project")
    and nothing changes. What #716 pinned for a switch (A's state out of B's game) holds trivially: B is never opened, and A
    keeps its quests, state, room, memory and saves (quicksave writes A's, with A's rooms)."""
    window, a, b = _launch(tmp_path, monkeypatch, editor=True)
    try:
        quests, state = window.quest_manager, window.game_state_controller
        a_marks = _progress_in_a(window)
        before_env = os.environ.get("MESH_REPO_ROOT")
        values_before = json.dumps(state.state.values, default=str, sort_keys=True)
        quest_before = quests.get_state_snapshot(SHARED)

        assert window.main_menu_overlay._apply_project_root(str(b)) is False
        assert "close the editor to open another project" in window.main_menu_overlay._project_error
        assert os.environ.get("MESH_REPO_ROOT") == before_env
        assert Path(window.engine_config._config_base_dir).resolve() == a
        assert window.quest_manager is quests and window.game_state_controller.quests is quests
        assert {q.id for q in quests.get_all_quests()} == {"quest_a", SHARED}  # (A's quest definitions, not B's)
        assert window.editor_controller.active is True and window.switch_room_pending is False
        assert [e["id"] for e in window.scene_controller._loaded_scene_data["entities"]] == ["crate_a"]
        assert json.dumps(state.state.values, default=str, sort_keys=True) == values_before  # (not reset: flags, room memory)
        assert state.state.flags.get("flag_from_a") is True
        assert quests.get_state_snapshot(SHARED) == quest_before and quests.is_stage_completed(SHARED, "first")

        assert window.save_manager.save_game("quicksave")  # (A's own save: A's marks, A's room, nowhere else)
        saved = (a / "saves" / "quicksave.json").read_text(encoding="utf-8")
        assert [mark for mark in a_marks if mark not in saved] == []
        assert not (b / "saves").exists()
    finally:
        _dispose(window)


def test_a_main_menu_project_switch_starts_the_new_projects_game_afresh(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """The switch that remains reachable: the editor closed, no launched project (the project browser). The editor-open
    steps this test had (F4 before the switch, F4 after it to let the start room load) are gone: the editor holds scene
    loads and D-8 refuses the switch while it is open; the room now loads by itself after its fade."""
    window, a, b = _launch(tmp_path, monkeypatch, editor=False)
    try:
        assert window.editor_controller is None  # (a game launch has no editor: TD4-L-c)
        quests = window.quest_manager
        a_marks = _progress_in_a(window)

        assert window.main_menu_overlay._apply_project_root(str(b)) is True, window.main_menu_overlay._project_error
        assert Path(window.engine_config._config_base_dir).resolve() == b
        assert window.quest_manager is quests and window.game_state_controller.quests is quests
        assert {q.id for q in quests.get_all_quests()} == {"quest_b", SHARED}
        for _ in range(240):  # (the switch asks for B's start room, as New Game does; it loads after its fade)
            window.on_update(1 / 60)
            room = window.scene_controller._loaded_scene_data
            if [e["id"] for e in room["entities"]] != ["crate_a"]:
                break
        assert [e["id"] for e in room["entities"]] == ["crate_b"], "A's room is still the one loaded"
        values = window.game_state_controller.state.values
        left = [mark for mark in a_marks if mark in json.dumps(values, default=str)]
        assert left == [], f"A's state survived the switch: {left}"
        assert "flag_from_a" not in window.game_state_controller.state.flags
        # B's quest starts fresh, as in a new game (these quests start themselves at their first stage)
        assert quests.get_state_snapshot(SHARED) == quests.get_state_snapshot("quest_b")
        assert not quests.is_stage_completed(SHARED, "first") and quests.get_current_stage(SHARED)["id"] == "first"

        assert window.save_manager.save_game("quicksave")
        saved = (b / "saves" / "quicksave.json").read_text(encoding="utf-8")
        leaked = [mark for mark in a_marks if mark in saved]
        assert leaked == [], f"A's state was saved into B's game: {leaked}"
        assert SHARED in saved and not (a / "saves" / "quicksave.json").exists()
    finally:
        _dispose(window)


def test_a_particle_picture_both_projects_have_is_the_new_projects_after_the_switch(tmp_path: Path,
                                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from PIL import Image

    from engine.particles import ParticleData

    window, a, b = _launch(tmp_path, monkeypatch, editor=False)
    try:
        for root, colour in ((a, (255, 0, 0, 255)), (b, (0, 0, 255, 255))):
            Image.new("RGBA", (4, 4), colour).save(root / "assets" / "spark.png")

        def shown() -> set[tuple[int, ...]]:
            """The colours of a spark, whole and cut, as the particles are drawn now."""
            window.particle_manager.system.spawn([
                ParticleData(x=1.0, y=1.0, vx=0.0, vy=0.0, life=0.1, sprite_path="assets/spark.png", sprite_rect=rect)
                for rect in (None, (0, 0, 2, 2))])
            window.particle_manager.update(1 / 60)
            colours = {tuple(s.texture.image.getpixel((0, 0))) for s in window.particle_manager.particles}
            window.particle_manager.clear()
            return colours

        assert shown() == {(255, 0, 0, 255)}
        assert window.main_menu_overlay._apply_project_root(str(b)) is True, window.main_menu_overlay._project_error
        assert shown() == {(0, 0, 255, 255)}
    finally:
        _dispose(window)
