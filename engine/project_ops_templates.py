"""The template operations (``make_template``, ``update_template``, ``rename_template``, ``remove_template``): what a template
is, how "use this one's settings for every copy" is worked out, and what refuses, as functions on documents.
``Project`` runs them (undo, one transaction over every room, dry runs, saving), ``engine.authoring`` offers them to AIs,
Studio's panel calls the same ones.

A template is an entry of ``assets/prefabs.json`` (``{"id", "display_name", "tags", "entity", ...}``). Two kinds of objects
come from one:

- a **copy**: placing a template copies its settings into the room and notes the template in ``placed_from`` (a note, no
  live link: the game ignores it). Changing the template changes no copy by itself.
- a **tied** object: it has a ``prefab_id``. It holds only its own settings; the game fills in the rest from the template,
  so a change to the template reaches it in every room, whether or not the room is open, unless the object has its own
  value (the game's rule, ``PrefabManager.resolve``: an object's own ``behaviour_config`` for a behaviour, its own
  ``behaviours`` list and every field it writes replace the template's).

``update_template`` takes the settings of one object of the template and makes them the template's. Everywhere else a
setting changes only where it **equals the template's old value** (an object that has its own keeps it, and is told so);
tied objects change by themselves (no room is written for them), except where they have their own. What is said and what
is done come from one ``Plan``, and the summary of a proposal is read back from what changed (``template_summary``), so
neither can say more or less than the other.

A *setting* is one top-level field of the object (``scale``), one setting of one behaviour (``Health.max_hp``) or a
behaviour being there at all (``+Loot``). Lists and conversations are compared whole: a copy whose loot differs by one
row keeps its whole loot. Never copied: who and where an object is (``id``, ``name``, ``x``, ``y``, ``elevation``, its
walking route, ``layer``), its link to its template and variant. Not copied either, and said: settings that belong to
the place it stands in (``PLACE_KEYS``, ``PLACE_WHOLE``: routes and anything with coordinates, whoever or whatever of the
room is named, doors whole, which lights and levers, a flag it shows when, a daily schedule); a test goes through every
setting of every behaviour and demands each is sorted into one side or the other.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from engine import project_data
from engine.entity_naming import both_names
from engine.project_ops_base import PLAYER_PREFAB, Doc, OpError, entities, slug
from engine.project_ops_quests import answers_of, free_id

SPEC = project_data.DATA_FILES[project_data.PREFABS]


class NothingToTake(OpError):
    """The object has its template's settings already."""


MISSING: Any = object()  # (a setting the object doesn't have)

NEVER = frozenset({"id", "name", "x", "y", "elevation", "patrol_points", "patrol_speed", "placed_from", "prefab_id",
                   "variant_id", "layer", "prefab_overrides"})
ROOM_FIELDS = frozenset({"require_flags", "forbid_flags", "follow_target", "spawn_id", "trigger_target", "mesh_name", "facing",
                         "encounter_group"})
# What belongs to the place an object stands in, not to the object: it stays with each object and is never copied. By behaviour
# (the keys of its settings) and whole behaviours (a door: where it leads and where it arrives go together).
PLACE_WHOLE = frozenset({"NpcSchedule", "SceneExit", "SceneTransition", "QuestGiver"})
PLACE_KEYS: dict[str, tuple[str, ...]] = {
    "ActionListRunner": ("require_flags", "forbid_flags", "actions"),
    "BreedingShrineZone": ("trigger_target", "enabled_flag"),
    "ChaseTarget": ("target_entity_id",),
    "Collectible": ("collect_by_name",),
    "ConditionalActivator": ("require_flags", "forbid_flags"),
    "DamageOnTouch": ("target_name",),
    "Dialogue": ("require_flags", "forbid_flags"),
    "DoorLock": ("unlock_event",),
    "FleeFromTarget": ("threat_entity_id",),
    "FloorRoute": ("route",),
    "FollowPath": ("target_name", "goal_x", "goal_y"),
    "FollowTarget": ("follow_target",),
    "MessageOnZoneEnter": ("zone_name",),
    "MonsterEncounterZone": ("trigger_target", "enabled_flag"),
    "RewardChest": ("unlock_event",),
    "SwitchInteract": ("event_id",),
    "Patrol": ("patrol_points", "patrol_speed"),
    "PatrolChase": ("patrol_points", "patrol_speed", "patrol_tag", "target_entity_id"),
    "PatrolPath": ("waypoints", "waypoint_tag"),
    "PatternAttacker": ("require_flag",),
    "SequencePlayer": ("steps",),
    "SetGameStateOnEvent": ("require_flags", "forbid_flags", "set_flags", "clear_flags", "payload_field", "payload_value"),
    "ToggleSceneLights": ("group", "indices"),
    "TriggerVolume": ("polygon", "target_name"),
    "TriggerZone": ("trigger_target",),
}
# What each of them is, in the words a notice uses ("Stays with each Wolf: walking route, whom it follows").
_PLACE_WORDS = {
    "patrol_points": "walking route", "patrol_speed": "walking route", "waypoints": "walking route", "route": "walking route",
    "goal_x": "walking route", "goal_y": "walking route", "polygon": "walking route", "steps": "what it plays",
    "waypoint_tag": "walking route", "patrol_tag": "walking route", "follow_target": "whom it follows",
    "target_name": "whom it targets", "target_entity_id": "whom it targets", "threat_entity_id": "whom it flees from",
    "collect_by_name": "what it collects", "zone_name": "which place it reports", "trigger_target": "whom it reacts to",
    "actions": "what it does to others", "require_flags": "when it shows", "forbid_flags": "when it shows",
    "require_flag": "when it shows", "unlock_event": "what unlocks it", "group": "which lights it switches",
    "indices": "which lights it switches", "spawn_id": "where its door leads", "NpcSchedule": "its daily schedule",
    "SceneExit": "where its door leads", "SceneTransition": "where its door leads", "enabled_flag": "when it shows",
    "event_id": "what it switches", "set_flags": "which flags it sets", "clear_flags": "which flags it sets",
    "payload_field": "which flags it sets", "payload_value": "which flags it sets", "QuestGiver": "which quest it gives",
    "mesh_name": "what others know it by", "facing": "which way it faces", "encounter_group": "its group in the room",
}
_INHERITS = ("base", "base_prefab_id")


# --- the templates of the file ------------------------------------------------------------------------------------
def templates_of(doc: Doc) -> list[tuple[str, Doc]]:
    """``(id, entry)`` of every template of the document that has an id (an entry that is no object, or has none, is kept
    as it is and is not Mesh's to change)."""
    return [(i, e) for i, _k, e in project_data.members(doc, SPEC)]


def no_twins(doc: Doc) -> None:
    """A change to the templates is refused while two of them have one id (the game uses one of them; which one an edit would
    mean isn't known). Saving a player's change and the rooms still works: only an edit of the templates is refused."""
    ids = [i for i, _e in templates_of(doc) if i != PLAYER_PREFAB]  # (the player isn't a template: saving handles two of it)
    twice = next((i for i in ids if ids.count(i) > 1), None)
    if twice is not None:
        raise OpError(f"{SPEC.rel} has two templates with the id '{twice}', so a template can't be changed until one of them is "
                      "removed or given another id in that file. Nothing was changed.")


def check_entry(entry: Doc) -> None:
    """The template as it would be written, checked as the game reads the file (``prefab.schema.json``): an entry the game
    can't load would make the game unable to load any template."""
    from engine.schema_validation import SchemaValidationError, validate  # noqa: PLC0415

    try:
        validate([entry], "prefab.schema.json", SPEC.rel)
    except SchemaValidationError as err:
        parts = [p for p in str(err.json_pointer).split("/") if p and not p.isdigit()]
        what = parts[-1] if parts else "a setting"
        words = ("has no value (null), and the game needs one there" if str(err.message).startswith("None is not")
                 else f"has a value the game can't use ({err.message})")
        raise OpError(f"The template '{entry.get('id')}' wouldn't work in the game: '{what}' {words}. Nothing was changed. Give it a "
                      "value of the right kind, or take it away.") from err


def find_template(doc: Doc, ref: Any, packs: Mapping[str, str] | None = None) -> tuple[str, Doc]:
    """The template ``ref`` names: its id, or its name when exactly one has it. One a pack brings is refused, in words (the
    game reads packs after the project's file, so a pack's id wins over an entry of the file that has it too)."""
    text = str(ref if ref is not None else "").strip()
    packs = packs or {}
    no_twins(doc)
    found = templates_of(doc)
    if text in packs:
        raise OpError(f"The template '{text}' comes from the pack '{packs[text]}', so it can't be changed or removed here: "
                      "place it and make your own template from the object (make_template).")
    by_id = [(i, e) for i, e in found if i == text]
    named = [(i, e) for i, e in found if str(e.get("display_name") or "").strip() == text]
    if not by_id and len(named) > 1:
        raise OpError(f"{len(named)} templates are called '{text}': use an id ({', '.join(i for i, _e in named)}).")
    hit = (by_id or named)
    if not hit:
        raise OpError(f"There is no template '{text}'. Templates: {', '.join(i for i, _e in found) or 'none'}.")
    if hit[0][0] in packs:
        raise OpError(f"The template '{hit[0][0]}' comes from the pack '{packs[hit[0][0]]}', so it can't be changed or "
                      "removed here: make your own template from an object.")
    return hit[0]


def template_view(tid: str, entry: Doc, pack: str | None = None) -> Doc:
    """A template as ``read_project`` lists it: id, name, tags, the settings of its object, and where it comes from."""
    return {"id": tid, "name": entry.get("display_name") or tid, "tags": copy.deepcopy(entry.get("tags") or []),
            "entity": copy.deepcopy(entry.get("entity") if isinstance(entry.get("entity"), dict) else {}),
            "pack": pack, "readonly": pack is not None or tid == PLAYER_PREFAB}


def _entity(entry: Doc, tid: str) -> Doc:
    entity = entry.get("entity")
    if not isinstance(entity, dict):
        raise OpError(f"The template '{tid}' has no object settings of its own to read ('entity' is not an object), so Mesh "
                      "leaves it as it is.")
    return entity


def _own_template(tid: str) -> None:
    if tid == PLAYER_PREFAB:
        raise OpError("The shared player isn't a template: it is changed where it stands, in any room.")


def _name(value: Any) -> str:
    if not isinstance(value, str):
        raise OpError("A template's name must be text.")
    text = " ".join(value.split())
    if not text:
        raise OpError("A template needs a name.")
    if len(text) > 80 or any(ord(c) < 32 for c in value if c not in " \t"):
        raise OpError("A template's name is a short line of text (80 characters at most, no line breaks).")
    return text


def _taken_names(doc: Doc, skip: str | None = None) -> set[str]:
    return {str(e.get("display_name") or "").strip().lower() for i, e in templates_of(doc) if i != skip}


def add_template_to(doc: Doc, name: Any, source: Doc, packs: Mapping[str, str] | None = None,
                    named: Collection[str] = (), heard: Collection[str] = ()) -> tuple[Doc, str]:
    """``doc`` with a new template (last) made from the object ``source``: its settings but for who and where it is and what
    belongs to its place. Returns ``(document, id)``; the id is made from the name once and never changes, and isn't one
    an object's note still names (``named``: a template that was removed leaves copies that name it). ``heard``: answer ids
    a quest listens to: the template's conversation doesn't take them (that quest stays with the original). A copy of another
    template may become one of its own (whatever Studio places is a copy: a wolf begins as a Person); a tied object may not."""
    no_twins(doc)
    no_params(source)
    title = _name(name)
    if source.get("prefab_id"):
        raise OpError(f"This object already follows the template '{source.get('prefab_id')}': change that one, or place "
                      "an object from it.")
    if title.lower() in _taken_names(doc):
        raise OpError(f"There is a template called '{title}' already: give the new one another name.")
    taken = {i for i, _e in templates_of(doc)} | set(packs or {}) | set(named)
    tid = free_id(slug(title), taken)
    out = copy.deepcopy(doc)
    entity: Doc = {"name": title}  # (an object placed from it is called what the template is)
    apply_settings(entity, settings_of(without_links(source, heard)[0]).items())
    own_tags = [t for t in (source.get("tags") or []) if isinstance(t, str) and t.strip()] if isinstance(source.get("tags"), list) else []
    entry = {"id": tid, "display_name": title, "tags": own_tags or ["custom"], "metadata": {"author": "project"}, "entity": entity}
    check_entry(entry)
    out.setdefault(SPEC.key, []).append(entry)
    return out, tid


def rename_in(doc: Doc, ref: Any, name: Any, packs: Mapping[str, str] | None = None) -> Doc:
    """``doc`` with the template ``ref`` shown as ``name``: its id, and every object made from it, are untouched."""
    tid, entry = find_template(doc, ref, packs)
    _own_template(tid)
    title = _name(name)
    if title.lower() in _taken_names(doc, skip=tid):
        raise OpError(f"There is a template called '{title}' already: give this one another name.")
    return replace_entry(doc, tid, {**entry, "display_name": title})


def replace_entry(doc: Doc, tid: str, entry: Doc) -> Doc:
    """``doc`` with the entry ``tid`` replaced where it stands (everything else as it is)."""
    out = copy.deepcopy(doc)
    held = out[SPEC.key]
    for n, e in enumerate(held):
        if isinstance(e, dict) and e.get("id") == tid:
            held[n] = copy.deepcopy(entry)
            return out
    raise OpError(f"There is no template '{tid}'.")


def remove_from(doc: Doc, ref: Any, uses: list[Doc], packs: Mapping[str, str] | None = None,
                elsewhere: Iterable[str] = ()) -> Doc:
    """``doc`` without the template ``ref``; refused, with the places, while a tied object (or another template that
    builds on it, or a place named in ``elsewhere``: an encounter set, a pack's variant) would lose what it takes from it.
    Copies keep their note, which then names nothing."""
    tid, _entry = find_template(doc, ref, packs)
    _own_template(tid)
    where = list(dict.fromkeys(u["place"] for u in uses if u["template"] == tid and u["kind"] == "tied"))
    where += list(elsewhere)
    for other, entry in templates_of(doc):
        if any(entry.get(k) == tid for k in _INHERITS):
            where.append(f"the template '{other}' builds on it")
    if where:
        raise OpError(f"The template '{tid}' is still used by: {'; '.join(where)}. It wasn't removed: those take their "
                      "settings from it.")
    out = copy.deepcopy(doc)
    out[SPEC.key] = [e for e in out[SPEC.key] if not (isinstance(e, dict) and e.get("id") == tid)]
    return out


def no_params(entity: Doc) -> None:
    """A behaviour written with its settings beside its name (``{"type": "Patrol", "params": {...}}``) can't be taken apart by
    place: refused in words, as an object to make a template from or to take settings from."""
    held = entity.get("behaviours")
    for item in held if isinstance(held, list) else ():
        if isinstance(item, dict) and any(v for k, v in item.items() if k != "type"):  # (an empty 'params' holds nothing to sort)
            raise OpError(f"The behaviour '{item.get('type')}' of this object has its settings written beside its name, which "
                          "Mesh can't sort into what travels and what stays with the place. Write them under 'behaviour_config' "
                          "(the way Studio does), then try again.")


def without_links(entity: Doc, heard: Collection[str]) -> tuple[Doc, int]:
    """A copy of ``entity`` whose answers don't have the ids a quest listens to (``heard``): that quest stays with the original
    object. With how many were taken out."""
    out = copy.deepcopy(entity)
    n = 0
    for answer in answers_of(out):
        if answer.get("id") in heard:
            answer.pop("id", None)
            n += 1
    return out, n


def _row(item: Any) -> str:
    if isinstance(item, dict):
        for key in ("name", "item", "item_id", "id", "text", "type"):
            if isinstance(item.get(key), str) and item[key]:
                return str(item[key])
    text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
    return text if len(text) <= 60 else text[:59] + "..."


def changed_rows(old: Any, new: Any) -> list[str]:
    """For a setting that is a list: what the new one has that the old hasn't (``+ Wolf Pelt``) and what it lacks (``- Bone``),
    as the rows of a table in a form would show. Not a list on both sides: none."""
    if not isinstance(old, list) or not isinstance(new, list):
        return []
    added = [x for x in new if not any(_same(x, y) for y in old)]
    gone = [x for x in old if not any(_same(x, y) for y in new)]
    return [f"+ {_row(x)}" for x in added] + [f"- {_row(x)}" for x in gone]


# --- settings -----------------------------------------------------------------------------------------------------
def _same(a: Any, b: Any) -> bool:
    """Equal as the game reads them: numbers as numbers (10 and 10.0 are one value, which Studio's setting box turns one
    into the other), and ``true`` is not 1."""
    if a is MISSING or b is MISSING:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and bool(a == b)


def _n(n: int, one: str, many: str | None = None) -> str:
    """``1 object``, ``2 objects`` (``many``: the plural when it isn't ``one`` + s)."""
    return f"{n} {one if n == 1 else many or one + 's'}"


def _bound(name: str, key: str) -> bool:
    return name in PLACE_WHOLE or key in PLACE_KEYS.get(name, ())


def place_words(labels: Iterable[str]) -> list[str]:
    """What the settings ``labels`` (as ``settings_of`` spells them) are, in plain words, each once."""
    found: list[str] = []
    for label in labels:
        name = label[1:] if label.startswith("+") else label.split(".", 1)[0]
        key = label.split(".", 1)[1] if "." in label else label
        word = _PLACE_WORDS.get(key) or _PLACE_WORDS.get(name) or key.replace("_", " ")
        if word not in found:
            found.append(word)
    return found


def _bname(item: Any) -> str | None:
    name = item if isinstance(item, str) else (item.get("type") if isinstance(item, dict) else None)
    return name if isinstance(name, str) and name else None


def settings_of(entity: Doc, *, room_bound: bool = False, names: Collection[str] = ()) -> dict[str, Any]:
    """The settings of an object as ``{label: value}``: ``scale``; ``Health.max_hp``; ``+Loot`` (the behaviour itself, as the
    list has it). ``room_bound``: the ones that belong to the room (``follow_target``, ``Hurts.target_name``, a flag it
    shows when) instead of the ones that travel. ``names``: what the objects made from its template are called
    (``_names_of``): one of them as the speaker of its talk is no setting, it is somebody's own name."""
    out: dict[str, Any] = {}
    for key, value in entity.items():
        if key in NEVER or key in ("behaviours", "behaviour_config"):
            continue
        if (key in ROOM_FIELDS) is room_bound:
            out[key] = copy.deepcopy(value)
    behaviours = entity.get("behaviours")
    for item in behaviours if isinstance(behaviours, list) else ():
        name = _bname(item)
        if name is not None and f"+{name}" not in out and (name in PLACE_WHOLE) is room_bound:
            out[f"+{name}"] = copy.deepcopy(item)
    config = entity.get("behaviour_config")
    for name, cfg in config.items() if isinstance(config, dict) else ():
        if isinstance(cfg, dict):  # (a behaviour's settings that are no object are no setting: left out)
            for key, value in cfg.items():
                if _bound(str(name), str(key)) is room_bound:
                    out[f"{name}.{key}"] = copy.deepcopy(value)
    talk = out.get("Dialogue.dialogue")
    if isinstance(talk, dict) and _own_speaker(entity, talk, names):
        del talk["speaker"]  # (the object speaks for itself, as when nothing is said about it)
    return out


def _names_of(tid: str, entry: Doc, rooms: Iterable[Doc]) -> frozenset[str]:
    """What the template's object and every object made from it are called."""
    held = entry.get("entity")
    every = [held if isinstance(held, dict) else {}, *(e for room in rooms for e in entities(room) if tid in (e.get("prefab_id"), e.get("placed_from")))]
    return frozenset(e["name"] for e in every if isinstance(e.get("name"), str))


def _own_speaker(entity: Doc, talk: Doc, names: Collection[str]) -> bool:
    """Whether the speaker of this conversation is the object's own name, or that of another one made from the same template (a copy that was
    pasted, or placed as the second of its name, may still speak under that)."""
    speaker = talk.get("speaker")
    return isinstance(speaker, str) and (speaker == entity.get("name") or speaker in names)


def apply_settings(entity: Doc, settings: Iterable[tuple[str, Any]], names: Collection[str] = ()) -> None:
    """Set each ``(label, value)`` on ``entity`` (``MISSING`` takes it away), in place. A conversation that says no speaker leaves the one the
    object speaks under (``names``: see ``settings_of``). What a behaviour taken away leaves
    empty (its settings, the whole ``behaviour_config``) is tidied away; everything else stays as it is."""
    touched: set[str] = set()
    for label, value in settings:
        if label.startswith("+"):
            name = label[1:]
            held = entity.get("behaviours")
            held = held if isinstance(held, list) else []
            if value is MISSING:
                if held:
                    entity["behaviours"] = [i for i in held if _bname(i) != name]
            else:
                at = next((n for n, i in enumerate(held) if _bname(i) == name), None)
                if at is None:
                    entity["behaviours"] = [*held, copy.deepcopy(value)]
                else:
                    held[at] = copy.deepcopy(value)
                    entity["behaviours"] = held
        elif "." in label:
            name, key = label.split(".", 1)
            config = entity.get("behaviour_config")
            config = config if isinstance(config, dict) else {}
            cfg = config.get(name)
            cfg = cfg if isinstance(cfg, dict) else {}
            if value is MISSING:
                cfg.pop(key, None)
            else:
                held, cfg[key] = cfg.get(key), copy.deepcopy(value)
                if label == "Dialogue.dialogue" and isinstance(value, dict) and "speaker" not in value and isinstance(held, dict) \
                        and _own_speaker(entity, held, names):
                    cfg[key] = {"speaker": held["speaker"], **cfg[key]}
            config[name] = cfg
            entity["behaviour_config"] = config
            touched.add(name)
        elif label in ("behaviours", "behaviour_config"):
            raise OpError(f"'{label}' is not a setting by itself.")
        elif value is MISSING:
            entity.pop(label, None)
        else:
            entity[label] = copy.deepcopy(value)
    config = entity.get("behaviour_config")
    if isinstance(config, dict):
        for name in touched:
            if config.get(name) == {}:
                del config[name]
        if not config and touched:
            del entity["behaviour_config"]


def resolved(entity: Doc, entry: Doc) -> Doc:
    """An object tied to the template ``entry`` as the game reads it (``PrefabManager.resolve``): the template's settings,
    each replaced by the object's own, a behaviour's whole config included."""
    merged = copy.deepcopy(_entity(entry, str(entry.get("id"))))
    for key, value in entity.items():
        if key == "sprite" and value is None and merged.get("sprite") is not None:
            continue
        if key == "behaviour_config" and isinstance(value, dict) and isinstance(merged.get("behaviour_config"), dict):
            merged["behaviour_config"].update(copy.deepcopy(value))
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def owns(entity: Doc, label: str) -> bool:
    """Whether a tied object has its own value for ``label`` (the game's rule: see the module's text)."""
    if label.startswith("+"):
        return "behaviours" in entity
    if "." in label:
        config = entity.get("behaviour_config")
        return isinstance(config, dict) and label.split(".", 1)[0] in config
    return label in entity and not (label == "sprite" and entity[label] is None)  # (an empty picture takes the template's)


# --- the plan: one computation for what is said and what is done -----------------------------------------------------
@dataclass
class Setting:
    label: str
    old: Any
    new: Any
    rows: list[str] = field(default_factory=list)  # for a list: what was added and taken away (``+ Wolf Pelt``)


@dataclass
class Spot:
    """An object a setting concerns: where it is, and (for a keep) what it has of its own."""
    room: str
    entity_id: str
    name: str
    setting: str
    old: Any = None
    new: Any = None
    own: Any = None


@dataclass
class Plan:
    template: str
    title: str
    settings: list[Setting]  # what the template takes (the ones that differ and were asked for)
    left_out: list[Setting] = field(default_factory=list)  # differ, but belong to the room: not copied
    changes: list[Spot] = field(default_factory=list)  # copies whose room is edited
    keeps: list[Spot] = field(default_factory=list)  # copies or tied objects with their own value
    follows: list[Spot] = field(default_factory=list)  # tied objects: change by themselves, no room edited
    variants: list[tuple[str, str, str]] = field(default_factory=list)  # (room, object, variant) tied or copied, with a variant
    unlinked: int = 0  # answers a quest listens to, left out of the conversation the template takes
    inheritors: list[tuple[str, int]] = field(default_factory=list)  # (template that builds on this one, objects that follow it)
    names: frozenset[str] = frozenset()  # what the template's object and everything made from it are called (``_names_of``)

    def notices(self) -> list[str]:
        """What is said besides the changes, in plain words (the same for a preview and for the change itself)."""
        out: list[str] = []
        if self.left_out:
            out.append(f"Stays with each {self.title}: {', '.join(place_words(s.label for s in self.left_out))}.")
        if self.unlinked:
            out.append(f"{_n(self.unlinked, 'answer')} a quest listens to {'stays' if self.unlinked == 1 else 'stay'} with the "
                       "original: the template and the copies get the conversation without that link.")
        if self.variants:
            names = ", ".join(sorted({v for _r, _o, v in self.variants}))
            k = len(self.variants)
            out.append(f"{_n(k, 'object')} {'uses' if k == 1 else 'use'} a variant ({names}), which may set some of these on top: "
                       f"{'it keeps' if k == 1 else 'they keep'} what the variant sets.")
        for other, n in self.inheritors:
            out.append(f"The template '{other}' builds on '{self.title}', so it changes with it, and so {'does' if n == 1 else 'do'} "
                       f"its {_n(n, 'object')} unless {'it has' if n == 1 else 'they have'} their own value.")
        return out

    def counts(self) -> Doc:
        """Objects, not settings: ``{"change", "keep", "follow"}`` (an object that keeps one setting and changes another is
        in both)."""
        def n(spots: list[Spot]) -> int:
            return len({(s.room, s.entity_id) for s in spots})
        return {"change": n(self.changes), "keep": n(self.keeps), "follow": n(self.follows)}

    def rooms(self) -> list[str]:
        return list(dict.fromkeys(s.room for s in self.changes))


def differences(old: Doc, new: Doc, names: Collection[str] = ()) -> list[Setting]:
    """The settings that differ between a template's object and another, in the order of the old one then the new one's."""
    a, b = settings_of(old, names=names), settings_of(new, names=names)
    labels = [*a, *(k for k in b if k not in a)]
    return [Setting(k, a.get(k, MISSING), b.get(k, MISSING), changed_rows(a.get(k), b.get(k)))
            for k in labels if not _same(a.get(k, MISSING), b.get(k, MISSING))]


def plan_update(tid: str, entry: Doc, source: Doc, source_at: tuple[str, str], rooms: Mapping[str, Doc],
                chosen: Iterable[str] | None = None, heard: Collection[str] = (),
                templates: Iterable[tuple[str, Doc]] = (), labels: Mapping[str, str] | None = None) -> Plan:
    """What "use this object's settings for the template" does. ``source``: the object (a copy of the template, or one tied
    to it), at ``source_at`` = ``(room key, object id)``; ``rooms``: every room as the project has it now (the
    template as it is in the open project: a second change compares with the new one). ``chosen``: the labels to take (None:
    every one that differs). ``heard``: answer ids a quest listens to, which the template and copies don't take from the
    object. ``templates``: every template, to find those that build on this one. A selection that has only settings that
    belong to the place gives a plan with no ``settings`` and its ``left_out``, to say so before anything is done."""
    _own_template(tid)
    old = _entity(entry, tid)
    if any(entry.get(k) for k in _INHERITS):
        raise OpError(f"The template '{tid}' builds on another ('base'), which Mesh doesn't change: change it in "
                      "assets/prefabs.json.")
    if source.get("prefab_id") == tid:
        seen = resolved(source, entry)
    elif source.get("placed_from") == tid and not source.get("prefab_id"):
        seen = source
    else:
        raise OpError(f"'{source.get('name') or source.get('id')}' wasn't made from the template '{tid}' and doesn't follow "
                      "it: choose one of its objects.")
    no_params(seen)
    held_links = copy.deepcopy(seen)
    seen, _dropped = without_links(seen, heard)
    names = _names_of(tid, entry, rooms.values())
    found = differences(old, seen, names)
    asked = list(chosen) if chosen is not None else None
    if asked is not None:
        unknown = [c for c in asked if c not in {s.label for s in found}]
        if unknown:
            raise OpError(f"{', '.join(repr(u) for u in unknown)} {'is' if len(unknown) == 1 else 'are'} not a setting this "
                          f"object has changed from the template. Settings that differ: {', '.join(s.label for s in found) or 'none'}.")
        found = [s for s in found if s.label in asked]
    left = [Setting(k, a, b) for k, a, b in _room_differences(old, seen)]
    probe: Doc = {}  # (only said when the conversation is among the settings it takes)
    apply_settings(probe, [(s.label, settings_of(held_links, names=names).get(s.label, MISSING)) for s in found])
    plan = Plan(tid, str(entry.get("display_name") or tid), found, left, unlinked=without_links(probe, heard)[1], names=names)
    if not found and not left:
        raise NothingToTake(f"There is nothing to take: this object has the template '{plan.title}'s settings already.")
    builds = [i for i, e in templates if any(e.get(k) == tid for k in _INHERITS)]
    was = settings_of(old, names=names)
    for key, scene in rooms.items():
        every = entities(scene) if found else []
        for entity in every:
            tied = entity.get("prefab_id") == tid
            if not tied and entity.get("placed_from") != tid:
                continue
            twins = [n for n, e in enumerate(every) if e.get("id") == entity.get("id")]
            if len(twins) > 1:  # (a change by that id would reach them all, or the wrong one: refused as any other edit is)
                who = ", ".join(f"'{every[n].get('name')}'" for n in twins)
                raise OpError(f"{who} are one and the same to Mesh: they have the id '{entity.get('id')}' (in {(labels or {}).get(key) or key}). A change "
                              "could reach the wrong one, so nothing was changed. Give each of them an id of its own, then try again.")
            if (key, entity.get("id")) == source_at:
                continue
            name = both_names(entity, entity.get("id"))
            if entity.get("variant_id"):
                plan.variants.append((key, name, str(entity["variant_id"])))
            have = settings_of(entity, names=names) if not tied else {}
            own = set() if tied else _own_behaviours(found, was, have)
            for s in found:
                spot = Spot(key, str(entity.get("id")), name, s.label, s.old, s.new)
                if tied:
                    if owns(entity, s.label):
                        spot.own = _own_value(entity, s.label)
                        plan.keeps.append(spot)
                    else:
                        plan.follows.append(spot)
                elif _behaviour(s.label) not in own and _same(have.get(s.label, MISSING), s.old):
                    plan.changes.append(spot)
                else:
                    spot.own = have.get(s.label, MISSING)
                    plan.keeps.append(spot)
    for other in builds:
        n = sum(1 for scene in rooms.values() for e in entities(scene) if e.get("prefab_id") == other)
        plan.inheritors.append((other, n))
    return plan


def _behaviour(label: str) -> str:
    """The behaviour a setting is of (``Health`` of ``+Health`` and ``Health.max_hp``); a field of the object: itself."""
    return label.lstrip("+").partition(".")[0]


def _own_behaviours(found: Iterable[Setting], was: Mapping[str, Any], have: Mapping[str, Any]) -> set[str]:
    """The behaviours that come or go as a whole, where a copy (``have``) has something of its own in them that the template hadn't (``was``):
    it keeps all of it. (Its health taken away, its own number left behind, would be no health of its own.)"""
    return {name for name in (s.label[1:] for s in found if s.label.startswith("+"))
            if any(_behaviour(k) == name and not _same(have.get(k, MISSING), was.get(k, MISSING)) for k in {*have, *was} if "." in k or k == f"+{name}")}


def _own_value(entity: Doc, label: str) -> Any:
    if label.startswith("+"):
        return entity.get("behaviours")
    if "." in label:
        name, key = label.split(".", 1)
        config = entity.get("behaviour_config")
        cfg = config.get(name) if isinstance(config, dict) else None
        return cfg.get(key, MISSING) if isinstance(cfg, dict) else cfg
    return entity.get(label, MISSING)


def _room_differences(old: Doc, new: Doc) -> list[tuple[str, Any, Any]]:
    a, b = settings_of(old, room_bound=True), settings_of(new, room_bound=True)
    return [(k, a.get(k, MISSING), b.get(k, MISSING)) for k in [*a, *(k for k in b if k not in a)]
            if not _same(a.get(k, MISSING), b.get(k, MISSING))]


def template_entity_after(entry: Doc, plan: Plan) -> Doc:
    """The template's object with the plan's settings taken (everything else of it, and of the entry, as it is)."""
    entity = copy.deepcopy(_entity(entry, plan.template))
    apply_settings(entity, [(s.label, s.new) for s in plan.settings], plan.names)
    return entity


def _apply_to_scene(scene: Doc, spots: list[Spot], names: Collection[str] = ()) -> Doc:
    """``scene`` with the plan's changes made on its copies (nothing else of it changes)."""
    out = copy.deepcopy(scene)
    by_id: dict[str, list[Spot]] = {}
    for spot in spots:
        by_id.setdefault(spot.entity_id, []).append(spot)
    for entity in entities(out):
        mine = by_id.get(str(entity.get("id")))
        if mine:
            apply_settings(entity, [(s.setting, s.new) for s in mine], names)
    return out


# --- where templates are used -----------------------------------------------------------------------------------------
def template_uses(rooms: Mapping[str, Doc], labels: Mapping[str, str], known: Collection[str] | None = None) -> list[Doc]:
    """Every object made from a template: ``{"template", "kind", "room", "who", "place", "id", "gone"}``; ``kind`` is ``copy``
    (a note) or ``tied`` (a ``prefab_id``); ``gone``: the template isn't in ``known`` any more (a note that names nothing)."""
    found: list[Doc] = []
    for key, scene in rooms.items():
        for entity in entities(scene):
            who = both_names(entity, entity.get("id") or "an object")
            for field_, kind in (("prefab_id", "tied"), ("placed_from", "copy")):
                value = entity.get(field_)
                if isinstance(value, str) and value:
                    found.append({"template": value, "kind": kind, "room": key, "who": who, "id": entity.get("id"),
                                  "place": f"{labels.get(key) or key}: {who}",
                                  "gone": known is not None and value not in known})
                    break
    return found


# --- what a proposal says, read back from what it did ----------------------------------------------------------------------
def _show(value: Any) -> str:
    return "(none)" if value is MISSING or value is None else json.dumps(value, ensure_ascii=False, sort_keys=False)


def _friendly(label: str) -> str:
    return f"the {label[1:]} behaviour" if label.startswith("+") else label


def template_summary(before: Doc, after: Doc, rooms_before: Mapping[str, Doc], rooms_after: Mapping[str, Doc],
                     labels: Mapping[str, str]) -> tuple[list[str], set[tuple[str, Any]]]:
    """Plain lines for what a change did to the templates and what is made from them, read from the documents before and
    after (``before``/``after``: ``assets/prefabs.json`` as ``{"prefabs": [...]}``). First the totals and every object that
    KEEPS its own value, then the template's changes, then the objects that change (every one, with whole values), then
    those that follow by themselves. Also the set of ``(room, object id)`` these lines fully explain, whose generic lines
    would only repeat them."""
    old = {i: e for i, e in templates_of(before) if i != PLAYER_PREFAB}
    new = {i: e for i, e in templates_of(after) if i != PLAYER_PREFAB}
    head = [f"New template: {e.get('display_name') or i}" for i, e in new.items() if i not in old]
    head += [f"Removed template: {e.get('display_name') or i}" for i, e in old.items() if i not in new]
    head += [f"Renamed template: {old[i].get('display_name') or i} -> {e.get('display_name') or i}"
             for i, e in new.items() if i in old and old[i].get("display_name") != e.get("display_name")]
    keeps: list[str] = []
    template_lines: list[str] = []
    changed: list[str] = []
    follows: list[str] = []
    totals: list[str] = []
    explained: set[tuple[str, Any]] = set()
    for tid, entry in new.items():
        if tid not in old or not isinstance(entry.get("entity"), dict) or not isinstance(old[tid].get("entity"), dict):
            continue
        names = _names_of(tid, old[tid], [*rooms_before.values(), *rooms_after.values()])
        settings = differences(old[tid]["entity"], entry["entity"], names)
        if not settings:
            continue
        title = str(entry.get("display_name") or tid)
        template_lines += [f"Template '{title}': {_friendly(s.label)}: {_show(s.old)} -> {_show(s.new)}" for s in settings]
        n_change, n_keep, n_follow = set(), set(), set()
        for key, scene in rooms_after.items():
            label = labels.get(key) or key
            was = {e.get("id"): e for e in entities(rooms_before.get(key) or {})}
            for entity in entities(scene):
                tied, copied = entity.get("prefab_id") == tid, entity.get("placed_from") == tid
                if not (tied or copied) or entity.get("id") not in was:
                    continue
                before_e = was[entity.get("id")]
                name = str(entity.get("name") or entity.get("id"))
                a_have, b_have = settings_of(before_e, names=names), settings_of(entity, names=names)
                own = set() if tied else _own_behaviours(settings, settings_of(old[tid]["entity"], names=names), a_have)
                moves: list[tuple[str, Any, Any]] = []
                for s in settings:
                    if tied:
                        if owns(entity, s.label):
                            keeps.append(f"{label}: '{name}' follows '{title}' and keeps its own {_friendly(s.label)} "
                                         f"({_show(_own_value(entity, s.label))}) instead of {_show(s.new)}")
                            n_keep.add((key, entity.get("id")))
                        else:
                            follows.append(f"{label}: '{name}' follows '{title}': {_friendly(s.label)}: {_show(s.old)} -> "
                                           f"{_show(s.new)} (it changes by itself; its room isn't written)")
                            n_follow.add((key, entity.get("id")))
                        continue
                    was_v, now_v = a_have.get(s.label, MISSING), b_have.get(s.label, MISSING)
                    if not _same(was_v, now_v):
                        moves.append((s.label, was_v, now_v))
                    elif not _same(now_v, s.new) and (not _same(was_v, s.old) or _behaviour(s.label) in own):
                        keeps.append(f"{label}: '{name}' keeps its own {_friendly(s.label)} ({_show(now_v)}) instead of {_show(s.new)}")
                        n_keep.add((key, entity.get("id")))
                if moves:
                    rebuilt = copy.deepcopy(before_e)
                    apply_settings(rebuilt, [(k, b) for k, _a, b in moves], names)
                    if _same(rebuilt, entity):  # (these lines say all of it: the generic ones would repeat them)
                        explained.add((key, entity.get("id")))
                    changed += [f"{label}: '{name}' (made from '{title}') {_friendly(k)}: {_show(a)} -> {_show(b)}"
                                for k, a, b in moves]
                    n_change.add((key, entity.get("id")))
        c, k, f = len(n_change), len(n_keep), len(n_follow)
        totals.append(f"Template '{title}': {_n(c, 'object')} {'changes' if c == 1 else 'change'} in {'its room' if c == 1 else 'their rooms'}, "
                      f"{_n(k, 'object')} {'keeps its' if k == 1 else 'keep their'} own value, {_n(f, 'object')} "
                      f"{'follows' if f == 1 else 'follow'} it and {'changes' if f == 1 else 'change'} by "
                      f"{'itself' if f == 1 else 'themselves'}.")
    return head + totals + keeps + template_lines + changed + follows, explained
