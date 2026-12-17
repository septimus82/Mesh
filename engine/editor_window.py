"""The part of ``GameWindow`` the legacy editor uses (TD3-T2b-2).

``EditorWindow`` is the type of every ``window`` parameter in the legacy-editor modules (tooling/subsystems.json). It
lists only the window members those modules read or write, found by measurement (the string-named window accesses and
the plain ``window.x`` accesses in the subsystem), and only members a real ``GameWindow`` has from construction on:
tests/test_editor_window_protocol.py checks each one against a real hidden window. It is not a services object and not
shared: another subsystem gets its own, narrower Protocol, built from what that subsystem reads.

mypy cannot check this for us: ``GameWindow`` derives from arcade's untyped ``Window`` (an ``Any`` base), so mypy
accepts any attribute on it and the static assignment in tests/test_editor_window_protocol.py holds whatever the
members are. The real-window test is the check that a member exists. (The static check lives in the test because a
runtime-free ``engine.game`` import here would put this module in mypy's big import cycle, which turns names
elsewhere into ``Any?`` placeholders.)

State the editor creates on first use (``_last_cursor_kind``, ``background_plane_editor_state``, the command palette's
prompt history, ...) is not a member: those reads stay ``getattr(window, "<name>", default)``. So do the reads of
optional members that the TD2 stub windows don't carry; see docs/architecture/subsystems.md ("Legacy editor").

Object-valued members are typed ``Any`` here: tightening them (``scene_controller``, ``ui_controller``, ...) is a
follow-up that would put the typed callers of each in view.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class EditorWindow(Protocol):
    # --- the window and the pointer ---
    width: int
    height: int
    camera: Any
    camera_controller: Any

    @property
    def mouse_x(self) -> float: ...
    @property
    def mouse_y(self) -> float: ...

    _mouse_x: int
    _mouse_y: int

    def close(self) -> None: ...
    def set_mouse_cursor(self, cursor: Any = None) -> None: ...
    def screen_to_world(self, x: float, y: float) -> tuple[float, float]: ...
    def get_camera_center(self) -> tuple[float, float]: ...
    def set_camera_zoom_target(self, zoom: float, *, speed: float | None = None) -> None: ...

    # --- the room, the game's controllers and what they own ---
    scene_controller: Any
    game_state_controller: Any
    cutscene_controller: Any
    editor_controller: Any
    ui_controller: Any
    input_controller: Any
    quest_manager: Any
    event_bus: Any
    lighting: Any
    player_hud: Any
    perf_stats: Any
    text_cache: Any
    engine_config: Any
    runtime_settings: Any
    runtime_settings_path: Path
    strict_mode: bool
    show_debug: bool

    @property
    def input(self) -> Any: ...

    def request_scene_change(self, scene_path: str) -> None: ...
    def load_scene(self, scene_path: str) -> dict[str, Any]: ...
    def _on_recent_scene_recorded(self, scene_path: str) -> None: ...
    def get_flag(self, name: str, default: bool = False) -> bool: ...
    def player_input_blocked(self) -> bool: ...
    def dialogue_blocks_input(self) -> bool: ...

    # --- the editor's overlays and tool state ---
    light_occluder_overlay: Any
    editor_shell_overlay: Any
    scene_browser_overlay: Any
    find_everything_overlay: Any
    profiler_overlay: Any
    demo_complete_overlay: Any
    capture_state: Any
    tile_paint_state: Any
    entity_paint_state: Any
    entity_select_state: Any
    asset_hot_reload_watcher: Any | None
    entity_snap_to_tile: bool
    entity_clipboard: dict[str, Any] | None
    tile_quick_slots: dict[int, int]
    tile_recent: list[int]
    prefab_quick_slots: dict[int, str]
    prefab_recent: list[str]
    capture_persist_armed: bool
    capture_persist_status: str
    scene_persist_armed: bool

    # --- unsaved changes, undo and the "last action" read-outs ---
    scene_dirty: bool
    scene_dirty_reason: str
    scene_dirty_counter: int
    undo_stack: list[Any]
    redo_stack: list[Any]
    last_transform_action: str
    last_transform_count: int
    last_transform_counter: int
    last_props_action: str
    last_props_changed: int
    last_props_counter: int
    last_config_action: str
    last_config_changed: int
    last_config_counter: int
    last_duplicate_count: int
    last_duplicate_primary: str
    last_duplicate_counter: int

    # --- the command palette ---
    command_palette_enabled: bool
    command_palette_help_enabled: bool
    command_palette_query: str
    command_palette_index: int
    command_palette_prompt_active: bool
    command_palette_prompt_text: str
    command_palette_prompt_placeholder: str
    command_palette_prompt_title: str
    command_palette_prompt_command_id: str
    command_palette_prompt_kind: str
    command_palette_prompt_query: str
    command_palette_prompt_index: int
    command_palette_prompt_steps: tuple[Any, ...]
    command_palette_prompt_step_index: int
    command_palette_prompt_values: dict[str, Any]
    last_macro_args: dict[str, dict[str, Any]]

