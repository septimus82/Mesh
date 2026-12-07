"""The encounter_cost prefab warning applies only to scenes that use encounter budgeting."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.project_scaffold import create_project
from engine.validators.encounter_budget_validator import EncounterBudgetValidator

pytestmark = pytest.mark.integration  # the validator reads config and presets; one test runs the CLI
ROOT = Path(__file__).resolve().parents[1]
ENTITIES = [{"name": "Hero", "prefab_id": "player"}, {"name": "Slime", "prefab_id": "mesh_test_uncosted_prefab"}]


class _Prefabs:
    def get_prefab(self, pid: str) -> dict[str, object] | None:
        return {"id": pid}  # a prefab with no encounter_cost


@pytest.fixture(autouse=True)
def _uncosted_prefabs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("engine.validators.encounter_budget_validator.get_prefab_manager", lambda: _Prefabs())


def _warnings(settings: dict[str, object]) -> list[str]:
    scene = {"settings": settings, "entities": ENTITIES}
    return [r.message for r in EncounterBudgetValidator().validate(scene, "s.json") if "encounter_cost" in r.message]


def test_scene_without_budgets_is_not_warned() -> None:
    assert _warnings({}) == []


def test_scene_with_budget_still_warns_for_uncosted_prefab_but_not_the_player() -> None:
    warned = _warnings({"encounter_budget": 10})
    assert len(warned) == 1 and "mesh_test_uncosted_prefab" in warned[0]


@pytest.mark.parametrize("key,value", [
    ("elite_cap", 1), ("boss_budget_reserve", 1), ("encounter_group_budgets", {"a": 1}),
    ("encounter_preset_id", "normal"), ("encounter_budget_profile", "normal"),
])
def test_other_budget_settings_also_enable_the_check(key: str, value: object) -> None:
    assert len(_warnings({key: value})) == 1


def test_fresh_hd2d_rpg_project_doctor_has_no_encounter_cost_warnings(tmp_path: Path) -> None:
    project = tmp_path / "fresh"
    create_project(project, "fresh", template_id="hd2d_rpg")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "MESH_USER_DIR": str(tmp_path / "user"),
           "MESH_PROJECTS_PATH": str(tmp_path / "user" / "projects.json"),
           "MESH_PROJECTS_DIR": str(tmp_path / "user" / "projects"),
           "MESH_RUNTIME_SETTINGS_PATH": str(tmp_path / "user" / "rs.json")}
    done = subprocess.run([sys.executable, "-m", "mesh_cli", "doctor"], cwd=project, env=env,
                          capture_output=True, text=True, timeout=300)
    assert "[DOCTOR] Summary" in done.stdout, done.stdout + done.stderr
    assert "encounter_cost" not in done.stdout
