"""Episode 01-05 paths on the real runtime: the scene's own entities in a hidden ``GameWindow`` (T3g-2C, #946).

These replace the hand-wired harnesses (a gameplay bus, a quest runner and a cutscene runner routed by the test): each
path is an action script played by ``mesh episode replay-check``, as Episode 06's tests are. A path that stops short
fails the replay itself (``assert_flag``). Every run is then checked against what the game recorded: the episode's quest
is ``completed`` in the final state, its completion event and reward flag are there, and the episode's own events are
on the bus. The event and digest streams of two runs of the same script must be byte-identical.

``replay-check`` can play an action and assert a flag, not read a hit point, the clock or whether a cutscene is
running, so the checks that need those are in ``tests/test_episode_state_real_window.py``, on the same window.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import mesh_cli

pytestmark = [pytest.mark.slow]

Action = dict[str, Any]

# scene -> (the episode's quest, the event its last stage emits, the flag its reward sets)
QUESTS = {
    "episode_01_intro.json": ("episode_01", "quest_episode_01_complete", "episode_01_complete"),
    "episode_02_ep02.json": ("episode_02_ep02", "quest_ep02_complete", "episode_02_ep02_complete"),
    "episode_03_ep03.json": ("episode_03_ep03", "quest_ep03_complete", "episode_03_ep03_complete"),
    "episode_04_ep04.json": ("episode_04_ep04", "quest_ep04_complete", "episode_04_ep04_complete"),
    "episode_05_ep05.json": ("episode_05_ep05", "quest_ep05_complete", "episode_05_ep05_complete"),
}


def _emit(t: int, event: str, **payload: Any) -> Action:
    action: Action = {"t": t, "type": "emit", "event": event}
    if payload:
        action["payload"] = payload
    return action


def _interact(t: int, entity: str) -> Action:
    return {"t": t, "type": "interact", "entity": entity}


def _choose(t: int, choice: int) -> Action:
    return {"t": t, "type": "dialogue_choose", "choice": choice}


def _save(t: int, slot: str) -> Action:
    return {"t": t, "type": "save", "slot": slot}


def _restore(t: int, slot: str) -> Action:
    return {"t": t, "type": "restore", "slot": slot}


def _flag(t: int, flag: str, value: bool = True) -> Action:
    return {"t": t, "type": "assert_flag", "flag": flag, "value": value}


def _event_names(out_dir: Path) -> list[str]:
    lines = (out_dir / "events.ndjson").read_text(encoding="utf-8").splitlines()
    return [str(json.loads(line)["event_type"]) for line in lines if line]


def _play(tmp_path: Path, scene: str, actions: list[Action], *, name: str = "run", dt: float = 0.2,
          events: tuple[str, ...] = ()) -> Path:
    """Play ``actions`` once; the out dir (replay_report.json, events.ndjson, digests.json).

    The episode's quest must have completed in the game's own quest state, its completion event been sent and its reward
    flag set, and ``events`` (the path's own, besides the episode's ``_entered``) been sent.
    """
    out_dir = tmp_path / name
    out_dir.mkdir(parents=True, exist_ok=True)
    ticks = max(int(a["t"]) for a in actions) + 3
    script = {"dt_schedule": [dt] * ticks, "actions": actions, "steps": [{"dump_state": True}]}
    script_path = out_dir / "script.json"
    script_path.write_text(json.dumps(script, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    rc = mesh_cli.main(["episode", "replay-check", "--scene", scene, "--script", str(script_path),
                        "--out-dir", str(out_dir), "--seed", "123", "--quiet"])
    assert rc == 0
    report = json.loads((out_dir / "replay_report.json").read_text(encoding="utf-8"))
    assert report["ok"] is True, report
    assert report["determinism"]["events_match"] is True
    assert report["determinism"]["digests_match"] is True

    quest_id, quest_event, reward_flag = QUESTS[scene]
    final = json.loads((out_dir / "final_state_bundle.json").read_text(encoding="utf-8"))["final_state"]
    quest = final["quest_state"]["quests"][quest_id]
    assert quest["status"] == "completed", quest
    assert quest["completed_stages"] == ["step0", "step1", "step2"], quest
    assert final["flags"].get(reward_flag) is True, reward_flag
    names = _event_names(out_dir)
    for expected in (f"{final['episode_prefix']}_entered", quest_event, *events):
        assert expected in names, expected
    return out_dir


def _same_twice(tmp_path: Path, scene: str, actions: list[Action]) -> None:
    a = _play(tmp_path, scene, actions, name="a")
    b = _play(tmp_path, scene, actions, name="b")
    assert (a / "events.ndjson").read_bytes() == (b / "events.ndjson").read_bytes()
    assert (a / "digests.json").read_bytes() == (b / "digests.json").read_bytes()


# --- Episode 01 -------------------------------------------------------------------------------------------------

EP01 = "episode_01_intro.json"


def _ep01(choice: int, *, saves: tuple[Action, ...] = ()) -> list[Action]:
    return [_emit(0, "ep01_entered"), *saves, _choose(4, choice), _interact(5, "episode_01_journal"),
            _flag(6, "ep01.exit_unlocked"), _interact(7, "episode_01_exit_door"), _flag(10, "ep01.complete")]


def test_episode_01_help_path(tmp_path: Path) -> None:
    actions = _ep01(0)
    actions.insert(-1, _flag(6, "ep01.choice_help"))
    actions.insert(-1, _flag(6, "ep01.choice_solo", False))
    _play(tmp_path, EP01, actions, events=("ep01_complete",))


def test_episode_01_solo_path(tmp_path: Path) -> None:
    actions = _ep01(1)
    actions.insert(-1, _flag(6, "ep01.choice_solo"))
    actions.insert(-1, _flag(6, "ep01.choice_help", False))
    _play(tmp_path, EP01, actions, events=("ep01_complete",))


def test_episode_01_save_restore_mid_cutscene(tmp_path: Path) -> None:
    _play(tmp_path, EP01, _ep01(0, saves=(_save(1, "cutscene"), _restore(2, "cutscene"))), events=("ep01_complete",))


def test_episode_01_save_restore_mid_dialogue(tmp_path: Path) -> None:
    _play(tmp_path, EP01, _ep01(1, saves=(_save(2, "dialogue"), _restore(3, "dialogue"))), events=("ep01_complete",))


def test_episode_01_is_deterministic(tmp_path: Path) -> None:
    _same_twice(tmp_path, EP01, _ep01(0))


# --- Episode 02 -------------------------------------------------------------------------------------------------

EP02 = "episode_02_ep02.json"
_E2 = "episode_02_ep02_"


def _ep02_stabilize(*, saves: tuple[Action, ...] = (), first: int = 4) -> list[Action]:
    return [_emit(0, "ep02_entered"), *saves, _choose(first, 0), _interact(5, _E2 + "signal_terminal"),
            _interact(6, _E2 + "relay_a"), _interact(7, _E2 + "relay_b"), _interact(8, _E2 + "relay_c"),
            _interact(9, _E2 + "exit_door"), _flag(12, "ep02.complete")]


def _ep02_shutdown(*, saves: tuple[Action, ...] = ()) -> list[Action]:
    return [_emit(0, "ep02_entered"), *saves, _choose(4, 1), _interact(5, _E2 + "signal_terminal"),
            _interact(6, _E2 + "breaker"), _interact(7, _E2 + "exit_door"), _flag(10, "ep02.complete")]


def test_episode_02_stabilize_path(tmp_path: Path) -> None:
    actions = _ep02_stabilize()
    actions[-1:-1] = [_flag(8, "ep02.choice_stabilize"), _flag(8, "ep02.choice_shutdown", False),
                      _flag(8, "ep02.signal_stable"), _flag(8, "ep02.signal_off", False),
                      _flag(8, "ep02.exit_unlocked")]
    _play(tmp_path, EP02, actions, events=("ep02_signal_stable",))


def test_episode_02_shutdown_path(tmp_path: Path) -> None:
    actions = _ep02_shutdown()
    actions[-1:-1] = [_flag(7, "ep02.choice_shutdown"), _flag(7, "ep02.choice_stabilize", False),
                      _flag(7, "ep02.signal_off"), _flag(7, "ep02.signal_stable", False),
                      _flag(7, "ep02.exit_unlocked")]
    _play(tmp_path, EP02, actions, events=("ep02_signal_off",))


def test_episode_02_save_restore_mid_cutscene(tmp_path: Path) -> None:
    _play(tmp_path, EP02, _ep02_shutdown(saves=(_save(1, "cutscene"), _restore(2, "cutscene"))))


def test_episode_02_save_restore_mid_dialogue(tmp_path: Path) -> None:
    _play(tmp_path, EP02, _ep02_stabilize(saves=(_save(2, "dialogue"), _restore(3, "dialogue"))))


def test_episode_02_save_restore_mid_objective_half_relays(tmp_path: Path) -> None:
    actions = [_emit(0, "ep02_entered"), _choose(2, 0), _interact(3, _E2 + "signal_terminal"),
               _interact(4, _E2 + "relay_a"), _flag(4, "ep02.relay_1_done"), _flag(4, "ep02.relay_2_done", False),
               _save(5, "half"), _restore(6, "half"),
               _flag(6, "ep02.relay_1_done"), _flag(6, "ep02.relay_2_done", False),
               _interact(7, _E2 + "relay_b"), _interact(8, _E2 + "relay_c"), _interact(9, _E2 + "exit_door"),
               _flag(12, "ep02.complete")]
    _play(tmp_path, EP02, actions)


def test_episode_02_is_deterministic(tmp_path: Path) -> None:
    _same_twice(tmp_path, EP02, _ep02_stabilize())


# --- Episode 03 -------------------------------------------------------------------------------------------------

EP03 = "episode_03_ep03.json"
_E3 = "episode_03_ep03_"


def _sigils(t: int) -> list[Action]:
    return [_interact(t, _E3 + "sigil_a"), _interact(t + 1, _E3 + "sigil_b"), _interact(t + 2, _E3 + "sigil_c")]


def test_episode_03_hints_enabled_path(tmp_path: Path) -> None:
    actions = [_emit(0, "ep03_entered"), _choose(2, 0), _flag(2, "ep03.no_hints", False),
               _interact(3, _E3 + "hint_plaque"), *_sigils(4), _flag(8, "ep03.solved"),
               _interact(9, _E3 + "exit_door"), _flag(12, "ep03.complete")]
    _play(tmp_path, EP03, actions, events=("ep03_hint_shown",))


def test_episode_03_no_hints_path(tmp_path: Path) -> None:
    actions = [_emit(0, "ep03_entered"), _choose(2, 1), _flag(2, "ep03.hints_enabled", False), *_sigils(3),
               _interact(7, _E3 + "exit_door"), _flag(10, "ep03.complete"), _flag(10, "ep03.hint_seen", False)]
    _play(tmp_path, EP03, actions)


def test_episode_03_wrong_order_resets_then_can_solve(tmp_path: Path) -> None:
    actions = [_emit(0, "ep03_entered"), _choose(2, 0), _interact(3, _E3 + "sigil_b"),
               _flag(6, "ep03.seq1", False), _flag(6, "ep03.seq2", False),
               _interact(8, _E3 + "sigil_a"), *_sigils(12)[1:], _interact(15, _E3 + "exit_door"),
               _flag(18, "ep03.complete")]
    _play(tmp_path, EP03, actions, events=("ep03_wrong_order", "ep03_reset_start"))


def test_episode_03_save_restore_mid_puzzle(tmp_path: Path) -> None:
    actions = [_emit(0, "ep03_entered"), _choose(2, 0), _interact(3, _E3 + "sigil_a"), _flag(3, "ep03.seq2", False),
               _save(4, "puzzle"), _restore(5, "puzzle"), _flag(5, "ep03.seq2", False),
               _interact(6, _E3 + "sigil_b"), _interact(7, _E3 + "sigil_c"), _interact(8, _E3 + "exit_door"),
               _flag(11, "ep03.complete")]
    _play(tmp_path, EP03, actions)


def test_episode_03_is_deterministic(tmp_path: Path) -> None:
    actions = [_emit(0, "ep03_entered"), _choose(2, 0), _interact(3, _E3 + "hint_plaque"), *_sigils(4),
               _interact(8, _E3 + "exit_door"), _flag(11, "ep03.complete")]
    _same_twice(tmp_path, EP03, actions)


# --- Episode 04 -------------------------------------------------------------------------------------------------

EP04 = "episode_04_ep04.json"
_E4 = "episode_04_ep04_"


_EP04_EVENTS = ("ep04_combat_started", "ep04_all_enemies_dead", "ep04_reward_collected")


def _kill(t: int, name: str) -> Action:
    # (replay-check has no damage action: the death is the event Health sends. The sentries take real damage, and
    # their hit points survive a save, in tests/test_episode_state_real_window.py.)
    return _emit(t, "died", name=name)


def test_episode_04_easy_path(tmp_path: Path) -> None:
    actions = [_emit(0, "ep04_entered"), _choose(2, 0), _flag(2, "ep04.hard_mode", False),
               _kill(3, "Episode04SentryEasy"), _flag(4, "ep04.all_enemies_dead"),
               _interact(5, _E4 + "reward_cache"), _flag(8, "ep04.complete")]
    _play(tmp_path, EP04, actions, events=_EP04_EVENTS)


def test_episode_04_hard_path(tmp_path: Path) -> None:
    actions = [_emit(0, "ep04_entered"), _choose(2, 1), _flag(2, "ep04.easy_mode", False),
               _kill(3, "Episode04SentryHardA"), _flag(4, "ep04.all_enemies_dead", False),
               _kill(5, "Episode04SentryHardB"), _flag(6, "ep04.all_enemies_dead"),
               _interact(7, _E4 + "reward_cache"), _flag(10, "ep04.complete")]
    _play(tmp_path, EP04, actions, events=_EP04_EVENTS)


def test_episode_04_save_restore_mid_cutscene_then_complete(tmp_path: Path) -> None:
    actions = [_emit(0, "ep04_entered"), _save(1, "cutscene"), _restore(2, "cutscene"), _choose(4, 0),
               _kill(5, "Episode04SentryEasy"), _interact(6, _E4 + "reward_cache"), _flag(9, "ep04.complete")]
    _play(tmp_path, EP04, actions, events=_EP04_EVENTS)


def test_episode_04_save_restore_mid_dialogue_and_mid_combat(tmp_path: Path) -> None:
    actions = [_emit(0, "ep04_entered"), _save(2, "dialogue"), _restore(3, "dialogue"), _choose(4, 1),
               _kill(5, "Episode04SentryHardA"), _save(6, "combat"), _restore(7, "combat"),
               _flag(7, "ep04.all_enemies_dead", False), _kill(8, "Episode04SentryHardB"),
               _save(9, "after_kills"), _restore(10, "after_kills"),
               _interact(11, _E4 + "reward_cache"), _flag(14, "ep04.complete")]
    _play(tmp_path, EP04, actions, events=_EP04_EVENTS)


def test_episode_04_is_deterministic(tmp_path: Path) -> None:
    actions = [_emit(0, "ep04_entered"), _choose(2, 1), _kill(3, "Episode04SentryHardA"),
               _kill(4, "Episode04SentryHardB"), _interact(5, _E4 + "reward_cache"), _flag(8, "ep04.complete")]
    _same_twice(tmp_path, EP04, actions)


# --- Episode 05 -------------------------------------------------------------------------------------------------

EP05 = "episode_05_ep05.json"
_E5 = "episode_05_ep05_"


def _ep05(*, side: bool, saves: tuple[Action, ...] = ()) -> list[Action]:
    actions = [_emit(0, "ep05_entered"), _choose(2, 0 if side else 1)]
    if side:
        actions.append(_interact(3, _E5 + "notice_board"))
    actions += [_emit(4, "ep05_vendor_opened"), _interact(5, _E5 + "vendor"), *saves,
                _emit(9, "ep05_night_gate_opened"), _interact(10, _E5 + "mentor")]
    if side:
        actions.append(_interact(11, _E5 + "reward_bonus_cache"))
    else:
        actions.append(_interact(11, _E5 + "reward_cache"))
    actions += [_interact(12, _E5 + "exit_door"), _flag(15, "ep05.complete"),
                _flag(15, "ep05.reward_bonus_collected", side)]
    return actions


def test_episode_05_required_path(tmp_path: Path) -> None:
    _play(tmp_path, EP05, _ep05(side=False), events=("ep05_vendor_spoken", "ep05_tavern_met"))


def test_episode_05_side_objective_bonus_path(tmp_path: Path) -> None:
    _play(tmp_path, EP05, _ep05(side=True), events=("ep05_vendor_spoken", "ep05_tavern_met", "ep05_reward_bonus_collected"))


def test_episode_05_save_restore_mid_day(tmp_path: Path) -> None:
    _play(tmp_path, EP05, _ep05(side=True, saves=(_save(6, "midday"), _restore(7, "midday"))),
          events=("ep05_vendor_spoken", "ep05_reward_bonus_collected"))


def test_episode_05_is_deterministic(tmp_path: Path) -> None:
    _same_twice(tmp_path, EP05, _ep05(side=True, saves=(_save(6, "midday"), _restore(7, "midday"))))


# --- Scene size ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("scene", "budget"), [(EP01, 20), (EP02, 25), (EP03, 26), (EP04, 26), (EP05, 26)])
def test_episode_scene_stays_within_its_entity_budget(scene: str, budget: int) -> None:
    """How many entities an episode's scene may spawn (a read of the shipped scene, as the old harness checked)."""
    entities = json.loads((Path("scenes") / scene).read_text(encoding="utf-8"))["entities"]
    assert len(entities) <= budget
