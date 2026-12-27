"""Web entry point for Mesh Engine (Pygbag/WebAssembly)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Protocol, cast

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


def main() -> None:
    configure_web_runtime()
    from engine.config import load_config  # noqa: PLC0415
    from engine.game_runtime.scene_flow import start_game  # noqa: PLC0415

    config = load_config()
    window = create_window(config=config, config_path="config.json")
    start_game(cast(Any, window), config)  # (the same first room as main.py and mesh play)
    window.run()


if __name__ == "__main__":
    main()
