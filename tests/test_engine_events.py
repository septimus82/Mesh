"""Mesh's own events need no line in a project's events.json, and engine.constants.ENGINE_EVENTS names them all."""

from __future__ import annotations

import ast
import json
import unicodedata
from pathlib import Path

import pytest

from engine.constants import ENGINE_EVENTS
from engine.tooling_runtime.event_validator import EventValidatorCore
from tests._sources import python_files, text

pytestmark = pytest.mark.fast

ENGINE = Path(__file__).resolve().parent.parent / "engine"


# What a behaviour sends unless its author names another, by the setting that names it. (Every other setting that ends in
# "event" names one it waits for.)
SENT_BY_DEFAULT = {("EncounterCleared", "clear_event"), ("EnemyAI", "attack_event"), ("Interactable", "interact_event"),
                   ("Timer", "timer_event"), ("TriggerVolume", "on_enter_event"), ("TriggerVolume", "on_exit_event")}


def _defaults() -> dict[tuple[str, str], str]:
    from engine.behaviours.registry import BEHAVIOUR_REGISTRY, get_behaviour_param_defs

    return {(name, key): spec.default for name in BEHAVIOUR_REGISTRY for key, spec in get_behaviour_param_defs(name).items()
            if key.endswith("event") and isinstance(spec.default, str) and spec.default}


@pytest.mark.builtin_behaviours
def test_the_list_holds_exactly_the_events_the_engine_sends() -> None:
    """Read from its code: a name written out, or an ``EVENT_...`` / ``..._EVENT`` constant, in a call whose name has
    "emit" in it (or ``MeshEvent(...)``). It doesn't see a name that comes from a local variable, a constant called
    anything else, or a sender without "emit" in its name: add such an event by hand, here and to the list."""
    constants: dict[str, str] = {}
    literals: set[str] = set()
    named: set[str] = set()
    for path in python_files(ENGINE):
        if path.relative_to(ENGINE).as_posix().startswith(("editor", "studio", "tooling")):
            continue
        source = text(path)
        spelled = unicodedata.normalize("NFKC", source)  # (as the parser reads names)
        if not any(name in spelled for name in ("emit", "MeshEvent", "EVENT")):
            continue  # (all that is read below spells one of them)
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                constants.update({t.id: node.value.value for t in node.targets if isinstance(t, ast.Name)})
            if not isinstance(node, ast.Call):
                continue
            func = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if func != "MeshEvent" and "emit" not in func:
                continue
            for arg in [*node.args[:2], *(k.value for k in node.keywords if k.arg in ("type", "event_type"))]:
                for part in (arg.body, arg.orelse) if isinstance(arg, ast.IfExp) else (arg,):
                    if isinstance(part, ast.Constant) and isinstance(part.value, str):
                        literals.add(part.value)
                    name = part.attr if isinstance(part, ast.Attribute) else getattr(part, "id", "")
                    if name.startswith("EVENT_") or name.endswith("_EVENT"):
                        named.add(name)
    constants["EVENT_DAMAGE_APPLIED"] = constants["EVENT_DAMAGE_APPLIED_ALIAS"]  # (engine.constants gives it so)
    sent = literals | {constants[name] for name in named}
    assert {"died", "dialogue_choice", "collectible_picked", "monster_battle_ended"} <= sent
    sent |= {default for setting, default in _defaults().items() if setting in SENT_BY_DEFAULT}
    sent |= {"entered_zone",  # (by hand: TriggerZone sends it from a loop over two names, these four are put in a variable)
             "inventory_overlay_opened", "inventory_overlay_closed", "quest_log_opened", "quest_log_closed"}
    assert (sorted(sent - ENGINE_EVENTS), sorted(ENGINE_EVENTS - sent)) == ([], [])


@pytest.mark.builtin_behaviours
def test_an_event_a_behaviour_only_waits_for_is_no_engine_event(tmp_path: Path) -> None:
    """A quest that waits for one is never completed, unless the game sends it: doctor asks for its line in events.json."""
    waited_for = {default for setting, default in _defaults().items() if setting not in SENT_BY_DEFAULT}
    assert waited_for - ENGINE_EVENTS == {"quest_start", "use_exit", "cutscene", "open_shop"}
    quest = {"id": "q", "stages": [{"id": name, "complete_on": {"type": name}} for name in sorted(waited_for)]}
    assert _project(tmp_path, [quest]).errors == [
        f"[Quest q Stage {name} complete_on] Undefined event '{name}'" for name in ("cutscene", "open_shop", "quest_start", "use_exit")]


def _project(root: Path, quests: list[object]) -> EventValidatorCore:
    data = root / "assets/data"
    data.mkdir(parents=True)
    (data / "events.json").write_text('{"events": []}', encoding="utf-8")
    (data / "quests.json").write_text(json.dumps({"quests": quests}, ensure_ascii=False), encoding="utf-8")
    validator = EventValidatorCore(root)
    validator.load_definitions()
    validator.validate_quests()
    return validator


def test_a_quest_written_as_docs_quests_md_shows_is_valid(tmp_path: Path) -> None:
    choice = {"type": "dialogue_choice", "payload_field": "choice_id", "payload_value": "warden_turnin",
              "payload": {"entity": "FieldWarden"}}
    quest = {"id": "supplies", "title": "Supplies", "description": "The warden’s “errand”",
             "start_on_event": "collectible_picked",
             "stages": [{"id": "agree", "complete_on": choice}, {"id": "beat", "complete_on": {"type": "died"}},
                        {"id": "crate", "complete_on": ["collectible_picked"]}]}
    assert _project(tmp_path, [quest]).errors == []


def test_an_event_nobody_sends_is_still_refused(tmp_path: Path) -> None:
    quest = {"id": "q", "stages": [{"id": "s", "complete_on": {"type": "diedd"}}]}
    assert _project(tmp_path, [quest]).errors == ["[Quest q Stage s complete_on] Undefined event 'diedd'"]


def test_the_content_audit_knows_the_engines_events_too(tmp_path: Path) -> None:
    from engine.content_integrity import _Collector, _validate_reference_sets

    collector = _Collector()
    refs = [(name, "assets/data/quests.json", "$", "quest_event") for name in ("died", "diedd")]
    *_, missing = _validate_reference_sets(collector=collector, event_refs=refs, known_events=set(), dialogue_refs=[],
                                           known_dialogues=set(), cutscene_refs=[], known_cutscenes=set())
    assert missing == ("diedd",)
