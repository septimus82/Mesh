"""What a player reads uses the shown name of an object (``mesh_shown_name``), never the name the game finds it by
(``mesh_name``): a conversation's speaker and "Talk to", a door's, switch's and chest's label, a sequence's speaker."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.dialogue import Dialogue
from engine.behaviours.puzzle_behaviours import RewardChest, SwitchInteract
from engine.behaviours.scene_transition import SceneTransition
from engine.behaviours.sequence_player import SequencePlayer
from tests.test_dialogue_interaction import DummyEntity, DummyWindow

pytestmark = pytest.mark.fast


def _renamed(found_by: str = "Person", shown: str = "Mira") -> SimpleNamespace:
    """A running object renamed in Studio: found as ``found_by``, shown as ``shown``."""
    return SimpleNamespace(mesh_name=found_by, mesh_shown_name=shown)


def test_a_conversations_speaker_and_label_show_the_shown_name_and_its_events_name_the_game_s() -> None:
    entity = DummyEntity("Person", ["Hello."])
    setattr(entity, "mesh_shown_name", "Mira")
    talk = Dialogue(entity, DummyWindow())
    assert talk.entity_name == "Person" and talk.shown_name == "Mira"
    assert talk._script[0]["speaker"] == "Mira"
    assert talk.get_interact_label(None).endswith("Mira")


@pytest.mark.parametrize("behaviour,label", [(SceneTransition, "Door"), (SwitchInteract, "Switch"), (RewardChest, "Chest")])
def test_a_door_a_switch_and_a_chest_label_show_the_shown_name(behaviour: Any, label: str) -> None:
    fake = SimpleNamespace(entity=_renamed("Door to Moor", "Door to Dark Moor"))
    assert behaviour.get_interact_label(fake) == "Door to Dark Moor"
    assert behaviour.get_interact_label(SimpleNamespace(entity=SimpleNamespace())) == label  # (unnamed: as before)


def test_a_sequence_line_without_its_own_speaker_shows_the_shown_name() -> None:
    entity = DummyEntity("Person", [])
    setattr(entity, "mesh_shown_name", "Mira")
    player = SequencePlayer(entity, DummyWindow(), steps=[{"type": "dialogue", "lines": ["Well?"]}])
    assert player.shown_name == "Mira" and player.entity_name == "Person"


def test_the_running_object_has_both_names() -> None:
    from engine.entity_naming import shown_name

    assert shown_name({"mesh_name": "Person", "name": "Mira"}) == "Mira"
