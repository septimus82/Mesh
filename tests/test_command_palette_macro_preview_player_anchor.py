"""TD2-S5b item 2: the command palette's macro preview anchors ``anchor=player`` at the room's player by the one rule
(engine.player_identity); it checked only ``prefab_id == "player"``, so a tagged or PlayerController hero previewed at
(0, 0)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.ui_overlays.providers import command_palette_provider

pytestmark = pytest.mark.fast

ZONE = {"anchor": "player", "zone_id": "Gate", "set_flag": "demo.gate", "radius": 24}


def preview_centre(hero: dict[str, Any], *before: dict[str, Any]) -> tuple[float, float]:
    """Where the objective-zone macro's preview is centred, in a room holding a crate, ``before`` and ``hero``."""
    centres: list[tuple[float, float]] = []

    def preview(**kwargs: Any) -> dict[str, Any]:
        centres.append((kwargs["center_x"], kwargs["center_y"]))
        return {"will_create": 0, "will_update": 0, "create_ids": [], "update_ids": []}

    room = {"entities": [{"id": "crate", "x": 9.0, "y": 9.0, "tag": "crate"}, *before,
                         {"id": "hero", "x": 40.0, "y": 60.0, **hero}]}
    window = SimpleNamespace(
        show_debug=True, command_palette_enabled=True, command_palette_query="objective zone", command_palette_index=0,
        command_palette_prompt_active=False, last_macro_args={"macro.objective_zone": dict(ZONE)},
        scene_controller=SimpleNamespace(get_authored_scene_payload=lambda: room,
                                         debug_preview_macro_objective_zone=preview),
        scene_dirty=False, scene_dirty_counter=0, scene_persist_armed=False, undo_stack=[], redo_stack=[],
        capture_state=None, entity_paint_state=None, tile_paint_state=None)
    command_palette_provider(window)
    assert len(centres) == 1, "the objective-zone macro wasn't previewed"
    return centres[0]


@pytest.mark.parametrize("hero", [{"tag": "player"}, {"tag": "Player"}, {"tags": ["player"]},
                                  {"prefab_id": "player"}, {"behaviours": ["PlayerController"]}],
                         ids=["tag player", "tag Player", "tags [player]", "prefab_id player", "PlayerController only"])
def test_the_player_anchor_previews_at_the_rooms_player(hero: dict[str, Any]) -> None:
    assert preview_centre(hero) == (40.0, 60.0)


def test_a_room_without_a_player_previews_at_the_origin() -> None:
    assert preview_centre({"tag": "npc"}) == (0.0, 0.0)


def test_a_tagged_hero_wins_over_an_earlier_player_controller_escort() -> None:
    """TD2-S5b item 3: in the runtime finder's order (a tagged player first), as the game picks."""
    escort = {"id": "escort", "x": 1.0, "y": 2.0, "behaviours": ["PlayerController"]}
    assert preview_centre({"tag": "Player"}, escort) == (40.0, 60.0)
