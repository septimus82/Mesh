"""A project's main.py from before set_game_dpi_mode, start_game and player_window (tests/test_start_without_arcade.py)."""

import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))

from engine.config import load_config  # noqa: E402
from engine.game import GameWindow  # noqa: E402

config = load_config()
window = GameWindow(width=config.width, height=config.height, title=config.title, config=config)
window.load_scene(config.start_scene)
window.run()
