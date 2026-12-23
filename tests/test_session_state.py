"""``engine.session_state.SessionState`` (TD4 X-d): what one play session keeps outside its game state. That a new
session starts with a fresh one is in test_session_reset.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.game_state_controller import reset_session
from engine.ui_overlays import hud
from engine.ui_overlays.demo_complete_overlay import maybe_trigger_demo_complete_endcap

pytestmark = pytest.mark.fast


def test_a_boss_seen_in_a_room_is_announced_again_after_a_boss_in_another_room() -> None:
    window = SimpleNamespace(player_hud=SimpleNamespace(enqueue_toast=lambda *_a, **_k: None))
    boss = {"id": "slime_king", "name": "Slime King", "tags": ["boss"]}
    shown = [hud.maybe_enqueue_boss_spawn_toast(window, boss, room) for room in ("a", "a", "b", "a")]
    assert shown == [True, False, True, True]


def test_the_demos_end_card_shows_once_a_session() -> None:
    window = SimpleNamespace(demo_complete_overlay=SimpleNamespace(show=lambda **_k: None))
    assert [maybe_trigger_demo_complete_endcap(window, previous=False, current=True) for _ in range(2)] == [True, False]


def test_a_reset_listener_that_raises_leaves_the_rest_of_the_reset_done() -> None:
    done: list[str] = []

    def broken() -> None:
        raise RuntimeError("a listener's bug")

    window: Any = SimpleNamespace(
        game_state_controller=SimpleNamespace(replace_state=lambda _d: done.append("state"), session_reset_listeners=[broken]),
        scene_controller=SimpleNamespace(drop_queued_changes=lambda: done.append("room change")),
        cutscene_controller=SimpleNamespace(stop=lambda: done.append("cutscene")),
        transition_fade_overlay=SimpleNamespace(reset=lambda: done.append("fade")),
        input=SimpleNamespace(release_all=lambda: done.append("keys")),
        player_hud=SimpleNamespace(clear_toasts=lambda: done.append("toasts")))
    with pytest.raises(RuntimeError):
        reset_session(window)
    assert done == ["state", "room change", "cutscene", "fade", "keys", "toasts"]
