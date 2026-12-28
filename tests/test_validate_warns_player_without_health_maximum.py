"""``mesh validate`` says so when the project switches the player stats off and the player's Health names no maximum
(the player then has 1 hit point out of 1); the game itself still does exactly that."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.paths import reset_path_caches
from engine.scene_loader import SceneLoader

pytestmark = [pytest.mark.fast]

SAYS = "player stats are switched off"


def _check(root: Path, monkeypatch: pytest.MonkeyPatch, stats: bool, health: dict[str, Any] | None) -> list[str]:
    (root / "config.json").write_text(json.dumps({"player_stats_enabled": stats}), encoding="utf-8")
    player: dict[str, Any] = {"id": "hero", "name": "Hero", "tag": "player", "x": 1, "y": 1,
                              "sprite": "assets/placeholder.png", "behaviours": ["PlayerController"]}
    if health is not None:
        player["behaviours"].append("Health")
        player["behaviour_config"] = {"Health": health}
    room = root / "r.json"
    room.write_text(json.dumps({"name": "R", "schema_version": 1, "version": 1, "layers": [], "entities": [player]}),
                    encoding="utf-8")
    monkeypatch.setenv("MESH_REPO_ROOT", str(root))
    reset_path_caches()
    try:
        return SceneLoader().validate_scene_file(str(room)).warnings
    finally:
        monkeypatch.undo()
        reset_path_caches()


def test_stats_off_and_no_maximum_is_warned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for health in ({}, {"hp": 5}):
        assert any(SAYS in w for w in _check(tmp_path, monkeypatch, False, health)), health


@pytest.mark.parametrize("stats, health", [(True, {}), (False, {"max_hp": 20}), (False, None)])
def test_nothing_to_say_otherwise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stats: bool,
                                  health: dict[str, Any] | None) -> None:
    assert not any(SAYS in w for w in _check(tmp_path, monkeypatch, stats, health))
