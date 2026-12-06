"""#799: the pinned objective is the active quest progressed last, not the first one listed: a quest left hanging (still
active) no longer hides the next chapter's. Quests are stamped (``touched``) when a stage starts or completes; a save
keeps the stamps; a save from before them pins the first active quest, as before."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import MagicMock

import pytest

from engine.game_state_controller import GameStateController
from engine.paths import reset_path_caches, set_content_roots
from engine.project_scaffold import create_project
from engine.quests import QuestManager
from engine.ui import PlayerHUD

pytestmark = pytest.mark.integration  # (scaffolds a project)


def _entry(quest_id: str, touched: Any = None) -> dict[str, Any]:
    entry = {"id": quest_id, "title": quest_id, "status": "active", "stage_title": f"{quest_id} step"}
    if touched is not None:
        entry["touched"] = touched
    return entry


class _Listing:
    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.entries = entries

    def list_active_quests(self) -> list[dict[str, Any]]:
        return self.entries


@pytest.mark.parametrize("entries, pinned", [
    ([_entry("road", 1), _entry("castle", 2)], "castle"),
    ([_entry("castle", 3), _entry("road", 2)], "castle"),
    ([_entry("road"), _entry("castle")], "road"),  # (a save from before #799: the first, as before)
    ([_entry("road", True), _entry("castle", "9")], "road"),  # (not a count: ignored)
])
def test_the_quest_progressed_last_is_pinned(entries: list[dict[str, Any]], pinned: str) -> None:
    assert PlayerHUD.build_pinned_objective_text(_Listing(entries)) == f"Objective: {pinned} step"


class _Window:
    def __init__(self) -> None:
        self.game_state_controller = GameStateController(self)
        self.game_state = self.game_state_controller.state
        self.scene_controller = MagicMock()
        self.scene_controller.current_scene_path = None

    def emit_signal(self, event_name: str, **payload: Any) -> None:
        pass


@pytest.fixture
def game(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    quests = {"road": {"title": "The Road", "stages": [{"id": "home", "title": "Home before dark", "text": "Go home."},
                                                       {"id": "rest", "title": "Rest", "text": "Sleep."}]},
              "errand": {"title": "Errand", "stages": [{"id": "fetch", "title": "Fetch water", "text": "Go."}]},
              "castle": {"title": "Castle Town", "requires_flags": ["chapter_two"],
                         "stages": [{"id": "gate", "title": "To the gate", "text": "Go."}]}}
    (root / "assets/data").mkdir(parents=True, exist_ok=True)
    (root / "assets/data/quests.json").write_text(json.dumps({"quests": quests}), encoding="utf-8")
    set_content_roots([root])
    try:
        yield root
    finally:
        reset_path_caches()


def test_a_quest_left_hanging_doesnt_hide_the_next_one_and_a_save_keeps_it(game: Path) -> None:
    window = _Window()
    quests = QuestManager(window)
    assert quests.start_quest("road")
    assert PlayerHUD.build_pinned_objective_text(quests).startswith("Objective: Home before dark")
    window.game_state_controller.set_flag("chapter_two")
    assert quests.start_quest("castle")  # the road is still active, stuck on its first step
    assert PlayerHUD.build_pinned_objective_text(quests).startswith("Objective: To the gate")

    saved = quests.to_dict()
    again = QuestManager(_Window())
    again.load_from_dict(json.loads(json.dumps(saved)))
    assert PlayerHUD.build_pinned_objective_text(again).startswith("Objective: To the gate")

    assert again.complete_stage("road", "home")  # the road moves on: it is pinned again
    assert PlayerHUD.build_pinned_objective_text(again).startswith("Objective: Rest")


def test_a_new_game_pins_the_first_quest_that_starts_on_its_own(game: Path) -> None:
    window = _Window()
    quests = QuestManager(window)  # the road and the errand both start at load: neither is progress
    states = window.game_state.values["quests"]
    assert states["road"]["status"] == states["errand"]["status"] == "active"
    assert "touched" not in states["road"] and "touched" not in states["errand"]
    assert PlayerHUD.build_pinned_objective_text(quests).startswith("Objective: Home before dark")


def test_a_stamp_that_isnt_a_number_is_ignored_and_progress_goes_on(game: Path) -> None:
    window = _Window()
    quests = QuestManager(window)
    window.game_state.values["quests"]["errand"]["touched"] = "abc"  # (a hand-edited save, or a script's write)
    assert PlayerHUD.build_pinned_objective_text(quests).startswith("Objective: Home before dark")
    assert quests.complete_stage("road", "home")
    assert PlayerHUD.build_pinned_objective_text(quests).startswith("Objective: Rest")
    quests.reload_from_state()
    assert "touched" not in window.game_state.values["quests"]["errand"]
