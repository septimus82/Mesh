"""engine.encounter_spawns (TD4 X-b): the game and `mesh encounter-report` resolve a room's enemies with one resolver. The
expected enemies were taken from the game's own copy before the two became one: they must never change (a room's seed is its
content)."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

import pytest

import engine.encounter_report as encounter_report
import engine.scene_controller_core as scene_controller_core
from engine.encounter_sets import EncounterSet, RegionTheme
from engine.encounter_spawns import encounter_rules
from engine.scene_controller_core import SceneController

pytestmark = [pytest.mark.fast]

PREFABS: dict[str, dict[str, Any]] = {
    "slime": {"encounter_cost": 1},
    "orc": {"encounter_cost": 2.5},
    "captain": {"encounter_cost": 1, "is_elite": True},
    "ogre": {"encounter_cost": 1, "tags": ["mini_boss"]},
}
PRESETS = {"tough": {"encounter_budget": 9, "elite_cap": 1, "boss_budget_reserve": 2}}
PROFILES = {"easy": 0.5, "normal": 1.0, "hard": 1.5}


class _Prefabs:
    def get_prefab(self, pid: str) -> dict[str, Any] | None:
        return PREFABS.get(pid)

    def resolve_with_variant(self, pid: str, _variant: str) -> dict[str, Any] | None:
        return PREFABS.get(pid)


def _room(**settings: Any) -> dict[str, Any]:
    groups = ["a", "a", "a", "boss_guard", "boss_guard", None]
    entities = [{"prefab_id": "theme_enemy_placeholder", **({"encounter_group": g} if g else {})} for g in groups]
    return {"settings": settings, "entities": entities}


def _resolve(room: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The enemies' prefabs, resolved by the game's controller; the report's must be the same."""
    themes = SimpleNamespace(get_encounter_preset=PRESETS.get)
    for module in (scene_controller_core, encounter_report):
        monkeypatch.setattr(module, "get_prefab_manager", _Prefabs)
        monkeypatch.setattr(module, "get_theme_manager", lambda: themes)
    enemies = EncounterSet("wild", enemy_prefab_ids=["orc", "captain", "slime", "ogre"])  # type: ignore[list-item]
    theme = RegionTheme("moss", "")

    game: Any = object.__new__(SceneController)
    game.window = SimpleNamespace(engine_config=SimpleNamespace(encounter_budget_profiles=PROFILES))
    game.current_scene_path = "rooms/cave.json"
    in_game = copy.deepcopy(room)
    game._resolve_budgeted_spawns(in_game, enemies, theme)

    report = encounter_report.HeadlessSceneController(PROFILES)
    report.current_scene_path = "rooms/cave.json"
    in_report = copy.deepcopy(room)
    report._resolve_budgeted_spawns(in_report, enemies, theme)
    assert in_report == in_game
    return [e["prefab_id"] for e in in_game["entities"]]


@pytest.mark.parametrize(
    ("settings", "enemies"),
    [
        ({}, ["ogre", "ogre", "ogre", "slime", "captain", "ogre"]),
        ({"encounter_budget": 4}, ["captain", "slime", "slime", "slime", "slime", "captain"]),
        ({"encounter_budget": 4, "encounter_budget_profile": "hard", "encounter_seed": 7}, ["slime", "slime", "slime", "orc", "slime", "captain"]),
        ({"encounter_budget": 9, "encounter_budget_profile": "hard", "encounter_seed": 1}, ["ogre", "slime", "ogre", "ogre", "ogre", "captain"]),
        ({"encounter_preset_id": "tough"}, ["captain", "slime", "slime", "slime", "slime", "captain"]),
        ({"encounter_budget": 9, "allow_elites": False, "encounter_group_budgets": {"a": 1, "boss_guard": None}}, ["slime", "slime", "slime", "slime"]),
        ({"encounter_budget": 20, "elite_cap": 1, "mini_boss_cap": 0, "encounter_seed": 3}, ["slime", "orc", "captain", "slime", "orc", "captain"]),
    ],
    ids=["no budget", "budget", "hard, seeded", "hard: a boss's guards may be elite", "preset", "group budgets", "caps"],
)
def test_a_rooms_enemies_never_change(settings: dict[str, Any], enemies: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert _resolve(_room(**settings), monkeypatch) == enemies


def test_the_rooms_own_rule_wins_over_its_presets() -> None:
    def rules(**settings: Any) -> Any:
        return encounter_rules(settings, PRESETS.get)

    assert (rules(encounter_preset_id=" tough ").budget, rules(encounter_preset_id="tough", encounter_budget=0).budget) == (9, 0)
    assert rules(encounter_budget_profile="tough").elite_cap == 1  # (a budget profile's name can be a preset's)
    assert (rules(encounter_preset_id="none").preset_id, rules(encounter_preset_id="tough").preset_id) == (None, "tough")
    assert rules().allow_elites is True and rules(allow_elites=0).allow_elites is False
