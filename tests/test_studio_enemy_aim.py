"""G1-2: in a project whose player attacks something else than enemies (here ``npc``), Studio's "enemy" tag is not
offered, so a hunter made there kept its own attack aimed at enemies: it chased the player and never hurt, silently.
Its attack is aimed at the player whenever it hunts the player, whatever happens to its tag, in either order."""

from __future__ import annotations

import json
from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.project_scaffold import create_project
from engine.studio import Studio
from engine.studio_project import Project

pytestmark = pytest.mark.fast


def _studio(tmp_path: Path) -> tuple[SimpleNamespace, Project, str]:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    scene, goblin = ops.place_blank(project.scene(), project.current, "Goblin", 100, 100)
    project.edit_scene(lambda _s: scene)
    studio = SimpleNamespace(project=project, selected=goblin, said=[], panel="", expanded=None, tab="",
                             lighting=SimpleNamespace(light=None), hd2d=SimpleNamespace(newly_buried=[]),
                             _player_hits=lambda: {"npc"}, _rebuild=lambda: None, _reload=lambda: None)
    studio._say = lambda text, ok=True: studio.said.append((text, ok))
    for name in ("_edit", "_after_change", "_entity", "set_enemy", "add_behaviour"):
        setattr(studio, name, MethodType(getattr(Studio, name), studio))
    return studio, project, goblin


@pytest.mark.parametrize("order", [("EnemyAI", "Combat"), ("Combat", "EnemyAI")])
def test_a_hunter_in_a_project_whose_player_hits_npc_gets_its_attack_aimed_at_the_player(tmp_path: Path,
                                                                                         order: tuple[str, str]) -> None:
    studio, project, goblin = _studio(tmp_path)
    before = project.scene()
    for name in order:
        studio.add_behaviour(name)
    goblin_now = ops.find_entity(project.scene(), goblin)
    assert goblin_now.get("tag") != "enemy", "the tag is the project's own business here"
    assert goblin_now["behaviour_config"]["Combat"]["target_tag"] == "player", studio.said
    assert project.undo() and project.undo() and project.scene() == before


def test_an_attack_on_a_person_who_hunts_nobody_still_aims_at_enemies(tmp_path: Path) -> None:
    studio, project, goblin = _studio(tmp_path)
    studio.add_behaviour("Combat")
    config = ops.find_entity(project.scene(), goblin)["behaviour_config"]["Combat"]
    assert config.get("target_tag", "enemy") == "enemy"


def _aim(project: Project, goblin: str) -> str | None:
    config: dict[str, Any] = ops.find_entity(project.scene(), goblin)["behaviour_config"]["Combat"]
    target: str | None = config.get("target_tag")
    return target


def test_an_aim_chosen_elsewhere_survives_every_behaviour_added_later(tmp_path: Path) -> None:
    studio, project, goblin = _studio(tmp_path)
    for name in ("EnemyAI", "Combat"):
        studio.add_behaviour(name)
    project.edit_scene(lambda s: ops.set_behaviour_param(s, goblin, "Combat", "target_tag", "npc"))
    for name in ("DropTable", "Animator", "RangedEnemyAI", "AutoAttack"):  # (unrelated ones, then a hunter and an attack)
        studio.add_behaviour(name)
        assert _aim(project, goblin) == "npc", name


def test_an_unrelated_behaviour_added_to_a_hunter_leaves_its_default_aim_alone(tmp_path: Path) -> None:
    studio, project, goblin = _studio(tmp_path)
    studio.add_behaviour("Combat")
    studio.add_behaviour("EnemyAI")
    project.edit_scene(lambda s: ops.set_behaviour_param(s, goblin, "Combat", "target_tag", "enemy"))  # (chosen: hits enemies)
    studio.add_behaviour("DropTable")
    assert _aim(project, goblin) == "enemy"
