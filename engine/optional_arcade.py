from __future__ import annotations

import os
import sys
from typing import Any

from .dpi_bootstrap import set_process_dpi_unaware

# Must run before ``import arcade`` (pyglet sets per-monitor DPI awareness at import).
set_process_dpi_unaware()

from . import arcade_fallback  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import

# Sound that a room load can't stall (E34). pyglet picks its audio driver the moment arcade imports pyglet.media,
# before arcade's own ARCADE_SOUND_BACKENDS handling runs. XAudio2 (the Windows default) calls back into Python on
# its mixing thread every 10 ms, so all sound stops whenever loading holds Python. DirectSound's mixer never waits
# for Python: pyglet's own thread keeps a buffer ahead of it. ARCADE_SOUND_BACKENDS, if set, still decides.
WINDOWS_SOUND_DRIVERS = "openal,directsound,xaudio2,silent"
SOUND_BUFFER_SECONDS = 2.0  # sound queued ahead of the speaker: longer than a slow room load holds Python


def _choose_sound_driver() -> None:
    if sys.platform != "win32" or "pyglet.media" in sys.modules:
        return
    try:
        import pyglet
    except Exception:  # noqa: BLE001  # REASON: no pyglet means the headless arcade shim, which has no sound
        return
    order = os.environ.get("ARCADE_SOUND_BACKENDS") or WINDOWS_SOUND_DRIVERS
    pyglet.options.audio = tuple(name.strip() for name in order.split(",") if name.strip())


_choose_sound_driver()

_arcade: Any = None
_arcade_gl: Any = None
HAS_ARCADE = False

try:  # pragma: no cover - exercised in headless tests
    import arcade as _arcade
    HAS_ARCADE = True
except Exception:  # noqa: BLE001  # REASON: arcade import failures should fall back to the headless arcade shim
    _arcade = arcade_fallback
    HAS_ARCADE = False

if HAS_ARCADE:
    try:
        import arcade.gl as _arcade_gl
    except ImportError:
        _arcade_gl = None
    try:
        from pyglet.media.drivers.base import AbstractAudioPlayer

        # A game that asked for more (before importing the engine) keeps it.
        AbstractAudioPlayer.audio_buffer_length = max(AbstractAudioPlayer.audio_buffer_length, SOUND_BUFFER_SECONDS)
    except Exception:  # noqa: BLE001  # REASON: a pyglet without this class keeps its own buffer
        pass

arcade: Any = _arcade
arcade_gl: Any = _arcade_gl


def has_arcade() -> bool:
    return HAS_ARCADE


def has_arcade_gl() -> bool:
    return arcade_gl is not None


def gui() -> Any:
    """``arcade.gui``, imported on first use: only the Studio editor needs it, and it
    requires real arcade (it is absent in the headless fallback)."""
    import arcade.gui as _gui

    return _gui


def draw_texture_rect_compat(
    center_x: float,
    center_y: float,
    width: float,
    height: float,
    texture: Any,
    *,
    angle: float = 0.0,
    alpha: int = 255,
) -> None:
    """Draw ``texture`` centered at ``(center_x, center_y)`` with the given size.

    Arcade 3 removed ``arcade.draw_texture_rectangle`` in favour of
    ``draw_texture_rect(texture, rect)`` (rect via ``arcade.XYWH``). This shim
    prefers the Arcade-3 API and falls back to the legacy call (still defined by
    the headless arcade stub) so headless render paths keep working. Centralising
    the getattr dance keeps every call site off the removed bare attribute.
    """
    backend = arcade
    if backend is None:
        return
    draw_rect = getattr(backend, "draw_texture_rect", None)
    xywh = getattr(backend, "XYWH", None)
    if callable(draw_rect) and callable(xywh):
        draw_rect(
            texture,
            xywh(float(center_x), float(center_y), float(width), float(height)),
            angle=float(angle),
            alpha=int(alpha),
        )
        return
    legacy = getattr(backend, "draw_texture_rectangle", None)
    if callable(legacy):
        legacy(
            float(center_x),
            float(center_y),
            float(width),
            float(height),
            texture,
            angle=float(angle),
            alpha=int(alpha),
        )


__all__ = [
    "arcade",
    "arcade_gl",
    "has_arcade",
    "has_arcade_gl",
    "HAS_ARCADE",
    "draw_texture_rect_compat",
]
