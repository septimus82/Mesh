"""E34: on Windows Mesh puts DirectSound just before XAudio2 (whose mixer stalls while a room load holds Python), queues
2 s of sound ahead, and plays a volume as loud as XAudio2 did. A silent or custom driver order is left alone,
ARCADE_SOUND_BACKENDS decides when set, and a driver already chosen is not touched."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration]

pyglet = pytest.importorskip("pyglet")

PYGLET_DEFAULT = ("xaudio2", "directsound", "openal", "pulse", "silent")


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delitem(sys.modules, "pyglet.media", raising=False)
    monkeypatch.delenv("ARCADE_SOUND_BACKENDS", raising=False)
    monkeypatch.setattr(pyglet.options, "audio", PYGLET_DEFAULT)
    return monkeypatch


def test_directsound_moves_just_before_xaudio2(fresh: pytest.MonkeyPatch) -> None:
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == ("directsound", "xaudio2", "openal", "pulse", "silent")


@pytest.mark.parametrize("order", [("silent",), ("openal", "silent"), ("directsound", "xaudio2", "silent")])
def test_an_order_set_on_purpose_is_left_alone(fresh: pytest.MonkeyPatch, order: tuple[str, ...]) -> None:
    fresh.setattr(pyglet.options, "audio", order)
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == order


def test_silent_wins_over_arcade_sound_backends(fresh: pytest.MonkeyPatch) -> None:
    fresh.setattr(pyglet.options, "audio", ("silent",))
    fresh.setenv("ARCADE_SOUND_BACKENDS", "directsound,silent")
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == ("silent",)


def test_arcade_sound_backends_decides(fresh: pytest.MonkeyPatch) -> None:
    fresh.setenv("ARCADE_SOUND_BACKENDS", "xaudio2, silent")
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == ("xaudio2", "silent")


def test_a_driver_already_chosen_is_left_alone(fresh: pytest.MonkeyPatch) -> None:
    fresh.setitem(sys.modules, "pyglet.media", object())
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == PYGLET_DEFAULT


def test_other_platforms_keep_their_order(fresh: pytest.MonkeyPatch) -> None:
    fresh.setattr(sys, "platform", "linux")
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == PYGLET_DEFAULT


@pytest.mark.parametrize("gain, hundredths", [(1.0, 0), (0.5, -602), (0.25, -1204), (0.1, -2000), (0.0, -10000),
                                              (1e-9, -10000), (2.0, 0)])
def test_directsound_volume_is_xaudio2s(monkeypatch: pytest.MonkeyPatch, gain: float, hundredths: int) -> None:
    adaptation = SimpleNamespace(_gain2db=None, _db2gain=None)
    monkeypatch.setitem(sys.modules, "pyglet.media.drivers.directsound.adaptation", adaptation)
    optional_arcade._match_directsound_volume()
    assert adaptation._gain2db(gain) == hundredths
    assert adaptation._db2gain(-602) == pytest.approx(0.5, abs=1e-3)


def test_two_seconds_of_sound_queued_ahead() -> None:
    if not optional_arcade.has_arcade():
        pytest.skip("needs arcade")
    from pyglet.media.drivers.base import AbstractAudioPlayer

    assert AbstractAudioPlayer.audio_buffer_length >= optional_arcade.SOUND_BUFFER_SECONDS == 2.0


@pytest.mark.skipif(sys.platform != "win32",
                    reason="the driver order only changes on Windows: the default lane runs this on Windows")
def test_a_real_game_import_gets_directsound_with_xaudio2s_volume() -> None:
    script = textwrap.dedent("""
        import engine.game  # noqa: F401
        from pyglet.media import get_audio_driver
        driver = type(get_audio_driver()).__name__
        if driver == "DirectSoundDriver":
            from pyglet.media.drivers.directsound import adaptation
            assert adaptation._gain2db(0.5) == -602
        print(driver)
    """)
    env = {k: v for k, v in os.environ.items() if k != "ARCADE_SOUND_BACKENDS"}
    done = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1], env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    # (arcade rewrites pyglet.options.audio after the driver is chosen: the driver is what counts. A machine with no
    # sound device has neither, and gets the silent one.)
    assert done.stdout.strip().splitlines()[-1] in {"DirectSoundDriver", "SilentDriver"}
