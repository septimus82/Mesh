"""A streamed sound that plays round without a gap at its join (imported only when pyglet plays sound)."""

from __future__ import annotations

from typing import Any

from pyglet.media.codecs.base import AudioData, StreamingSource

from engine.swallowed_exceptions import _log_swallow

from .logging_tools import get_logger

logger = get_logger(__name__)

# The decoders that may be taken back to their start on the driver's worker thread. pyglet's FFmpeg decoder may not: the
# main thread fills its queue. It (and those not tried: GStreamer, PyOgg, CoreAudio) keeps pyglet's own looping.
_DECODERS = ("WaveSource", "WMFSource")


class LoopingSource(StreamingSource):
    """``source`` read round and round while ``loop`` is on: at its end it goes on from its start, inside one stream.

    pyglet's own looping stops the player at the end of the file and starts it again from the main thread, so a slow
    frame or a room load there is heard as silence. The driver's worker thread reads this one ahead instead, and the
    join needs nothing from the main thread.

    ponytail: up to about a second is read ahead, so a loop turned off within it plays once more to its end."""

    def __init__(self, source: Any, loop: bool) -> None:
        self._inner = source
        self.loop = bool(loop)
        self.audio_format, self.info, self._duration = source.audio_format, source.info, source.duration

    def get_audio_data(self, num_bytes: int, compensation_time: float = 0.0) -> AudioData | None:
        data = self._inner.get_audio_data(num_bytes)
        if data is not None or not self.loop:
            return data
        try:
            self._inner.seek(0.0)
            return self._inner.get_audio_data(num_bytes)  # None (no sound in it at all): the stream ends
        except Exception as exc:  # noqa: BLE001  # REASON: an error here would end the driver's worker, so all sound
            _log_swallow("AUDO-023", "engine.audio_loop can't go back to the start", once=True)
            logger.error("A sound can't go on from its start (it restarts with a gap): %s", exc)
            return None  # the stream ends; the player restarts it the old way

    def seek(self, timestamp: float) -> None:
        self._inner.seek(timestamp)


def seamless(sound: Any, loop: bool) -> Any:
    """Play ``sound`` (a streamed arcade Sound) silent, gapless at its join where its decoder allows; its player."""
    if type(sound.source).__name__ not in _DECODERS:
        return sound.play(volume=0.0, loop=loop)
    sound.source = LoopingSource(sound.source, loop)
    player = sound.play(volume=0.0, loop=loop)
    # pyglet holds sound to a wall clock (for video): it drops or repeats samples as the two drift, and after the
    # computer sleeps asks for all the sound it missed. A file's end used to reset that; an endless stream has none.
    audio = getattr(player, "_audio_player", None)
    if audio is not None:
        audio.get_audio_time_diff = lambda _audio_time: (0, False)
    return player
