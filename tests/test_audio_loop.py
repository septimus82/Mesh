"""E32: music and ambience go round without a gap, and without the main thread. Headless; nothing is played aloud."""

from __future__ import annotations

import gc
import io
import wave
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("pyglet")

import pyglet.media as media  # noqa: E402
from pyglet.media.codecs.base import AudioData  # noqa: E402
from pyglet.media.codecs.wave import WaveSource  # noqa: E402
from pyglet.media.drivers.base import SourcePrecisionBuffer  # noqa: E402
from pyglet.media.drivers.silent.adaptation import SilentDriver  # noqa: E402

import engine.audio as audio_mod  # noqa: E402
from engine.audio import AudioManager  # noqa: E402
from engine.audio_loop import LoopingSource, seamless  # noqa: E402

pytestmark = pytest.mark.fast


def _wav(path: Path, frames: int = 4411, channels: int = 1) -> tuple[str, bytes]:
    pcm = b"".join((i % 30000 + 1).to_bytes(2, "little") for i in range(frames * channels))  # nothing near is alike
    with wave.open(str(path), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(44100)
        f.writeframes(pcm)
    return str(path), pcm


@pytest.fixture
def tone(tmp_path: Path) -> tuple[str, bytes]:
    return _wav(tmp_path / "tone.wav")


class StandInSound:
    """arcade.Sound over pyglet's own Player, on a driver that plays nothing."""

    def __init__(self, path: Any, streaming: bool = True) -> None:
        self.source: Any = WaveSource(str(path))

    def play(self, volume: float = 1.0, loop: bool = False) -> Any:
        player = media.Player()
        player.volume, player.loop = volume, loop
        player.queue(self.source)
        player.play()
        return player


def _stop(player: Any) -> None:
    player.pause()
    player.delete()


@pytest.fixture
def silent(monkeypatch: pytest.MonkeyPatch) -> Any:
    driver = SilentDriver()
    monkeypatch.setattr("pyglet.media.player.get_audio_driver", lambda: driver)
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "Sound", StandInSound)
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "stop_sound", _stop, raising=False)
    monkeypatch.setattr(audio_mod, "resolve_path", lambda p: p)
    yield driver
    driver.delete()


@pytest.mark.parametrize("frames", [1, 700, 4411])
@pytest.mark.parametrize("ask", [1024, 4410, 32768])
def test_the_join_holds_every_sample_and_nothing_else(tmp_path: Path, frames: int, ask: int) -> None:
    path, pcm = _wav(tmp_path / "t.wav", frames)
    # (read from memory: a file of one frame is taken back to its start 196,000 times below, each a call to the disk)
    source = LoopingSource(WaveSource(path, file=io.BytesIO(Path(path).read_bytes())), True)
    buffer = SourcePrecisionBuffer(source)  # as every driver reads a source
    got = b"".join(bytes(buffer.get_audio_data(ask).data) for _ in range(12))
    assert len(got) == 12 * ask and got == (pcm * (len(got) // len(pcm) + 1))[: len(got)]


def test_off_it_plays_to_its_end_and_stops(tone: tuple[str, bytes]) -> None:
    source = LoopingSource(WaveSource(tone[0]), False)
    assert source.get_audio_data(1 << 20).length == len(tone[1]) and source.get_audio_data(1024) is None
    source.loop = True  # turned on at its end: it goes on
    assert bytes(source.get_audio_data(1024).data) == tone[1][:1024]
    source.loop = False  # and off again: to this pass's end
    assert source.get_audio_data(1 << 20).length == len(tone[1]) - 1024 and source.get_audio_data(1024) is None


class Broken:
    """A decoder that has come to its end and can't go back (or fails while reading: ``fails``)."""

    audio_format, info, duration = None, None, 1.0
    fails = "seek"

    def get_audio_data(self, _n: int) -> AudioData | None:
        if self.fails == "read":
            raise OSError("gone")
        return None

    def seek(self, _t: float) -> None:
        if self.fails == "seek":
            raise OSError("gone")


@pytest.mark.parametrize("fails", ["seek", "read", "nothing, but holds no sound"])
def test_a_decoder_that_fails_ends_the_stream_instead_of_the_drivers_worker(fails: str) -> None:
    broken = Broken()
    broken.fails = fails
    assert LoopingSource(broken, True).get_audio_data(1024) is None


@pytest.mark.parametrize(("channels", "cut"), [(1, 1), (2, 1), (2, 2), (2, 3)])
def test_a_file_cut_mid_frame_loops_on_its_whole_frames(tmp_path: Path, channels: int, cut: int) -> None:
    """Its odd last bytes, joined to the next pass, turned that pass into full-scale noise."""
    path, _ = _wav(tmp_path / "t.wav", 4000, channels=channels)
    whole = Path(path).read_bytes()
    Path(path).write_bytes(whole[:-cut])
    pcm = whole[44 : -(2 * channels)]
    source = LoopingSource(WaveSource(path), True)
    buffer = SourcePrecisionBuffer(source)
    got = b"".join(bytes(buffer.get_audio_data(4096).data) for _ in range(12))
    assert got == (pcm * 8)[: len(got)] and len(got) > 2 * len(pcm)


def test_it_is_the_files_sound_in_every_other_way(tone: tuple[str, bytes]) -> None:
    inner = WaveSource(tone[0])
    source = LoopingSource(inner, True)
    assert (source.duration, source.audio_format) == (inner.duration, inner.audio_format) and source.duration > 0.0
    source.seek(0.05)
    assert bytes(source.get_audio_data(1024).data) == tone[1][2205 * 2 : 2205 * 2 + 1024]


@pytest.mark.parametrize("bus", ["music", "ambience"])
def test_music_and_ambience_go_round_while_the_main_thread_does_nothing(
    silent: Any, tone: tuple[str, bytes], bus: str
) -> None:
    audio = AudioManager()
    if bus == "music":
        audio.play_music(tone[0])
        track = audio._music_track
    else:
        assert audio.play_loop("k", tone[0])
        track = audio._loops["k"]
    assert track is not None
    track.player.pause()  # off the driver's worker, so that only this test reads it
    seeks: list[float] = []
    inner = track.player.source._inner
    seek = inner.seek
    inner.seek = lambda t: (seeks.append(t), seek(t))
    driver_player = track.player._audio_player
    # What the driver's worker does, seen from here: 5 s of sound asked for, 50 passes of a 0.1 s file.
    got = b"".join(bytes(driver_player._get_and_compensate_audio_data(44100, 0).data) for _ in range(10))
    start = (tone[1] * 2).index(got[:64])
    whole = tone[1] * (len(got) // len(tone[1]) + 2)
    assert got == whole[start : start + len(got)] and len(seeks) >= 49
    assert not driver_player._exhausted
    audio.shutdown()


def test_the_wall_clock_never_makes_it_drop_or_repeat_sound(silent: Any, tone: tuple[str, bytes]) -> None:
    """pyglet would ask for 8 hours of sound at once after the computer slept 8 hours."""
    player = seamless(StandInSound(tone[0]), True)
    try:
        player.pause()  # off the driver's worker
        asked: list[int] = []
        driver_player = player._audio_player
        driver_player._get_audio_data = lambda size: asked.append(size)
        player._timer.set_time(8 * 3600.0)
        driver_player._get_and_compensate_audio_data(4096, 0)
        assert asked == [4096]
    finally:
        _stop(player)


def test_asked_again_without_loop_the_same_track_ends(silent: Any, tone: tuple[str, bytes]) -> None:
    audio = AudioManager()
    audio.play_music(tone[0])
    player = audio._music_track.player
    assert player.loop and player.source.loop
    audio.transition_music(tone[0], loop=False)
    assert audio._music_track.player is player and not player.loop and not player.source.loop
    audio.transition_music(tone[0], loop=True)
    assert player.loop and player.source.loop
    audio.shutdown()


@pytest.mark.parametrize("bus", ["music", "ambience"])
def test_played_once_it_ends_at_its_end(silent: Any, tone: tuple[str, bytes], bus: str) -> None:
    audio = AudioManager()
    if bus == "music":
        audio.play_music(tone[0], loop=False)
        player = audio._music_track.player
    else:
        audio.play_loop("k", tone[0], loop=False)
        player = audio._loops["k"].player
    player.pause()
    assert not player.loop and player._audio_player._pseudo_write_cursor == len(tone[1])  # read once, to its end
    assert player._audio_player._get_audio_data(4096) is None
    audio.shutdown()


def test_after_the_sound_device_came_back_it_plays_on(silent: Any, tone: tuple[str, bytes]) -> None:
    player = seamless(StandInSound(tone[0]), True)
    player.pause()
    state = vars(player._audio_player)
    resets: list[int] = []  # (XAudio2's leaves a player that never reads on)
    state["on_driver_reset"] = lambda: (resets.append(1), state.update(_pseudo_write_cursor=10**9))
    player.loop = False  # played once: as pyglet does it
    player.dispatch_event("on_driver_reset")
    assert resets == [1] and state["_pseudo_write_cursor"] == 10**9
    player.loop = True
    player.dispatch_event("on_driver_reset")
    assert resets == [1, 1] and state["_pseudo_write_cursor"] < 10**6 and player.volume == 0.0
    state.pop("on_driver_reset")
    gone = weakref.ref(player)
    _stop(player)
    del player
    assert gone() is None  # at once: its handler holds no cycle


@pytest.mark.parametrize("after", [0, 1])
def test_a_sound_that_can_not_be_read_any_more_ends_instead_of_freezing_the_game(
    silent: Any, tone: tuple[str, bytes], monkeypatch: pytest.MonkeyPatch, after: int
) -> None:
    """XAudio2 says a stream with nothing in it ended as soon as it is started, so pyglet restarted it for ever."""
    said: list[str] = []
    monkeypatch.setattr("engine.audio_loop.logger.error", lambda text, *_a: said.append(text))
    player = seamless(StandInSound(tone[0]), True)
    player.pause()
    inner, audio_player, ends = player.source._inner, player._audio_player, [1]
    read, reads = inner.get_audio_data, [0]

    def gone(size: int) -> AudioData | None:
        reads[0] += 1
        if reads[0] > after:
            raise OSError("the drive is gone")
        return read(size)

    inner.get_audio_data = gone
    prefill = audio_player.prefill_audio

    def eager() -> None:
        prefill()
        prefill()  # (what is left of it, then its end)
        if audio_player._exhausted:
            ends.append(1)

    audio_player.prefill_audio = eager
    player.play()
    player.pause()
    for _ in range(50):
        if not ends:
            break
        ends.pop()
        player._playing = True
        player.dispatch_event("on_eos")
    assert not ends and player.source is None and not player.loop and len(said) == 1


@pytest.mark.parametrize("packet", [None, b""])
def test_an_empty_sound_is_not_started_again(silent: Any, tone: tuple[str, bytes], packet: bytes | None) -> None:
    """A header and no sound (pyglet restarted that for ever too), and a decoder that gives empty packets."""
    sound = StandInSound(tone[0])
    sound.source.get_audio_data = lambda _size: None if packet is None else AudioData(packet, 0)
    player = seamless(sound, True)
    player.pause()
    player.dispatch_event("on_eos")
    assert player.source is None and not player.loop


def test_played_once_it_is_not_started_again(silent: Any, tone: tuple[str, bytes]) -> None:
    player = seamless(StandInSound(tone[0]), False)
    player.pause()
    player.dispatch_event("on_eos")
    assert player.source is None and not player.loop


def test_turned_on_again_after_its_last_sound_was_read_it_starts_again(silent: Any, tone: tuple[str, bytes]) -> None:
    player = seamless(StandInSound(tone[0]), False)
    player.pause()
    assert player._audio_player._get_audio_data(4096) is None  # all of it read
    player.loop = player.source.loop = True
    player.dispatch_event("on_eos")
    assert player.loop and player.source is not None
    assert bytes(player.source._inner.get_audio_data(64).data) == tone[1][:64]
    _stop(player)


class _Decoder:
    """A stand-in decoder under any class name."""

    audio_format, info, duration, is_player_source = None, None, 1.0, False


class _Player:
    """A stand-in player (no driver)."""


@pytest.mark.parametrize(
    ("decoder", "seconds", "wrapped"),
    [("WaveSource", 1.0, True), ("WMFSource", 1.0, True), ("FFmpegSource", 1.0, False), ("GStreamerSource", 1.0, False),
     ("WaveSource", 0.01, False)],
)
def test_which_files_it_loops_itself(decoder: str, seconds: float, wrapped: bool) -> None:
    """MP3 and OGG on Windows are WMFSource. FFmpeg's queue is filled by the main thread, so pyglet loops that."""
    source = type(decoder, (_Decoder,), {})()
    source.duration = seconds
    played: list[dict[str, Any]] = []
    sound = SimpleNamespace(source=source, play=lambda **kw: played.append(kw) or _Player())
    seamless(sound, True)
    assert played == [{"volume": 0.0, "loop": True}]
    assert isinstance(sound.source, LoopingSource) is wrapped and (wrapped or sound.source is source)


def test_released_it_holds_nothing(silent: Any, tone: tuple[str, bytes]) -> None:
    audio = AudioManager()
    inner = []
    for i in range(20):
        audio.transition_music(tone[0] if i % 2 else "", fade_out_s=0.0, fade_in_s=0.0)
        if audio._music_track is not None:
            inner.append(weakref.ref(audio._music_track.player.source._inner))
    audio.shutdown()
    gc.collect()
    assert len(inner) == 10 and [r for r in inner if r() is not None] == []
    assert not silent.worker.players
