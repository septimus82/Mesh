"""A room's rain, snow or leaves shown by the game's flags (``show_when`` on a ``settings.particles`` effect, as a
structure's), followed live, and the rain's weather sound with it.

Headless: a stand-in window with the game's flag test (``get_flag``), its particle layer built on a stand-in GL
context (tests/test_scene_particles.py's), 2D (``environment_of(window).room.particles``) and HD-2D (its renderer's ``particles``),
and the audio manager on a stand-in backend that counts every player made and released (nothing is played aloud).
The real windows, a save loaded and a room re-entered: tests/test_particle_show_when_gpu.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.audio as audio_mod
import engine.project_ops as ops
from engine import authoring, optional_arcade
from engine import scene_particles as sp
from engine import sound_emitters as se
from engine.audio import AudioManager
from engine.environment import environment_of
from tests.test_audio_buses_and_scene_music import Backend
from tests.test_scene_particles import _GL_MODULE, _FakeGL
from tests.test_sound_emitters import _sprite

pytestmark = pytest.mark.fast

RAIN = "assets/ambience/rain_loop.wav"
GATED = [{"preset": "rain", "count": 3000, "show_when": {"forbid_flags": ["storm_over"]}}, {"preset": "wind"}]
SOUNDS = {"rain": RAIN, "rain_volume": 0.6}


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> Backend:
    fake = Backend()
    # (raising=False: with arcade blocked, MESH_TEST_BLOCK_ARCADE=1, its stand-in module has no stop_sound)
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "Sound", fake.sound, raising=False)
    monkeypatch.setattr(audio_mod.optional_arcade.arcade, "stop_sound", fake.stop, raising=False)
    monkeypatch.setattr(audio_mod, "resolve_path", lambda p: p)
    return fake


@pytest.fixture(autouse=True)
def stand_in_gl(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 2D room's layer is built with ``arcade.gl``'s buffer descriptions: the stand-in context's own."""
    monkeypatch.setattr(optional_arcade.arcade, "gl", _GL_MODULE, raising=False)


class _Renderer:
    """An HD-2D room's renderer as far as its weather goes: it keeps the room's particle layer (``particles``)."""

    def __init__(self) -> None:
        self.particles: Any = None

    def set_particles(self, effects: Any, bounds: Any = None) -> None:
        self.particles = sp.ParticleLayer(_FakeGL(fail_at=-1), tuple(effects), gl=_GL_MODULE, bounds=bounds) \
            if effects else None


def _window(flags: dict[str, bool], hd2d: bool = False) -> Any:
    player = _sprite(0, 0)  # (the listener)
    window = SimpleNamespace(hd2d_renderer=_Renderer() if hd2d else None, ctx=_FakeGL(fail_at=-1),
                             audio=AudioManager(), flags=flags,
                             scene_controller=SimpleNamespace(_find_player_sprite=lambda: player))
    window.get_flag = lambda name, default=False: bool(window.flags.get(name, default))
    return window


def _enter(window: Any, settings: dict[str, Any]) -> None:
    """The room loads: its particles (``configure``) and its sound (``reset``), as the scene loader does."""
    sp.configure(window, settings)
    se.reset(window, "room", settings)


def _layer(window: Any) -> Any:
    return window.hd2d_renderer.particles if window.hd2d_renderer is not None else environment_of(window).room.particles


def _shown(window: Any) -> list[bool]:
    return list(_layer(window).enabled)


def _run(window: Any, seconds: float, step: float = 1 / 60) -> None:
    """Game frames as the tick runs them: the audio manager's fades and the room's sound, then the particle refresh."""
    for _ in range(round(seconds / step)):
        window.audio.update(step)
        se.update(window, step)
        sp.refresh(window)


# ---------------------------------------------------------------- the setting
def test_show_when_parses_as_a_structures_and_decides_by_the_entities_flag_test() -> None:
    rain, wind = sp.parse_particles([{"preset": "rain", "show_when": {"require_flags": [" storm "],
                                                                      "forbid_flags": ["storm_over"]}}, {"preset": "wind"}])
    assert rain.show_when == (("storm",), ("storm_over",)) and wind.show_when == ((), ())
    assert sp.parse_particles([{"preset": "rain", "show_when": {}}])[0].show_when == ((), ())


@pytest.mark.parametrize("bad", ["storm", ["storm"], {"require": ["storm"]}, {"require_flags": "storm"},
                                 {"forbid_flags": [3]}, {"require_flags": [""]}])
def test_a_malformed_show_when_is_refused_naming_it(bad: object) -> None:
    with pytest.raises(sp.SceneParticlesError, match=r"particles\[1\]\.show_when"):
        sp.parse_particles([{"preset": "snow"}, {"preset": "rain", "show_when": bad}])


# ---------------------------------------------------------------- live, in 2D and HD-2D rooms
@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_entered_with_the_flag_set_the_rain_is_not_shown_from_its_first_frame(hd2d: bool) -> None:
    window = _window({"storm_over": True}, hd2d)
    sp.configure(window, {"particles": GATED})  # (no frame yet)
    assert _shown(window) == [False, True]  # the leaves have no show_when
    assert environment_of(window).room.particles_error is None


@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_a_flag_set_and_cleared_in_the_room_switches_it_within_a_frame(hd2d: bool) -> None:
    window = _window({}, hd2d)
    sp.configure(window, {"particles": GATED})
    layer = _layer(window)
    assert _shown(window) == [True, True]
    window.flags["storm_over"] = True
    sp.refresh(window)
    assert _shown(window) == [False, True] and _layer(window) is layer  # the same layer: nothing rebuilt
    window.flags["storm_over"] = False
    sp.refresh(window)
    assert _shown(window) == [True, True]


def test_require_flags_and_an_effect_authored_off() -> None:
    window = _window({})
    sp.configure(window, {"particles": [{"preset": "snow", "show_when": {"require_flags": ["winter"]}},
                                        {"preset": "rain", "enabled": False, "show_when": {"require_flags": ["winter"]}}]})
    assert _shown(window) == [False, False]
    window.flags["winter"] = True
    sp.refresh(window)
    assert _shown(window) == [True, False]  # one authored off stays off


def test_flags_unchanged_cost_a_few_reads_and_nothing_else() -> None:
    window = _window({})
    reads: list[str] = []
    get_flag = window.get_flag
    window.get_flag = lambda name, default=False: reads.append(name) or get_flag(name, default)
    sp.configure(window, {"particles": GATED})
    layer = _layer(window)
    layer.enabled[1] = False  # (anything that switched an effect: left alone while the flags stay as they were)
    reads.clear()
    for _ in range(10):
        sp.refresh(window)
    assert reads == ["storm_over"] * 10 and layer.enabled == [True, False]
    plain = _window({})
    plain.get_flag = lambda name, default=False: pytest.fail("a room without show_when reads no flag")
    sp.configure(plain, {"particles": [{"preset": "rain"}]})
    sp.refresh(plain)
    assert _shown(plain) == [True]


def test_a_flag_change_rewrites_only_the_effects_with_a_show_when() -> None:
    window = _window({})
    sp.configure(window, {"particles": GATED})
    layer = _layer(window)
    layer.set_enabled(1, False)  # (the leaves switched off by the layer's own switch: no show_when)
    window.flags["storm_over"] = True
    sp.refresh(window)
    assert layer.enabled == [False, False]
    window.flags["storm_over"] = False
    sp.refresh(window)
    assert layer.enabled == [True, False]  # the rain back; the leaves left as they were set


def test_a_save_loaded_or_the_room_entered_again_is_read_from_the_flags_alone() -> None:
    window = _window({})
    sp.configure(window, {"particles": GATED})
    window.flags = {"storm_over": True}  # a save loaded: the game's flags replaced, no hook
    sp.refresh(window)
    assert _shown(window) == [False, True]
    sp.configure(window, {"particles": [{"preset": "snow"}]})  # another room
    sp.configure(window, {"particles": GATED})  # back
    assert _shown(window) == [False, True]
    window.flags = {}  # an older save, before the storm was over
    sp.refresh(window)
    assert _shown(window) == [True, True]


def test_the_studio_editing_view_shows_it_as_authored() -> None:
    window = _window({"storm_over": True})
    window.studio = SimpleNamespace(mode="edit")
    sp.configure(window, {"particles": GATED})
    assert _shown(window) == [True, True]
    window.studio.mode = "play"
    sp.refresh(window)
    assert _shown(window) == [False, True]


# ---------------------------------------------------------------- the rain's sound follows its rain
@pytest.mark.parametrize("hd2d", [False, True], ids=["2d", "hd2d"])
def test_the_rain_sound_stops_with_its_rain_and_comes_back_with_it(backend: Backend, hd2d: bool) -> None:
    window = _window({}, hd2d)
    _enter(window, {"particles": GATED, "weather_sounds": SOUNDS})
    _run(window, 6.0)
    assert window.audio._loops["weather:rain"].volume == pytest.approx(0.6, abs=0.01)
    window.flags["storm_over"] = True  # e.g. waking up in the room
    _run(window, 2 / 60)
    assert "weather:rain" not in window.audio.loops()  # stopped the frame after the rain went, not eased out over seconds
    _run(window, 1.0)
    assert backend.playing(RAIN) == []  # released by the backend's stop (stop_sound): not paused
    assert [p.released for p in backend.players] == [True]
    window.flags["storm_over"] = False
    _run(window, 6.0)
    assert len(backend.playing(RAIN)) == 1 and len(backend.players) == 2  # once more, eased in: never per frame


def test_entered_with_the_flag_set_no_rain_is_heard(backend: Backend) -> None:
    window = _window({"storm_over": True})
    _enter(window, {"particles": GATED, "weather_sounds": SOUNDS})
    _run(window, 3.0)
    assert backend.players == []


def test_indoors_the_rain_heard_from_outside_follows_the_flags_too(backend: Backend) -> None:
    window = _window({})
    _enter(window, {"particles": GATED, "weather_exposure": "indoor",
                    "weather_sounds": {**SOUNDS, "indoors": True}})
    assert [e.preset for e in _layer(window).effects] == ["wind"]  # no rain falls in here
    _run(window, 8.0)
    assert window.audio._loops["weather:rain"].volume == pytest.approx(0.6 * se.INDOORS, abs=0.01)
    window.flags["storm_over"] = True
    _run(window, 1.0)
    assert backend.playing(RAIN) == []


def test_rain_without_show_when_still_eases_out(backend: Backend) -> None:
    window = _window({"storm_over": True})
    _enter(window, {"particles": [{"preset": "rain"}], "weather_sounds": SOUNDS})
    _run(window, 6.0)
    environment_of(window).room.particles.enabled[0] = False  # (the layer's own switch, as before)
    _run(window, 1.0)
    assert "weather:rain" in window.audio.loops()  # still fading out, as rain always has
    assert se.soundscape_of(window).rain_gated is False


# ---------------------------------------------------------------- authored as a room edit
def test_set_rain_takes_show_when_checks_it_and_clears_it() -> None:
    scene: dict[str, Any] = {"entities": [], "settings": {"particles": [{"preset": "snow"}]}}
    gate = {"forbid_flags": ["storm_over"]}
    rained = ops.set_rain(scene, "heavy", show_when=gate)
    assert rained["settings"]["particles"] == [{"preset": "rain", "count": 6000, "show_when": gate}, {"preset": "snow"}]
    assert ops.set_rain(rained, "light")["settings"]["particles"][0]["show_when"] == gate  # kept unless given
    for clear in (None, {}):
        assert "show_when" not in ops.set_rain(rained, "steady", show_when=clear)["settings"]["particles"][0]
    with pytest.raises(ops.OpError, match=r"particles\[0\]\.show_when\.forbid_flags must be a list"):
        ops.set_rain(scene, "steady", show_when={"forbid_flags": "storm_over"})
    with pytest.raises(ops.OpError, match="has no show_when"):
        ops.set_rain(rained, "off", show_when=gate)
    snow = ops.set_weather(scene, "snow", show_when={"require_flags": ["winter"]})
    assert snow["settings"]["particles"] == [{"preset": "snow", "show_when": {"require_flags": ["winter"]}}]
    with pytest.raises(ops.OpError, match="unknown keys"):
        ops.set_particles(scene, [{"preset": "rain", "show_when": {"when": ["x"]}}])


def test_studio_s_weather_panel_names_the_show_when_as_kept() -> None:
    scene: dict[str, Any] = {"entities": [], "settings": {}}
    rain = next(w for w in ops.weather_of(ops.set_rain(scene, "steady", show_when={"forbid_flags": ["storm_over"]}))
                if w["preset"] == "rain")
    assert rain["custom"] == ["show_when"] and rain["strength"] == "steady"  # "Kept as set: its own show_when."
    plain = next(w for w in ops.weather_of(ops.set_rain(scene, "steady")) if w["preset"] == "rain")
    assert plain["custom"] == []


def test_the_ai_tooling_sees_it_and_the_change_is_told_in_words() -> None:
    params = {d["op"]: [p["name"] for p in d["params"]] for d in authoring.describe()}
    assert "show_when" in params["set_rain"] and "show_when" in params["set_weather"]
    words = authoring._weather_words([{"preset": "rain", "count": 3000,
                                       "show_when": {"require_flags": ["storm"], "forbid_flags": ["storm_over"]}}])
    assert words == "rain x3000 (shown while storm set, storm_over clear)"
