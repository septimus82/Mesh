"""Controls page: a swap never hands another action the key of a skill (Heavy Strike, Guard)."""

from __future__ import annotations

from pathlib import Path

import pytest

import engine.optional_arcade as optional_arcade
from engine.input import InputManager
from engine.settings import SavedKeys, load_settings

pytestmark = [pytest.mark.fast]

KEY = optional_arcade.arcade.key


def test_a_swap_does_not_give_another_action_a_skills_key(tmp_path: Path) -> None:
    manager = InputManager()
    manager.bind_default_actions(optional_arcade.arcade)
    for key in list(manager.get_bindings()["attack"]):
        manager.unbind("attack", key)
    manager.bind("attack", KEY.F)  # (saved long ago, before the game gave F to Heavy Strike)
    path = tmp_path / "keys.json"
    saved = SavedKeys(manager, None, load_settings(path), path)
    saved.choose("attack", KEY.E, {KEY.F: "Heavy Strike"})  # (Attack to E: Talk / use takes what Attack had)
    for action, keys in manager.get_bindings().items():
        assert action == "attack" or KEY.F not in keys, action
