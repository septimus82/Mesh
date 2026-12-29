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
the room it stands in (a flag it shows when, whom it follows or hurts, where a door leads).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from engine import project_data
from engine.project_ops_base import PLAYER_PREFAB, Doc, OpError, entities, slug
from engine.project_ops_quests import free_id

SPEC = project_data.DATA_FILES[project_data.PREFABS]
MISSING: Any = object()  # (a setting the object doesn't have)

NEVER = frozenset({"id", "name", "x", "y", "elevation", "patrol_points", "patrol_speed", "placed_from", "prefab_id",
                   "variant_id", "layer"})
ROOM_FIELDS = frozenset({"require_flags", "forbid_flags", "follow_target", "spawn_id", "trigger_target"})
ROOM_KEYS = frozenset({"follow_target", "target_name", "collect_by_name", "target_entity_id", "target_spawn", "target_scene"})
_INHERITS = ("base", "base_prefab_id")


# --- the templates of the file ------------------------------------------------------------------------------------
def templates_of(doc: Doc) -> list[tuple[str, Doc]]:
    """``(id, entry)`` of every template of the document that has an id (an entry that is no object, or has none, is kept
    as it is and is not Mesh's to change)."""
    return [(i, e) for i, _k, e in project_data.members(doc, SPEC)]


def find_template(doc: Doc, ref: Any, packs: Mapping[str, str] | None = None) -> tuple[str, Doc]:
    """The template ``ref`` names: its id, or its name when exactly one has it. One a pack brings is refused, in words (the
    game reads packs after the project's file, so a pack's id wins over an entry of the file that has it too)."""
    text = str(ref if ref is not None else "").strip()
    packs = packs or {}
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


def add_template_to(doc: Doc, name: Any, source: Doc, packs: Mapping[str, str] | None = None) -> tuple[Doc, str]:
    """``doc`` with a new template (last) made from the object ``source``: its settings but for who and where it is and what
    belongs to its room. Returns ``(document, id)``; the id is made from the name once and never changes."""
    title = _name(name)
    if source.get("prefab_id"):
        raise OpError(f"This object already follows the template '{source.get('prefab_id')}': change that one, or place "
                      "an object from it.")
    if source.get("placed_from"):
        raise OpError(f"This object was made from the template '{source.get('placed_from')}' (update_template changes it "
                      "from this object); a new template is made from an object that has none.")
    if title.lower() in _taken_names(doc):
        raise OpError(f"There is a template called '{title}' already: give the new one another name.")
    taken = {i for i, _e in templates_of(doc)} | set(packs or {})
    tid = free_id(slug(title), taken)
    out = copy.deepcopy(doc)
    settings = {label: value for label, value in settings_of(source).items()}
    entity: Doc = {}
    apply_settings(entity, settings.items())
    own_tags = [t for t in (source.get("tags") or []) if isinstance(t, str) and t.strip()] if isinstance(source.get("tags"), list) else []
    out.setdefault(SPEC.key, []).append({"id": tid, "display_name": title, "tags": own_tags or ["custom"],
                                         "metadata": {"author": "project"}, "entity": entity})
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


def remove_from(doc: Doc, ref: Any, uses: list[Doc], packs: Mapping[str, str] | None = None) -> Doc:
    """``doc`` without the template ``ref``; refused, with the places, while a tied object (or another template that
    builds on it) would lose what it takes from it. Copies keep their note, which then names nothing."""
    tid, _entry = find_template(doc, ref, packs)
    _own_template(tid)
    where = list(dict.fromkeys(u["place"] for u in uses if u["template"] == tid and u["kind"] == "tied"))
    for other, entry in templates_of(doc):
        if any(entry.get(k) == tid for k in _INHERITS):
            where.append(f"the template '{other}' builds on it")
    if where:
        raise OpError(f"The template '{tid}' is still used by: {'; '.join(where)}. It wasn't removed: those take their "
                      "settings from it.")
    out = copy.deepcopy(doc)
    out[SPEC.key] = [e for e in out[SPEC.key] if not (isinstance(e, dict) and e.get("id") == tid)]
    return out


# --- settings -----------------------------------------------------------------------------------------------------
def _same(a: Any, b: Any) -> bool:
    """Equal as JSON (1 and 1.0 and true are three different values: an object that has its own keeps it)."""
    if a is MISSING or b is MISSING:
        return a is b
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)


def _bname(item: Any) -> str | None:
    name = item if isinstance(item, str) else (item.get("type") if isinstance(item, dict) else None)
    return name if isinstance(name, str) and name else None


def settings_of(entity: Doc, *, room_bound: bool = False) -> dict[str, Any]:
    """The settings of an object as ``{label: value}``: ``scale``; ``Health.max_hp``; ``+Loot`` (the behaviour itself, as the
    list has it). ``room_bound``: the ones that belong to the room (``follow_target``, ``Hurts.target_name``, a flag it
    shows when) instead of the ones that travel."""
    out: dict[str, Any] = {}
    for key, value in entity.items():
        if key in NEVER or key in ("behaviours", "behaviour_config"):
            continue
        if (key in ROOM_FIELDS) is room_bound:
            out[key] = copy.deepcopy(value)
    behaviours = entity.get("behaviours")
    if not room_bound:
        for item in behaviours if isinstance(behaviours, list) else ():
            name = _bname(item)
            if name is not None and f"+{name}" not in out:
                out[f"+{name}"] = copy.deepcopy(item)
    config = entity.get("behaviour_config")
    for name, cfg in config.items() if isinstance(config, dict) else ():
        if isinstance(cfg, dict):
            for key, value in cfg.items():
                if (key in ROOM_KEYS) is room_bound:
                    out[f"{name}.{key}"] = copy.deepcopy(value)
        elif not room_bound:
            out[str(name)] = copy.deepcopy(cfg)
    return out


def apply_settings(entity: Doc, settings: Iterable[tuple[str, Any]]) -> None:
    """Set each ``(label, value)`` on ``entity`` (``MISSING`` takes it away), in place. What a behaviour taken away leaves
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
                cfg[key] = copy.deepcopy(value)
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
    return label in entity


# --- the plan: one computation for what is said and what is done -----------------------------------------------------
@dataclass
class Setting:
    label: str
    old: Any
    new: Any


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

    def counts(self) -> Doc:
        """Objects, not settings: ``{"change", "keep", "follow"}`` (an object that keeps one setting and changes another is
        in both)."""
        def n(spots: list[Spot]) -> int:
            return len({(s.room, s.entity_id) for s in spots})
        return {"change": n(self.changes), "keep": n(self.keeps), "follow": n(self.follows)}

    def rooms(self) -> list[str]:
        return list(dict.fromkeys(s.room for s in self.changes))


def differences(old: Doc, new: Doc) -> list[Setting]:
    """The settings that differ between two objects' settings, in the order of the old one then the new one's."""
    a, b = settings_of(old), settings_of(new)
    labels = [*a, *(k for k in b if k not in a)]
    return [Setting(k, a.get(k, MISSING), b.get(k, MISSING)) for k in labels if not _same(a.get(k, MISSING), b.get(k, MISSING))]


def plan_update(tid: str, entry: Doc, source: Doc, source_at: tuple[str, str], rooms: Mapping[str, Doc],
                chosen: Iterable[str] | None = None) -> Plan:
    """What "use this object's settings for the template" does. ``source``: the object (a copy of the template, or one tied
    to it), at ``source_at`` = ``(room key, object id)``; ``rooms``: every room as the project has it now (the
    template as it is in the open project: a second change compares with the new one). ``chosen``: the labels to take (None:
    every one that differs)."""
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
    found = differences(old, seen)
    asked = list(chosen) if chosen is not None else None
    if asked is not None:
        unknown = [c for c in asked if c not in {s.label for s in found}]
        if unknown:
            raise OpError(f"{', '.join(repr(u) for u in unknown)} {'is' if len(unknown) == 1 else 'are'} not a setting this "
                          f"object has changed from the template. Settings that differ: {', '.join(s.label for s in found) or 'none'}.")
        found = [s for s in found if s.label in asked]
    left = [Setting(k, a, b) for k, a, b in _room_differences(old, seen)]
    plan = Plan(tid, str(entry.get("display_name") or tid), found, left)
    if not found:
        raise OpError(f"There is nothing to take: this object has the template '{plan.title}'s settings already"
                      + (" (what differs belongs to its room, which isn't copied)." if left else "."))
    for key, scene in rooms.items():
        for entity in entities(scene):
            if (key, entity.get("id")) == source_at:
                continue
            tied = entity.get("prefab_id") == tid
            if not tied and entity.get("placed_from") != tid:
                continue
            name = str(entity.get("name") or entity.get("id"))
            if entity.get("variant_id"):
                plan.variants.append((key, name, str(entity["variant_id"])))
            have = settings_of(entity) if not tied else {}
            for s in found:
                spot = Spot(key, str(entity.get("id")), name, s.label, s.old, s.new)
                if tied:
                    if owns(entity, s.label):
                        spot.own = _own_value(entity, s.label)
                        plan.keeps.append(spot)
                    else:
                        plan.follows.append(spot)
                elif _same(have.get(s.label, MISSING), s.old):
                    plan.changes.append(spot)
                else:
                    spot.own = have.get(s.label, MISSING)
                    plan.keeps.append(spot)
    return plan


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
    apply_settings(entity, [(s.label, s.new) for s in plan.settings])
    return entity


def _apply_to_scene(scene: Doc, spots: list[Spot]) -> Doc:
    """``scene`` with the plan's changes made on its copies (nothing else of it changes)."""
    out = copy.deepcopy(scene)
    by_id: dict[str, list[Spot]] = {}
    for spot in spots:
        by_id.setdefault(spot.entity_id, []).append(spot)
    for entity in entities(out):
        mine = by_id.get(str(entity.get("id")))
        if mine:
            apply_settings(entity, [(s.setting, s.new) for s in mine])
    return out


# --- where templates are used -----------------------------------------------------------------------------------------
def template_uses(rooms: Mapping[str, Doc], labels: Mapping[str, str]) -> list[Doc]:
    """Every object made from a template: ``{"template", "kind", "room", "who", "place"}``; ``kind`` is ``copy`` (a note) or
    ``tied`` (a ``prefab_id``)."""
    found: list[Doc] = []
    for key, scene in rooms.items():
        for entity in entities(scene):
            who = str(entity.get("name") or entity.get("id") or "an object")
            for field_, kind in (("prefab_id", "tied"), ("placed_from", "copy")):
                value = entity.get(field_)
                if isinstance(value, str) and value:
                    found.append({"template": value, "kind": kind, "room": key, "who": who,
                                  "place": f"{labels.get(key) or key}: {who}"})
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
        settings = differences(old[tid]["entity"], entry["entity"])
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
                a_have, b_have = settings_of(before_e), settings_of(entity)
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
                    elif not _same(now_v, s.new) and not _same(was_v, s.old):
                        keeps.append(f"{label}: '{name}' keeps its own {_friendly(s.label)} ({_show(now_v)}) instead of {_show(s.new)}")
                        n_keep.add((key, entity.get("id")))
                if moves:
                    rebuilt = copy.deepcopy(before_e)
                    apply_settings(rebuilt, [(k, b) for k, _a, b in moves])
                    if _same(rebuilt, entity):  # (these lines say all of it: the generic ones would repeat them)
                        explained.add((key, entity.get("id")))
                    changed += [f"{label}: '{name}' (made from '{title}') {_friendly(k)}: {_show(a)} -> {_show(b)}"
                                for k, a, b in moves]
                    n_change.add((key, entity.get("id")))
        totals.append(f"Template '{title}': {len(n_change)} object(s) change in their rooms, {len(n_keep)} keep their own "
                      f"value, {len(n_follow)} follow it and change by themselves.")
    return head + totals + keeps + template_lines + changed + follows, explained
