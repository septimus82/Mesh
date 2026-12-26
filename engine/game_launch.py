"""Shared launch helpers for play and editor entry points."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from engine import project_context
from engine.config import load_config
from engine.game import GameWindow
from engine.game_runtime.scene_flow import resolve_game_start_scene
from engine.paths import pin_config, reset_path_caches
from engine.repo_root import is_standalone_project_root, pin_launched_project_root
from engine.scene_lifecycle_controller import leave_room
from engine.scene_runtime.reload_check import RoomEntryError
from engine.version_info import log_about


def resolve_project_root(project_path: str | Path | None) -> Path:
    """Alias of ``project_context.named_folder``: the folder named, else the current folder."""
    return project_context.named_folder(project_path)


def launch_editor(
    *,
    project_root: str | Path | None = None,
    scene_path: str | None = None,
    open_tile_paint: bool = True,
) -> int:
    """Open a project for editing: Mesh Studio for projects with a world, else the legacy editor.

    ``MESH_LEGACY_EDITOR=1`` forces the legacy editor.
    """
    from engine.dpi_bootstrap import native_pixels_active  # noqa: PLC0415

    if native_pixels_active():  # (a game's process: Studio and the editor are laid out DPI-unaware only)
        print("[Mesh][CLI] Error: the editor can't open in a native-pixels game process; start it with `mesh edit`.")
        return 1
    log_about()  # (Studio's log starts with it)
    root = resolve_project_root(project_root)
    config_path = root / "config.json"
    if not config_path.is_file():
        project = project_context.owner_of(root)  # (one with only packs/ can't be edited, from any folder in it)
        packs_only = project is not None and not (project / "config.json").is_file()
        print("[Mesh][CLI] " + (f"Error: no config.json in project root: {project}" if packs_only
                                else project_context.not_a_project(root, "mesh edit")))
        return 1

    with project_context.working_in(root):
        return _run_editor(root, config_path, scene_path=scene_path, open_tile_paint=open_tile_paint)


def _run_editor(root: Path, config_path: Path, *, scene_path: str | None, open_tile_paint: bool) -> int:
    """Own the project (#462 R2: one editor writes a project at a time), then open the editor on it. The project is
    taken before a window exists or a file is read, and let go when the editor has closed."""
    from engine import project_ownership  # noqa: PLC0415

    kind = project_ownership.EDITOR if os.environ.get("MESH_LEGACY_EDITOR") == "1" else project_ownership.STUDIO
    try:
        held = project_ownership.acquire(project_ownership.ownership_root(root), kind, wait=2.0)
    except project_ownership.OwnedElsewhere as owned:
        print(f"[Mesh][CLI] {owned}")
        return project_ownership.EXIT_OPEN_ELSEWHERE
    except project_ownership.OwnershipUnavailable as exc:
        print(f"[Mesh][CLI] {exc}")
        return 1
    try:
        return _run_owned_editor(root, config_path, held, scene_path=scene_path, open_tile_paint=open_tile_paint)
    finally:
        held.release()


def _why_not_studio(world_file: str | None, room: str) -> str:
    """One line for a project ``open_studio`` can't open (TD4 Q2): why, and a world file that would do."""
    why = f"its world file, {world_file}, isn't there" if world_file else '"world_file" in config.json is null'
    world = {"start_scene": "start", "scenes": {"start": {"path": Path(room).as_posix()}}}
    return (f"[Mesh][CLI] The old editor opened: this project has no world ({why}). To get Mesh Studio, set "
            f'"world_file" in config.json to a file that lists the rooms, such as {world_file or "worlds/main_world.json"} '
            f"holding {json.dumps(world)}, and run mesh edit again.")


def _run_owned_editor(root: Path, config_path: Path, held: Any, *, scene_path: str | None, open_tile_paint: bool) -> int:
    reset_path_caches()

    config = load_config(str(config_path))
    if scene_path:
        config.start_scene = str(scene_path)
        setattr(config, "_mesh_editor_scene_override", str(scene_path))
    pin_config(config)
    setattr(config, "_mesh_launch_mode", "editor")
    # Decided before the window is made: Mesh Studio opens when the project has its world file (and the legacy editor
    # isn't asked for by name). Such a launch builds no legacy editor (``legacy_editor_allowed``).
    world_file = getattr(config, "world_file", None)
    studio_launch = os.environ.get("MESH_LEGACY_EDITOR") != "1" and bool(world_file) and (root / str(world_file)).is_file()
    setattr(config, "_mesh_studio_launch", studio_launch)

    if is_standalone_project_root(root):
        pin_launched_project_root(root, config=config)

    window = GameWindow(
        width=config.width,
        height=config.height,
        title=config.title,
        fullscreen=config.fullscreen,
        vsync=config.vsync,
        config=config,
        config_path=str(config_path),
    )
    window.project_ownership = held  # (Mesh Studio, or the legacy editor's bridge, holds the project by this)

    wc = getattr(window, "world_controller", None)
    initial_scene = (
        scene_path
        or resolve_game_start_scene(engine_config=config, world_controller=wc)
        or config.start_scene
    )

    scene_data: dict[str, Any] = {}
    refused: RoomEntryError | None = None
    try:
        # (an editor opens a room that fails validation, empty, so it can be fixed: not a game's strict room entry)
        scene_data = window.scene_controller.load_scene(initial_scene, strict=False)
    except RoomEntryError as exc:  # (refused, or failed while it was built: undone)
        if scene_path and exc.reason == "scene_missing":  # (a mistyped --scene: no room to fix in Studio)
            print(f"[Mesh][CLI] Failed to load scene '{initial_scene}': {exc}")
            return 1
        # D3: Mesh Studio still opens, on nothing of it, its own reload saying which room and why (Studio.room_error),
        # so a room saved broken can still be fixed in Studio
        refused = exc
        leave_room(window.scene_controller)
    except Exception as exc:  # noqa: BLE001  # REASON: editor launch should report scene load failures before opening the window loop
        print(f"[Mesh][CLI] Failed to load scene '{initial_scene}': {exc}")
        return 1
    window.scene_controller._pending_scene_path = None
    window.scene_controller._pending_scene_change = None

    studio = None
    if os.environ.get("MESH_LEGACY_EDITOR") != "1":
        from engine.studio import open_studio

        try:
            studio = open_studio(window, root, getattr(config, "world_file", None), scene_path)
        except Exception as exc:  # noqa: BLE001  # REASON: a Studio start-up failure must be reported plainly, not crash the CLI with a traceback
            if refused is not None:  # (the room it failed on, by name: open_studio reads it again)
                print(f"[Mesh][CLI] Failed to load scene '{initial_scene}': {refused}", file=sys.stderr)
            print(f"[Mesh][CLI] Mesh Studio failed to start: {type(exc).__name__}: {exc}")
            print("[Mesh][CLI] Set MESH_LEGACY_EDITOR=1 to use the legacy editor meanwhile.")
            return 1
        if studio is not None and refused is not None:  # (said at launch and in Studio, with the room it opened)
            opened = studio.project.label(studio.project.current)
            said = f"Couldn't open {initial_scene}: {refused}. Mesh Studio opened {opened}."
            print(f"[Mesh][CLI] {said}", file=sys.stderr)
            studio._say(said, ok=False)
        # Mesh Studio uses the whole screen (Milestone 23A), still an ordinary window to resize or restore;
        # MESH_STUDIO_WINDOWED=1 keeps the project's own window size.
        # Only a window on screen, on the first frame of its own loop: maximising a hidden window shows it (Windows),
        # and a launch whose loop never runs (a test's) never shows or grows one.
        import engine.optional_arcade as optional_arcade  # noqa: PLC0415  # the engine's one arcade import route

        maximize, schedule = getattr(window, "maximize", None), getattr(optional_arcade.arcade, "schedule_once", None)

        def _maximize(_dt: float) -> None:
            if getattr(window, "visible", False) and callable(maximize):
                maximize()

        if studio is not None and os.environ.get("MESH_STUDIO_WINDOWED") != "1" and callable(schedule) \
                and getattr(window, "resizable", True):
            schedule(_maximize, 0.0)

    if studio is None and studio_launch:  # (the world file went away since the launch decided: no fallback, D6)
        print(f"[Mesh][CLI] Error: Mesh Studio can't open: the world file, {world_file}, is gone. Put it back and run "
              "mesh edit again.")
        return 1
    if studio is None and refused is not None:  # (the legacy editor, as before: no room to open)
        print(f"[Mesh][CLI] Failed to load scene '{initial_scene}': {refused}")
        return 1
    editor = window.editor_controller
    if studio is None:
        assert editor is not None  # (of mesh edit's windows only Studio's has none, and Studio didn't open)
        editor._enable_editor_mode()
        if os.environ.get("MESH_LEGACY_EDITOR") != "1":  # (not asked for by name)
            print(_why_not_studio(getattr(config, "world_file", None), initial_scene))

    if studio is None and editor is not None and open_tile_paint:
        tile_ctrl = editor.tile
        if tile_ctrl.tilemap_available():
            tilemap = scene_data.get("tilemap") if isinstance(scene_data, dict) else None
            collision_id = (
                tilemap.get("collision_layer_id")
                if isinstance(tilemap, dict)
                else None
            )
            tile_ctrl.refresh_tile_palette()
            if isinstance(collision_id, str) and collision_id in editor.tile_layers:
                editor.tile_layer_index = editor.tile_layers.index(collision_id)
            tile_ctrl.set_tile_panel_active(True)

    try:
        window.run()
    except KeyboardInterrupt:
        print("[Mesh] Shutdown requested — exiting cleanly.")
    return 0
