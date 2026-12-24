"""What every UI element is built from: the ``UIElement`` base class and the rectangle and picking helpers they draw and
debug with. The game's UI, the monster game's and the legacy editor's overlays use them (moved from
``engine.ui_overlays.common``, which still names them)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:  # pragma: no cover
    from arcade import Sprite

    from .game import GameWindow


def _get_arcade() -> Any:
    return importlib.import_module("engine.optional_arcade").arcade


class UIElement:
    """Base class for overlay elements that can update and draw."""

    editor_chrome: bool

    def __init__(self, window: "GameWindow", *, editor_chrome: bool = True) -> None:
        self.window = window
        self.editor_chrome = bool(editor_chrome)

    def update(self, dt: float) -> None:  # pragma: no cover - default no-op
        return

    def on_resize(self, width: int, height: int) -> None:  # pragma: no cover - default no-op
        """Resize hook for overlays; override when caching geometry."""
        return

    def draw(self) -> None:  # pragma: no cover - default no-op
        return

    @property
    def blocks_input(self) -> bool:
        """Return True if this element captures gameplay input."""
        return False


def ask_about_unsaved_edits(window: "GameWindow", reason: str, action: Callable[[], object]) -> bool:
    """For a menu, before ``action`` replaces the game in ``window``: True if the open legacy editor has unsaved edits and
    now asks the person about them (it runs ``action`` if they agree), so the menu does nothing more. A game has no
    editor: False."""
    editor = getattr(window, "editor_controller", None)
    if editor is None or not getattr(editor, "active", False):
        return False
    ask = getattr(editor, "confirm_unsaved_changes", None)
    return callable(ask) and ask(reason, action) is True


def _draw_rectangle_filled(
    center_x: float,
    center_y: float,
    width: float,
    height: float,
    color: Any,
) -> None:
    arcade = _get_arcade()
    fn = getattr(arcade, "draw_rectangle_filled", None)
    if callable(fn):
        fn(center_x, center_y, width, height, color)
    else:
        # Fallback for newer arcade that might only have lrbt bounds drawing.
        half_w = width / 2
        half_h = height / 2
        arcade.draw_lrbt_rectangle_filled(
            center_x - half_w,
            center_x + half_w,
            center_y - half_h,
            center_y + half_h,
            color
        )


def _draw_tb_rectangle_filled(
    left: float,
    right: float,
    top: float,
    bottom: float,
    color: Any,
) -> None:
    arcade = _get_arcade()
    arcade.draw_lrbt_rectangle_filled(left, right, bottom, top, color)


def _draw_tb_rectangle_outline(
    left: float,
    right: float,
    top: float,
    bottom: float,
    color: Any,
    border_width: float = 1.0,
) -> None:
    arcade = _get_arcade()
    arcade.draw_lrbt_rectangle_outline(left, right, bottom, top, color, border_width)


def _sprite_under_cursor(window: "GameWindow") -> "Sprite | None":
    if not getattr(window, "show_debug", False):
        return None

    world_x, world_y = window.screen_to_world(window._mouse_x, window._mouse_y)

    candidates: list["Sprite"] = []
    layers = getattr(window.scene_controller, "layers", {})
    arcade = _get_arcade()
    for layer in layers.values():
        hits = arcade.get_sprites_at_point((world_x, world_y), layer)
        if hits:
            candidates.extend(hits)

    if not candidates:
        return None
    return candidates[-1]
