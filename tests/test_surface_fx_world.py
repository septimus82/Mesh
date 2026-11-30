"""SurfaceFX in an HD-2D room's floors (a real collision world, built headless from tooling/hd2d_assets/
stone_crossing.glb): the surface is the floor the feet stand on at their own height (a wooden deck over a river, the
painted ground under it), never the ground below an elevated character; prints lie on that floor and are dropped at
its edge. Integration: the world's builder reads the model file."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import surface_fx as fx
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.hd2d.world import build_world

pytestmark = [pytest.mark.integration]

REPO = Path(__file__).resolve().parents[1]
CROSSING = REPO / "tooling" / "hd2d_assets" / "stone_crossing.glb"
P = 32.0


def _room(*, surface: str = "wood", river: bool = False) -> SimpleNamespace:
    """The crossing at (16, 12) m: platforms 2 m up west and east, stairs, and a deck between them (x 13-19 m);
    optionally a shallow river running north-south under the deck."""
    hd2d = {"structures": [{"id": "crossing", "model": "crossing.glb", "x": 16 * P, "y": 12 * P,
                            **({"surface": surface} if surface else {})}],
            "ground": {"to": [32 * P, 24 * P]}}
    if river:
        hd2d["rivers"] = [{"id": "brook", "points": [[16 * P, 0, 3 * P, 0.3 * P], [16 * P, 24 * P, 3 * P, 0.3 * P]]}]
    settings = parse_hd2d(hd2d)
    world, _models, _aside = build_world(settings, None, lambda rel: CROSSING if rel == "crossing.glb" else REPO / rel)
    return SimpleNamespace(hd2d_world=world, hd2d_renderer=SimpleNamespace(settings=settings, terrain=None),
                           water_bodies=[], surface_marks=None)


def test_on_the_deck_it_is_the_decks_surface_and_under_it_the_grounds() -> None:
    room = _room()
    assert fx.surface_at(room, 16 * P, 12 * P, 2.0) == ("wood", 2.0)  # on the deck
    assert fx.surface_at(room, 9 * P, 12 * P, 2.0) == ("wood", 2.0)  # the platform: the same structure
    assert fx.surface_at(room, 16 * P, 12 * P, 0.0) == (None, 0.0)  # under it: the plain ground (no surface)
    assert fx.surface_at(_room(surface=""), 16 * P, 12 * P, 2.0) == (None, 2.0)  # a structure without one: none


def test_a_river_under_the_deck_is_water_below_and_wood_above() -> None:
    room = _room(river=True)
    assert fx.surface_at(room, 16 * P, 12 * P, 0.0)[0] == "water"
    assert fx.surface_at(room, 16 * P, 12 * P, 2.0) == ("wood", 2.0)  # (a deck over water: dry)


def test_a_print_lies_on_the_floor_it_was_made_on_and_none_hangs_over_an_edge() -> None:
    world = _room().hd2d_world
    on_deck = fx.print_corners(world, 16 * P, 12 * P, 2.0, (1.0, 0.0), 1)
    assert on_deck is not None and {round(c[2], 3) for c in on_deck} == {2.05}  # (the deck, not the ground 2 m below)
    below = fx.print_corners(world, 16 * P, 12 * P, 0.0, (1.0, 0.0), 1)
    assert below is not None and {round(c[2], 3) for c in below} == {0.05}
    edges = [fx.print_corners(world, 16 * P, y, 2.0, (0.0, 1.0), 1) for y in range(int(11 * P), int(13.5 * P))]
    assert None in edges  # (somewhere along the deck's side a corner would fall off it: that print is dropped)


def test_a_structures_surface_is_checked_where_it_is_written() -> None:
    with pytest.raises(Hd2dSettingsError, match="surface must be one of"):
        parse_hd2d({"structures": [{"model": "a.glb", "surface": "lava"}]})
    assert parse_hd2d({"structures": [{"model": "a.glb"}]}).structures[0].surface == ""


def test_the_starter_tilesets_ground_says_what_it_is_underfoot() -> None:
    import json
    import sys

    sys.path.insert(0, str(REPO / "tooling"))
    import make_starter_tileset as maker

    data = json.loads((REPO / "assets" / "tilesets" / "starter.json").read_text(encoding="utf-8"))
    assert data == maker.tileset(), "run: py -3.13 tooling/make_starter_tileset.py (the JSON and its maker agree)"
    surfaces = {p["value"] for t in data["tiles"] for p in t["properties"] if p["name"] == "surface"}
    ground = {t["id"] for t in data["tiles"] if {"name": "layer", "type": "string", "value": "ground"} in t["properties"]}
    marked = {t["id"] for t in data["tiles"] if any(p["name"] == "surface" for p in t["properties"])}
    assert surfaces <= set(fx.SURFACES) and marked == ground - {6}  # (every ground tile but the carpet)
