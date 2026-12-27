"""G1-1: in an HD-2D room Studio's right-click "Place ... here", "Paste ... here", "Add door to ..." and Ctrl+V put the
object where a normal click does: on the floor under the mouse, at that floor's height. They took the point on the
plane at height 0 (beside the mouse, inside a hill on a terrace) and kept no height. 2D rooms stay as they were."""

from __future__ import annotations

import json
from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.project_scaffold import create_project
from engine.studio import Studio
from engine.studio_hd2d import Hd2dView
from engine.studio_project import Project

pytestmark = pytest.mark.fast

DECK = (176.0, 96.0, 64.0)  # the spot (x px, y px, up px) of a click that hits the deck: 2 m up, snapped to the 16 px grid
GROUND_BESIDE = (400.0, 380.0)  # what the plane at height 0 gives for the same click
CRATE = {"id": "crate", "display_name": "Crate", "entity": {"name": "Crate", "sprite": "assets/crate.png"}}


class _World:
    def __init__(self, z: float = 2.0) -> None:
        self.z = z

    def walkable_hit(self, origin: object, direction: object) -> tuple[tuple[float, float, float], str]:
        return (5.3, 3.1, 2.0), "deck"

    def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str]:
        return self.z, "deck"


@pytest.fixture
def game(tmp_path: Path) -> Project:
    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    project.add_room("Cellar")
    return project


def _studio(project: Project, *, hd2d: bool, clipboard: dict[str, Any] | None = None, z: float = 2.0) -> SimpleNamespace:
    said: list[tuple[str, bool]] = []
    view = SimpleNamespace(_feet_below_centre=lambda entity=None: 0.0, ground_px=lambda x, y: GROUND_BESIDE,
                           ray=lambda x, y: ("origin", "direction"),
                           studio=SimpleNamespace(window=SimpleNamespace(hd2d_world=_World(z)), project=project))
    studio = SimpleNamespace(
        project=project, hd2d=SimpleNamespace(active=hd2d, newly_buried=[], object_spot=lambda x, y, entity=None:
                                              Hd2dView.object_spot(view, x, y, entity), ids_under=lambda x, y: [],
                              floor_arrival=lambda at, up: Hd2dView.floor_arrival(view, at, up)),
        clipboard=clipboard, prefabs=[CRATE], selected=None, menu=None, mouse=(300.0, 300.0), said=said, opened=[],
        lighting=SimpleNamespace(light=None), place_prefab=None,
        _say=lambda text, ok=True: said.append((text, ok)), _reload=lambda: None, _rebuild=lambda: None,
        _entity_at=lambda wx, wy: None, _cell_under=lambda x, y: None, _in_map=lambda x, y: True,
        _to_world=lambda x, y: (x, y), _image=lambda path: None)
    studio._open_new_room = lambda door_at=None: studio.opened.append(door_at)
    studio.select = lambda entity_id: setattr(studio, "selected", entity_id)
    studio._entity = lambda entity_id: Studio._entity(studio, entity_id)
    for name in ("_edit", "_after_change", "place_at", "paste_at", "paste_here", "_spot_at", "_place_here", "add_door_to",
                 "_open_menu"):
        if hasattr(Studio, name):
            setattr(studio, name, MethodType(getattr(Studio, name), studio))
    return studio


def _choose(studio: SimpleNamespace, label: str) -> None:
    studio._open_menu(300.0, 300.0, *(GROUND_BESIDE if studio.hd2d.active else (300.0, 300.0)))
    dict((text, act) for text, act in studio.menu[2])[label]()


def _entity(project: Project, name: str, key: str | None = None) -> dict[str, Any]:
    return next(e for e in ops.entities(project.scene(key)) if str(e.get("name", "")).startswith(name))


def _copied(project: Project, **fields: Any) -> dict[str, Any]:
    scene, new_id = ops.place_blank(project.scene(), project.current, "Barrel", 10, 10)
    return {**ops.find_entity(scene, new_id), **fields}


def test_place_here_puts_the_object_on_the_floor_under_the_mouse(game: Project) -> None:
    studio = _studio(game, hd2d=True)
    before = game.scene()
    _choose(studio, "Place Crate here")
    crate = _entity(game, "Crate")
    assert (crate["x"], crate["y"], crate["elevation"]) == DECK, studio.said
    assert game.undo() and game.scene() == before


def test_paste_here_and_ctrl_v_use_the_floor_and_replace_the_copied_height(game: Project) -> None:
    clip = _copied(game, elevation=96.0)  # (copied from a floor 3 m up)
    studio = _studio(game, hd2d=True, clipboard=clip)
    before = game.scene()
    _choose(studio, "Paste Barrel here")
    menu_paste = _entity(game, "Barrel")
    assert (menu_paste["x"], menu_paste["y"], menu_paste["elevation"]) == DECK, studio.said
    studio.paste_here()  # Ctrl+V: the same spot
    keys = _entity(game, "Barrel 2")
    assert (keys["x"], keys["y"], keys["elevation"]) == DECK
    assert game.undo() and game.undo() and game.scene() == before


def test_a_door_added_on_a_floor_stands_on_it_with_its_arrival_spot(game: Project) -> None:
    studio = _studio(game, hd2d=True)
    origin = game.current
    cellar = next(k for k, label, _p in game.rooms() if label == "Cellar")
    before, other = game.scene(), game.scene(cellar)
    _choose(studio, "Add door to Cellar")
    door, arrival = _entity(game, "Door to Cellar"), _entity(game, "Arrival from Cellar")
    assert (door["x"], door["y"], door["elevation"]) == DECK and arrival["elevation"] == 64.0, studio.said
    assert (arrival["x"], arrival["y"]) == (DECK[0], DECK[1] - 96.0), "3 m below the door, where the deck is also"
    assert "elevation" not in _entity(game, "Door to ", cellar) and "elevation" not in _entity(game, "Arrival", cellar)
    assert game.undo() and game.scene(origin) == before and game.scene(cellar) == other


def test_a_door_to_a_new_room_carries_its_floor(game: Project) -> None:
    studio = _studio(game, hd2d=True)
    _choose(studio, "Add door to a new room...")
    assert studio.opened == [DECK]
    studio.pending_door_at, studio.new_room_form = studio.opened[0], {}
    studio._flush_fields = lambda: None
    studio.switch_room = lambda key: None
    Studio.create_room(studio, "Attic")
    assert _entity(game, "Door to Attic")["elevation"] == 64.0, studio.said
    assert game.undo() and not any(e.get("name") == "Door to Attic" for e in ops.entities(game.scene()))


def test_a_spot_nobody_can_stand_on_is_refused_with_its_reason_and_changes_nothing(game: Project) -> None:
    studio = _studio(game, hd2d=True, clipboard=_copied(game))
    studio.hd2d.object_spot = lambda x, y, entity=None: "Point at the ground."
    before = game.scene()
    for label in ("Place Crate here", "Paste Barrel here", "Add door to Cellar"):
        _choose(studio, label)
        assert studio.said[-1] == ("Point at the ground.", False), label
    assert game.scene() == before


def test_a_2d_room_places_and_pastes_as_before(game: Project) -> None:
    clip = _copied(game, elevation=96.0)
    studio = _studio(game, hd2d=False, clipboard=clip)
    _choose(studio, "Place Crate here")
    crate = _entity(game, "Crate")
    assert (crate["x"], crate["y"]) == (304.0, 304.0) and "elevation" not in crate
    studio.mouse = (300.0, 316.0)
    studio.paste_here()
    pasted = _entity(game, "Barrel")
    assert (pasted["x"], pasted["y"], pasted["elevation"]) == (304.0, 320.0, 96.0), "the copy keeps its own, as before"
    _choose(studio, "Add door to Cellar")
    assert "elevation" not in _entity(game, "Door to Cellar") and "elevation" not in _entity(game, "Arrival from Cellar")


def test_a_pasted_copy_on_the_ground_leaves_no_elevation_where_there_was_none(game: Project) -> None:
    scene, new_id = ops.paste_entity(game.scene(), game.current, _copied(game), 5.0, 6.0, elevation=0.0)
    assert "elevation" not in ops.find_entity(scene, new_id)


def test_ground_below_the_rooms_zero_is_a_place_too(game: Project) -> None:
    """A hollow dug 1 m deep: Place, Paste, Ctrl+V and Add door stand 32 px down, as the room format allows."""
    studio = _studio(game, hd2d=True, clipboard=_copied(game), z=-1.0)
    _choose(studio, "Place Crate here")
    _choose(studio, "Paste Barrel here")
    studio.paste_here()
    _choose(studio, "Add door to Cellar")
    got = [_entity(game, name)["elevation"] for name in ("Crate", "Barrel", "Barrel 2", "Door to Cellar", "Arrival from")]
    assert got == [-32.0] * 5, (got, studio.said)


SCENE: dict[str, Any] = {"entities": []}


def test_where_the_floor_ends_the_arrival_is_the_next_side_else_the_door_itself() -> None:
    class Deck:  # a deck only east of x = 6 m
        def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str] | None:
            return (2.0, "deck") if x > 6.0 and z == 2.0 else None

    view = SimpleNamespace(_feet_below_centre=lambda entity=None: 18.0, studio=SimpleNamespace(
        window=SimpleNamespace(hd2d_world=Deck()), project=SimpleNamespace(player=None, scene=lambda: SCENE)))
    assert Hd2dView.floor_arrival(view, (400.0, 400.0), 64.0) == (400.0, 304.0), "below, when the deck is there"
    assert Hd2dView.floor_arrival(view, (150.0, 400.0), 64.0) == (246.0, 400.0), "to the right, the first side with the deck"
    assert Hd2dView.floor_arrival(view, (20.0, 400.0), 64.0) == (20.0, 418.0), "no side has it: the door's spot, the feet on it"


def test_a_copy_that_only_names_its_template_is_placed_with_the_templates_feet(game: Project) -> None:
    from engine import prefabs

    manager = prefabs.PrefabManager()
    manager._prefabs = {"guard": {"id": "guard", "entity": {"name": "Guard", "components": {"collider": {"auto": True}}}}}
    manager._loaded = True
    saved, prefabs._instance = prefabs._instance, manager
    try:
        studio = _studio(game, hd2d=True, clipboard={"id": "c", "name": "Guard", "x": 0, "y": 0, "prefab_id": "guard"})
        seen: list[Any] = []
        studio.hd2d.object_spot = lambda x, y, entity=None: seen.append(entity) or "stop"
        studio.paste_here()
    finally:
        prefabs._instance = saved
    assert seen[0]["components"] == {"collider": {"auto": True}}, "the template's collider reaches the feet rule"


def test_a_door_on_a_low_sill_still_arrives_on_the_ground_outside_it() -> None:
    """A cottage's floor 0.1 m up: the ground 3 m south is within a step of it, so it is the arrival, as before."""
    class Ground:
        def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str] | None:
            return (0.0, "ground") if abs(z) <= 0.5 else None

    view = SimpleNamespace(_feet_below_centre=lambda entity=None: 18.0, studio=SimpleNamespace(
        window=SimpleNamespace(hd2d_world=Ground()), project=SimpleNamespace(player=None, scene=lambda: SCENE)))
    assert Hd2dView.floor_arrival(view, (400.0, 400.0), 3.2) == (400.0, 304.0)


def test_a_narrow_floor_brings_the_feet_back_onto_the_doors_spot() -> None:
    """A bridge's south strip or a 0.8 m deep platform: no side 3 m away has the floor; the feet land where the click was."""
    class Strip:  # a floor only at feet y 23.4 .. 24.2 m
        def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str] | None:
            return (1.0, "strip") if 23.4 <= y <= 24.2 and z == 1.0 else None

    view = SimpleNamespace(_feet_below_centre=lambda entity=None: 18.0, studio=SimpleNamespace(
        window=SimpleNamespace(hd2d_world=Strip()), project=SimpleNamespace(player=None, scene=lambda: SCENE)))
    x, y = Hd2dView.floor_arrival(view, (640.0, 23.5 * 32), 32.0)
    assert (x, y) == (640.0, 23.5 * 32 + 18.0), "the feet (not the centre) are on the spot"
    assert Strip().stand(x / 32, (y - 18.0) / 32, 1.0, 0.3, 0.19) is not None


def test_a_spot_inside_a_solid_object_is_skipped() -> None:
    class Wide:
        def stand(self, x: float, y: float, z: float, hw: float, hd: float) -> tuple[float, str] | None:
            return (2.0, "deck")

    boulder = {"id": "b", "name": "Boulder", "x": 400.0, "y": 304.0, "solid": True}
    view = SimpleNamespace(_feet_below_centre=lambda entity=None: 18.0, studio=SimpleNamespace(
        window=SimpleNamespace(hd2d_world=Wide()), project=SimpleNamespace(player=None, scene=lambda: {"entities": [boulder]})))
    assert Hd2dView.floor_arrival(view, (400.0, 400.0), 64.0) == (400.0, 496.0), "the spot below is a boulder: the next side"
