"""Web entry point for Mesh Engine (Pygbag/WebAssembly)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, Protocol, cast

from engine.config import EngineConfig


def _is_web_runtime() -> bool:
    return sys.platform == "emscripten" or os.environ.get("PYGBAG") == "1"


def configure_web_runtime() -> None:
    """Apply lightweight path fixes for web builds."""
    if not _is_web_runtime():
        return
    from engine.project_context import select  # noqa: PLC0415

    select(".", source="default")
    try:
        from engine import paths

        paths.reset_path_caches()
        paths.set_content_roots([Path(".")])
    except Exception:  # noqa: BLE001
        return


def _load_game_window():
    from engine.game import GameWindow  # noqa: PLC0415

    return GameWindow


class _WindowProto(Protocol):
    world_controller: Any | None
    game_state_controller: Any

    def set_next_spawn_point(self, spawn_id: str | None) -> None: ...
    def load_scene(self, scene_path: str) -> Dict[str, Any]: ...
    def run(self) -> None: ...


def create_window(*, config: EngineConfig, config_path: str) -> _WindowProto:
    GameWindow = _load_game_window()
    return cast(
        _WindowProto,
        GameWindow(
            width=config.width,
            height=config.height,
            title=config.title,
            fullscreen=config.fullscreen,
            vsync=config.vsync,
            config=config,
            config_path=config_path,
        ),
    )


def _resolve_initial_scene(window: _WindowProto, config: EngineConfig) -> tuple[str, str | None]:
    from engine.game_runtime.scene_flow import resolve_game_start_scene, world_start_scene  # noqa: PLC0415

    wc = getattr(window, "world_controller", None)
    # (the web entry's own order, as before: the world's start room, with its spawn, when it names a real one; else the
    # menu room, else config.start_scene. ``scene_flow.start_game`` puts the menu room first: not changed here. The start
    # room itself is the one rule, resolve_game_start_scene)
    if wc is None or world_start_scene(wc) is None:
        return config.main_menu_scene or resolve_game_start_scene(engine_config=config, world_controller=wc) or "", None
    start_key = wc.get_start_scene_key()
    spawn_id = wc.get_start_spawn()
    window.game_state_controller.set_var("world_id", wc.id)
    window.game_state_controller.set_var("world_scene_key", start_key)
    if spawn_id:
        window.set_next_spawn_point(spawn_id)
    return resolve_game_start_scene(engine_config=config, world_controller=wc) or "", spawn_id


def main() -> None:
    configure_web_runtime()
    from engine.config import load_config  # noqa: PLC0415

    config = load_config()
    window = create_window(config=config, config_path="config.json")

    initial_scene, _ = _resolve_initial_scene(window, config)
    scene_data: Dict[str, Any] = window.load_scene(initial_scene)
    _ = scene_data
    window.run()


if __name__ == "__main__":
    main()
