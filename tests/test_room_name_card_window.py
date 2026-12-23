"""The room-name card in a hidden GameWindow: ``scene_loaded``'s ``entered`` from real room loads (a door into another
room and New Game show the card; a save loading, a hot reload, the same room again and a respawn where the player fell
don't), ``first_visit_only`` across a save and its load, and (GL-gated) the card's pixels at mid-hold."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.scene_lifecycle_controller import handle_pending_scene_load
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

DT = 1 / 60
HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _room(path: Path, name: str, hero: dict[str, Any] = HERO) -> str:
    path.write_text(json.dumps({"name": name, "schema_version": 1, "version": 1, "layers": [], "entities": [hero]}),
                    encoding="utf-8")
    return str(path)


def _card(arena: Arena) -> str | None:
    """The card the room just loaded shows (its first frame), or None."""
    overlay = arena.window.room_name_card_overlay
    overlay.update(DT)
    return overlay.text if overlay.card is not None else None


def _go(arena: Arena, path: str) -> str | None:
    arena.controller.load_scene(path)
    return _card(arena)


def test_doors_and_new_game_show_it_loads_reloads_and_respawns_dont(arena: Arena) -> None:
    window = arena.window
    window.engine_config.room_name_card = True
    entered: list[bool] = []
    window.event_bus.subscribe("scene_loaded", lambda event: entered.append(event.payload["entered"]))
    yard = _room(arena.room, "Yard")
    mill = _room(arena.root / "mill.json", "Old Mill")
    assert _go(arena, yard) == "Yard"  # (the game's first room)
    assert _go(arena, mill) == "Old Mill"  # a door into another room
    assert _go(arena, mill) is None  # the same room again
    arena.controller.request_scene_reload()  # a reload (checked first: a hot reload)
    assert handle_pending_scene_load(arena.controller) and _card(arena) is None
    assert arena.controller.reload_scene(yard)  # a hot reload naming another room
    assert _card(arena) is None
    window.game_state_controller.replace_state({})  # New Game, into the room the player was in
    assert _go(arena, yard) == "Yard"
    arena.save("slot1")
    assert _go(arena, mill) == "Old Mill"
    assert arena.load("slot1") and _card(arena) is None  # a save loading (into another room, a new game state)
    assert entered == [True, True, False, False, False, True, True, False]

    cfg = window.engine_config  # a respawn where the player fell (the defeat's own room load, a frame later)
    cfg.defeat_mode = "respawn"
    _go(arena, _room(arena.root / "camp.json", "Camp", {**HERO, "behaviours": ["Health"],
                                                         "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}}))
    health = next(b for b in arena.by_id("hero").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(100, source_entity="Goblin")
    for _ in range(3):
        window.on_update(DT)
    assert entered[-2:] == [True, False] and window.room_name_card_overlay.card is None


def test_first_visit_only_survives_a_save_and_its_load_and_new_game_clears_it(arena: Arena) -> None:
    window = arena.window
    window.engine_config.room_name_card = {"first_visit_only": True}
    yard = _room(arena.room, "Yard")
    mill = _room(arena.root / "mill.json", "Old Mill")
    noted: list[Any] = []  # (what a game saving on scene_loaded would save)
    window.event_bus.subscribe(
        "scene_loaded", lambda _e: noted.append(list(window.game_state_controller.get_var("rooms_entered", []))))
    assert (_go(arena, yard), _go(arena, mill), _go(arena, yard)) == ("Yard", "Old Mill", None)
    assert noted[0] == [yard.replace("\\", "/")]
    arena.save("slot1")
    window.game_state_controller.replace_state({})  # New Game: every room new again
    assert _go(arena, mill) == "Old Mill"
    assert arena.load("slot1") and _card(arena) is None
    assert window.game_state_controller.get_var("rooms_entered") == sorted(
        p.replace("\\", "/") for p in (yard, mill))  # (the save's)
    assert _go(arena, mill) is None  # (entered before that save)


@pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1",
                    reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")
def test_the_card_is_drawn_at_mid_hold(arena: Arena) -> None:
    window = arena.window
    window.engine_config.room_name_card = True
    assert _go(arena, _room(arena.room, "Old Mill")) == "Old Mill"
    window.main_menu_overlay.close()  # (this bare test window opens its menu over everything)
    overlay = window.room_name_card_overlay
    overlay.update(1.0)  # (mid-hold)
    arcade = optional_arcade.arcade
    width, height = window.get_framebuffer_size()

    def frame() -> Any:
        window.on_draw()
        return arcade.get_image(0, 0, width, height).convert("RGB")

    shown = frame()
    left, bottom, right, top = overlay.drawn
    overlay.card = None
    plain = frame()
    changed = [(x, y) for y in range(height) for x in range(width) if shown.getpixel((x, y)) != plain.getpixel((x, y))]
    xs, ys = [x for x, _ in changed], [height - 1 - y for _, y in changed]  # (rows from the bottom, as drawn)
    assert len(changed) > 0.5 * (right - left) * (top - bottom), "the card's box and text"
    assert left - 2 <= min(xs) and max(xs) <= right + 2 and bottom - 2 <= min(ys) and max(ys) <= top + 2
    bright = [p for p in (shown.getpixel((x, y)) for x, y in changed) if min(p) > 200]
    assert bright, "its white text"


def _run(arena: Arena, seconds: float) -> None:
    for _ in range(max(1, round(seconds / DT))):
        arena.window.on_update(DT)


def _fade(arena: Arena, on: bool) -> None:
    cfg = arena.window.engine_config
    cfg.scene_fade_enabled, cfg.scene_fade_out_s, cfg.scene_fade_in_s = on, 0.2, 0.2


@pytest.mark.parametrize("fade", [False, True])
def test_new_game_from_the_main_menu_into_the_room_behind_it_shows_the_card(arena: Arena, fade: bool) -> None:
    """Start Game from the menu over the start room asks for that same room: a reload, but a new game's entry."""
    window = arena.window
    window.engine_config.room_name_card = True
    _fade(arena, fade)
    yard = _room(arena.room, "Yard")
    window.engine_config.start_scene = yard
    entered: list[bool] = []
    window.event_bus.subscribe("scene_loaded", lambda event: entered.append(event.payload["entered"]))
    _go(arena, yard)  # launch: the start room behind the menu
    menu, overlay = window.main_menu_overlay, window.room_name_card_overlay
    menu.open()
    menu._handle_start_game_impl()
    if not fade:
        assert handle_pending_scene_load(arena.controller)
    _run(arena, 0.8)  # (the fade out, the load, the fade in, then the card's own time)
    assert entered[-1] is True and not menu.visible
    assert overlay.card is not None and overlay.text == "Yard" and 0.0 < overlay.age < overlay.card.total
    window.on_draw()
    assert overlay.drawn is not None  # (drawn, the menu closed)


@pytest.mark.parametrize("fade", [False, True])
def test_hot_reload_retry_and_respawn_are_no_entry_with_or_without_the_fade(arena: Arena, fade: bool) -> None:
    from engine.game_runtime.defeat import retry

    window = arena.window
    cfg = window.engine_config
    cfg.room_name_card, cfg.defeat_mode = True, "respawn"
    _fade(arena, fade)
    entered: list[bool] = []
    window.event_bus.subscribe("scene_loaded", lambda event: entered.append(event.payload["entered"]))
    _go(arena, _room(arena.room, "Camp", {**HERO, "behaviours": ["Health"],
                                          "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}}))
    assert arena.controller.reload_scene()  # F7
    _run(arena, 0.1)
    retry(window)  # the game-over screen's Retry
    _run(arena, 0.8)
    health = next(b for b in arena.by_id("hero").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(100, source_entity="Goblin")  # a respawn where the player fell
    _run(arena, 0.8)
    assert entered == [True, False, False, False] and window.room_name_card_overlay.card is None


def test_an_older_single_file_saves_continue_is_a_load_not_an_entry(arena: Arena) -> None:
    from engine.savegame import apply_savegame, build_savegame

    window = arena.window
    window.engine_config.room_name_card = True
    yard = _room(arena.room, "Yard")
    mill = _room(arena.root / "mill.json", "Old Mill")
    _go(arena, mill)
    payload = build_savegame(window)
    assert payload is not None and _go(arena, yard) == "Yard"
    assert apply_savegame(window, payload)  # (asks for the room file itself, not a save slot)
    assert handle_pending_scene_load(arena.controller) and arena.controller.room_path == mill.replace("\\", "/")
    assert _card(arena) is None and arena.controller.room_entered is False


def test_a_legacy_continue_into_a_room_without_a_player_leaves_nothing_behind(arena: Arena) -> None:
    """engine.savegame clears its pending room only once it places a player: read once by the load it asked for."""
    window = arena.window
    yard = _room(arena.room, "Yard")
    empty = arena.root / "empty.json"
    empty.write_text(json.dumps({"name": "Empty", "schema_version": 1, "version": 1, "layers": [], "entities": []}),
                     encoding="utf-8")
    _go(arena, yard)
    window.session_state.older_save.scene_path = str(empty)  # (as apply_savegame_to_window sets it)
    window.session_state.older_save.player_pos = (10.0, 10.0)
    _go(arena, str(empty))
    assert arena.controller.room_entered is False and window.session_state.older_save.scene_path is None
    _go(arena, yard)
    _go(arena, str(empty))
    assert arena.controller.room_entered is True  # (a later door into it is an entry again)
