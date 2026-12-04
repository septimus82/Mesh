"""Floating damage numbers: the pure model (spawn, stagger, rise, fade, expiry). Drawing is engine.ui_overlays.damage_numbers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SECONDS = 0.9  # a number's life
MAX_ITEMS = 64
RISE = 46.0  # px it floats up over its life
SIZE, CRIT_SIZE, MISS_SIZE = 20.0, 26.0, 16.0
DEFAULT_COLORS = {"normal": (255, 255, 255), "crit": (255, 214, 92), "taken": (255, 96, 80)}


def parse_colors(raw: Any) -> dict[str, tuple[int, int, int]]:
    """DEFAULT_COLORS with the valid ``[r, g, b]`` entries of ``raw`` (config ``damage_number_colors``) laid over them."""
    out = dict(DEFAULT_COLORS)
    for key, value in (raw if isinstance(raw, dict) else {}).items():
        ok = isinstance(value, (list, tuple)) and len(value) == 3 and all(isinstance(v, int) and 0 <= v <= 255 for v in value)
        if key in out and ok:
            out[key] = (value[0], value[1], value[2])
    return out


@dataclass
class FloatingNumber:
    text: str
    x: float  # screen px, where it started
    y: float
    size: float
    color: tuple[int, int, int]
    age: float = 0.0

    def pose(self) -> tuple[float, float, float, int]:
        """(x, y, size, alpha) now: lands big and settles, rises with ease-out, fades over its last 35%."""
        share = min(1.0, self.age / SECONDS)
        pop = 1.0 + 0.5 * max(0.0, 1.0 - self.age / 0.12)
        alpha = int(255 * min(1.0, (1.0 - share) / 0.35))
        return self.x, self.y + RISE * (1 - (1 - share) ** 2), self.size * pop, alpha


class DamageNumbers:
    def __init__(self, colors: dict[str, tuple[int, int, int]] | None = None) -> None:
        self.colors = colors or dict(DEFAULT_COLORS)
        self.items: list[FloatingNumber] = []
        self._spawned = 0

    def spawn(self, rect: tuple[float, float, float, float], amount: float, *, crit: bool = False, taken: bool = False,
              miss: bool = False, text: str | None = None, color: tuple[int, int, int] | None = None) -> FloatingNumber:
        """A number above ``rect`` (left, bottom, right, top; screen px); simultaneous ones stagger by 12 px over 3 slots.
        ``text`` / ``color``: shown instead of the amount / the colour it would take (a coin's "+10")."""
        text = text if text is not None else "Miss" if miss else str(max(1, round(amount)))
        size = MISS_SIZE if miss else CRIT_SIZE if crit else SIZE
        color = color or self.colors["taken" if taken else "crit" if crit else "normal"]
        item = FloatingNumber(text, (rect[0] + rect[2]) / 2 + (self._spawned % 3 - 1) * 12, rect[3] - 6, size, color)
        self._spawned += 1
        self.items.append(item)
        del self.items[:-MAX_ITEMS]  # (bounded whatever happens to the overlay)
        return item

    def advance(self, dt: float) -> None:
        for n in self.items:
            n.age += dt
        self.items = [n for n in self.items if n.age < SECONDS]

    def clear(self) -> None:
        self.items = []
