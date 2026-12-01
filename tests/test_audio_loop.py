"""E32: music and ambience go round without a gap, and without the main thread. Headless; nothing is played aloud."""

from __future__ import annotations

import gc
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


def _wav(path: Path, frames: int = 4411, rate: int = 44100) -> tuple[str, bytes]:
    pcm = b"".join((i % 30000 + 1).to_bytes(2, "little") for i in range(frames))  # no two frames nearby are alike
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(rate)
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
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "stop_sound", _stop)
    monkeypatch.setattr(audio_mod, "resolve_path", lambda p: p)
    yield driver
    driver.delete()


@pytest.mark.parametrize("frames", [1, 700, 4411])
@pytest.mark.parametrize("ask", [1024, 4410, 32768])
def test_the_join_holds_every_sample_and_nothing_else(tmp_path: Path, frames: int, ask: int) -> None:
    path, pcm = _wav(tmp_path / "t.wav", frames)
    source = LoopingSource(WaveSource(path), True)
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


def test_a_decoder_that_fails_at_the_join_ends_the_stream_instead_of_the_driver_s_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken:
        audio_format, info, duration = None, None, 1.0

        def get_audio_data(self, _n: int) -> AudioData | None:
            return None

        def seek(self, _t: float) -> None:
            raise OSError("gone")

    said: list[str] = []
    monkeypatch.setattr("engine.audio_loop.logger.error", lambda text, *_a: said.append(text))
    assert LoopingSource(Broken(), True).get_audio_data(1024) is None and len(said) == 1
    empty = Broken()
    empty.seek = lambda _t: None  # type: ignore[method-assign]
    assert LoopingSource(empty, True).get_audio_data(1024) is None  # no sound in it: no endless search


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


def test_a_decoder_fed_by_the_main_thread_keeps_pyglets_looping() -> None:
    class FFmpegSource(WaveSource):
        def __init__(self) -> None:
            pass

    played: list[dict[str, Any]] = []
    source = FFmpegSource()
    sound = SimpleNamespace(source=source, play=lambda **kw: played.append(kw))
    seamless(sound, True)
    assert sound.source is source and played == [{"volume": 0.0, "loop": True}]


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
