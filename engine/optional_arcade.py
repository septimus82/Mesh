from __future__ import annotations

import math
import os
import sys
from typing import TYPE_CHECKING, Any

from .dpi_bootstrap import apply_pyglet_dpi_scaling, set_process_dpi_unaware

# Must run before ``import arcade`` (pyglet sets per-monitor DPI awareness at import).
set_process_dpi_unaware()

from . import arcade_fallback  # noqa: E402 # REASON: DPI bootstrap must precede pyglet import

# Sound that a room load can't stall (E34). pyglet picks its audio driver the moment arcade imports pyglet.media,
# before arcade's own ARCADE_SOUND_BACKENDS handling runs. XAudio2 (pyglet's Windows default) calls back into Python
# on its mixing thread every 10 ms, so all sound stops whenever loading holds Python. DirectSound's mixer never waits
# for Python: pyglet's own thread keeps a buffer ahead of it. So on Windows DirectSound goes just before XAudio2 in
# whatever order is set; an order without both (a test's silent driver) is left as it is. ARCADE_SOUND_BACKENDS, if
# set, decides the order (arcade documents it, but applies it too late to count).
SOUND_BUFFER_SECONDS = 2.0  # sound queued ahead of the speaker: longer than a slow room load holds Python


def _choose_sound_driver() -> None:
    if sys.platform != "win32" or "pyglet.media" in sys.modules:
        return
    try:
        import pyglet
    except ImportError:  # (no pyglet: the headless arcade shim, which has no sound)
        return
    if tuple(pyglet.options.audio) == ("silent",):  # tests and tools that promise no sound, whatever else is set
        return
    chosen = os.environ.get("ARCADE_SOUND_BACKENDS")
    order = [name.strip() for name in chosen.split(",") if name.strip()] if chosen else list(pyglet.options.audio)
    if not chosen and "directsound" in order and "xaudio2" in order and order.index("xaudio2") < order.index(
            "directsound"):
        order.remove("directsound")
        order.insert(order.index("xaudio2"), "directsound")
    pyglet.options.audio = tuple(order)


def _gain_to_hundredths_db(gain: float) -> int:
    """A volume (0..1, amplitude) as DirectSound's hundredths of a dB: 0.5 is -6 dB, as XAudio2 plays it."""
    if gain <= 0:
        return -10000
    return max(-10000, min(int(round(2000 * math.log10(min(gain, 1.0)))), 0))


def _match_directsound_volume() -> None:
    """pyglet's DirectSound driver turns a volume into 1000 * log2(gain) hundredths of a dB (0.5 -> -10 dB), quieter
    than XAudio2 plays the same volume (-6 dB). Mixes were made and heard under XAudio2: make DirectSound's the same."""
    adaptation = sys.modules.get("pyglet.media.drivers.directsound.adaptation")
    if adaptation is None:
        return
    setattr(adaptation, "_gain2db", _gain_to_hundredths_db)
    setattr(adaptation, "_db2gain", lambda db: 10 ** (db / 2000))


_choose_sound_driver()

_arcade: Any = None
_arcade_gl: Any = None
HAS_ARCADE = False
ARCADE_PROBLEM = ""  # why arcade couldn't be loaded: a game can't start then (engine.startup_errors.refuse_without_arcade)

try:  # pragma: no cover - exercised in headless tests
    import arcade as _arcade
    HAS_ARCADE = True
    ARCADE_PROBLEM = str(getattr(_arcade, "__mesh_headless_stub__", ""))  # (the CLI's own: mesh_cli.headless_arcade)
except Exception as exc:  # noqa: BLE001  # REASON: arcade import failures should fall back to the headless arcade shim
    _arcade = arcade_fallback
    HAS_ARCADE = False
    ARCADE_PROBLEM = f"{type(exc).__name__}: {exc}"

if HAS_ARCADE and not ARCADE_PROBLEM:
    import pyglet

    apply_pyglet_dpi_scaling(pyglet)  # (a native-pixels game: arcade's import has just set "stretch"; no window yet)
    try:
        import arcade.gl as _arcade_gl
    except ImportError:
        _arcade_gl = None
    from . import gl_checks

    gl_checks.install()  # (after arcade: whatever was set before pyglet loaded, and whoever loaded it)
    from pyglet.media.drivers.base import AbstractAudioPlayer

    # A game that asked for more (before importing the engine) keeps it.
    AbstractAudioPlayer.audio_buffer_length = max(AbstractAudioPlayer.audio_buffer_length, SOUND_BUFFER_SECONDS)
    _match_directsound_volume()

if TYPE_CHECKING:  # a type checker sees arcade's own types; at run time it's arcade or the headless shim, as found above
    import arcade
    import arcade.gl as arcade_gl
else:
    arcade = _arcade
    arcade_gl = _arcade_gl


def has_arcade() -> bool:
    return HAS_ARCADE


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
    pixelated: bool = False,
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
            **({"pixelated": True} if pixelated else {}),  # (hard pixels: pixel-art icons)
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
    "HAS_ARCADE",
    "draw_texture_rect_compat",
]
