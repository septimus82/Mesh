"""Hit flash: the pure timing model (a flash holds, then fades). Applying it is engine.ui_overlays.hit_flash."""

from __future__ import annotations

from typing import Any

SECONDS = 0.14  # a flash's life
HOLD = 0.35  # the share of it at full strength before it fades
DEFAULT_COLOR = (255, 80, 64)


def parse_color(raw: Any) -> tuple[int, int, int]:
    """``raw`` (config ``hit_flash_color``, ``[r, g, b]``) if valid, else DEFAULT_COLOR."""
    if isinstance(raw, (list, tuple)) and len(raw) == 3 and all(isinstance(v, int) and 0 <= v <= 255 for v in raw):
        return (raw[0], raw[1], raw[2])
    return DEFAULT_COLOR


def amount(age: float) -> float:
    """How much of the flash colour shows ``age`` s in: 1 while it holds, then down to 0 at SECONDS."""
    share = age / SECONDS
    return 0.0 if share >= 1.0 else 1.0 if share <= HOLD else (1.0 - share) / (1.0 - HOLD)


class HitFlashes:
    def __init__(self) -> None:
        self.live: dict[Any, float] = {}  # key -> age (s)

    def start(self, key: Any) -> None:
        self.live[key] = 0.0  # (a second hit restarts it)

    def advance(self, dt: float) -> list[Any]:
        """Age every flash; returns the keys that just ended."""
        for key in self.live:
            self.live[key] += dt
        done = [key for key, age in self.live.items() if age >= SECONDS]
        for key in done:
            del self.live[key]
        return done

    def clear(self) -> None:
        self.live = {}
