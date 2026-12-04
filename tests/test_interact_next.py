"""#806 E47: interact_next (R / gamepad RB) moves E's target through the things in reach.

Two things on the same side of the player (a bed with a chest at its foot) used to leave one of them unusable: E
always took the natural pick (priority, facing, distance, id). Now interact_next cycles E through every candidate in
reach, the choice holds while that set stays in reach and resets when it changes, and the prompt says "R next".
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import arcade_fallback, interaction
from engine.behaviours.player_controller import PlayerController
from engine.input import InputManager
from engine.input_controller import map_gamepad_state, read_gamepad_state
from engine.interaction import (
    cycle_interaction,
    get_interact_prompt,
    perform_interaction,
    resolve_interaction_candidate,
    select_interaction_candidate,
)
from tests._typing import as_any

pytestmark = [pytest.mark.fast]

KEY_E, KEY_R, KEY_F = 101, 114, 102


class _Use:
    def __init__(self, label: str, calls: list[str]) -> None:
        self.interact_label = label
        self.calls = calls

    def on_interact(self, _window: Any, _actor: Any) -> None:
        self.calls.append(self.interact_label)


def _sprite(eid: str, x: float, y: float, calls: list[str] | None = None, **data: Any) -> SimpleNamespace:
    behaviours = [] if calls is None else [_Use(eid, calls)]
    return SimpleNamespace(mesh_id=eid, mesh_name=eid, mesh_tags=["npc"], mesh_entity_data={"id": eid, **data},
                           mesh_behaviours_runtime=behaviours, center_x=float(x), center_y=float(y),
                           width=16.0, height=16.0, visible=True)


class _Window:
    """A plain window (weakly referable and hashable, as GameWindow is: a SimpleNamespace is neither)."""

    def __init__(self, actor: Any, entities: list[Any], manager: InputManager | None = None) -> None:
        self.player = actor
        self.all_sprites = [actor, *entities]
        self.scene_controller = SimpleNamespace(_find_player_sprite=lambda: actor, all_sprites=self.all_sprites,
                                                solid_sprites=None)
        self.get_flag = lambda _name, default=False: default
        self.input = manager
        self.player_input_blocked = lambda: False
        self.is_input_locked = lambda: False
        self.dialogue_blocks_input = lambda: False
        self.move_entity_with_collision = lambda *_a, **_k: None


def _three() -> tuple[_Window, Any, list[Any], list[str]]:
    """Player at the origin facing right; bed (nearest), chest, lamp: all in reach, natural order bed, chest, lamp."""
    calls: list[str] = []
    actor = _sprite("player", 0, 0, facing="right")
    things = [_sprite("chest", 30, 0, calls), _sprite("bed", 20, 0, calls), _sprite("lamp", 40, 0, calls)]
    return _Window(actor, things), actor, things, calls


def _picked(window: Any) -> str:
    candidate = resolve_interaction_candidate(window)
    return "" if candidate is None else candidate.entity_id


def test_cycle_walks_the_natural_order_and_wraps() -> None:
    window, _actor, _things, _calls = _three()
    assert _picked(window) == "bed"
    order = [as_any(cycle_interaction(window)).entity_id for _ in range(4)]
    assert order == ["chest", "lamp", "bed", "chest"]
    assert _picked(window) == "chest"


def test_e_and_the_prompt_use_the_cycled_one() -> None:
    window, _actor, _things, calls = _three()
    cycle_interaction(window)
    assert perform_interaction(window) is True
    assert calls == ["chest"]
    assert as_any(resolve_interaction_candidate(window)).label == "chest"
    assert get_interact_prompt(window) == "E: Interact: chest · R next"  # (no input manager: the default key)


def test_choice_holds_while_turning_slightly_and_resets_when_the_set_changes() -> None:
    window, actor, things, _calls = _three()
    cycle_interaction(window)
    assert _picked(window) == "chest"
    actor.mesh_entity_data["facing"] = "up"  # (reorders the three by distance only: same set in reach)
    assert _picked(window) == "chest"
    bed = things[1]
    bed.center_x = 500.0  # (walks out of reach: the set changed)
    assert _picked(window) == "chest"  # (chest is the natural pick of the two left)
    bed.center_x = 20.0  # (back: the same three as when R was pressed, but the choice was forgotten)
    assert _picked(window) == "bed"


def test_a_set_change_resets_to_the_natural_pick() -> None:
    window, _actor, things, _calls = _three()
    cycle_interaction(window)
    cycle_interaction(window)
    assert _picked(window) == "lamp"
    things[0].center_x = 500.0  # (the chest leaves)
    assert _picked(window) == "bed"


def test_one_candidate_changes_nothing() -> None:
    calls: list[str] = []
    actor = _sprite("player", 0, 0, facing="right")
    window = _Window(actor, [_sprite("bed", 20, 0, calls)])
    candidate = cycle_interaction(window)
    assert candidate is not None and candidate.entity_id == "bed" and candidate.others == 0
    assert as_any(resolve_interaction_candidate(window)).others == 0
    assert get_interact_prompt(window) == "E: Interact: bed"
    assert cycle_interaction(_Window(actor, [])) is None


def test_others_counts_the_rest_in_reach() -> None:
    window, actor, things, _calls = _three()
    assert as_any(resolve_interaction_candidate(window)).others == 2
    assert as_any(select_interaction_candidate(window.all_sprites, actor=actor)).others == 2
    assert as_any(cycle_interaction(window)).others == 2


def test_prompt_hint_names_the_bound_key_and_hides_when_unbound() -> None:
    window, _actor, _things, _calls = _three()
    manager = InputManager()
    manager.bind("interact", KEY_E)
    manager.bind("interact_next", KEY_F)  # (rebound)
    window.input = manager
    assert get_interact_prompt(window) == "E: Interact: bed · F next"
    manager.unbind("interact_next", KEY_F)
    assert get_interact_prompt(window) == "E: Interact: bed"  # (nothing offered that can't be pressed)
    manager.set_gamepad_state(actions_down=(), supported_actions=set(), source_active=True)
    assert get_interact_prompt(window) == "A: Interact: bed · RB next"


def test_runtime_diagnose_peek_does_not_forget_the_choice() -> None:
    window, actor, things, _calls = _three()
    cycle_interaction(window)
    fewer = interaction.rank_interaction_candidates(things[1:], actor=actor)  # (a different set: only looks)
    peek = interaction._cycled(window, fewer, forget=False)
    assert peek is not None and peek.entity_id == "bed"
    assert _picked(window) == "chest"


def test_player_controller_r_then_e() -> None:
    window, actor, _things, calls = _three()
    manager = InputManager()
    manager.bind("interact", KEY_E)
    manager.bind("interact_next", KEY_R)
    window.input = manager
    controller = PlayerController(actor, as_any(window), speed=0.0)

    def tap(key: int) -> None:
        manager.press(key)
        manager.update(0.016)
        controller.update(0.016)
        manager.release(key)
        manager.update(0.016)
        controller.update(0.016)

    tap(KEY_R)
    tap(KEY_E)
    assert calls == ["chest"]
    tap(KEY_R)
    tap(KEY_R)
    tap(KEY_E)
    assert calls == ["chest", "bed"]


def test_gamepad_rb_is_interact_next() -> None:
    actions, _axes, _active = map_gamepad_state(0.0, 0.0, {"rb"}, deadzone=0.2)
    assert "interact_next" in actions
    buttons = [SimpleNamespace(pressed=i == 5) for i in range(8)]  # (index 5: RB)
    assert read_gamepad_state(SimpleNamespace(buttons=buttons))[2] == {"rb"}


def test_default_interact_next_key_collides_with_no_other_default_action() -> None:
    manager = InputManager()
    manager.bind_default_actions(arcade_fallback)
    bindings = manager.get_bindings()
    key = arcade_fallback.key.R
    assert bindings["interact_next"] == [key]
    assert [action for action, keys in bindings.items() if key in keys] == ["interact_next"]

    config = json.loads(Path("config.json").read_text(encoding="utf-8"))["input_bindings"]
    assert config["interact_next"] == ["R"]
    assert [action for action, keys in config.items() if "R" in keys] == ["interact_next"]


def test_a_config_without_interact_next_gets_r_unless_r_is_taken() -> None:
    from engine.input_controller import InputController

    def loaded(bindings: dict[str, list[str]]) -> dict[str, list[int]]:
        controller = InputController.__new__(InputController)
        controller.manager = InputManager()
        controller.window = SimpleNamespace(engine_config=SimpleNamespace(input_bindings=dict(bindings)))
        controller._load_configured_bindings()
        return controller.manager.get_bindings()

    import engine.optional_arcade as optional_arcade

    r = optional_arcade.arcade.key.R
    assert loaded({"interact": ["E"], "attack": ["SPACE"]})["interact_next"] == [r]
    taken = loaded({"interact": ["E"], "attack": ["R"]})
    assert "interact_next" not in taken
    assert loaded({"interact": ["E"], "interact_next": ["F"]})["interact_next"] == [optional_arcade.arcade.key.F]


def test_one_key_on_interact_and_interact_next_interacts_with_what_the_prompt_shows() -> None:
    window, actor, _things, calls = _three()
    manager = InputManager()
    manager.bind("interact", KEY_R)
    manager.bind("interact_next", KEY_R)
    window.input = manager
    controller = PlayerController(actor, as_any(window), speed=0.0)
    shown = _picked(window)
    manager.press(KEY_R)
    manager.update(0.016)
    controller.update(0.016)
    assert calls == [shown] == ["bed"], "the prompt's pick, not the next one"


def test_a_settings_key_for_another_action_takes_r_from_interact_next() -> None:
    from engine.settings import SettingsV1, apply_settings

    manager = InputManager()
    manager.bind("interact", KEY_E)
    manager.bind("interact_next", KEY_R)
    window = SimpleNamespace(input_controller=SimpleNamespace(manager=manager), engine_config=None)
    apply_settings(window, SettingsV1(keybinds={"interact": KEY_R}))
    bindings = manager.get_bindings()
    assert KEY_R in bindings["interact"] and KEY_R not in bindings.get("interact_next", [])
