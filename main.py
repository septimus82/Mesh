"""Main entry point for the Mesh 2D game engine demo."""

import sys

from engine.dpi_bootstrap import set_game_dpi_mode, set_process_dpi_unaware

# Must precede pyglet (pyglet forces per-monitor DPI awareness at import time). The editor is always DPI-unaware; the
# game may opt in to native pixels (engine.dpi_bootstrap).
if "--edit" in sys.argv[1:]:
    set_process_dpi_unaware()
else:
    set_game_dpi_mode()

import argparse  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import
import warnings  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import
from collections import deque  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import
from typing import Any, Dict  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import

# Suppress arcade draw_text PerformanceWarning as refactoring all UI to Text objects is pending
warnings.filterwarnings("ignore", message=".*draw_text is an extremely slow function.*")

# Attempt to patch Pyglet for Python 3.13 compatibility
# This fixes AttributeError: 'list' object has no attribute 'popleft' in pyglet 1.5.x
try:
    import pyglet
    if sys.platform == "win32":
        import pyglet.window.win32
        _old_init = pyglet.window.win32.Win32Window.__init__

        def _new_init(self, *args, **kwargs):
            _old_init(self, *args, **kwargs)
            if hasattr(self, "_event_queue") and not isinstance(self._event_queue, deque):
                print(f"[Mesh][Patch] Converting _event_queue to deque for {self}")
                self._event_queue = deque(self._event_queue)

        pyglet.window.win32.Win32Window.__init__ = _new_init  # type: ignore
        print("[Mesh][Patch] Applied Pyglet Win32Window patch for Python 3.13")
except (ImportError, AttributeError) as e:
    print(f"[Mesh][Patch] Failed to apply Pyglet patch: {e}")
    pass

from engine.config import load_config  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import
from engine.game import GameWindow  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import
from engine.game_runtime.scene_flow import start_game  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import


def main() -> None:
    """Initialize Arcade, load the test scene, and start the game loop."""
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)  # (exactly --edit: as the DPI choice above)
    parser.add_argument(
        "--edit",
        action="store_true",
        help="Open the in-game editor for this project (standalone entry)",
    )
    args, _unknown = parser.parse_known_args()
    if args.edit:
        from engine.game_launch import launch_editor

        raise SystemExit(launch_editor())

    config = load_config()
    window = GameWindow(
        width=config.width,
        height=config.height,
        title=config.title,
        fullscreen=config.fullscreen,
        vsync=config.vsync,
        config=config,
        config_path="config.json",
        player_window=True,  # (the player's window settings: a game, not a tool)
    )

    # The main menu, else the world's start room and spawn, else config.start_scene (as mesh play does).
    scene_data: Dict[str, Any] = start_game(window, config)
    _ = scene_data  # Placeholder until we expose scene metadata to other systems.

    try:
        window.run()
    except KeyboardInterrupt:
        print("[Mesh] Shutdown requested — exiting cleanly.")


if __name__ == "__main__":
    main()
