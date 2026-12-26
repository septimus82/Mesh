"""Owner decision 2026-12-25: F6 does nothing in a finished game (a quick load beside the save key was one slip from
losing a whole session). It keeps quick-loading in ``mesh play`` and Mesh Studio's play-test (``mesh edit``); F9 loads and
F5 saves everywhere. A finished game that bound F6 to an action of its own still gets that action; the dead
``toggle_shadowmask`` line that older config.json files carry is not such a binding. Real keys, a real hidden window."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests.test_legacy_editor_gate_real_window import _close, _window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

KEY = optional_arcade.arcade.key
FLAG = "f6_probe"


def _press(window: Any, symbol: int) -> None:
    window.dispatch_event("on_key_press", symbol, 0)
    window.dispatch_event("on_key_release", symbol, 0)
    window.on_update(1 / 60)


def _launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None, **config: Any) -> Any:
    monkeypatch.delenv("MESH_LEGACY_EDITOR", raising=False)
    return _window(tmp_path, monkeypatch, mode, **config)


def _flag(window: Any) -> bool:
    return bool(window.game_state_controller.get_flag(FLAG))


def _saved_then_changed(window: Any) -> None:
    """The flag is set and quick-saved (F5), then cleared: a quick load would bring it back."""
    window.game_state_controller.set_flag(FLAG, True)
    _press(window, KEY.F5)
    window.game_state_controller.set_flag(FLAG, False)


@pytest.mark.parametrize("mode,loads", [(None, False), ("play", True), ("editor", True)],
                         ids=["finished game", "mesh play", "mesh edit (Studio's play-test)"])
def test_f6_quick_loads_only_in_a_developer_launch_and_f9_loads_everywhere(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None, loads: bool) -> None:
    window = _launch(tmp_path, monkeypatch, mode)
    try:
        _saved_then_changed(window)
        _press(window, KEY.F6)
        assert _flag(window) is loads
        window.game_state_controller.set_flag(FLAG, False)
        _press(window, KEY.F9)
        assert _flag(window) is True
    finally:
        _close(window)


@pytest.mark.parametrize("bindings,own", [({}, False), ({"toggle_shadowmask": ["F6"]}, False),
                                          ({"my_action": ["F6"]}, True),
                                          ({"toggle_shadowmask": ["F6"], "my_action": ["F6"]}, True),
                                          ({"attack": ["SPACE", "F6"], "toggle_shadowmask": ["F6"]}, True)],
                         ids=["no binding", "the dead shadow-mask line", "the game's own binding",
                              "the dead line and the game's binding", "the dead line and the player's Attack on F6"])
def test_a_finished_game_keeps_f6_only_for_a_binding_of_its_own(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bindings: dict[str, list[str]], own: bool) -> None:
    window = _launch(tmp_path, monkeypatch, None, input_bindings=bindings)
    try:
        _saved_then_changed(window)
        window.dispatch_event("on_key_press", KEY.F6, 0)
        assert (KEY.F6 in window.input_controller.manager.get_keys_down()) is own  # (the key reached the bindings)
        window.dispatch_event("on_key_release", KEY.F6, 0)
        assert _flag(window) is False  # (and never loaded)
        assert window.lighting.shadowmask_enabled is False  # (the dead line toggled nothing)
    finally:
        _close(window)


@pytest.mark.parametrize("mods", [0, KEY.MOD_SHIFT], ids=["F6", "Shift+F6"])
@pytest.mark.parametrize("bindings", [{"toggle_shadowmask": ["F6"]}, {"toggle_shadowmask": ["F6"], "my_action": ["F6"]},
                                      {"attack": ["SPACE", "F6"], "toggle_shadowmask": ["F6"]},
                                      {"toggle_shadowmask": [" f6"], "my_action": ["F6"]}],
                         ids=["only the dead line", "and the game's binding", "and the player's Attack",
                              "written by hand in lower case"])
def test_the_dead_shadow_mask_line_is_dropped_when_the_bindings_are_read(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bindings: dict[str, list[str]], mods: int) -> None:
    window = _launch(tmp_path, monkeypatch, None, input_bindings=bindings)
    try:
        assert "toggle_shadowmask" not in window.input_controller.manager.get_bindings()
        window.dispatch_event("on_key_press", KEY.F6, mods)
        window.on_update(1 / 60)
        window.dispatch_event("on_key_release", KEY.F6, mods)
        window.on_update(1 / 60)
        assert window.lighting.shadowmask_enabled is False
        assert not any("Shadow mask" in str(t) for t in window.player_hud.active_toasts())
    finally:
        _close(window)


def test_another_key_chosen_for_the_old_line_stays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    window = _launch(tmp_path, monkeypatch, None, input_bindings={"toggle_shadowmask": ["F6", "K"]})
    try:
        assert window.input_controller.manager.get_bindings()["toggle_shadowmask"] == [KEY.K]
    finally:
        _close(window)


@pytest.mark.parametrize("mode,loads", [(None, False), ("play", True), ("editor", True)],
                         ids=["finished game", "mesh play", "mesh edit (Studio's play-test)"])
def test_ctrl_f6_follows_f6(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None, loads: bool) -> None:
    window = _launch(tmp_path, monkeypatch, mode)
    try:
        _saved_then_changed(window)
        window.dispatch_event("on_key_press", KEY.F6, KEY.MOD_CTRL)
        window.dispatch_event("on_key_release", KEY.F6, KEY.MOD_CTRL)
        window.on_update(1 / 60)
        assert _flag(window) is loads
    finally:
        _close(window)
