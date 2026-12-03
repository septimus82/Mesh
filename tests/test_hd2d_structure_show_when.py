"""#802: a structure in ``settings.hd2d.structures`` with ``show_when`` ({require_flags, forbid_flags}, as an entity's
ConditionalActivator) is drawn and collided with only while the flags allow. Parser, collision, the per-frame refresh."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d.glb import load_glb
from engine.hd2d.runtime import refresh_structures
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.hd2d.world import PIXELS_PER_METRE, build_world

COTTAGE = Path(__file__).resolve().parents[1] / "assets" / "hd2d_starter" / "models" / "cottage.glb"
MODEL = "assets/hd2d_starter/models/cottage.glb"
AT = (384.0, 256.0)


def _hd2d(show_when: object = None, strict: bool = True) -> dict:
    structure: dict = {"id": "gate", "model": MODEL, "x": AT[0], "y": AT[1]}
    if show_when is not None:
        structure["show_when"] = show_when
    return {"structures": [structure, {"id": "always", "model": MODEL, "x": 1500.0, "y": 256.0}],
            "ground": {"from": [0, 0], "to": [2048, 512]}}


def _flags(**on: bool) -> object:
    return lambda name, default=False: on.get(name, default)


def test_show_when_parses_and_decides_by_the_entities_flag_test() -> None:
    gate, always = parse_hd2d(_hd2d({"require_flags": ["open"], "forbid_flags": ["burned"]})).structures
    assert gate.show_when == (("open",), ("burned",)) and always.show_when == ((), ())
    assert not gate.shown(_flags()) and gate.shown(_flags(open=True)) and not gate.shown(_flags(open=True, burned=True))
    assert always.shown(_flags()) and always.shown(None) and gate.shown(None)  # (no flags to read: as authored)


@pytest.mark.parametrize("bad", ["open", ["open"], {"require": ["open"]}, {"require_flags": "open"},
                                 {"forbid_flags": [3]}, {"require_flags": [""]}])
def test_a_malformed_show_when_is_refused_naming_it(bad: object) -> None:
    for lenient in (False, True):
        with pytest.raises(Hd2dSettingsError, match=r"structures\[0\]\.show_when"):
            parse_hd2d(_hd2d(bad), lenient=lenient)


def _world(show_when: object) -> tuple[Any, Any]:
    settings = parse_hd2d(_hd2d(show_when))
    world, _models, _aside = build_world(settings, None, lambda rel: COTTAGE, models={MODEL: load_glb(COTTAGE)})
    assert world is not None
    return settings, world


def _floors(world: Any, at: tuple[float, float]) -> set[str]:
    return {s.floor.partition("/")[0] for _h, s in world.heights_at(at[0] / PIXELS_PER_METRE, at[1] / PIXELS_PER_METRE)}


def test_a_hidden_structure_has_no_floors_and_no_walls_and_a_shown_one_gets_them_back() -> None:
    _settings, world = _world({"require_flags": ["open"]})
    walls = len(world.walls)
    assert "gate" in _floors(world, AT) and "always" in _floors(world, (1500.0, 256.0))
    world.set_hidden(frozenset({"gate"}))
    assert "gate" not in _floors(world, AT) and "ground" in _floors(world, AT)
    assert "always" in _floors(world, (1500.0, 256.0))
    assert not any(w.name.startswith("gate/") for w in world.walls)
    assert len(world.walls) < walls
    world.set_hidden(frozenset())
    assert "gate" in _floors(world, AT) and len(world.walls) == walls


def test_the_tick_refresh_follows_the_flags_and_rebuilds_only_on_a_change() -> None:
    settings, world = _world({"require_flags": ["open"]})
    flags: dict[str, bool] = {}
    renderer = SimpleNamespace(settings=settings, hidden=frozenset(), rebuilt=0)

    def hidden_now() -> frozenset[str]:
        return frozenset(st.id for st in settings.structures if not st.shown(lambda n, d=False: flags.get(n, d)))

    def set_hidden_ids(ids: frozenset[str]) -> None:
        renderer.hidden, renderer.rebuilt = ids, renderer.rebuilt + 1

    renderer.hidden_now, renderer.set_hidden_ids = hidden_now, set_hidden_ids
    window = SimpleNamespace(hd2d_renderer=renderer, hd2d_world=world)
    refresh_structures(window)
    assert renderer.hidden == {"gate"} and "gate" not in _floors(world, AT)
    refresh_structures(window)
    assert renderer.rebuilt == 1  # (nothing changed: nothing rebuilt)
    flags["open"] = True
    refresh_structures(window)
    assert renderer.hidden == frozenset() and "gate" in _floors(world, AT) and renderer.rebuilt == 2
