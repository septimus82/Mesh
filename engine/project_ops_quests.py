"""The quest operations (``add_quest``, ``set_quest``, ``remove_quest``, ``link_answer``): what a quest is, what may be
written for it and what refuses, as functions on the quests document (``assets/data/quests.json``: ``{"quests": [...]}``,
or an object holding the quests by id, as the game reads both). ``Project`` runs them through ``edit_data`` (undo, grouped
edits, dry runs, saving), ``engine.authoring`` offers them to AIs, Studio's forms and the old AI quest tools
(``AIOps``, ``apply_ops``) call the same ones.

A quest as a person sees it: a title, a description, how it starts (``answer``: an answer the person links to it, or
``game``: as the game starts), its steps (each a title and a line for the log, finished by an answer or by something
else) and what it pays at the end (gold, experience, flags). Its id is made from its title once and never changes, so
renaming a quest changes only the title people see; progress in saves is kept by id.

``set_quest`` writes exactly what it is given and nothing else; fields the form doesn't know (toasts, requirements,
special triggers, other events...) are kept as they are, in the order the file has them. A step given with the id of
one the quest has keeps that step's other fields. A trigger a form doesn't know (``entered_zone``, a counter) is never
replaced by ``link_answer``: it refuses and names it.

``link_answer`` gives an answer of a conversation a fixed id (an id it has already is kept), and the quest listens for
that id (not for the person's name or the answer's words): the first step starts on it, or a step is finished by it; the
answer also sets the flag ``<quest>_started`` or, on the last step, ``<quest>_done``.

Also here: where quests are named by behaviours (``QUEST_SETTINGS``), where quest steps and event filters name an item
(``quest_item_uses``, counted with the places items are used), and the words about what looks wrong (``quest_warnings``).
The quests packs bring are listed, and refused for any change. An odd value written by hand is never taken for what
it isn't: a quest whose fields the game wouldn't read is kept exactly as it is and its edit refused, in words.
"""

from __future__ import annotations

import copy
import math
import re
import unicodedata
from typing import Any, Iterable, Iterator, Mapping

from engine import project_data
from engine.project_ops_base import _UNSET, Doc, OpError, slug
from engine.project_ops_data import _settings
from engine.quest_runtime.normalize import normalize_event_trigger, normalize_stages
from engine.quest_runtime.validation import validate_quest_definition

SPEC = project_data.DATA_FILES[project_data.QUESTS]
STARTS = {"answer": "with an answer", "game": "as the game starts"}
LIMIT = 1_000_000  # the most gold or experience: more is a typing slip
_FLAG = re.compile(r"[A-Za-z0-9_.:-]+")
_ID = re.compile(r"[A-Za-z0-9_-]+")
_START_KEYS = ("start_on_event", "start_event", "start_on")  # what the game reads, first one that has something first
_DONE_KEYS = ("complete_on", "complete_event", "complete_when")
# Every behaviour setting that names a quest: ``behaviour -> setting`` (tests/test_project_data_quests.py checks it against
# the behaviours' own parameter list, so a new behaviour that names a quest is not forgotten).
QUEST_SETTINGS: dict[str, str] = {"QuestGiver": "quest_id", "QuestHook": "quest_id", "QuestProgressOnEvent": "quest_id",
                                  "IncrementCounterOnEvent": "quest_id"}
_ITEM_KEYS = ("item_id", "item")  # what an event filter names an item by (``collectible_picked`` carries ``item_id``)


# --- finding a quest ----------------------------------------------------------------------------------------------
def quests_of(doc: Doc) -> list[tuple[str, str | None, Doc]]:
    """``(id, key, entry)`` of the quests of ``doc`` that have an id (``key``: its name in an object holding them by id)."""
    return project_data.members(doc, SPEC)


def find_quest(doc: Doc, ref: Any, packs: Mapping[str, str] | None = None) -> tuple[str, str | None, Doc]:
    """The project's quest ``ref`` names: its id, or its title when exactly one has it. One a pack brings is the pack's:
    refused, and said so."""
    text = str(ref or "").strip()
    rows = quests_of(doc)
    hit = [r for r in rows if r[0] == text] or [r for r in rows if str(r[2].get("title") or "").strip() == text]
    if len(hit) == 1:
        return hit[0]
    if len(hit) > 1:
        raise OpError(f"{len(hit)} quests are called '{text}'; use an id.")
    if packs and text in packs:
        raise OpError(f"The quest '{text}' comes from the pack '{packs[text]}': Mesh lists it but doesn't change a pack's "
                      "quests. Change the pack itself, or make a quest of this project's own.")
    names = ", ".join(r[0] for r in rows) or "none"
    raise OpError(f"There is no quest '{text}'. This project has: {names}.")


def start_of(entry: Doc) -> str:
    """How a quest starts as the game reads it: ``game`` (``auto_start``, or, with none said, a first step no trigger waits
    on) or ``answer`` (a trigger or a behaviour starts it)."""
    auto = entry.get("auto_start")
    if auto is True:
        return "game"
    first = normalize_stages(entry.get("stages"))[:1]
    return "game" if auto is None and first and not first[0]["start_event"] else "answer"


def quest_view(qid: str, entry: Doc, pack: str | None = None) -> Doc:
    """A quest as ``read_project`` lists it: what ``set_quest`` takes back (``steps`` are the file's own, with their
    triggers), and, for a quest a pack brings, ``pack`` (it can't be changed)."""
    reward: Doc = entry.get("reward") or {}
    reward = reward if isinstance(reward, dict) else {}
    flags: Doc = reward.get("set_flags") or {}
    flags = flags if isinstance(flags, dict) else {}
    stages = entry.get("stages")
    return {"id": qid, "title": entry.get("title") or qid, "description": entry.get("description") or "",
            "start": start_of(entry), "steps": copy.deepcopy([s for s in (stages if isinstance(stages, list) else [])
                                                                if isinstance(s, dict)]),
            "gold": reward.get("gold"), "xp": reward.get("xp"), "flags": [n for n, v in flags.items() if v is True],
            "pack": pack, "readonly": pack is not None}


# --- checks -------------------------------------------------------------------------------------------------------
def _text(value: Any, what: str, *, lines: bool = False) -> str:
    """Text a person typed, as the file may hold it: no half characters (they can't be written), no control characters
    (a line break in a title); ``lines``: line breaks and tabs are fine (a description)."""
    if not isinstance(value, str):
        raise OpError(f"{what} must be text, not {value!r}.")
    for ch in value:
        kind = unicodedata.category(ch)
        if kind == "Cs" or (kind == "Cc" and not (lines and ch in "\n\r\t")):
            raise OpError(f"{what} can't hold the character {ch!r}: type plain text{'' if lines else ' on one line'}.")
    return value


def _title(value: Any) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise OpError("A quest needs a title.")
    return _text(value, "The title").strip()


def _start(value: Any) -> bool:
    text = str(value).strip().lower()
    if text not in STARTS:
        raise OpError(f"start must be one of {', '.join(STARTS)} (with an answer, as the game starts), not {value!r}.")
    return text == "game"


def _amount(value: Any, what: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        raise OpError(f"{what} must be a number, not {value!r}.")
    if value < 0:
        raise OpError(f"{what} can't be below 0, not {value!r}.")
    if value > LIMIT:
        raise OpError(f"{what} can't be more than {LIMIT:,}.")
    return int(value) if float(value).is_integer() else value


def _flags(value: Any) -> list[str]:
    items = value.replace(";", ",").split(",") if isinstance(value, str) else value
    if value is None:
        items = []
    if not isinstance(items, (list, tuple)):
        raise OpError(f"flags must be a list of names (like met_the_hunter), not {value!r}.")
    names = [str(item).strip() for item in items if str(item or "").strip()]
    for name in names:
        if not _FLAG.fullmatch(name):
            raise OpError(f"'{name}' can't be a flag name: use letters, digits and _ (like met_the_hunter).")
    return list(dict.fromkeys(names))


def _check_entry(qid: str, entry: Doc) -> None:
    """Refuse to edit a quest whose fields aren't what the game reads: it is kept exactly as it is."""
    for field, kind, words in (("stages", list, "a list"), ("reward", dict, "an object")):
        if field in entry and not isinstance(entry[field], kind):
            raise OpError(f"The quest '{entry.get('title') or qid}' has a '{field}' that isn't {words} (it is "
                          f"{entry[field]!r}), so it can't be changed here without losing what is there. Fix it in "
                          f"{SPEC.rel}, then try again.")
    reward = entry.get("reward")
    if isinstance(reward, dict) and "set_flags" in reward and not isinstance(reward["set_flags"], dict):
        raise OpError(f"The quest '{entry.get('title') or qid}' has a reward 'set_flags' that isn't an object (it is "
                      f"{reward['set_flags']!r}), so it can't be changed here without losing what is there. Fix it in "
                      f"{SPEC.rel}, then try again.")
    if isinstance(entry.get("stages"), list) and any(not isinstance(s, dict) for s in entry["stages"]):
        raise OpError(f"The quest '{entry.get('title') or qid}' has a step that isn't an object, so it can't be changed "
                      f"here without losing what is there. Fix it in {SPEC.rel}, then try again.")


def _problems(qid: str, entry: Doc) -> set[tuple[str, str, str]]:
    return {(e.code, e.json_path, str(e)) for e in validate_quest_definition({"id": qid, **entry})}


def _refuse_new_problems(qid: str, before: Doc | None, after: Doc, *, everything: bool) -> None:
    """Refuse what the game would drop or read wrongly that the change brought: a reward it would drop (always, as the old
    AI tools did), and, ``everything``, any other the quest checks find (a step with no title, a trigger of no type)."""
    old = _problems(qid, before) if before is not None else set()
    new = sorted(p for p in _problems(qid, after) - old if everything or p[0].startswith("reward"))
    if new:
        raise OpError(f"Quest '{qid}' not written: " + "; ".join(message for _code, _path, message in new))


def _deep_merge(dest: Doc, src: Doc) -> Doc:
    merged = dict(dest)
    for key, value in src.items():
        merged[key] = _deep_merge(merged[key], value) if isinstance(value, dict) and isinstance(merged.get(key), dict) \
            else copy.deepcopy(value)
    return merged


def free_id(base: str, taken: Iterable[str]) -> str:
    """``base``, or ``base_2``, ``base_3``... the first that isn't in ``taken``."""
    have = set(taken)
    found, n = base, 2
    while found in have:
        found, n = f"{base}_{n}", n + 1
    return found


def _unique_id(title: str, taken: Iterable[str]) -> str:
    base = slug(title)
    return free_id(base if base != "room" or title.strip().lower() == "room" else "quest", taken)  # (slug's own fallback is for rooms)


# --- steps --------------------------------------------------------------------------------------------------------
def _steps(value: Any, old: list[Doc]) -> list[Doc]:
    """The steps ``value`` says (the whole list): a title, or an object in the file's own form. One given with the id of a
    step the quest has keeps that step's other fields (its triggers, requirements, events); a field given as null is
    taken away. A new step's id is made from its title."""
    if not isinstance(value, (list, tuple)) or not value:
        raise OpError("A quest needs at least one step: give steps as a list of titles, or of objects like "
                      "{\"title\": \"Bring the pelts\", \"text\": \"Bring five pelts to the Hunter\"}.")
    had = {s["id"]: s for s in old if isinstance(s, dict) and isinstance(s.get("id"), str)}
    out: list[Doc] = []
    used: set[str] = set()
    for n, raw in enumerate(value, 1):
        given = {"title": raw} if isinstance(raw, str) else raw
        if not isinstance(given, dict):
            raise OpError(f"Step {n} must be a title or an object, not {raw!r}.")
        given = dict(given)
        sid = given.pop("id", None)
        if sid is not None and (not isinstance(sid, str) or not sid.strip()):
            raise OpError(f"Step {n}'s id must be text, not {sid!r}.")
        step = copy.deepcopy(had.get(sid.strip(), {})) if sid is not None else {}
        for key, field in given.items():
            if field is None:
                step.pop(key, None)
            else:
                step[key] = copy.deepcopy(field)
        title = step.get("title")
        if not isinstance(title, str) or not title.strip():
            raise OpError(f"Step {n} needs a title.")
        _text(title, f"Step {n}'s title")
        if "text" in step:
            _text(step["text"], f"Step {n}'s text", lines=True)
        if sid is not None:
            found = sid.strip()
            if found in used:
                raise OpError(f"Two steps have the id '{found}': each step needs an id of its own (leave it out to have one made).")
        else:
            base = slug(title) if slug(title) != "room" or title.strip().lower() == "room" else "step"
            found, k = base, 2
            while found in used or found in had or found in {s.get("id") for s in value if isinstance(s, dict)}:
                found, k = f"{base}_{k}", k + 1
        used.add(found)
        out.append({"id": found, **{k: v for k, v in step.items() if k != "id"}})
    return out


# --- the operations -----------------------------------------------------------------------------------------------
def _write(doc: Doc, qid: str, key: str | None, entry: Doc, position: int | None) -> Doc:
    """``doc`` with ``entry`` as the quest ``qid``: where it stands (list: at ``position``; object: under ``key``), or last."""
    out = copy.deepcopy(doc)
    found = out.get(SPEC.key)
    if isinstance(found, dict):
        found[key if key is not None else qid] = entry
    else:
        quests = out.setdefault(SPEC.key, [])
        if position is None:
            quests.append(entry)
        else:
            quests[position] = entry
    return out


def _position(doc: Doc, entry: Doc) -> int | None:
    found = doc.get(SPEC.key)
    return next((n for n, e in enumerate(found) if e is entry), None) if isinstance(found, list) else None


def _reward(entry: Doc, gold: Any, xp: Any, flags: Any) -> None:
    reward = dict(entry["reward"]) if isinstance(entry.get("reward"), dict) else {}
    touched = False
    for field, value in (("gold", gold), ("xp", xp)):
        if value is _UNSET:
            continue
        touched = True
        number = 0 if value is None else _amount(value, "Gold" if field == "gold" else "Experience")
        if number:
            reward[field] = number
        else:
            reward.pop(field, None)
    if flags is not _UNSET:
        touched = True
        names = _flags(flags)
        if names:
            reward["set_flags"] = {name: True for name in names}
        else:
            reward.pop("set_flags", None)
    if touched:
        if reward:
            entry["reward"] = reward
        else:
            entry.pop("reward", None)


def _apply(qid: str, entry: Doc, title: Any, description: Any, start: Any, steps: Any, gold: Any, xp: Any, flags: Any,
           fields: Any) -> None:
    if fields is not _UNSET:
        entry.update(_deep_merge(entry, fields))
    if title is not _UNSET:
        entry["title"] = _title(title)
    if description is not _UNSET:
        text = _text(description or "", "The description", lines=True)
        if text:
            entry["description"] = text
        else:
            entry.pop("description", None)
    if steps is not _UNSET:
        entry["stages"] = _steps(steps, entry["stages"] if isinstance(entry.get("stages"), list) else [])
    if start is not _UNSET:
        entry["auto_start"] = _start(start)
    _reward(entry, gold, xp, flags)
    entry["id"] = qid  # (never changed)


def add_quest_to(doc: Doc, title: Any = _UNSET, description: Any = _UNSET, start: Any = _UNSET, steps: Any = _UNSET,
                 gold: Any = _UNSET, xp: Any = _UNSET, flags: Any = _UNSET, quest_id: Any = None, fields: Any = _UNSET,
                 packs: Mapping[str, str] | None = None) -> tuple[Doc, str]:
    """``doc`` with a new quest last, and its id (made from the title, one no quest has, unless ``quest_id`` says one).
    Made from settings (``title`` and ``steps`` are needed, and it starts ``with an answer`` unless said), or from
    ``fields``, a quest in the file's own form, which is what the old AI tools give; both may be given."""
    fields = _fields(fields)
    if fields is _UNSET and (title is _UNSET or steps is _UNSET):
        raise OpError("A quest needs a title and at least one step.")
    taken = [r[0] for r in quests_of(doc)] + list(packs or ())
    if quest_id is not None:
        qid = str(quest_id).strip()
        if fields is _UNSET and not _ID.fullmatch(qid):  # (the old tools' own ids are theirs to choose)
            raise OpError(f"A quest's id can use letters, digits, _ and - only, not {quest_id!r}.")
        if qid in taken:
            raise OpError(f"There is already a quest with the id '{qid}'" + (f" (from the pack '{packs[qid]}')" if packs and qid in packs else "")
                          + "; give this one another title or id.")
    else:  # (made from the title: given, or the one the quest's own fields have)
        named = title if title is not _UNSET else fields.get("title") if isinstance(fields, dict) else None
        qid = _unique_id(_title(named), taken)
    if start is _UNSET and fields is _UNSET:
        start = "answer"
    entry: Doc = {"id": qid}
    _apply(qid, entry, title, description, start, steps, gold, xp, flags, fields)
    _refuse_new_problems(qid, None, entry, everything=fields is _UNSET)
    if isinstance(doc.get(SPEC.key), dict):  # (in an object holding the quests by id, the key is the id: as the old tools wrote it)
        entry = {k: v for k, v in entry.items() if k != "id"}
    return _write(doc, qid, qid, entry, None), qid


def _fields(value: Any) -> Any:
    if value is _UNSET or value is None:
        return _UNSET
    if not isinstance(value, dict):
        raise OpError(f"fields must be an object holding the quest as the file has it, not {value!r}.")
    return value


def set_quest_in(doc: Doc, ref: Any, *, title: Any = _UNSET, description: Any = _UNSET, start: Any = _UNSET,
                 steps: Any = _UNSET, gold: Any = _UNSET, xp: Any = _UNSET, flags: Any = _UNSET, fields: Any = _UNSET,
                 packs: Mapping[str, str] | None = None) -> Doc:
    """``doc`` with the settings given changed on the quest ``ref`` names, and nothing else (``doc`` comes back equal when
    nothing differs), the rest of the quest as it was. Never its id."""
    qid, key, entry = find_quest(doc, ref, packs)
    _check_entry(qid, entry)
    new = copy.deepcopy(entry)
    own_id = "id" in entry  # (an object holding the quests by id may leave the id to the key: it stays so)
    raw = _fields(fields)
    _apply(qid, new, title, description, start, steps, gold, xp, flags, raw)
    if not own_id:
        new.pop("id", None)
    if new == entry:
        return doc
    _refuse_new_problems(qid, entry, new, everything=raw is _UNSET)
    return _write(doc, qid, key, new, _position(doc, entry))


def remove_quest_from(doc: Doc, ref: Any, uses: list[Doc], packs: Mapping[str, str] | None = None) -> Doc:
    """``doc`` without the quest ``ref`` names; refused, with the list of places, while something still names it."""
    qid, key, entry = find_quest(doc, ref, packs)
    where = list(dict.fromkeys(u["place"] for u in uses if u["quest"] == qid))
    if where:
        raise OpError(f"'{entry.get('title') or qid}' is still used in: {'; '.join(where)}. It wasn't removed: take it out "
                      "of those first, or change what they use.")
    out = copy.deepcopy(doc)
    found = out[SPEC.key]
    if isinstance(found, dict):
        del found[key]
    else:
        at = _position(doc, entry)
        out[SPEC.key] = [e for n, e in enumerate(found) if n != at]
    return out


# --- answers ------------------------------------------------------------------------------------------------------
def answers_of(entity: Doc) -> Iterator[Doc]:
    """Every answer (choice) of every conversation an object has, wherever its Dialogue is written."""
    for behaviour, settings in _settings(entity):
        graph = settings.get("dialogue") if behaviour == "Dialogue" else None
        nodes = graph.get("nodes") if isinstance(graph, dict) else None
        for node in nodes.values() if isinstance(nodes, dict) else ():
            for choice in node.get("choices") or [] if isinstance(node, dict) and isinstance(node.get("choices"), list) else ():
                if isinstance(choice, dict):
                    yield choice


def _flag_for(qid: str, last: bool, start: bool) -> str | None:
    base = re.sub(r"[^A-Za-z0-9_]", "_", qid)
    return f"{base}_started" if start else f"{base}_done" if last else None


def _trigger_of(stage: Doc, keys: tuple[str, ...]) -> tuple[str, Any]:
    """``(the key the game reads the trigger from, the trigger)``: the first that has something, else the first key, None."""
    for key in keys:
        if stage.get(key):
            return key, stage[key]
    return keys[0], None


def _is_link(trigger: Any, choice_id: str | None = None) -> bool:
    """Whether ``trigger`` is one an answer makes: a choice made (``dialogue_choice``), of the answer ``choice_id`` if said."""
    spec = normalize_event_trigger(trigger)
    if spec is None or spec["type"] != "dialogue_choice":
        return False
    return choice_id is None or (spec.get("payload") or {}).get("choice_id") == choice_id


def _list(value: Any) -> list[Any]:
    """``value`` if it is a list, else an empty one (a hand-written file may hold anything)."""
    return value if isinstance(value, list) else []


def links_of(doc: Doc, choice_id: str | None) -> list[tuple[str, str, bool]]:
    """``(quest id, step id, whether it is the start)`` of every place a quest listens for the answer ``choice_id``."""
    found: list[tuple[str, str, bool]] = []
    for qid, _key, entry in quests_of(doc) if choice_id else ():
        for stage in _list(entry.get("stages")):
            if isinstance(stage, dict):
                sid = str(stage.get("id") or "")
                if _is_link(_trigger_of(stage, _START_KEYS)[1], choice_id):
                    found.append((qid, sid, True))
                if _is_link(_trigger_of(stage, _DONE_KEYS)[1], choice_id):
                    found.append((qid, sid, False))
    return found


def link_quest_in(doc: Doc, ref: Any, step: Any, choice_id: str, packs: Mapping[str, str] | None = None) -> tuple[Doc, str | None]:
    """``doc`` with the quest ``ref`` listening for the answer ``choice_id``: ``step`` ``"start"`` (the first step starts on
    it) or the id or title of a step (it is finished by it); and the flag the answer then sets (None: none). A step
    that something else starts or finishes (a trigger that isn't an answer) is refused, and named."""
    qid, key, entry = find_quest(doc, ref, packs)
    _check_entry(qid, entry)
    stages = entry.get("stages")
    if not isinstance(stages, list) or not stages:
        raise OpError(f"The quest '{entry.get('title') or qid}' has no steps to link an answer to.")
    text = str(step if step is not None else "start").strip()
    starts = text.lower() == "start"
    pool = [s for s in stages if isinstance(s, dict)]
    by_id = [s for s in pool if s.get("id") == text]
    by_title = [s for s in pool if str(s.get("title") or "").strip() == text]
    named = by_id or by_title
    target: Doc | None = pool[0] if starts else (named[0] if named else None)
    if target is None:
        names = ", ".join(f"'{s.get('id')}'" for s in pool)
        raise OpError(f"The quest '{entry.get('title') or qid}' has no step '{text}'. Its steps: {names}; or \"start\" "
                      "for the answer that starts it.")
    new = copy.deepcopy(entry)
    stage = next(s for s in new["stages"] if isinstance(s, dict) and s.get("id") == target.get("id") and s.get("title") == target.get("title"))
    keys = _START_KEYS if starts else _DONE_KEYS
    used, trigger = _trigger_of(stage, keys)
    if trigger and not _is_link(trigger):
        kind = (normalize_event_trigger(trigger) or {}).get("type") or "something"
        raise OpError(f"The step '{target.get('title') or target.get('id')}' of '{entry.get('title') or qid}' is "
                      f"{'started' if starts else 'finished'} by something else ({kind}), which Mesh doesn't replace. "
                      "Change that in " + SPEC.rel + ", or link the answer to another step.")
    stage[used] = {"type": "dialogue_choice", "payload": {"choice_id": choice_id}}
    if starts and new.get("auto_start") is True:
        new["auto_start"] = False  # (an answer starts it now, not the start of the game)
    last = stage is new["stages"][-1]
    out = doc if new == entry else _write(doc, qid, key, new, _position(doc, entry))
    return out, _flag_for(qid, last, starts)


def unlink_in(doc: Doc, choice_id: str | None) -> tuple[Doc, list[str]]:
    """``doc`` with no quest listening for the answer ``choice_id`` (the triggers it made are taken away; any other stays),
    and the flags that answer set for them."""
    out = copy.deepcopy(doc)
    flags: list[str] = []
    for qid, key, entry in quests_of(out) if choice_id else ():
        stages = _list(entry.get("stages"))
        for stage in stages:
            if not isinstance(stage, dict):
                continue
            last = stage is stages[-1]
            for keys, starts in ((_START_KEYS, True), (_DONE_KEYS, False)):
                used, trigger = _trigger_of(stage, keys)
                if _is_link(trigger, choice_id):
                    del stage[used]
                    if (name := _flag_for(qid, last, starts)) is not None:
                        flags.append(name)
    return out, flags


# --- where quests are named, and what looks wrong ---------------------------------------------------------------
def quest_uses(rooms: Mapping[str, Doc], labels: Mapping[str, str], templates: Iterable[tuple[str, Doc]] = (),
               player: Doc | None = None) -> list[Doc]:
    """Every behaviour that names a quest, as ``{"quest", "place"}``: in the rooms, in the ``templates`` (``(name, entity)``)
    and in the shared ``player``, read wherever settings are written (``QUEST_SETTINGS``)."""
    found: list[Doc] = []

    def scan(entity: Any, label: str, who: str) -> None:
        for behaviour, settings in _settings(entity) if isinstance(entity, dict) else ():
            name = QUEST_SETTINGS.get(behaviour)
            value = settings.get(name) if name else None
            if isinstance(value, str) and value.strip():
                found.append({"quest": value.strip(), "place": f"{label}: {who} ({behaviour})"})

    for key, room in rooms.items():
        for entity in room.get("entities") or []:
            if isinstance(entity, dict):
                scan(entity, labels.get(key) or key, str(entity.get("name") or entity.get("id") or "an object"))
    for name, entity in templates:
        scan(entity, "Templates", name)
    if player is not None:
        scan(player, "The player", str(player.get("name") or "Player"))
    return found


def _triggers(stage: Doc) -> Iterator[tuple[str, Doc]]:
    for keys, what in ((_START_KEYS, "starts"), (_DONE_KEYS, "is finished by")):
        for key in keys:
            spec = normalize_event_trigger(stage.get(key))
            if spec is not None:
                yield what, spec
    for event in _list(stage.get("emit_events_on_complete")):
        spec = normalize_event_trigger(event)
        if spec is not None:
            yield "sends", spec


def quest_item_uses(docs: Iterable[tuple[str, Doc]]) -> list[Doc]:
    """Every place a quest step or event filter names an item, as ``{"item", "place", "who", "kind", "count"}`` (the shape
    ``item_uses`` has): the item an event filter holds (``item_id`` or ``item`` in what the event carries, or the value of a
    ``payload_field`` of those), in a trigger of a step, or in an event it sends. ``docs``: ``(where the quests are
    from, a quests document)``; the project's own is ``("", doc)``."""
    found: list[Doc] = []
    for source, doc in docs:
        for qid, _key, entry in quests_of(doc):
            title = str(entry.get("title") or qid)
            for stage in _list(entry.get("stages")):
                if not isinstance(stage, dict):
                    continue
                step = str(stage.get("title") or stage.get("id") or "a step")
                for what, spec in _triggers(stage):
                    payload: Doc = spec.get("payload") or {}
                    payload = payload if isinstance(payload, dict) else {}
                    named = [payload.get(k) for k in _ITEM_KEYS]
                    if spec.get("payload_field") in _ITEM_KEYS and "payload_value" in spec:
                        named.append(spec["payload_value"])
                    for item in named:
                        if isinstance(item, str) and item.strip():
                            place = f"{source + ' ' if source else ''}Quest '{title}', step '{step}'"
                            found.append({"item": item.strip(), "place": place, "who": place, "kind": what, "count": 1})
    return found


def quest_warnings(doc: Doc, uses: list[Doc]) -> list[str]:
    """What looks wrong about the quests of ``doc``, in plain words: one nothing starts (``uses``: ``quest_uses``, the
    objects that name a quest). Never a refusal."""
    named = {u["quest"] for u in uses}
    out: list[str] = []
    for qid, _key, entry in quests_of(doc):
        title = entry.get("title") or qid
        first = normalize_stages(entry.get("stages"))[:1]
        if first and start_of(entry) == "answer" and not first[0]["start_event"] and qid not in named:
            out.append(f"Nothing starts the quest '{title}': link an answer to it, or let it start as the game starts.")
    return list(dict.fromkeys(out))
