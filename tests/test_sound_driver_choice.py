"""E34: on Windows Mesh asks pyglet for DirectSound before XAudio2, whose mixer stalls while a room load holds Python,
and queues 2 s of sound ahead. ARCADE_SOUND_BACKENDS still decides, and a driver already chosen is left alone."""

from __future__ import annotations

import sys

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.integration]

pyglet = pytest.importorskip("pyglet")


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delitem(sys.modules, "pyglet.media", raising=False)
    monkeypatch.delenv("ARCADE_SOUND_BACKENDS", raising=False)
    monkeypatch.setattr(pyglet.options, "audio", ("xaudio2", "directsound", "openal", "pulse", "silent"))
    return monkeypatch


def test_windows_prefers_directsound_to_xaudio2(fresh: pytest.MonkeyPatch) -> None:
    optional_arcade._choose_sound_driver()
    order = list(pyglet.options.audio)
    assert order.index("directsound") < order.index("xaudio2")
    assert order[-1] == "silent"


def test_arcade_sound_backends_still_decides(fresh: pytest.MonkeyPatch) -> None:
    fresh.setenv("ARCADE_SOUND_BACKENDS", "xaudio2, silent")
    optional_arcade._choose_sound_driver()
    assert tuple(pyglet.options.audio) == ("xaudio2", "silent")


def test_a_driver_already_chosen_is_left_alone(fresh: pytest.MonkeyPatch) -> None:
    fresh.setitem(sys.modules, "pyglet.media", object())
    optional_arcade._choose_sound_driver()
    assert pyglet.options.audio[0] == "xaudio2"


def test_other_platforms_keep_pyglets_order(fresh: pytest.MonkeyPatch) -> None:
    fresh.setattr(sys, "platform", "linux")
    optional_arcade._choose_sound_driver()
    assert pyglet.options.audio[0] == "xaudio2"


def test_two_seconds_of_sound_queued_ahead() -> None:
    if not optional_arcade.has_arcade():
        pytest.skip("needs arcade")
    from pyglet.media.drivers.base import AbstractAudioPlayer

    assert AbstractAudioPlayer.audio_buffer_length >= optional_arcade.SOUND_BUFFER_SECONDS == 2.0
