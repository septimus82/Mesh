import pytest

from engine.ai_ops import AIOps
from engine.scene_loader import SceneLoader


def _builtin_registration_errors(errors: list[str]) -> list[str]:
    return [
        error
        for error in errors
        if "behaviour 'PlayerController' is not registered" in error
        or "behaviour 'CameraFollow' is not registered" in error
    ]


def test_scene_loader_validate_file_warms_builtin_behaviours() -> None:
    report = SceneLoader().validate_scene_file("scenes/outside.json")

    assert _builtin_registration_errors(report.errors) == []


def test_ai_ops_run_validation_warms_builtin_behaviours() -> None:
    result = AIOps(base_dir=".").run_validation("scenes/outside.json")

    errors = []
    if result.data is not None:
        errors = list(result.data.get("errors", []))
    assert _builtin_registration_errors(errors) == []


@pytest.mark.fast
def test_settings_in_behaviour_config_or_on_the_object_count_as_given() -> None:
    """`mesh validate` said "no params provided", and that a required one was missing, for settings given there (as
    Studio and `mesh new` write them)."""
    entity = {"name": "Goblin", "x": 0, "y": 0, "patrol_speed": 40.0,
              "behaviours": ["FollowPath", "Health", "Wander", {"type": "Combat", "params": {"damage": 2}}],
              "behaviour_config": {"FollowPath": {"goal_x": 5.0, "goal_y": 6.0}, "Health": {"max_hp": 12},
                                   "Combat": {"target_tag": "enemy"}}}
    report = SceneLoader().validate_scene({"entities": [entity]})
    details = next(iter(report.behaviour_details.values()))
    assert (report.errors, report.warnings) == ([], [])
    assert details["FollowPath"] == ["param goal_x = 5.0 (OK)", "param goal_y = 6.0 (OK)"]
    assert details["Health"] == ["param max_hp = 12 (OK)"]
    assert details["Combat"] == ["param damage = 2 (OK)", 'param target_tag = "enemy" (OK)']
    assert details["Wander"] == ["no params provided"]
