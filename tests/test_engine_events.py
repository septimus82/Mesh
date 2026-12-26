"""Mesh's own events need no line in a project's events.json, and engine.constants.ENGINE_EVENTS names them all."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from engine.constants import ENGINE_EVENTS
from engine.tooling_runtime.event_validator import EventValidatorCore

pytestmark = pytest.mark.fast

ENGINE = Path(__file__).resolve().parent.parent / "engine"


def test_every_event_the_engine_sends_is_in_the_list() -> None:
    """Read from its code: a name written out, or an ``EVENT_...`` constant, where an event is sent."""
    constants: dict[str, str] = {}
    literals: set[str] = set()
    named: set[str] = set()
    for path in sorted(ENGINE.rglob("*.py")):
        if path.relative_to(ENGINE).as_posix().startswith(("editor", "studio", "tooling")):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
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
    assert sorted(sent - ENGINE_EVENTS) == []


@pytest.mark.builtin_behaviours
def test_every_event_a_behaviour_names_by_default_is_in_the_list() -> None:
    from engine.behaviours.registry import BEHAVIOUR_REGISTRY, get_behaviour_param_defs

    defaults = {spec.default for name in BEHAVIOUR_REGISTRY for key, spec in get_behaviour_param_defs(name).items()
                if key.endswith("event") and isinstance(spec.default, str) and spec.default}
    assert "died" in defaults
    assert sorted(defaults - ENGINE_EVENTS) == []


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
