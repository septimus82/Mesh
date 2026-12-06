"""A streamed sound that plays round without a gap at its join (imported only when pyglet plays sound)."""

from __future__ import annotations

import weakref
from typing import Any

from pyglet.media.codecs.base import AudioData, StreamingSource

from engine.swallowed_exceptions import _log_swallow

from .logging_tools import get_logger

logger = get_logger(__name__)

# The decoders that may be taken back to their start on the driver's worker thread. pyglet's FFmpeg decoder may not: the
# main thread fills its queue. It (and those not tried: GStreamer, PyOgg, CoreAudio) keeps pyglet's own looping.
_DECODERS = ("WaveSource", "WMFSource")
_SHORTEST_S = 0.05  # a shorter file would be read hundreds of times a second: pyglet's own looping


class LoopingSource(StreamingSource):
    """``source`` read round and round while ``loop`` is on: at its end it goes on from its start, inside one stream.

    pyglet's own looping stops the player at the end of the file and starts it again from the main thread, so a slow
    frame or a room load there is heard as silence. The driver's worker thread reads this one ahead instead, and the
    join needs nothing from the main thread.

    ponytail: up to about 2 s is read ahead (optional_arcade.SOUND_BUFFER_SECONDS), so a loop turned off within it
    plays once more to its end (and one turned on within it starts again pyglet's way)."""

    def __init__(self, source: Any, loop: bool) -> None:
        self._inner = source
        self.loop = bool(loop)
        self.heard = False  # it has given sound since it was last taken to a place
        self._failed = False
        self.audio_format, self.info, self._duration = source.audio_format, source.info, source.duration

    def get_audio_data(self, num_bytes: int, compensation_time: float = 0.0) -> AudioData | None:
        try:
            data = self._read(num_bytes)
            if data is None and self.loop:
                self._inner.seek(0.0)
                data = self._read(num_bytes)  # None (no sound in it at all): the stream ends
            self.heard = self.heard or (data is not None and data.length > 0)
            return data
        except Exception as exc:  # noqa: BLE001  # REASON: an error here would end the driver's worker, so all sound
            _log_swallow("AUDO-023", "engine.audio_loop: a sound can't be read on; its stream ends")
            if not self._failed:
                logger.error("A sound can't be read on, so it ends: %s", exc)
            self._failed = True
            return None

    def _read(self, num_bytes: int) -> AudioData | None:
        """The next of it, in whole frames: a damaged file's odd last bytes would shift all that follows into noise."""
        data: AudioData | None = self._inner.get_audio_data(num_bytes)
        whole = 0 if data is None else self._inner.audio_format.align(data.length)
        if data is None or whole == data.length:
            return data
        return AudioData(bytes(data.data)[:whole], whole) if whole else None

    def seek(self, timestamp: float) -> None:
        self.heard = False
        self._inner.seek(timestamp)


def seamless(sound: Any, loop: bool) -> Any:
    """Play ``sound`` (a streamed arcade Sound) silent, gapless at its join where its decoder allows; its player."""
    if type(sound.source).__name__ not in _DECODERS or sound.source.duration < _SHORTEST_S:
        return sound.play(volume=0.0, loop=loop)
    sound.source = LoopingSource(sound.source, loop)
    player = sound.play(volume=0.0, loop=loop)
    # pyglet holds sound to a wall clock (for video): it drops or repeats samples as the two drift, and after the
    # computer sleeps asks for all the sound it missed. A file's end used to reset that; an endless stream has none.
    audio = getattr(player, "_audio_player", None)
    if audio is not None:
        audio.get_audio_time_diff = lambda _audio_time: (0, False)
    held = weakref.ref(player)  # (its handlers hold no cycle)

    def on_eos() -> None:
        kept = held()
        if kept is not None:
            # Restarted, a stream with no sound (a file gone, or empty) ends at once: pyglet would restart it for ever.
            kept.loop = kept.loop and kept.source is not None and kept.source.heard
            type(kept).on_eos(kept)

    def on_driver_reset() -> None:
        kept = held()
        if kept is not None:
            type(kept).on_driver_reset(kept)
            if kept.loop:  # the sound device came back: pyglet's player never reads on (a file's end used to free it)
                kept.seek(0.0)

    player.on_eos, player.on_driver_reset = on_eos, on_driver_reset
    return player
