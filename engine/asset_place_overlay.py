from __future__ import annotations

from engine import optional_arcade
from engine.ui_element import _draw_tb_rectangle_outline


def draw_asset_placement_ghost(
    asset_path: str,
    x: float,
    y: float,
) -> None:
    """
    Draws a semi-transparent ghost of the asset at the given world coordinates.
    """
    try:
        # Load texture (Arcade caches this automatically)
        # Note: asset_path is relative to project root, e.g. "assets/sprites/foo.png"
        # Arcade load_texture expects a path relative to CWD or absolute.
        # Assuming CWD is project root.
        texture = optional_arcade.arcade.load_texture(asset_path)
    except Exception:
        # If loading fails (e.g. headless or bad path), we might draw a fallback or skip
        # In editor context, we normally expect valid paths.
        # Draw a placeholder square
        _draw_tb_rectangle_outline(x - 16, x + 16, y + 16, y - 16, optional_arcade.arcade.color.RED, 2)
        return

    # Draw semi-transparent
    # alpha=128 is ~50% opacity
    optional_arcade.draw_texture_rect_compat(x, y, texture.width, texture.height, texture, alpha=128)
