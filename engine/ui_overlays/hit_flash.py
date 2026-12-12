from __future__ import annotations

from typing import Any

from ..combat_constants import EVENT_COMBAT_DAMAGE
from ..hit_flash_model import HitFlashes, amount, parse_color
from .combat_events import CombatEventOverlay


def _rgb(sprite: Any) -> tuple[int, int, int]:
    c = sprite.color
    return (int(c[0]), int(c[1]), int(c[2]))


def _set_rgb(sprite: Any, rgb: tuple[int, int, int]) -> None:
    """Write the colour's RGB only: the alpha is the game's (arcade's RGBA ``color`` setter sets it too)."""
    alpha = sprite.color[3] if len(sprite.color) > 3 else None
    sprite.color = rgb if alpha is None else (*rgb, alpha)


class _Flashed:
    """A sprite being flashed: the RGB it had, and what this overlay last wrote (so others' changes are told apart)."""

    def __init__(self, sprite: Any) -> None:
        self.sprite, self.base = sprite, _rgb(sprite)
        self.rgb: tuple[int, int, int] | None = None
        self.flash: tuple[int, int, int, float] | None = None
        self.prior: Any = None  # (a mesh_flash the game had set: given back at the end)

    def apply(self, color: tuple[int, int, int], k: float) -> None:
        # The colour on the first frame, or one the game set since our last: that is its colour now. (A game that
        # sets exactly the RGB we last wrote can't be told apart: rare, and the flash then ends on the old base.)
        if self.rgb is None or _rgb(self.sprite) != self.rgb:
            self.base = _rgb(self.sprite)
        current = getattr(self.sprite, "mesh_flash", None)
        if self.flash is None or current != self.flash:
            self.prior = current
        (r, g, b), (cr, cg, cb) = self.base, color
        self.rgb = (round(r + (cr - r) * k), round(g + (cg - g) * k), round(b + (cb - b) * k))
        self.flash = (*color, k)
        _set_rgb(self.sprite, self.rgb)
        self.sprite.mesh_flash = self.flash

    def restore(self) -> None:
        if self.rgb is not None and _rgb(self.sprite) == self.rgb:
            _set_rgb(self.sprite, self.base)  # (still ours; if the game changed it, it stays the game's)
        if getattr(self.sprite, "mesh_flash", None) == self.flash:
            self.sprite.mesh_flash = self.prior


class HitFlashOverlay(CombatEventOverlay):
    """Flashes whoever was hit, from the combat events (config ``hit_flash``; off by default). It sets the sprite's
    ``mesh_flash`` (r, g, b, amount) for the HD-2D renderer, and tints a 2D sprite's own ``color`` toward the colour."""

    CONFIG_KEY = "hit_flash"
    EVENTS = (EVENT_COMBAT_DAMAGE,)

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.model = HitFlashes()
        self._flashed: dict[int, _Flashed] = {}

    def _reset(self) -> None:
        for flashed in self._flashed.values():
            flashed.restore()
        self._flashed = {}
        self.model.clear()

    def update(self, dt: float) -> None:
        if not self._enabled():
            self._unsubscribe()
            self._reset()
            return
        if self._track():  # the old room's flashes are gone
            self._reset()
        if not getattr(self.window, "paused", False):
            for key in self.model.advance(float(dt)):
                self._flashed.pop(key).restore()
        color = parse_color(getattr(self.window.engine_config, "hit_flash_color", None))
        for key, age in self.model.live.items():
            self._flashed[key].apply(color, amount(age))

    def _on_event(self, event: Any) -> None:
        if not self._enabled():
            return
        sprite = self._target(getattr(event, "payload", None) or {})
        if sprite is None:
            return
        key = id(sprite)
        if key not in self._flashed:
            self._flashed[key] = _Flashed(sprite)
        self.model.start(key)
