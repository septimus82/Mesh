"""A scene change must not carry the last room's lighting into the next one.

Found by the capability lab (docs/reviews/milestone7_capability_lab.md): the lights an object carried
stayed behind, frozen where it was, in every later room, and a dark room's ambient darkened the next room.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from engine.config import load_config
from engine.lighting import LightManager
from engine.scene_lifecycle_controller import configure_scene_lighting

pytestmark = [pytest.mark.fast]


class _Lighting:
    def __init__(self) -> None:
        self.dynamic = ["torch from the last room"]
        self.tint = None

    def clear_dynamic_lights(self) -> None:
        self.dynamic = []

    def configure_scene_lights(self, _cfg) -> None:
        pass

    def configure_scene_occluders(self, _cfg) -> None:
        pass

    def set_ambient_tint(self, tint) -> None:
        self.tint = tuple(tint)


def _window(project_ambient=(255, 255, 255, 255)):
    return SimpleNamespace(lighting=_Lighting(), engine_config=SimpleNamespace(ambient_light_rgba=project_ambient))


def test_the_last_rooms_object_lights_are_dropped() -> None:
    window = _window()
    configure_scene_lighting(window, {"entities": [], "occluders": []}, {}, "next.json")
    assert window.lighting.dynamic == []


def test_a_room_without_its_own_ambient_gets_the_projects() -> None:
    window = _window(project_ambient=(200, 210, 220, 255))
    configure_scene_lighting(window, {"occluders": []}, {"ambient_light_rgba": [25, 25, 35, 255]}, "dark.json")
    assert window.lighting.tint == (25, 25, 35, 255)
    configure_scene_lighting(window, {"occluders": []}, {}, "next.json")
    assert window.lighting.tint == (200, 210, 220, 255)


def test_clear_dynamic_lights_forgets_every_handle() -> None:
    manager = object.__new__(LightManager)
    manager._dynamic_handles = [object(), object()]
    manager.clear_dynamic_lights()
    assert manager._dynamic_handles == []


# ---------------------------------------------------------------- lighting_shadows_mode: a word that isn't one
@pytest.fixture()
def warned(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the lighting warned of, as said."""
    import engine.lighting as lighting
    import engine.scene_lifecycle_controller as lifecycle

    said: list[str] = []
    monkeypatch.delenv("MESH_SHADOWS_MODE", raising=False)
    monkeypatch.setattr(lifecycle, "_MUSIC_WARNED", set())
    for module in (lighting, lifecycle):
        monkeypatch.setattr(module.logger, "warning", lambda msg, *a: said.append(msg % a))
    return said


def _project(word: str) -> SimpleNamespace:
    """A project whose config says ``word``, as the game starts it."""
    lighting = LightManager(MagicMock(), enabled=False, shadows_mode=word)
    return SimpleNamespace(lighting=lighting, engine_config=SimpleNamespace(lighting_shadows_mode=word))


def _enter(window: SimpleNamespace, name: str, **settings: object) -> str:
    configure_scene_lighting(window, {"occluders": [], "settings": settings}, settings, name)
    return window.lighting.shadows_mode


@pytest.mark.parametrize("word", ["sfot", "soft", "", 0, False, ["hard"]])
def test_an_unknown_shadow_word_in_a_room_is_reported_once_and_the_project_followed(warned: list[str], word: object) -> None:
    window = _project("none")
    assert _enter(window, "a.json", lighting_shadows_mode="hard") == "hard"
    for _ in range(3):
        assert _enter(window, "b.json", lighting_shadows_mode=word, lighting_shadow_softness="soft") == "none"
        assert window.lighting.shadow_softness == "soft", "the room's shadow edges were skipped"
    assert len(warned) == 1, warned
    assert all(part in warned[0] for part in ("b.json", "lighting_shadows_mode", repr(word), "none, hard, direct"))


def test_an_unknown_shadow_word_in_the_project_is_reported_once_and_means_no_shadows_in_every_room(warned: list[str]) -> None:
    window = _project("sfot")
    assert window.lighting.shadows_mode == "none"
    assert _enter(window, "a.json", lighting_shadows_mode="hard") == "hard"
    assert _enter(window, "b.json") == "none", "the last room's shadows stayed"
    assert len(warned) == 1 and "'sfot'" in warned[0] and "none, hard, direct" in warned[0], warned


@pytest.mark.parametrize("word", ["none", "hard", "direct", "HARD", " Direct "])
def test_every_spelling_of_the_three_shadow_words_is_taken_without_a_word(warned: list[str], word: str) -> None:
    window = _project(word)
    assert window.lighting.shadows_mode == word.strip().lower()
    assert _enter(window, "a.json", lighting_shadows_mode=word) == _enter(window, "b.json") == word.strip().lower()
    assert warned == []


def test_a_developers_shadow_override_beats_the_project_but_not_the_room(warned: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_SHADOWS_MODE", "direct")
    window = _project("hard")
    assert _enter(window, "a.json", lighting_shadows_mode="none") == "none"
    assert _enter(window, "b.json") == "direct"
    assert _enter(window, "c.json", lighting_shadows_mode="sfot") == "direct"
    assert len(warned) == 1


@pytest.mark.parametrize("word", ["none", "Hard", " DIRECT ", "sfot"])
def test_no_config_is_refused_for_its_shadow_word(tmp_path: Path, word: str) -> None:
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"lighting_shadows_mode": word}), encoding="utf-8")
    assert load_config(str(config)).lighting_shadows_mode == word
