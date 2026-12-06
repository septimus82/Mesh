"""#806 E47 in a real (hidden) GameWindow: R, through the window's own key dispatch and default bindings, moves E from
the bed to the chest at its foot; the engine's prompt says so, and E opens the chest."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

DT = 1 / 60
HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC,
        "behaviours": ["Health", "PlayerController"], "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}}


def _thing(eid: str, y: float) -> dict[str, Any]:  # (below the hero, who faces down: both in front, one behind the other)
    return {"id": eid, "name": eid, "x": 50, "y": y, "sprite": PIC, "layer": "entities",
            "behaviours": ["Interactable"], "behaviour_config": {"Interactable": {"interact_label": eid.title()}}}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        window.audio.set_master_volume(0.0)
        a = Arena(window, tmp_path)
        a.write_room(HERO, _thing("bed", 30), _thing("chest", 15))
        a.enter()
        menu = getattr(window, "main_menu_overlay", None)
        if menu is not None and menu.visible:
            menu.close()  # (a fresh window opens on the main menu, which blocks the player's input)
        window.on_update(DT)
        yield a
    finally:
        close_window(window)


def _tap(arena: Arena, key: int) -> None:
    arena.window.on_key_press(key, 0)
    arena.window.on_update(DT)
    arena.window.on_key_release(key, 0)
    arena.window.on_update(DT)


def test_r_moves_e_to_the_chest_and_the_prompt_follows(arena: Arena) -> None:
    from engine.interaction import get_interact_prompt
    from engine.ui_overlays.providers import interact_prompt_provider

    window, key = arena.window, optional_arcade.arcade.key
    used: list[str] = []
    window.event_bus.subscribe("on_interact", lambda e: used.append(str(e.payload.get("target"))))

    first = interact_prompt_provider(window)
    assert first is not None and first.entity_id == "bed" and first.others == 1
    assert get_interact_prompt(window, first) == "E: Interact: Bed · R next"

    _tap(arena, key.R)
    chosen = interact_prompt_provider(window)
    assert chosen is not None and chosen.entity_id == "chest" and chosen.others == 1
    assert get_interact_prompt(window, chosen) == "E: Interact: Chest · R next"

    _tap(arena, key.E)
    assert used == ["chest"]
