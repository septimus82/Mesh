"""TD4-L-b3: what the runtime and the MCP server took from the legacy editor. The shared code (the prefab palette loader, the
pick-list filter, when the clipboard is safe) has one definition below the editor, and the old names still give it. The
ghosting of an alt-drag duplicate's originals is the editor's, plugged into the frame draw through its draw controller."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from engine import paths, prefabs
from engine.ai_ops import AIOps
from engine.editor.editor_draw_controller import EditorDrawController
from engine.game_runtime import tick

pytestmark = pytest.mark.fast


def test_moved_names_have_one_definition() -> None:
    import engine.command_palette as command_palette
    import engine.editor.clipboard_capabilities_model as old_clipboard
    import engine.editor_palette as editor_palette
    import engine.option_filter as option_filter
    import engine.scene_index as scene_index

    assert prefabs.load_prefab_palette.__module__ == "engine.prefabs"
    assert editor_palette.load_prefab_palette is prefabs.load_prefab_palette
    assert editor_palette.DEFAULT_PREFAB_PATH is prefabs.DEFAULT_PREFAB_PATH
    assert option_filter.filter_options.__module__ == "engine.option_filter"
    assert command_palette.filter_options is scene_index.filter_options is option_filter.filter_options
    for name in ("should_attempt_clipboard", "is_ci_environment", "is_test_environment"):
        # (by module, not `is`: the clipboard tests reload engine.tooling_runtime.clipboard)
        assert getattr(old_clipboard, name).__module__ == "engine.tooling_runtime.clipboard", name


CHEST = {"id": "chest", "display_name": "Chest", "entity": {"sprite": "c.png", "behaviours": "Loot"}}
HERO = {"id": "player", "display_name": "Hero", "entity": {}, "metadata": {"shared_player": True}}


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project that is not the current folder: the palette is the project's file."""
    root, elsewhere = tmp_path / "game", tmp_path / "elsewhere"
    (root / "assets").mkdir(parents=True)
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(paths, "project_root", lambda: root)
    return root


def test_the_prefab_palette_is_the_projects_file(project) -> None:
    file = project / "assets" / "prefabs.json"
    file.write_text(json.dumps([CHEST, HERO]), encoding="utf-8")
    row = {"id": "chest", "display_name": "Chest", "entity": {"sprite": "c.png", "behaviours": ["Loot"]}}
    assert prefabs.load_prefab_palette() == [row]  # the shared player is nothing to place
    file.write_text(json.dumps([{**CHEST, "id": "barrel"}]), encoding="utf-8")
    assert [r["id"] for r in prefabs.load_prefab_palette()] == ["barrel"]  # read again each time: no cache


@pytest.mark.parametrize("text, problem", [
    (None, "Missing prefab file"),
    ("[{", "Invalid JSON"),
    ("{}", "Expected list at root"),
    # (one bad entry empties the whole palette, the good ones too)
    (json.dumps([CHEST, 1]), "Entry 1 is not an object"),
    (json.dumps([CHEST, {"id": "a", "entity": {}}]), "Entry 1 missing 'display_name'"),
    (json.dumps([CHEST, {"id": "a", "display_name": "A", "entity": []}]), "Entry 1 has invalid entity data"),
])
def test_a_missing_or_broken_palette_is_empty_or_an_error_when_strict(project, text, problem) -> None:
    if text is not None:
        (project / "assets" / "prefabs.json").write_text(text, encoding="utf-8")
    assert prefabs.load_prefab_palette() == []
    with pytest.raises(RuntimeError, match=problem):
        prefabs.load_prefab_palette(strict=True)


def test_ai_ops_places_from_the_projects_palette(project) -> None:
    (project / "assets" / "prefabs.json").write_text(json.dumps([CHEST]), encoding="utf-8")
    scene = project / "room.json"
    scene.write_text(json.dumps({"name": "Room", "entities": []}), encoding="utf-8")
    ops = AIOps(str(project))
    assert ops.add_entity_from_prefab(str(scene), "Chest", 10, 20).ok
    assert [e["sprite"] for e in json.loads(scene.read_text(encoding="utf-8"))["entities"]] == ["c.png"]
    assert ops.add_entity_from_prefab(str(scene), "Nobody", 0, 0).message == "Prefab 'Nobody' not found"


class _Sprite:
    def __init__(self, entity_id: str) -> None:
        self.mesh_entity_data = {"id": entity_id}
        self.alpha = 255


def _frame(*, active: bool, dragging: bool = True, draw_fails: bool = False) -> tuple[Any, list[_Sprite], list[list[int]]]:
    """A window whose editor holds the real draw controller; ``seen`` gets the sprites' alphas as the scene draws."""
    sprites = [_Sprite("original"), _Sprite("other")]
    seen: list[list[int]] = []

    def draw_scene() -> None:
        seen.append([s.alpha for s in sprites])
        if draw_fails:
            raise ZeroDivisionError

    nothing = lambda *_a: None  # noqa: E731
    editor = SimpleNamespace(active=active, _alt_dup_active=dragging, _alt_dup_original_selection=["original"],
                             draw_world=nothing, draw_overlay=nothing)
    editor.draw = EditorDrawController(editor)  # type: ignore[arg-type]
    window = SimpleNamespace(
        camera_controller=SimpleNamespace(sync_gui_camera_to_window=nothing, use_gui_camera=nothing),
        camera=SimpleNamespace(use=nothing), clear=nothing, post_process_pipeline=None, render_queue=None, lighting=None,
        fog_overlay=None, perf_stats=None, main_menu_overlay=None, show_debug=False, ai_debug_overlay_enabled=False,
        engine_config=SimpleNamespace(debug_mode=False), ui_controller=SimpleNamespace(draw=nothing),
        particle_manager=SimpleNamespace(draw=nothing), editor_controller=editor,
        scene_controller=SimpleNamespace(draw=draw_scene, all_sprites=sprites))
    editor.window = window
    return window, sprites, seen


def test_the_frame_ghosts_an_alt_dragged_original_only_while_the_editor_is_active() -> None:
    window, sprites, seen = _frame(active=True)
    tick.on_draw(window)
    assert seen == [[90, 255]]
    assert [s.alpha for s in sprites] == [255, 255]  # put back after the draw
    window.editor_controller.active = False  # closed mid-drag
    tick.on_draw(window)
    window.editor_controller.active = True  # opened again: ghosted afresh
    tick.on_draw(window)
    assert seen[1:] == [[255, 255], [90, 255]]
    window.editor_controller._alt_dup_active = False  # the drag ends
    tick.on_draw(window)
    assert seen[3:] == [[255, 255]]


def test_a_draw_that_fails_still_puts_the_ghosted_sprites_back() -> None:
    window, sprites, seen = _frame(active=True, draw_fails=True)
    with pytest.raises(ZeroDivisionError):
        tick.on_draw(window)
    assert seen == [[90, 255]]
    assert [s.alpha for s in sprites] == [255, 255]
    window.editor_controller.active = False
    with pytest.raises(ZeroDivisionError):
        tick.on_draw(window)
