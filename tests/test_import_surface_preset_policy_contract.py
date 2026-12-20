"""TD3-T3f A-10: preset linting moved to engine.tooling.preset_policy; preset_commands keeps the names as the same objects."""

from __future__ import annotations

import importlib

import pytest

pytestmark = [pytest.mark.fast]

# preset_commands name -> preset_policy name
SURFACE = {
    "validate_presets": "validate_presets",
    "build_preset_lint_stage_result": "build_preset_lint_stage_result",
    "get_preset_policy_snapshot": "get_preset_policy_snapshot",
    "validate_preset_env": "validate_preset_env",
    "validate_preset_python_step": "validate_preset_python_step",
    "_validate_python_step": "validate_preset_python_step",
}


def test_preset_commands_reexports_preset_linting_as_the_same_objects() -> None:
    commands = importlib.import_module("engine.tooling.preset_commands")
    policy = importlib.import_module("engine.tooling.preset_policy")
    for name, owner_name in SURFACE.items():
        owned = getattr(policy, owner_name)
        assert owned.__module__ == "engine.tooling.preset_policy", owner_name
        assert getattr(commands, name, None) is owned, f"preset_commands.{name} is not preset_policy.{owner_name}"
