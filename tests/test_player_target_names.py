"""DamageOnTouch's ``target_name`` and Collectible's ``collect_by_name``: "player" in any case (also the default) means a
player by the one-player rule (D1), which a new project's "Player" is not by name; every other name stays exact, and a
sprite whose exact name matches still counts (also the behaviour's own). The player is asked once a tick (the finder's
memo). A name with no sprite of that exact name is still looked up by the room's own scan, as before (the cost is in the PR).
The behaviour's own sprite is never found as the player by the rule: a hazard or pickup on the player does nothing to it.

The rule alone, on the real finder with plain sprites; then the production behaviours in a hidden window."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.player_identity import REMOTE_AVATAR, targets_named
from tests._b01_arena import PIC, Arena, close_window, hero, hp_of, make_window


def _sprite(name: str, tag: str = "", **extra: Any) -> SimpleNamespace:
    return SimpleNamespace(mesh_name=name, mesh_tag=tag, mesh_tags=(), mesh_behaviours_runtime=[], **extra)


class _Sprites(list[Any]):
    walks = 0

    def __iter__(self) -> Iterator[Any]:
        _Sprites.walks += 1
        return super().__iter__()


def _room(*sprites: SimpleNamespace) -> Any:
    controller = SimpleNamespace(all_sprites=_Sprites(sprites), mesh_tick=1, mesh_player_memo=None)
    return SimpleNamespace(
        scene_controller=controller,
        find_sprite_by_name=lambda name: next((s for s in sprites if s.mesh_name == name), None) if name else None)


@pytest.mark.fast
@pytest.mark.parametrize("name", ["player", "Player", "PLAYER", "pLaYeR"])
def test_player_in_any_case_is_the_player_by_the_rule(name: str) -> None:
    me, other = _sprite("Hero", "player"), _sprite("Mara", "npc")
    assert targets_named(_room(other, me), name) == [me]


@pytest.mark.fast
def test_every_other_name_is_exact() -> None:
    me, mara = _sprite("Hero", "player"), _sprite("Mara", "npc")
    window = _room(me, mara)
    assert targets_named(window, "Mara") == [mara] and targets_named(window, "mara") == []
    assert targets_named(window, "Hero") == [me] and targets_named(window, "hero") == []
    assert targets_named(window, "Players") == [] and targets_named(window, " player") == [] and targets_named(window, "") == []


@pytest.mark.fast
def test_a_sprite_with_the_exact_name_still_counts_beside_the_player() -> None:
    me, decoy = _sprite("Hero", "player"), _sprite("player", "npc")  # (a game's own object, by that exact name)
    assert targets_named(_room(me, decoy), "player") == [decoy, me]
    assert targets_named(_room(_sprite("player", "player")), "player")[0].mesh_name == "player"  # (once, not twice)
    assert len(targets_named(_room(_sprite("player", "player")), "player")) == 1


@pytest.mark.fast
def test_a_peers_avatar_is_never_the_player() -> None:
    peer = _sprite("Peer", "player")
    setattr(peer, REMOTE_AVATAR, True)
    assert targets_named(_room(peer), "player") == []
    me = _sprite("Hero", "player")
    assert targets_named(_room(peer, me), "player") == [me]


@pytest.mark.fast
def test_the_player_is_asked_for_once_a_tick_not_once_per_hazard() -> None:
    window = _room(*(_sprite(f"Tile {i}") for i in range(50)), _sprite("Hero", "player"))
    _Sprites.walks = 0
    for _ in range(20):  # (20 hazards in one tick)
        assert [s.mesh_name for s in targets_named(window, "player")] == ["Hero"]
    assert _Sprites.walks == 1, "the finder's memo answers all but the first"


@pytest.mark.fast
def test_the_behaviours_own_sprite_is_left_out_of_the_rule_but_not_of_an_exact_name() -> None:
    me, other = _sprite("Player", "player"), _sprite("Mara", "npc")
    window = _room(me, other)
    assert targets_named(window, "player", exclude=me) == []
    assert targets_named(window, "player", exclude=other) == [me]
    assert targets_named(window, "Player", exclude=me) == [me]  # (named exactly: as it always did)
    own = _sprite("player", "player")
    assert targets_named(_room(own), "player", exclude=own) == [own]


# ------------------------------------------------------------------------------ the production behaviours
def _window_test(test: Any) -> Any:
    return pytest.mark.integration(pytest.mark.skipif(
        os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
        reason="real-window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")(test))


def _thing(eid: str, behaviour: str, **cfg: Any) -> dict[str, Any]:
    return {"id": eid, "name": eid.title(), "x": 50, "y": 50, "sprite": PIC, "layer": "entities",
            "behaviours": [behaviour], "behaviour_config": {behaviour: cfg}}


def _player(name: str) -> dict[str, Any]:
    out = hero()
    out["name"] = name  # (a new project's player is "Player": never the name "player" of the old default)
    return out


def _there(arena: Arena, eid: str) -> bool:
    return any(getattr(s, "mesh_id", None) == eid for s in arena.sprites())


def _update(arena: Arena, eid: str, kind: str) -> None:
    next(b for b in arena.by_id(eid).mesh_behaviours_runtime if type(b).__name__ == kind).update(0.1)


def _play(tmp_path: Path, *entities: dict[str, Any]) -> tuple[Any, Arena]:
    window = make_window()
    arena = Arena(window, tmp_path)
    arena.write_room(*entities)
    arena.enter()
    return window, arena


@_window_test
@pytest.mark.parametrize("setting", [None, "player", "Player", "PLAYER"], ids=str)
@pytest.mark.parametrize("kind", ["DamageOnTouch", "Collectible"])
@pytest.mark.parametrize("name", ["Player", "Hero"])
def test_the_players_name_does_not_matter_to_a_default_hazard_or_pickup(tmp_path: Path, kind: str, name: str,
                                                                        setting: str | None) -> None:
    key = "target_name" if kind == "DamageOnTouch" else "collect_by_name"
    cfg: dict[str, Any] = {"damage": 5} if kind == "DamageOnTouch" else {}  # (the player's defence is taken off)
    if setting is not None:
        cfg[key] = setting
    window, arena = _play(tmp_path, _player(name), _thing("trap", kind, **cfg))
    try:
        _update(arena, "trap", kind)
        if kind == "DamageOnTouch":
            assert hp_of(arena.by_id("hero")) < 10
        else:
            assert not _there(arena, "trap")
    finally:
        close_window(window)


@_window_test
@pytest.mark.parametrize("kind", ["DamageOnTouch", "Collectible"])
def test_another_name_is_still_exact(tmp_path: Path, kind: str) -> None:
    key = "target_name" if kind == "DamageOnTouch" else "collect_by_name"
    window, arena = _play(tmp_path, _player("Player"), _thing("trap", kind, **{key: "Villager"}, **({"damage": 5} if kind == "DamageOnTouch" else {})))
    try:
        _update(arena, "trap", kind)
        assert hp_of(arena.by_id("hero")) == 10
        assert _there(arena, "trap")
        villager = arena.spawn({"id": "v", "name": "Villager", "x": 50, "y": 50, "sprite": PIC, "behaviours": ["Health"],
                                "behaviour_config": {"Health": {"max_hp": 10, "hp": 10}}})
        arena.place(arena.by_id("hero"), 400, 400)  # (the player away: the exact name is touched, and counts as before)
        _update(arena, "trap", kind)
        if kind == "DamageOnTouch":
            assert hp_of(villager) < 10
        else:
            assert not _there(arena, "trap")
    finally:
        close_window(window)


def _on_the_player(kind: str, name: str, **cfg: Any) -> dict[str, Any]:
    out = _player(name)
    out["behaviours"] = ["Health", kind]
    out["behaviour_config"] = {"Health": {"max_hp": 10, "hp": 10}, kind: cfg}
    return out


@_window_test
@pytest.mark.parametrize("frames", [1, 30])
@pytest.mark.parametrize("kind", ["DamageOnTouch", "Collectible"])
def test_a_hazard_or_pickup_on_the_player_does_nothing_to_it(tmp_path: Path, kind: str, frames: int) -> None:
    cfg = {"damage": 9} if kind == "DamageOnTouch" else {}
    window, arena = _play(tmp_path, _on_the_player(kind, "Player", **cfg))
    try:
        for _ in range(frames):
            _update(arena, "hero", kind)
        assert _there(arena, "hero") and hp_of(arena.by_id("hero")) == 10
    finally:
        close_window(window)


@_window_test
def test_a_player_really_named_player_with_its_own_hazard_acts_on_itself_as_it_always_did(tmp_path: Path) -> None:
    window, arena = _play(tmp_path, _on_the_player("DamageOnTouch", "player", damage=9))
    try:
        _update(arena, "hero", "DamageOnTouch")
        assert hp_of(arena.by_id("hero")) < 10
    finally:
        close_window(window)
