"""Dialogue behaviour that shows scripted lines via DialogueBox."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Mapping, Tuple

if TYPE_CHECKING:
    from arcade import Sprite

    from engine.behaviour_window import BehaviourWindow

from ..entity_naming import shown_of
from ..events import MeshEvent
from ..i18n import tr
from ..inventory import Inventory, get_or_create_inventory, load_item_database, parse_item_specs
from ..log_utils import get_logger
from .base import Behaviour, ParamDef
from .registry import register_behaviour
from .utils import merge_entity_data

_LOG = get_logger(__name__)


def items_missing(needed: Iterable[tuple[str, int]], held: Callable[[str], int]) -> list[tuple[str, int]]:
    """The ``(item_id, count)`` of ``needed`` the player doesn't hold (``held(item_id)`` is how many they do). One rule
    for the game's choices and Studio's conversation tester: a choice needs its ``require_items`` and what it takes."""
    totals: dict[str, int] = {}
    for item_id, count in needed:  # (["rope", "rope"] needs two)
        totals[item_id] = totals.get(item_id, 0) + count
    return [(item_id, count) for item_id, count in totals.items() if held(item_id) < count]


def _held(values: Mapping[str, Any]) -> Inventory:
    """A copy of the player's inventory, read without creating one: asking what a choice needs changes nothing."""
    bucket = values.get("inventory")
    items = bucket.get("items") if isinstance(bucket, Mapping) else None
    return Inventory({"items": {k: int(v) for k, v in items.items()} if isinstance(items, Mapping) else {}})


def choice_items_missing(choice: Mapping[str, Any], held: Callable[[str], int]) -> list[tuple[str, int]]:
    """What ``choice`` needs and the player lacks: its ``require_items``, and what its ``take_item`` takes (each
    list counted on its own: requiring a rope and taking that rope needs one)."""
    return items_missing(choice.get("require_items") or [], held) + items_missing(choice.get("take_item") or [], held)


def parse_counter_amounts(value: Any) -> dict[str, float]:
    """A choice's ``require_counters`` as ``{counter: amount}`` (``{"gold": 50}``). ``None`` is none; anything else
    malformed raises ValueError."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f'needs an object of counter amounts, like {{"gold": 50}}, not {value!r}')
    out: dict[str, float] = {}
    for name, amount in value.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"a counter needs a name, not {name!r}")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise ValueError(f"counter '{name}': the amount must be a number, not {amount!r}")
        try:
            out[name.strip()] = float(amount)
        except OverflowError as exc:
            raise ValueError(f"counter '{name}': the amount is too big to be a number the game can keep") from exc
    return out


def counters_missing(needed: Mapping[str, float], value: Callable[[str], float]) -> list[tuple[str, float]]:
    """The ``(counter, amount)`` of a choice's ``require_counters`` the player has less of (``value(counter)`` is how
    much they have). One rule for the game's choices and Studio's conversation tester. A negative ``inc_counters``
    needs nothing: counters may go below 0, so a fee says ``require_counters`` itself."""
    return [(name, amount) for name, amount in needed.items() if value(name) < amount]


WHEN_UNMET_VALUES = ("grey", "hide")  # a choice's ``when_unmet``: how it shows while its conditions aren't met
CHOICE_EFFECTS = ("set_flags", "clear_flags", "inc_counters", "event", "give_item", "take_item")  # what an answer can change


def choice_when_unmet_errors(dialogue: Any) -> list[str]:
    """Every choice of a ``dialogue`` config whose ``when_unmet`` is neither ``"grey"`` nor ``"hide"`` (for the scene
    validator in ``mesh validate`` only: the game itself greys such a choice and the person stays in the room)."""
    errors: list[str] = []
    for node_id, node in _dialogue_entries(dialogue):
        choices = node.get("choices") if isinstance(node, dict) else None
        for choice in choices if isinstance(choices, list) else []:
            if isinstance(choice, dict) and choice.get("when_unmet") is not None and choice.get("when_unmet") not in WHEN_UNMET_VALUES:
                errors.append(f"dialogue line '{node_id}', choice '{choice.get('text')}': when_unmet must be \"hide\" "
                              f"(or \"grey\", the default), not {choice.get('when_unmet')!r}")
    return errors


def _dialogue_entries(dialogue: Any) -> list[tuple[Any, Any]]:
    nodes = dialogue.get("nodes") if isinstance(dialogue, dict) else None
    if isinstance(nodes, dict):
        return list(nodes.items())
    return [(n.get("id"), n) for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []


def choice_item_errors(dialogue: Any) -> list[str]:
    """What is malformed in the ``give_item`` / ``take_item`` / ``require_items`` / ``require_counters`` of every
    choice of a ``dialogue`` config (``{"nodes": {...}}``, nodes as an object or a list), for the scene validator."""
    errors: list[str] = []
    for node_id, node in _dialogue_entries(dialogue):
        choices = node.get("choices") if isinstance(node, dict) else None
        for choice in choices if isinstance(choices, list) else []:
            if not isinstance(choice, dict):
                continue
            for key in ("give_item", "take_item", "require_items"):
                try:
                    parse_item_specs(choice.get(key))
                except ValueError as exc:
                    errors.append(f"dialogue line '{node_id}', choice '{choice.get('text')}': {key}: {exc}")
            try:
                parse_counter_amounts(choice.get("require_counters"))
            except ValueError as exc:
                errors.append(f"dialogue line '{node_id}', choice '{choice.get('text')}': require_counters: {exc}")
    return errors
_COMPLETED = frozenset({"advance_complete", "choice_complete"})  # (dialogue_finished reasons: had to its end)


@register_behaviour(
    "Dialogue",
    description="Displays speaker-tagged lines when interacted with or when events fire.",
    config_fields=[
        {
            "name": "start_event",
            "description": "Mesh event name that auto-starts this dialogue",
            "type": "string",
            "default": "",
        },
        {
            "name": "event_field",
            "description": "Payload field to match when start_event triggers",
            "type": "string",
            "default": "",
        },
        {
            "name": "event_value",
            "description": "Optional value that the payload field must equal",
            "type": "string",
            "default": "",
        },
        {
            "name": "auto_start",
            "description": "Show this dialogue once automatically after load, when no other talk, shop or cutscene is on",
            "type": "bool",
            "default": False,
        },
        {
            "name": "once",
            "description": "Prevent replaying the dialogue after it finishes",
            "type": "bool",
            "default": True,
        },
        {
            "name": "dialogue",
            "description": "Inline dialogue object (speaker, lines, nodes, start, once)",
            "type": "object",
            "default": {},
        },
        {
            "name": "role",
            "description": "Role of the speaker (e.g. Merchant, Guard)",
            "type": "string",
            "default": "",
        },
        {
            "name": "dialogue_lines",
            "description": "Legacy array of dialogue line entries",
            "type": "array",
            "default": [],
        },
        {
            "name": "dialogue_nodes",
            "description": "Graph-based dialogue nodes map",
            "type": "object",
            "default": {},
        },
        {
            "name": "require_flags",
            "description": "Flags that must all be set before this dialogue can start (by talking, an event or auto_start)",
            "type": "array",
            "default": [],
        },
        {
            "name": "forbid_flags",
            "description": "Flags that must all be clear before this dialogue can start",
            "type": "array",
            "default": [],
        },
    ],
)
class Dialogue(Behaviour):
    """Feeds scripted or branching dialogue into the DialogueBox overlay."""

    # What stays spent when the room is left and re-entered, or a save loaded (room memory facts, S1 4.1; #620):
    # ``played``, an "Only once" conversation had to its end (one closed early, or saved mid-way, can be had again);
    # ``spent_choices``, the keys (``_once_key``) of the choices used up (``_spends``: "Choice once", and in an "Only
    # once" conversation any choice that changes something). Each is recorded the moment it happens, a choice before
    # it pays anything.
    FACT_FIELDS = ("played", "spent_choices")
    VISIT_FIELDS = ("_pending_auto",)

    PARAM_DEFS = {
        "start_event": ParamDef(str, default="", description="Mesh event name that auto-starts this dialogue"),
        "event_field": ParamDef(str, default="", description="Payload field to match when start_event triggers"),
        "event_value": ParamDef(str, default="", description="Optional value that the payload field must equal"),
        "auto_start": ParamDef(bool, default=False,
                               description="Show this dialogue once automatically after load, when no other talk, shop or cutscene is on"),
        "once": ParamDef(bool, default=True, description="Prevent replaying the dialogue after it finishes"),
        "dialogue": ParamDef(dict, default={}, description="Inline dialogue object"),
        "dialogue_lines": ParamDef(list, default=[], description="Legacy array of dialogue line entries"),
        "dialogue_nodes": ParamDef(dict, default={}, description="Graph-based dialogue nodes map"),
        "require_flags": ParamDef(list, default=[], description="Flags that must all be set before this dialogue can start"),
        "forbid_flags": ParamDef(list, default=[], description="Flags that must all be clear before this dialogue can start"),
    }

    def __init__(self, entity: Any, window: BehaviourWindow, **config: Any) -> None:
        merged = merge_entity_data(entity, config)
        super().__init__(entity, window, **merged)
        self.entity_name = getattr(entity, "mesh_name", "<unnamed>")
        self.shown_name = shown_of(entity, "<unnamed>")  # (what the box and the label show; ``entity_name`` is what events name)
        self.start_event = str(merged.get("start_event", "")).strip()
        self.event_field = str(merged.get("event_field", "")).strip()
        raw_value = merged.get("event_value")
        self.event_value = str(raw_value).strip() if raw_value not in (None, "") else None
        self.auto_start = bool(merged.get("auto_start", merged.get("dialogue_auto_start", False)))
        self.once = bool(merged.get("once", merged.get("dialogue_once", True)))
        self.config["start_event"] = self.start_event
        self.config["event_field"] = self.event_field
        self.config["event_value"] = self.event_value
        self.config["auto_start"] = self.auto_start
        self.config["once"] = self.once
        self._read_flag_conditions(merged)
        self._script = self._build_script(merged)
        self._graph_nodes, self._graph_start = self._build_graph(merged)
        self._graph_starts = self._build_starts(merged)
        self._owner_id = f"dialogue::{self.entity_name}"
        self._pending_auto = self.auto_start
        self._opened_by_itself = False  # (auto_start opened the talk now showing, and no answer was given in it yet)
        self._cut_by: set[str] = set()  # the talks that have cut it off (``_waits_again``)
        self._talk_box: Any = None  # the box its talk opened in (each room has its own)
        self._answering = self._left = False  # (its object left while an answer was being applied)
        self._active = False
        self._has_played = False
        self._graph_active = False
        self._current_node_id: str | None = None
        self._offered: list[dict[str, Any]] = []  # (the answers on screen now, hidden ones left out: what a submitted id is looked up among)
        self._choice_history: set[str] = set()
        self._last_actor: str | None = None
        self._ignore_interact_press_once: bool = False

        if not self._script and not self._graph_nodes:
            print(f"[Mesh][Dialogue] WARNING: No dialogue lines configured for '{self.entity_name}'")

    def on_config_updated(self, param_name: str, value: Any) -> None:
        """Editor hook (inspector edits, live-op proposals): re-parse lines so the next talk uses them."""
        del value  # already written into self.config by the editor
        if param_name in {"require_flags", "forbid_flags"}:
            self._read_flag_conditions(self.config)
            return
        if param_name not in {"dialogue", "dialogue_lines", "dialogue_speaker"}:
            return
        merged = merge_entity_data(self.entity, self.config)
        self._script = self._build_script(merged)
        self._graph_nodes, self._graph_start = self._build_graph(merged)
        self._graph_starts = self._build_starts(merged)
        if not self._active:
            self._has_played = False  # an edited "once" line should be hearable again

    def _read_flag_conditions(self, source: Dict[str, Any]) -> None:
        self.require_flags = self._normalize_flag_list(source.get("require_flags"))
        self.forbid_flags = self._normalize_flag_list(source.get("forbid_flags"))
        self.config["require_flags"] = list(self.require_flags)
        self.config["forbid_flags"] = list(self.forbid_flags)

    def _flags_allow(self) -> bool:
        """Whether the game state lets this dialogue start (its require_flags / forbid_flags).

        A pending auto_start keeps waiting until they do, so ``auto_start`` with
        ``require_flags`` means "start as soon as these flags are set".
        """
        return self._flags_ok(self.require_flags, self.forbid_flags)

    def _flags_ok(self, require: list[str], forbid: list[str]) -> bool:
        getter = self.window.get_flag
        if not callable(getter):
            return not require
        return all(getter(flag) for flag in require) and not any(getter(flag) for flag in forbid)

    # --- linear dialogue helpers -------------------------------------------

    def _build_script(self, data: Dict[str, Any]) -> List[dict[str, str]]:
        entries: List[dict[str, str]] = []
        default_speaker = str(data.get("dialogue_speaker") or self.shown_name)
        dialogue_root = data.get("dialogue")
        if isinstance(dialogue_root, dict):
            default_speaker = str(dialogue_root.get("speaker") or default_speaker)
            entries.extend(self._normalize_lines(dialogue_root.get("lines"), default_speaker))
            if "once" in dialogue_root:
                self.once = bool(dialogue_root.get("once"))
            if "auto_start" in dialogue_root:
                self.auto_start = bool(dialogue_root.get("auto_start"))
            if "start_event" in dialogue_root:
                self.start_event = str(dialogue_root.get("start_event", "")).strip()
        elif isinstance(dialogue_root, list):
            entries.extend(self._normalize_lines(dialogue_root, default_speaker))

        if not entries:
            entries.extend(self._normalize_lines(data.get("dialogue_lines"), default_speaker))

        single_line = data.get("dialogue_line") or data.get("dialogue_text") or data.get("text")
        if not entries and single_line:
            entries.append({"speaker": default_speaker, "text": str(single_line)})
        return entries

    def _normalize_lines(self, lines: Any, default_speaker: str) -> List[dict[str, str]]:
        normalized: List[dict[str, str]] = []
        if not isinstance(lines, list):
            return normalized
        for entry in lines:
            if isinstance(entry, str):
                text = entry.strip()
                if text:
                    normalized.append({"speaker": default_speaker, "text": text})
            elif isinstance(entry, dict):
                text = str(entry.get("text", "")).strip()
                if not text:
                    continue
                speaker = str(entry.get("speaker", default_speaker)).strip() or default_speaker
                normalized.append({"speaker": speaker, "text": text})
        return normalized

    # --- dialogue graph parsing --------------------------------------------

    @classmethod
    def lines_of(cls, settings: Dict[str, Any], name: str) -> dict[str, dict[str, Any]]:
        """The conversation ``settings`` make for the object called ``name``, as the game reads it: line id -> line, with its
        choices (and the flags each sets and clears). Nothing is built or shown."""
        reader = cls.__new__(cls)
        reader.entity_name = reader.shown_name = name
        return reader._build_graph(settings)[0]

    @classmethod
    def heard(cls, settings: Dict[str, Any], name: str) -> tuple[bool, bool]:
        """Whether the object called ``name`` says anything with these ``settings``, in any form the game reads, and whether
        only once."""
        reader = cls.__new__(cls)
        reader.entity_name = reader.shown_name = name
        reader.once, reader.auto_start, reader.start_event = bool(settings.get("once", settings.get("dialogue_once", True))), False, ""
        return bool(reader._build_script(settings) or reader._build_graph(settings)[0]), reader.once

    def _build_graph(self, data: Dict[str, Any]) -> Tuple[dict[str, dict[str, Any]], str | None]:
        dialogue_root = data.get("dialogue")
        nodes_root = None
        start_node: str | None = None
        default_speaker = str(data.get("dialogue_speaker") or self.shown_name)
        if isinstance(dialogue_root, dict):
            nodes_root = dialogue_root.get("nodes")
            start_node = str(dialogue_root.get("start", "")).strip() or None
            if "speaker" in dialogue_root:
                default_speaker = str(dialogue_root.get("speaker") or default_speaker)
        if nodes_root is None:
            nodes_root = data.get("dialogue_nodes")
        normalized: dict[str, dict[str, Any]] = {}
        fallback_start: str | None = None
        for node_id, raw in self._iter_nodes(nodes_root):
            clean_id = str(node_id or "").strip()
            if not clean_id or not isinstance(raw, dict):
                continue
            normalized_node = self._normalize_node(clean_id, raw, default_speaker)
            if not normalized_node:
                continue
            normalized[clean_id] = normalized_node
            if fallback_start is None:
                fallback_start = clean_id
        if not normalized:
            return ({}, None)
        if not start_node:
            start_node = fallback_start
        return (normalized, start_node)

    def _build_starts(self, data: Dict[str, Any]) -> list[dict[str, Any]]:
        """Conditional first lines: ``dialogue.starts = [{node, require_flags, forbid_flags}]``.

        Like an RPG Maker event's pages: the first rule whose flags allow it picks the line the
        conversation opens with ("the grave is already open"); otherwise it opens at ``start``.
        """
        root = data.get("dialogue")
        rules = root.get("starts") if isinstance(root, dict) else None
        out: list[dict[str, Any]] = []
        for rule in rules if isinstance(rules, list) else []:
            node = str(rule.get("node", "")).strip() if isinstance(rule, dict) else ""
            if node:
                out.append({"node": node, "require_flags": self._normalize_flag_list(rule.get("require_flags")),
                            "forbid_flags": self._normalize_flag_list(rule.get("forbid_flags"))})
        return out

    def _iter_nodes(self, nodes_root: Any) -> Iterable[tuple[str, dict[str, Any]]]:
        if isinstance(nodes_root, dict):
            for node_id, payload in nodes_root.items():
                if isinstance(payload, dict):
                    yield str(node_id), payload
        elif isinstance(nodes_root, list):
            for payload in nodes_root:
                if not isinstance(payload, dict):
                    continue
                node_id = str(payload.get("id", "")).strip()
                if node_id:
                    yield node_id, payload

    def _normalize_node(self, node_id: str, data: dict[str, Any], default_speaker: str) -> dict[str, Any] | None:
        text = str(data.get("text", "")).strip()
        if not text:
            return None
        speaker = str(data.get("speaker", default_speaker)).strip() or default_speaker
        choices = self._normalize_choices(node_id, data.get("choices"))
        next_id = str(data.get("next", "")).strip() or None
        return {
            "id": node_id,
            "speaker": speaker,
            "text": text,
            "choices": choices,
            "next": next_id,
        }

    def _normalize_choices(self, node_id: str, raw_choices: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_choices, list):
            return []
        normalized: list[dict[str, Any]] = []
        auto_index = 0
        for entry in raw_choices:
            if isinstance(entry, str):
                text = entry.strip()
                if not text:
                    continue
                choice_data: dict[str, Any] = {"text": text}
            elif isinstance(entry, dict):
                text = str(entry.get("text", "")).strip()
                if not text:
                    continue
                choice_data = dict(entry)
                choice_data["text"] = text
            else:
                continue
            choice_id = str(choice_data.get("id", "")).strip()
            if not choice_id:
                choice_id = f"{node_id}_choice_{auto_index}"
                auto_index += 1
            choice = {
                "id": choice_id,
                "text": choice_data["text"],
                "next": str(choice_data.get("next", "")).strip() or None,
                "end": bool(choice_data.get("end") or choice_data.get("close")),
                "set_flags": self._normalize_flag_map(choice_data.get("set_flags")),
                "clear_flags": self._normalize_flag_list(choice_data.get("clear_flags")),
                "inc_counters": self._normalize_counter_map(choice_data.get("inc_counters")),
                "event": self._normalize_event_spec(choice_data.get("event") or choice_data.get("emit_event")),
                "event_payload": self._normalize_payload(choice_data.get("event_payload")),
                "require_flags": self._normalize_flag_list(choice_data.get("require_flags")),
                "forbid_flags": self._normalize_flag_list(choice_data.get("forbid_flags")),
                "require_items": self._normalize_items(choice_data, "require_items"),
                "give_item": self._normalize_items(choice_data, "give_item"),
                "take_item": self._normalize_items(choice_data, "take_item"),
                "require_counters": self._normalize_required_counters(choice_data),
                "once": bool(choice_data.get("once", False)),
                "hide_when_unmet": self._hides_when_unmet(choice_data),
                "once_key": self._once_key(node_id, choice_data),
            }
            normalized.append(choice)
        return normalized

    def _hides_when_unmet(self, choice_data: Mapping[str, Any]) -> bool:
        """``when_unmet``: "hide", or "grey" (default). Anything else greys it and is logged (``mesh validate`` fails it)."""
        value = choice_data.get("when_unmet")
        if value is not None and value not in WHEN_UNMET_VALUES:
            _LOG.warning("Dialogue '%s': choice %r: when_unmet %r is not \"hide\" or \"grey\" (greyed)", self.entity_name,
                         choice_data.get("text"), value)
        return value == "hide"

    @staticmethod
    def _once_key(node_id: str, choice_data: Mapping[str, Any]) -> str:
        """What a "Choice once" choice is remembered by once taken (``spent_choices``): its line and its own authored
        ``id``, or, without one (Studio writes none), its line and its words. Never its position, so reordering a
        line's choices keeps each one's state. Editing a choice's words (when it has no id) or renaming its line makes
        it a new choice, not yet taken."""
        own = str(choice_data.get("id", "")).strip()
        identity = ["id", own] if own else ["text", str(choice_data.get("text", ""))]
        return hashlib.sha256(json.dumps([node_id, *identity]).encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _normalize_flag_map(value: Any) -> dict[str, bool]:
        if not isinstance(value, dict):
            return {}
        result: dict[str, bool] = {}
        for key, raw in value.items():
            name = str(key or "").strip()
            if not name:
                continue
            result[name] = bool(raw)
        return result

    @staticmethod
    def _normalize_flag_list(value: Any) -> list[str]:
        result: list[str] = []
        if value is None:
            return result
        if isinstance(value, str):
            value = [entry.strip() for entry in value.split(",") if entry.strip()]
        if isinstance(value, list):
            for entry in value:
                name = str(entry or "").strip()
                if name:
                    result.append(name)
        return result

    def _normalize_items(self, choice_data: Mapping[str, Any], key: str) -> list[tuple[str, int]]:
        try:
            return parse_item_specs(choice_data.get(key))
        except ValueError as exc:  # (a malformed key is ignored, as the other choice keys are; the scene validator names it: ``choice_item_errors``)
            _LOG.warning("Dialogue '%s': choice %r: %s: %s (ignored)", self.entity_name, choice_data.get("text"), key, exc)
            return []

    def _normalize_required_counters(self, choice_data: Mapping[str, Any]) -> dict[str, float]:
        try:
            return parse_counter_amounts(choice_data.get("require_counters"))
        except ValueError as exc:  # (ignored like a malformed item key; the scene validator names it)
            _LOG.warning("Dialogue '%s': choice %r: require_counters: %s (ignored)", self.entity_name,
                         choice_data.get("text"), exc)
            return {}

    def _normalize_counter_map(self, value: Any) -> dict[str, float]:
        if not isinstance(value, dict):
            return {}
        normalized: dict[str, float] = {}
        for key, raw in value.items():
            name = str(key or "").strip()
            if not name:
                continue
            try:
                normalized[name] = float(raw)
            except (OverflowError, TypeError, ValueError):
                continue
        return normalized

    def _normalize_event_spec(self, value: Any) -> dict[str, Any] | None:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            return {"type": cleaned, "payload": {}}
        if isinstance(value, dict):
            event_type = str(value.get("type") or value.get("event") or "").strip()
            if not event_type:
                return None
            payload = value.get("payload")
            if not isinstance(payload, dict):
                payload = {
                    key: val
                    for key, val in value.items()
                    if key not in {"type", "event", "payload"}
                }
            return {"type": event_type, "payload": dict(payload)}
        return None

    def _normalize_payload(self, value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return dict(value)
        return {}

    # --- behaviour lifecycle -----------------------------------------------

    def apply_facts(self, facts: Mapping[str, Any]) -> None:
        """This object's recorded once-state in this room (re-entry, a loaded save): onto the markers the checks read."""
        if facts.get("played"):
            self._has_played = True
        self._choice_history.update(str(key) for key in facts.get("spent_choices") or ())

    def update(self, dt: float) -> None:  # noqa: D401 ARG002
        if self._pending_auto and (self._script or self._graph_nodes) and not self._not_its_turn():
            if self._start_dialogue(trigger="auto"):
                self._pending_auto = False
                self._emit_line_event(stage="auto", actor_name=self._last_actor)
        if self._active and self._is_box_active():
            self._handle_dialogue_input()
        if self._active and not self._is_box_active():
            again = self._waits_again()
            self._handle_dialogue_finished(reason="closed", actor_name=self._last_actor)
            self._pending_auto = self._pending_auto or again
        if self._graph_active and self._active:
            self._update_graph_inputs()
        if self._ignore_interact_press_once:
            self._ignore_interact_press_once = False

    def on_destroy(self) -> None:
        """Its object left the room in the middle of its talk: the talk is over (nobody was left to close its box)."""
        if self._answering:  # (the player's answer sent it away: ``_handle_submitted_choice`` ends the talk, as answered)
            self._left = True
        elif self._get_box() is self._talk_box:
            self._handle_dialogue_finished(reason="closed", actor_name=self._last_actor)
        # (another box: its room was left long ago, and a speaker of its name may be talking in the one now)

    def _waits_again(self) -> bool:
        """Whether this talk, its box lost, opens again once the box is free (#801, owner decision 2026-12-26): one that
        opened by itself and that another object's talk cut off before any answer. It starts from its beginning, by its
        flags as they are then, as any pending auto_start; no flag is set for the player. Once for each talk that cuts
        it, so two can't take turns for ever. A cutscene's or a game's own lines, or the box just closed: no."""
        owner = str(getattr(self._get_box(), "owner", None) or "")
        if not self._opened_by_itself or not owner.startswith("dialogue::") or owner in self._cut_by:
            return False
        self._cut_by.add(owner)
        return True

    def on_interact(self, window: BehaviourWindow, actor: Sprite) -> None:
        if not self._script and not self._graph_nodes:
            return
        actor_name = getattr(actor, "mesh_name", None)
        if self._is_box_active():
            if self._graph_active:
                progressed = self._advance_graph_dialogue()
                self._ignore_interact_press_once = True  # don't let this press also pick a choice on the next line
                if progressed:
                    self._emit_line_event(stage="advance", actor_name=self._last_actor)
            else:
                advanced = self._advance_dialogue()
                if advanced:
                    self._emit_line_event(stage="advance", actor_name=actor_name)
                else:
                    self._handle_dialogue_finished(reason="advance_complete", actor_name=actor_name)
            return
        if self.once and self._has_played:
            return
        started = self._start_dialogue(trigger="interact", actor_name=actor_name)
        if started:
            self._emit_line_event(stage="start", actor_name=actor_name)

    @property
    def talking(self) -> bool:
        """A conversation of this object's is showing (started and not yet finished)."""
        return self._active

    def can_interact_with(self, _actor: Sprite) -> bool:
        if self._is_box_active():
            return True
        if not self._script and not self._graph_nodes:
            return False
        if not self._flags_allow():
            return False
        return not bool(self.once and self._has_played)

    def get_interact_label(self, _actor: Sprite | None = None) -> str | None:
        role = str(self.config.get("role") or "").strip()
        if role:
            return role
        return self.shown_name

    def subscribed_event_types(self) -> frozenset[str] | None:
        return frozenset({self.start_event}) if self.start_event else frozenset()

    def on_event(self, event: MeshEvent) -> None:
        if not self.start_event or event.type != self.start_event:
            return
        if self.event_field:
            payload = event.payload or {}
            candidate = payload.get(self.event_field)
            if self.event_value is not None:
                if str(candidate) != self.event_value:
                    return
            elif candidate is None:
                return
        if self.once and self._has_played and not self._is_box_active():
            return
        actor_name = None
        payload = event.payload or {}
        if "actor" in payload:
            actor_name = str(payload["actor"])
        started = self._start_dialogue(trigger=f"event:{event.type}", actor_name=actor_name)
        if started:
            self._emit_line_event(stage="event", actor_name=actor_name)

    def _start_dialogue(self, *, trigger: str, actor_name: str | None = None) -> bool:
        if not self._script and not self._graph_nodes:
            return False
        if self.once and self._has_played and not self._is_box_active():
            return False
        if not self._flags_allow():
            return False
        box = self._get_box()
        if box is None:
            print("[Mesh][Dialogue] WARNING: DialogueBox unavailable")
            return False
        if self._graph_nodes:
            success = self._start_graph_dialogue()
        else:
            success = box.play(self._script, owner=self._owner_id)
        if not success:
            return False
        self._active = True
        self._talk_box = box
        self._opened_by_itself = trigger == "auto" and self.auto_start  # (not one a game's own code set waiting)
        if self._cut_by:
            self._pending_auto = False  # (it waited to open again; the player's E did it first)
        self._last_actor = actor_name
        # The press that opened this (or closed the previous speaker's box) must not skip its first line.
        self._ignore_interact_press_once = True
        self.window.emit_signal(
            "dialogue_started",
            entity=self.entity_name,
            owner=self._owner_id,
            trigger=trigger,
            actor=actor_name,
        )
        return True

    def _advance_dialogue(self) -> bool:
        if self._graph_nodes:
            return self._advance_graph_dialogue()
        box = self._get_box()
        if box is None:
            return False
        return bool(box.advance(owner=self._owner_id))

    def _handle_dialogue_input(self) -> None:
        box = self._get_box()
        if box is None:
            return
        if getattr(box, "has_choices", lambda: False)():
            return
        if self._ignore_interact_press_once:
            return
        manager = self.window.input
        if manager is None:
            # Fallback to input_controller.manager if window.input is missing
            ctrl = self.window.input_controller
            manager = getattr(ctrl, "manager", None)
        if manager is None:
            return
        pressed = getattr(manager, "was_action_pressed", None)
        if not callable(pressed) or not pressed("interact"):
            return
        advanced = self._advance_dialogue()
        # This press is used up: if the next line offers choices, it must not also pick one.
        self._ignore_interact_press_once = True
        if advanced:
            self._emit_line_event(stage="advance", actor_name=self._last_actor)
        else:
            self._handle_dialogue_finished(reason="advance_complete", actor_name=self._last_actor)

    # --- branching support -------------------------------------------------

    def _start_graph_dialogue(self) -> bool:
        if not self._graph_nodes:
            return False
        start_id = self._graph_start or next(iter(self._graph_nodes))
        for rule in self._graph_starts:
            if rule["node"] in self._graph_nodes and self._flags_ok(rule["require_flags"], rule["forbid_flags"]):
                start_id = rule["node"]
                break
        self._graph_active = True
        self._current_node_id = start_id
        return self._show_node(start_id)

    def _show_node(self, node_id: str) -> bool:
        node = self._graph_nodes.get(node_id)
        if not node:
            print(f"[Mesh][Dialogue] WARNING: Missing dialogue node '{node_id}' on '{self.entity_name}'")
            self._handle_dialogue_finished(reason="missing_node", actor_name=self._last_actor)
            return False
        box = self._get_box()
        if box is None:
            return False
        entry = self._build_entry_for_node(node)
        if box.play([entry], owner=self._owner_id):
            self._current_node_id = node_id
            return True
        return False

    def _build_entry_for_node(self, node: dict[str, Any]) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "speaker": node.get("speaker", self.shown_name),
            "text": node.get("text", ""),
        }
        rendered_choices: list[dict[str, Any]] = []
        self._offered = []
        for choice in node.get("choices") or []:
            available = self._choice_is_available(choice)
            if not available and choice.get("hide_when_unmet"):
                continue  # (not drawn, not counted, not reachable by key, mouse or pad; decided as the line appears)
            self._offered.append(choice)
            rendered_choices.append(
                {
                    "id": choice.get("id"),
                    "text": choice.get("text", ""),
                    "disabled": not available,
                },
            )
        if rendered_choices:
            entry["choices"] = rendered_choices
        return entry

    def _choice_is_available(self, choice: dict[str, Any]) -> bool:
        if self._spends(choice) and choice.get("once_key") in self._choice_history:
            return False
        state = getattr(self.window, "game_state", None)
        flags = getattr(state, "flags", {}) if state else {}
        for flag in choice.get("require_flags") or []:
            if not flags.get(flag, False):
                return False
        for flag in choice.get("forbid_flags") or []:
            if flags.get(flag, False):
                return False
        items, counters = self._choice_shortfalls(choice, state)
        return not items and not counters  # (greyed like a flag-gated choice while the player lacks items or a fee)

    def _choice_shortfalls(self, choice: dict[str, Any], state: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """What ``choice`` needs and the player is short of: ``(items, counters)``, each a row of what is called for
        (``needed``) and what the player holds (``held``). ``state``: the game's state (None: nothing held)."""
        items: list[dict[str, Any]] = []
        counters: list[dict[str, Any]] = []
        values = getattr(state, "values", None)
        if values is not None:
            held = _held(values).get_count
            items = [{"item": item, "needed": count, "held": held(item)} for item, count in choice_items_missing(choice, held)]
        get_counter = self.window.get_counter
        if callable(get_counter):
            def have(name: str) -> float:
                return float(get_counter(name, 0.0))

            counters = [{"counter": name, "needed": amount, "held": have(name)}
                        for name, amount in counters_missing(choice.get("require_counters") or {}, have)]
        return items, counters

    def _spends(self, choice: dict[str, Any]) -> bool:
        """Whether taking ``choice`` uses it up (``spent_choices``): "Choice once"; or, in an "Only once" conversation
        (spent only once it completes), any choice that changes something, so a save made after it paid but before
        the conversation completed can't pay it again."""
        return bool(choice.get("once") or (self.once and any(choice.get(key) for key in CHOICE_EFFECTS)))

    def _advance_graph_dialogue(self) -> bool:
        if not self._graph_active or not self._current_node_id:
            return False
        node = self._graph_nodes.get(self._current_node_id)
        if not node:
            return False
        box = self._get_box()
        if box is None:
            return False
        if getattr(box, "page_pending", lambda: False)():
            return bool(box.advance(owner=self._owner_id))  # (a long line is read to its end first; its answers come with it)
        if getattr(box, "has_choices", lambda: False)():
            return False
        next_node = node.get("next")
        if next_node:
            if self._show_node(next_node):
                self._emit_line_event(stage="advance", actor_name=self._last_actor)
                return True
            return False
        self._handle_dialogue_finished(reason="advance_complete", actor_name=self._last_actor)
        return False

    def _update_graph_inputs(self) -> None:
        box = self._get_box()
        if box is None or not getattr(box, "has_choices", lambda: False)():
            return
        manager = self.window.input
        if manager is None:
            # Fallback to input_controller.manager if window.input is missing
            ctrl = self.window.input_controller
            manager = getattr(ctrl, "manager", None)
        if manager is None:
            return
        pressed = getattr(manager, "was_action_pressed", None)
        if not callable(pressed):
            return
        moved = False
        if pressed("move_up"):
            box.move_choice_cursor(-1, owner=self._owner_id)
            moved = True
        elif pressed("move_down"):
            box.move_choice_cursor(1, owner=self._owner_id)
            moved = True
        if moved:
            cursor = box.get_choice_cursor(owner=self._owner_id)
            if cursor is not None:
                self.window.emit_signal(
                    "dialogue_choice_cursor",
                    entity=self.entity_name,
                    owner=self._owner_id,
                    node=self._current_node_id,
                    index=cursor,
                )
        if self._ignore_interact_press_once:
            return
        if pressed("interact"):
            submitted = box.submit_choice(owner=self._owner_id)
            if submitted:
                self._handle_submitted_choice(submitted)

    def _handle_submitted_choice(self, submitted_choice: dict[str, Any]) -> None:
        node_id = self._current_node_id
        if not node_id:
            return
        node = self._graph_nodes.get(node_id)
        if node is None:
            return
        choice_id = submitted_choice.get("id")
        choice = None
        for candidate in self._offered:  # (same id twice: the one shown that is allowed, never a hidden one that has become allowed since)
            if (candidate.get("id") == choice_id and candidate.get("text") == submitted_choice.get("text", candidate.get("text"))
                    and self._choice_is_available(candidate)):  # (greyed twins: the words tell them apart)
                choice = candidate
                break
        if choice is None or not self._choice_is_available(choice):
            return
        if self._items_refused(choice):  # (nothing spent or applied; the box closes unspent, as a chest stays closed)
            self._handle_dialogue_finished(reason="choice_refused", actor_name=self._last_actor)
            return
        self._opened_by_itself = False  # (answered: cut off now, it isn't opened again, or the answer could pay twice)
        if self._spends(choice):
            self._choice_history.add(choice["once_key"])
            self.record_fact("spent_choices", sorted(self._choice_history))  # (before it pays)
        self._answering = True
        try:
            self._apply_choice_effects(choice)
            self._emit_choice_event(choice)
        finally:
            self._answering = False
        if self._left:  # (nobody left to say the next line; the player did answer)
            self._handle_dialogue_finished(reason="choice_complete", actor_name=self._last_actor)
            return
        next_node = choice.get("next")
        if next_node:
            if self._show_node(next_node):
                self._emit_line_event(stage="choice", actor_name=self._last_actor)
            return
        if choice.get("end") or not next_node:
            self._handle_dialogue_finished(reason="choice_complete", actor_name=self._last_actor)

    def _apply_choice_effects(self, choice: dict[str, Any]) -> None:
        window = self.window
        for name, value in (choice.get("set_flags") or {}).items():
            window.set_flag(name, bool(value))
        for name in choice.get("clear_flags") or []:
            window.set_flag(name, False)
        for name, amount in (choice.get("inc_counters") or {}).items():
            window.inc_counter(name, float(amount))
        self._apply_item_effects(choice)
        event_spec = choice.get("event")
        payload = dict((event_spec.get("payload") if isinstance(event_spec, dict) else {}) or {})
        payload.update(choice.get("event_payload") or {})
        if isinstance(event_spec, dict):
            event_type = event_spec.get("type")
            if event_type:
                payload.setdefault("entity", self.entity_name)
                payload.setdefault("owner", self._owner_id)
                payload.setdefault("node", self._current_node_id)
                payload.setdefault("choice_id", choice.get("id"))
                window.emit_signal(event_type, **payload)

    def _items_refused(self, choice: dict[str, Any]) -> bool:
        """Whether the inventory can't take ``choice``'s items (``take_item`` then ``give_item``, tried on a copy): the
        whole choice is then refused, as a pickup stays on the ground and a chest stays closed (#652/#627, D7). The
        player is told why, except for an item id the game doesn't have: that's the creator's to fix (the log)."""
        if not (choice.get("take_item") or choice.get("give_item")):
            return False
        values = getattr(self.window.game_state, "values", None)
        if values is None:
            return False
        trial = _held(values)
        for item_id, count in choice.get("take_item") or []:
            trial.remove_item(item_id, count)
        known = load_item_database()
        for item_id, count in choice.get("give_item") or []:
            refusal = trial.refusal(item_id, count)
            if refusal is None:
                trial.add_item(item_id, count)
                continue
            _LOG.warning("Dialogue '%s': choice %r refused: %s", self.entity_name, choice.get("text"), refusal)
            if known.get(item_id) is not None:
                self._toast(refusal)
            return True
        return False

    def _apply_item_effects(self, choice: dict[str, Any]) -> None:
        """``take_item`` then ``give_item`` (``_items_refused`` has checked they fit), each with a toast."""
        if not (choice.get("take_item") or choice.get("give_item")):
            return
        values = getattr(self.window.game_state, "values", None)
        if values is None:
            return
        inventory = get_or_create_inventory(values)
        names = load_item_database()

        def label(item_id: str, count: int) -> str:
            item = names.get(item_id)
            return (item.name if item else item_id) + (f" x{count}" if count > 1 else "")

        for item_id, count in choice.get("take_item") or []:
            inventory.remove_item(item_id, count)
            self._toast(tr("UI_DIALOGUE_HANDED_OVER", item=label(item_id, count)))
        for item_id, count in choice.get("give_item") or []:
            inventory.add_item(item_id, count)
            self._toast(tr("UI_DIALOGUE_RECEIVED", item=label(item_id, count)))

    def _toast(self, message: str) -> None:
        enqueue = getattr(self.window.player_hud, "enqueue_toast", None)
        if callable(enqueue):
            enqueue(message, seconds=2.5)

    def _emit_choice_event(self, choice: dict[str, Any]) -> None:
        self.window.emit_signal(
            "dialogue_choice",
            entity=self.entity_name,
            owner=self._owner_id,
            node=self._current_node_id,
            choice_id=choice.get("id"),
            choice_text=choice.get("text"),
            next=choice.get("next"),
            actor=self._last_actor,
        )

    # --- shared helpers ----------------------------------------------------

    def _handle_dialogue_finished(self, *, reason: str, actor_name: str | None = None) -> None:
        if not self._active:
            return
        self._active = False
        self._graph_active = False
        self._current_node_id = None
        if reason in _COMPLETED:  # (one closed early, or saved mid-way, can be had again)
            if self.once and not self._has_played:
                self.record_fact("played", True)
            self._has_played = True
        box = self._get_box()
        if box is not None:
            box.clear(owner=self._owner_id)
        self.window.emit_signal(
            "dialogue_finished",
            entity=self.entity_name,
            owner=self._owner_id,
            reason=reason,
            actor=actor_name,
        )

    def _emit_line_event(self, *, stage: str, actor_name: str | None = None) -> None:
        box = self._get_box()
        if box is None:
            return
        entry = box.get_current_entry()
        if not entry:
            return
        payload = {
            "entity": self.entity_name,
            "owner": self._owner_id,
            "speaker": entry.get("speaker"),
            "text": entry.get("text"),
            "stage": stage,
            "actor": actor_name,
            "node": self._current_node_id,
            "has_choices": bool(entry.get("choices")),
        }
        self.window.emit_signal("dialogue_line", **payload)

    def _is_box_active(self) -> bool:
        box = self._get_box()
        return bool(box and box.is_active_for(self._owner_id))

    def _box_busy_elsewhere(self) -> bool:
        """Another speaker has the box: an auto-start waits rather than cutting them off."""
        box = self._get_box()
        active = getattr(box, "is_active", False)
        return bool(box and (active() if callable(active) else active) and not box.is_active_for(self._owner_id))

    def _not_its_turn(self) -> bool:
        """A talk that opens by itself waits: for another speaker's lines, and (``auto_start``; one that a game's own code
        set waiting does as before) for an open shop to close and a cutscene to end. One with ``require_flags`` does open
        in a cutscene: a ``set_flag`` step is how a cutscene lets an object speak. A SequencePlayer's scene holds nothing
        back: its ``wait_for_event`` step may be waiting for this very talk to end, and then neither would go on."""
        if self._box_busy_elsewhere():
            return True
        if not self.auto_start:
            return False
        shop, cutscenes = getattr(self._ui(), "shop_panel", None), getattr(self.window, "cutscene_controller", None)
        return getattr(shop, "visible", False) is True or (
            not self.require_flags and getattr(cutscenes, "is_running", False) is True)

    def _ui(self) -> Any:
        return getattr(self.window, "ui_controller", None)

    def _get_box(self):
        box = getattr(self.window, "dialogue_box", None)
        return box if box is not None else getattr(self._ui(), "dialogue_box", None)
