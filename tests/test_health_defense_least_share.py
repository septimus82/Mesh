"""E50: armour can swallow a whole blow (``Health.apply_damage`` takes the player's defence off with no floor), and the player
saw "Miss" for a blow that hit. Config ``defense_least_share`` (default 0: every game exactly as before) is the share of a blow
that always gets through; a blow armour still swallows says so in its ``combat_miss`` payload (``reason: "armour"``)."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours import health as health_module
from engine.behaviours.health import Health
from engine.config import EngineConfig
from engine.schema_validation import SchemaValidationError, validate

pytestmark = pytest.mark.fast


def _hero(monkeypatch: pytest.MonkeyPatch, *, defense: float = 2.0, share: Any = None, player: bool = True,
          hp: float = 1000.0) -> tuple[Health, list[tuple[str, dict[str, Any]]]]:
    """A player (or not) with ``defense``, and the events its Health sends."""
    told: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(health_module, "emit_gameplay_event", lambda _w, kind, payload=None, **_k: told.append((kind, payload or {})))
    monkeypatch.setattr(health_module, "is_player", lambda *_a: player)
    config = EngineConfig()
    if share is not None:
        config.defense_least_share = share
    window: Any = SimpleNamespace(engine_config=config, event_bus=None, scene_controller=None,
                             game_state_controller=SimpleNamespace(get_player_stats=lambda: {"defense": defense, "max_hp": hp}))
    entity: Any = SimpleNamespace(mesh_name="hero", mesh_id="hero", mesh_entity_data={}, mesh_tag="player",
                             remove_from_sprite_lists=lambda: None)
    return Health(entity, window, max_hp=hp, hp=hp), told


def _blow(monkeypatch: pytest.MonkeyPatch, amount: float, **kw: Any) -> tuple[float, list[str], dict[str, Any]]:
    health, told = _hero(monkeypatch, **kw)
    before = health.hp
    health.apply_damage(amount, source_entity="x")
    kinds = [kind for kind, _p in told]
    return before - health.hp, kinds, next(p for k, p in told if k in ("combat_hit", "combat_miss"))


def test_a_share_lets_small_blows_through_exactly_and_the_table_of_the_docs_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    # defence 2, share 20 %: (blow, damage now, damage before)
    for blow, now, before in ((1, 1.0, 0.0), (2, 1.0, 0.0), (3, 1.0, 1.0), (10, 8.0, 8.0), (0.5, 0.1, 0.0)):
        taken, kinds, _p = _blow(monkeypatch, float(blow), share=0.2)
        assert taken == pytest.approx(now) and ("combat_hit" in kinds) == (now > 0), (blow, taken, kinds)
        assert _blow(monkeypatch, float(blow))[0] == pytest.approx(before)  # (no share: as ever)


def test_a_blow_armour_swallows_is_the_same_miss_as_ever_with_its_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    taken, kinds, payload = _blow(monkeypatch, 2.0)
    assert taken == 0.0 and kinds == ["combat_miss"] and payload["reason"] == "armour"
    assert {"attacker", "source", "target", "amount", "was_crit", "target_id", "guarded"} <= set(payload)
    _taken, kinds, payload = _blow(monkeypatch, 3.0)
    assert kinds[0] == "combat_hit" and "reason" not in payload
    _taken, kinds, payload = _blow(monkeypatch, 0.0)  # (no blow at all is no armour's doing)
    assert kinds == ["combat_miss"] and "reason" not in payload
    _taken, kinds, payload = _blow(monkeypatch, 5.0, player=False)  # (only the player has defence)
    assert _taken == 5.0 and "reason" not in payload


def test_random_blows_without_a_share_are_what_they_always_were(monkeypatch: pytest.MonkeyPatch) -> None:
    rng = random.Random(50)
    for _ in range(1500):
        blow, defense = round(rng.uniform(0, 30), rng.choice((0, 1, 2))), float(rng.randint(0, 12))
        for share in (None, 0, 0.0):
            taken, kinds, payload = _blow(monkeypatch, blow, defense=defense, share=share)
            expected = max(0.0, blow - defense)
            assert taken == pytest.approx(expected, abs=1e-6), (blow, defense)
            assert kinds[0] == ("combat_hit" if expected > 0 else "combat_miss"), (blow, defense, kinds)
            assert ("reason" in payload) == (blow > 0 and expected <= 0), (blow, defense)


def test_random_blows_with_a_share_never_fall_below_it_nor_above_the_blow(monkeypatch: pytest.MonkeyPatch) -> None:
    rng = random.Random(51)
    for _ in range(1500):
        blow, defense, share = rng.uniform(0.1, 30), float(rng.randint(0, 12)), rng.choice((0.05, 0.2, 0.5, 1.0))
        taken, kinds, payload = _blow(monkeypatch, blow, defense=defense, share=share)
        assert taken == pytest.approx(max(blow - defense, blow * share, 1.0 if blow >= 1 else 0.0), abs=1e-3) and taken <= blow + 1e-3
        assert kinds[0] == "combat_hit" and "reason" not in payload


def test_a_share_the_config_cannot_mean_is_refused_by_its_schema_and_ignored_by_the_game(monkeypatch: pytest.MonkeyPatch) -> None:
    base = {"defense_least_share": 0.2}
    validate(base, "config.schema.json", "config.json")
    for bad in (-0.1, 1.5, "a lot", True, None):
        with pytest.raises(SchemaValidationError, match="defense_least_share"):
            validate({"defense_least_share": bad}, "config.schema.json", "config.json")
    for odd in (float("nan"), -3, "x", True, object()):  # (a stand-in or damaged config: no floor, as before)
        assert _blow(monkeypatch, 1.0, share=odd)[0] == 0.0
    assert _blow(monkeypatch, 1.0, share=7)[0] == pytest.approx(1.0)  # (above 1: all of it, never more)
