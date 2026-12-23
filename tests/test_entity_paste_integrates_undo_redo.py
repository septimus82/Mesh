from __future__ import annotations

import arcade

from tests._game_window_undo_stub import as_game_window, bind_game_window_undo_methods


def test_entity_paste_integrates_undo_redo(capsys) -> None:
    from engine.entity_select_mode import EntitySelectState
    from engine.input_runtime import capture_runtime as input_capture
    from engine.palette_mode import get_state
    from engine.scene_controller_core import SceneController

    palette = get_state()
    original_enabled = bool(palette.enabled)
    palette.enabled = False
    try:
        window = type(
            "W",
            (),
            {
                "show_debug": True,
                "scene_dirty_counter": 0,
                "scene_dirty_reason": "",
                "scene_dirty": False,
                "undo_stack": [],
                "redo_stack": [],
                "_undo_ts_counter": 0,
                "_undo_suppress_count": 0,
                "entity_snap_to_tile": False,
                "editor_controller": type("E", (), {"active": False})(),
                "ui_controller": type("U", (), {"on_key_press": lambda *_a: False, "input_blocked": False})(),
                "console_controller": type("C", (), {"active": False, "toggle": lambda *_a: None, "process_key": lambda *_a: False})(),
                "input_controller": type("IC", (), {"mouse_x": 50.0, "mouse_y": 60.0})(),
                "screen_to_world": staticmethod(lambda x, y: (float(x), float(y))),
            },
        )()

        bind_game_window_undo_methods(window, include_undo=True, include_redo=True)
        sc = SceneController(as_game_window(window))
        sc.current_scene_path = "scenes/foo.json"
        sc._loaded_scene_source_data = {
            "entities": [{"id": "a", "prefab_id": "slime_blob", "x": 1.0, "y": 2.0}],
        }
        window.scene_controller = sc
        window.entity_select_state = EntitySelectState(selected_ids=["a"], primary_id="a")

        controller = type("Ctl", (), {"window": window, "manager": type("M", (), {"press": lambda *_a: None})(), "_keys": set()})()

        assert input_capture.handle_key_press(controller, arcade.key.C, arcade.key.MOD_CTRL) is True
        capsys.readouterr()

        assert input_capture.handle_key_press(controller, arcade.key.V, arcade.key.MOD_CTRL) is True
        assert "ENTITY_PASTE ok count=1" in capsys.readouterr().out.strip()
        assert any(e["id"] == "a__paste0" for e in sc.get_authored_scene_payload()["entities"])

        assert input_capture.handle_key_press(controller, arcade.key.Z, arcade.key.MOD_CTRL) is True
        assert capsys.readouterr().out.strip() == "UNDO ok depth=0 redo=1"
        assert not any(e["id"] == "a__paste0" for e in sc.get_authored_scene_payload()["entities"])

        assert input_capture.handle_key_press(controller, arcade.key.Y, arcade.key.MOD_CTRL) is True
        assert capsys.readouterr().out.strip() == "REDO ok depth=1 redo=0"
        assert any(e["id"] == "a__paste0" for e in sc.get_authored_scene_payload()["entities"])
    finally:
        palette.enabled = original_enabled
