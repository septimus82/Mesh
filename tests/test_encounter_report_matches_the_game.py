"""The encounter report and the debug overlay use the game's numbers (TD4 X-b): what they say of a room is what it gets."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.encounter_report as encounter_report
from engine.config import EngineConfig

pytestmark = [pytest.mark.fast]


@pytest.fixture(autouse=True)
def _one_slime(monkeypatch: pytest.MonkeyPatch) -> None:
    prefabs = SimpleNamespace(get_prefab=lambda _pid: {"encounter_cost": 1})
    monkeypatch.setattr(encounter_report, "get_prefab_manager", lambda: prefabs)


def _overlay(settings: dict[str, Any], profiles: dict[str, float] | None) -> encounter_report.EncounterSceneReport:
    """The debug overlay's report on a loaded room with one enemy in group "a"."""
    controller = SimpleNamespace(
        window=SimpleNamespace(engine_config=SimpleNamespace(encounter_budget_profiles=profiles)),
        current_scene_path="rooms/cave.json",
        loaded_scene_data={"settings": settings, "entities": [{"prefab_id": "slime", "encounter_group": "a"}]},
    )
    report = encounter_report.compute_current_scene_encounter_report(controller)
    assert report is not None
    return report


def test_a_group_with_no_budget_of_its_own_has_the_rooms() -> None:
    settings = {"encounter_budget": 4, "encounter_group_budgets": {"a": None}, "encounter_budget_profile": "hard"}
    assert _overlay(settings, {"hard": 1.5}).groups[0].budget == 6.0


@pytest.mark.parametrize("profiles", [{"normal": 2.0}, None], ids=["a 'normal' that isn't x1", "no table"])
def test_a_room_without_a_profile_has_its_budget_as_written(profiles: dict[str, float] | None) -> None:
    report = _overlay({"encounter_budget": 4}, profiles)
    assert (report.encounter_budget, report.groups[0].budget, report.difficulty) == (4.0, 4.0, "normal")


@pytest.mark.parametrize("config", [None, "{}", "{"], ids=["no config.json", "no table in it", "unreadable"])
def test_without_a_profile_table_the_report_uses_the_games_defaults(
    config: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    room = {"settings": {"use_theme_spawns": True, "encounter_budget": 10}, "entities": []}
    (tmp_path / "room.json").write_text(json.dumps(room), encoding="utf-8")
    if config is not None:
        (tmp_path / "config.json").write_text(config, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(encounter_report, "SceneLoader", lambda: SimpleNamespace(load_scene=lambda _p: json.loads(json.dumps(room))))
    report = encounter_report.generate_encounter_report(["room.json"], difficulties=["easy", "normal", "hard"])
    game = EngineConfig().encounter_budget_profiles
    assert [s.encounter_budget for s in report.scenes] == [10 * game[d] for d in ("easy", "normal", "hard")]
