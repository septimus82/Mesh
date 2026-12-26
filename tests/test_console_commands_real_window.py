"""Every command of the developer console runs on the real game (#644: ``quest``, ``quest active`` and ``rules`` raised,
written for objects only tests had). A real hidden window, GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from tests.test_new_game_events_real_window import START
from tests.test_new_game_events_real_window import window as window  # (a pytest fixture)

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]


def _says(window: Any, command: str) -> list[str]:
    window.console_controller.lines.clear()
    window.console_controller.execute_command(command)
    return list(window.console_controller.lines)[1:]  # (the first is the command)


def test_every_command_runs_without_raising(window: Any) -> None:
    from engine.console_runtime.commands import dispatch_keys

    # (reload_behaviours makes new behaviour classes for the whole process: other tests' would no longer be the engine's)
    for command in sorted(set(dispatch_keys()) - {"reload_behaviours"}):
        _says(window, command)


def test_quests_and_collision_rules_are_listed(window: Any) -> None:
    quests = window.quest_manager
    assert _says(window, "quest") == ["[Quest] (no quests)"]
    file = Path("assets/data/quests.json")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"quests": [{"id": i, "title": title, "stages": [{"id": "go", "title": "Go", "text": "Go"}]}
                                           for i, title in (("well", "Fix the well"), ("cat", "Find the cat"))]}),
                    encoding="utf-8")
    quests.relocate()
    _says(window, "quest complete well")
    assert _says(window, "quest") == _says(window, "quest list") == [
        "[Quest] Quests:", "  well [completed] - Fix the well", "  cat [active] - Find the cat"]
    assert _says(window, "quest active") == ["[Quest] Active quests:", "  cat - Find the cat"]
    _says(window, "quest complete cat")
    assert _says(window, "quest active") == ["[Quest] (no active quests)"]

    room = json.loads(Path(START).read_text(encoding="utf-8"))
    Path(START).write_text(json.dumps({**room, "collision_rules": {"player:ghost": False}}), encoding="utf-8")
    window.load_scene(START)
    rules = _says(window, "rules")
    assert "  ghost:player = pass through" in rules and "  player:terrain = meet" in rules
