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
that id (not for the person's name or the answer's words): the first step starts on it, or a step is finished by it. The
answer sets no flag: the quest does (``start_flags`` as it starts, ``reward.set_flags`` as it ends); the first link gives a
quest that has none of its own ``<quest>_started`` and ``<quest>_done``, true whoever starts it, and unlinking leaves them.
A link is exactly the trigger Mesh writes (``{"type": "dialogue_choice", "payload": {"choice_id": ...}}``): any other trigger
of a step (an answer of one person, a zone, a counter) is named and left as it is.

Also here: where quests are named by behaviours (``QUEST_SETTINGS``), where quest steps and event filters name an item
(``quest_item_uses``, counted with the places items are used), and the words about what looks wrong (``quest_warnings``).
The quests packs bring are listed, and refused for any change. An odd value written by hand is never taken for what
it isn't: a quest whose fields the game wouldn't read is kept exactly as it is and its edit refused, in words.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any, Iterable, Iterator, Mapping

from engine import project_data
from engine.project_ops_base import _UNSET, Doc, OpError, both_names, slug
from engine.project_ops_data import _settings, _text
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


def find_quest(doc: Doc, ref: Any, packs: Mapping[str, str] | None = None, *, by_key: bool = False) -> tuple[str, str | None, Doc]:
    """The project's quest ``ref`` names: its id, or its title when exactly one has it (``by_key``, the old AI tools: the id,
    then the name an object holding quests by id gives it, never a title). A blank ``ref`` is refused. One a pack brings is
    the pack's: refused, and said so."""
    text = str(ref or "").strip()
    if not text:
        raise OpError("A quest is named by its id: none was given.")
    rows = quests_of(doc)
    hit = [r for r in rows if r[0] == text] or [r for r in rows if (r[1] == text if by_key else str(r[2].get("title") or "").strip() == text)]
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
    started: Doc = entry.get("start_flags") or {}
    started = started if isinstance(started, dict) else {}
    stages = entry.get("stages")
    return {"id": qid, "title": entry.get("title") or qid, "description": entry.get("description") or "",
            "start": start_of(entry), "steps": copy.deepcopy([s for s in (stages if isinstance(stages, list) else [])
                                                                if isinstance(s, dict)]),
            "gold": reward.get("gold"), "xp": reward.get("xp"), "flags": [n for n, v in flags.items() if v is True],
            "start_flags": [n for n, v in started.items() if v is True],
            "pack": pack, "readonly": pack is not None}


# --- checks -------------------------------------------------------------------------------------------------------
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


def _check_entry(qid: str, entry: Doc, *, stages: bool = True, reward: bool = True) -> None:
    """Refuse to edit what the game wouldn't read in a quest (the ``stages`` if ``stages``, the ``reward`` if ``reward``):
    it is kept exactly as it is. What an edit doesn't touch is not looked at (a title is changed in a quest with an odd
    reward)."""
    for field, kind, words in (("stages", list, "a list"), ("reward", dict, "an object")):
        if (stages if field == "stages" else reward) and field in entry and not isinstance(entry[field], kind):
            raise OpError(f"The quest '{entry.get('title') or qid}' has a '{field}' that isn't {words} (it is "
                          f"{entry[field]!r}), so it can't be changed here without losing what is there. Fix it in "
                          f"{SPEC.rel}, then try again.")
    held = entry.get("reward")
    if reward and isinstance(held, dict) and "set_flags" in held and not isinstance(held["set_flags"], dict):
        raise OpError(f"The quest '{entry.get('title') or qid}' has a reward 'set_flags' that isn't an object (it is "
                      f"{held['set_flags']!r}), so it can't be changed here without losing what is there. Fix it in "
                      f"{SPEC.rel}, then try again.")
    if stages and isinstance(entry.get("stages"), list) and any(not isinstance(s, dict) for s in entry["stages"]):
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


def deep_merge(dest: Doc, src: Doc) -> Doc:
    """``dest`` with ``src`` merged in: objects into objects, anything else replaced (copies; the editor's merge too)."""
    merged = dict(dest)
    for key, value in src.items():
        merged[key] = deep_merge(merged[key], value) if isinstance(value, dict) and isinstance(merged.get(key), dict) \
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
    bare = [s for s in old if isinstance(s, dict) and not isinstance(s.get("id"), str)]  # (no id: the game gives it its own, by place)
    given_ids = {s["id"] for s in value if isinstance(s, dict) and isinstance(s.get("id"), str)}
    out: list[Doc] = []
    used: set[str] = set()
    kept: list[Doc] = []
    for n, raw in enumerate(value, 1):
        given = {"title": raw} if isinstance(raw, str) else raw
        if not isinstance(given, dict):
            raise OpError(f"Step {n} must be a title or an object, not {raw!r}.")
        given = dict(given)
        sid = given.pop("id", None)
        held = next((s for s in old if isinstance(s, dict) and "id" in s and not isinstance(s["id"], str) and s["id"] == sid), None)
        if sid is not None and (not isinstance(sid, str) or not sid.strip()) and held is None:
            raise OpError(f"Step {n}'s id must be text, not {sid!r}.")
        step = copy.deepcopy(had.get(sid.strip(), {})) if isinstance(sid, str) else copy.deepcopy(held) if held else {}
        kept_bare = False
        if sid is None:  # (a step given back with no id, as it was listed, is that step: its progress in saves is by its id)
            same = next((s for s in bare if s.get("title") == given.get("title") and all(s is not o for o in kept)), None)
            if same is not None:
                step, kept_bare = copy.deepcopy(same), True
                kept.append(same)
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
        if held is not None:  # (an id that is no text, given back as it was listed: the step is kept as it is)
            out.append(step)
            continue
        if sid is not None:
            found = sid.strip()
            if found in used:
                raise OpError(f"Two steps have the id '{found}': each step needs an id of its own (leave it out to have one made).")
        elif kept_bare:
            out.append({k: v for k, v in step.items() if k != "id"})
            continue
        else:
            base = slug(title) if slug(title) != "room" or title.strip().lower() == "room" else "step"
            found = free_id(base, used | set(had) | given_ids | {"start"})  # ("start" names the quest's start: ``link_answer``)
        used.add(found)
        out.append({"id": found, **{k: v for k, v in step.items() if k != "id"}})
    return out


# --- the operations -----------------------------------------------------------------------------------------------
def _write(doc: Doc, qid: str, key: str | None, entry: Doc, position: int | None, *, new: bool = False) -> Doc:
    """``doc`` with ``entry`` as the quest ``qid``: where it stands (list: at ``position``; object: under ``key``), or last.
    ``new``: it is added, so what an object holds under that name (a quest, a null, anything) is never written over."""
    out = copy.deepcopy(doc)
    found = out.get(SPEC.key)
    if isinstance(found, dict):
        name = key if key is not None else qid
        if new and name in found:
            raise OpError(f"{SPEC.rel} already has an entry named '{name}': give the new quest another title or id.")
        found[name] = entry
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
        kept = {k: v for k, v in (reward.get("set_flags") or {}).items() if v is not True and k not in names} \
            if isinstance(reward.get("set_flags"), dict) else {}  # (a flag set to false isn't in the list given back: it stays)
        both = {**{name: True for name in names}, **kept}
        if both:
            reward["set_flags"] = both
        else:
            reward.pop("set_flags", None)
    if touched:
        if reward:
            entry["reward"] = reward
        else:
            entry.pop("reward", None)


def _start_flags(entry: Doc, value: Any) -> None:
    """The flags the quest sets as it starts (``start_flags``): ``value`` is the list of names, as ``flags`` is for the end."""
    names = _flags(value)
    held = entry.get("start_flags")
    kept = {k: v for k, v in held.items() if v is not True and k not in names} if isinstance(held, dict) else {}
    both = {**{name: True for name in names}, **kept}
    if both:
        entry["start_flags"] = both
    else:
        entry.pop("start_flags", None)


def _apply(qid: str, entry: Doc, title: Any, description: Any, start: Any, steps: Any, gold: Any, xp: Any, flags: Any,
           fields: Any, start_flags: Any = _UNSET) -> None:
    if fields is not _UNSET:
        entry.update(deep_merge(entry, fields))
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
    if start is not _UNSET and _start(start) != (start_of(entry) == "game"):  # (what it has already is not written again)
        entry["auto_start"] = _start(start)
    if start_flags is not _UNSET:
        _start_flags(entry, start_flags)
    _reward(entry, gold, xp, flags)
    entry["id"] = qid  # (never changed)


def add_quest_to(doc: Doc, title: Any = _UNSET, description: Any = _UNSET, start: Any = _UNSET, steps: Any = _UNSET,
                 gold: Any = _UNSET, xp: Any = _UNSET, flags: Any = _UNSET, quest_id: Any = None, fields: Any = _UNSET,
                 packs: Mapping[str, str] | None = None, start_flags: Any = _UNSET) -> tuple[Doc, str]:
    """``doc`` with a new quest last, and its id (made from the title, one no quest has, unless ``quest_id`` says one).
    Made from settings (``title`` and ``steps`` are needed, and it starts ``with an answer`` unless said), or from
    ``fields``, a quest in the file's own form, which is what the old AI tools give; both may be given."""
    fields = _fields(fields)
    if fields is _UNSET and (title is _UNSET or steps is _UNSET):
        raise OpError("A quest needs a title and at least one step.")
    taken = [r[0] for r in quests_of(doc)] + sorted(project_data.keys_of(doc, SPEC)) + list(packs or ())  # (every name an object has)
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
    _apply(qid, entry, title, description, start, steps, gold, xp, flags, fields, start_flags)
    _refuse_new_problems(qid, None, entry, everything=fields is _UNSET)
    if isinstance(doc.get(SPEC.key), dict):  # (in an object holding the quests by id, the key is the id: as the old tools wrote it)
        entry = {k: v for k, v in entry.items() if k != "id"}
    return _write(doc, qid, qid, entry, None, new=True), qid


def _fields(value: Any) -> Any:
    if value is _UNSET or value is None:
        return _UNSET
    if not isinstance(value, dict):
        raise OpError(f"fields must be an object holding the quest as the file has it, not {value!r}.")
    return value


def set_quest_in(doc: Doc, ref: Any, *, title: Any = _UNSET, description: Any = _UNSET, start: Any = _UNSET,
                 steps: Any = _UNSET, gold: Any = _UNSET, xp: Any = _UNSET, flags: Any = _UNSET, fields: Any = _UNSET,
                 packs: Mapping[str, str] | None = None, start_flags: Any = _UNSET) -> Doc:
    """``doc`` with the settings given changed on the quest ``ref`` names, and nothing else (``doc`` comes back equal when
    nothing differs), the rest of the quest as it was. Never its id."""
    qid, key, entry = find_quest(doc, ref, packs)
    raw = _fields(fields)
    _check_entry(qid, entry, stages=steps is not _UNSET or raw is not _UNSET or start is not _UNSET,
                 reward=any(v is not _UNSET for v in (gold, xp, flags)) or raw is not _UNSET)
    new = copy.deepcopy(entry)
    own_id = "id" in entry  # (an object holding the quests by id may leave the id to the key: it stays so)
    _apply(qid, new, title, description, start, steps, gold, xp, flags, raw, start_flags)
    if not own_id:
        new.pop("id", None)
    if new == entry:
        return doc
    _refuse_new_problems(qid, entry, new, everything=raw is _UNSET)
    return _write(doc, qid, key, new, _position(doc, entry))


def steps_gone(before: Doc, after: Doc, ref: Any, packs: Mapping[str, str] | None = None) -> list[str]:
    """The titles of the steps the quest ``ref`` had in ``before`` and no longer has in ``after`` (by id, else by title)."""
    qid, _key, old = find_quest(before, ref, packs)
    new = next((e for i, _k, e in quests_of(after) if i == qid), {})

    def names(entry: Doc) -> list[tuple[Any, str]]:
        return [(s.get("id"), str(s.get("title") or s.get("id") or "a step")) for s in _list(entry.get("stages"))
                if isinstance(s, dict)]

    kept = [i or t for i, t in names(new)]  # (a list: an id may be anything in a hand-written file)
    return [t for i, t in names(old) if (i or t) not in kept]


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
def behaviour_flags(entity: Doc) -> set[str]:
    """The flag names an object's own event behaviour (``SetGameStateOnEvent``) sets or clears."""
    found: set[str] = set()
    for behaviour, settings in _settings(entity):
        if behaviour == "SetGameStateOnEvent":
            held, clears = settings.get("set_flags"), settings.get("clear_flags")
            found |= {str(k) for k in held} if isinstance(held, dict) else set()
            found |= {str(k) for k in clears} if isinstance(clears, list) else set()
    return found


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
    """Whether ``trigger`` is exactly the one Mesh writes for an answer (``{"type": "dialogue_choice", "payload":
    {"choice_id": X}}``, nothing else), for the answer ``choice_id`` if said. A trigger that asks for more (a person, the
    words) or in another way is somebody's own."""
    if not isinstance(trigger, dict) or set(trigger) != {"type", "payload"} or trigger["type"] != "dialogue_choice":
        return False
    payload = trigger["payload"]
    if not isinstance(payload, dict) or set(payload) != {"choice_id"} or not isinstance(payload["choice_id"], str):
        return False
    return choice_id is None or payload["choice_id"] == choice_id


def is_link(trigger: Any) -> bool:
    """Whether ``trigger`` is one ``link_answer`` made: then ``trigger["payload"]["choice_id"]`` is the answer's id."""
    return _is_link(trigger)


def trigger_of(stage: Doc, *, starts: bool) -> tuple[str, Any]:
    """``(the field the game reads it from, the trigger)`` that starts a step, or finishes it; None: none."""
    return _trigger_of(stage, _START_KEYS if starts else _DONE_KEYS)


def done_of(stage: Doc) -> tuple[str, Any]:
    """What finishes a step, as a form shows it: ``("answer", its id)``, ``("defeated", a name)``, ``("flags", [names])``,
    ``("none", None)``, or ``("other", None)``: something else, or more than one thing (made in the file)."""
    trigger = _trigger_of(stage, _DONE_KEYS)[1]
    asks = [stage[key] for key in ("requirements", "reqs", "conditions") if stage.get(key)]
    if trigger and not asks:
        if _is_link(trigger):
            return "answer", trigger["payload"]["choice_id"]
        payload = trigger.get("payload") if isinstance(trigger, dict) and set(trigger) == {"type", "payload"} else None
        if isinstance(payload, dict) and trigger["type"] == "died" and set(payload) == {"name"} and isinstance(payload["name"], str):
            return "defeated", payload["name"]
        return "other", None
    if not trigger and len(asks) == 1 and asks[0] is stage.get("requirements") and isinstance(asks[0], dict) and set(asks[0]) == {"flags"}:
        flags = asks[0]["flags"]
        if isinstance(flags, dict) and flags and all(v is True for v in flags.values()):
            return "flags", [str(name) for name in flags]
    return ("other", None) if trigger or asks else ("none", None)


def linked_answers(entry: Doc) -> list[tuple[str, bool, str]]:
    """``(step id or title, whether it is the start, the answer's id)`` of every answer linked to a quest, step by step."""
    found = []
    for stage in _list(entry.get("stages")):
        for starts in (True, False) if isinstance(stage, dict) else ():
            trigger = trigger_of(stage, starts=starts)[1]
            if _is_link(trigger):
                found.append((str(stage.get("id") or stage.get("title") or ""), starts, str(trigger["payload"]["choice_id"])))
    return found


def _step_named(qid: str, entry: Doc, step: Any) -> tuple[int, bool]:
    """``(its place in the file's steps, whether it is the start)`` of the step ``step`` names: ``"start"`` (the first one's
    start), or a step's id or title."""
    title, stages = entry.get("title") or qid, entry.get("stages")
    if not isinstance(stages, list) or not stages:
        raise OpError(f"The quest '{title}' has no steps.")
    text = str(step if step is not None else "start").strip()
    if text.lower() == "start":
        own = next((s for s in stages if isinstance(s.get("id"), str) and s["id"].strip().lower() == "start"), None)
        if own is not None:
            raise OpError(f"The step '{own.get('title') or 'start'}' of '{title}' has the id '{own['id']}', which means the quest's own "
                          f"start here, so it can't be told which is meant: give that step another id in {SPEC.rel}.")
        return 0, True
    named = [n for n, s in enumerate(stages) if s.get("id") == text] or [
        n for n, s in enumerate(stages) if str(s.get("title") or "").strip() == text]
    if len(named) > 1:
        raise OpError(f"{len(named)} steps of '{title}' are called '{text}': give them different titles first.")
    if not named:
        names = ", ".join(f"'{s.get('title') or s.get('id')}' ('{s.get('id')}')" for s in stages)
        raise OpError(f"The quest '{title}' has no step '{text}'. Its steps: {names}; or \"start\" for the answer that starts it.")
    return named[0], False


def set_step_done_in(doc: Doc, ref: Any, step: Any, defeated: Any = None, flags: Any = None,
                     packs: Mapping[str, str] | None = None) -> Doc:
    """``doc`` with a step finished by somebody ``defeated`` (a name) or by ``flags`` being set, or, with neither, by nothing
    (``step`` ``"start"``: no answer starts the quest any more). See ``Project.set_step_done``."""
    qid, key, entry = find_quest(doc, ref, packs)
    _check_entry(qid, entry, reward=False)
    at, starts = _step_named(qid, entry, step)
    who, names = _text(defeated, "The name").strip() if defeated is not None else "", _flags(flags)
    if who and names or starts and (who or names):
        raise OpError("A quest starts with an answer or as the game starts." if starts else
                      "A step is finished by one thing: somebody defeated, or flags that are set.")
    new = copy.deepcopy(entry)
    stage = new["stages"][at]
    field, trigger = trigger_of(stage, starts=starts)
    kind = done_of(stage)[0] if not starts else "answer" if _is_link(trigger) else "other" if trigger else "none"
    if kind in ("answer", "defeated", "flags"):
        stage.pop("requirements" if kind == "flags" else field, None)
    elif kind == "other":
        raise OpError(f"The step '{stage.get('title') or stage.get('id')}' of '{entry.get('title') or qid}' is "
                      f"{'started' if starts else 'finished'} in a way made in the file{_asks(trigger)}, which Mesh doesn't replace. "
                      f"Change that in {SPEC.rel}.")
    if who:
        stage[_DONE_KEYS[0]] = {"type": "died", "payload": {"name": who}}
    elif names:
        stage["requirements"] = {"flags": {name: True for name in names}}
    if start_of(entry) == "answer" and start_of(new) == "game":  # (nothing said and no trigger: the game would start it)
        new["auto_start"] = False
    return doc if new == entry else _write(doc, qid, key, new, _position(doc, entry))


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


def _flag_names(doc: Doc, skip: str | None = None) -> set[str]:
    """Every flag the quests of ``doc`` (but ``skip``) set, ask for or block."""
    found: set[str] = set()
    for qid, _key, entry in quests_of(doc):
        if qid == skip:
            continue
        reward = entry.get("reward")
        for held in (entry.get("start_flags"), reward.get("set_flags") if isinstance(reward, dict) else None):
            found |= {str(k) for k in held} if isinstance(held, dict) else set()
        for field in ("requires_flags", "blocks_flags"):
            found |= {str(f) for f in _list(entry.get(field))}
    return found


def link_quest_in(doc: Doc, ref: Any, step: Any, choice_id: str, packs: Mapping[str, str] | None = None,
                  used_flags: Iterable[str] = ()) -> tuple[Doc, list[str]]:
    """``doc`` with the quest ``ref`` listening for the answer ``choice_id``: ``step`` ``"start"`` (the first step starts on
    it) or the id or title of a step (it is finished by it); and what that says (the flag names the quest was given, if
    not the usual ones). A step that something else starts or finishes (a trigger that isn't exactly the one Mesh writes) is
    refused, and named, never replaced. A quest that sets no flag as it starts or ends is given ``<quest>_started`` and
    ``<quest>_done`` (a name in ``used_flags``, or another quest's, gets a free one): the quest owns them, true whoever
    starts it."""
    qid, key, entry = find_quest(doc, ref, packs)
    _check_entry(qid, entry)
    at, starts = _step_named(qid, entry, step)
    target = entry["stages"][at]
    if not starts and not isinstance(target.get("id"), str):
        raise OpError(f"The step '{target.get('title')}' of '{entry.get('title') or qid}' has no id of its own, and the "
                      f"game keeps a player's progress by it: give it one in {SPEC.rel}, then link the answer.")
    new = copy.deepcopy(entry)
    stage = new["stages"][at]
    keys = _START_KEYS if starts else _DONE_KEYS
    used, trigger = _trigger_of(stage, keys)
    if trigger and not _is_link(trigger):
        kind = (normalize_event_trigger(trigger) or {}).get("type") or "something"
        raise OpError(f"The step '{target.get('title') or target.get('id')}' of '{entry.get('title') or qid}' is "
                      f"{'started' if starts else 'finished'} by something else ({kind}{_asks(trigger)}), which Mesh "
                      "doesn't replace. Change that in " + SPEC.rel + ", or link the answer to another step.")
    stage[used] = {"type": "dialogue_choice", "payload": {"choice_id": choice_id}}
    if starts and new.get("auto_start") is True:
        new["auto_start"] = False  # (an answer starts it now, not the start of the game)
    notes: list[str] = []
    if starts and start_of(entry) == "game" and start_of(new) != "game":
        notes.append(f"'{entry.get('title') or qid}' no longer starts as the game starts: this answer starts it.")
    taken = set(used_flags) | _flag_names(doc, qid)
    base = re.sub(r"[^A-Za-z0-9_]", "_", qid)
    reward = new.get("reward")
    if not new.get("start_flags"):
        name = free_id(f"{base}_started", taken)
        new["start_flags"] = {name: True}
        taken.add(name)
        if name != f"{base}_started":
            notes.append(f"The flag '{base}_started' is used elsewhere in the project, so the quest sets '{name}' as it starts.")
    if not (isinstance(reward, dict) and reward.get("set_flags")):
        name = free_id(f"{base}_done", taken)
        new["reward"] = {**(reward if isinstance(reward, dict) else {}), "set_flags": {name: True}}
        if name != f"{base}_done":
            notes.append(f"The flag '{base}_done' is used elsewhere in the project, so the quest sets '{name}' as it ends.")
    return (doc if new == entry else _write(doc, qid, key, new, _position(doc, entry))), notes


def _asks(trigger: Any) -> str:
    """What else a trigger asks for, in words (a person, the words of an answer): ``", asking for entity 'Miller'"``."""
    spec = normalize_event_trigger(trigger) or {}
    asked = {k: v for k, v in (spec.get("payload") or {}).items() if k != "choice_id"}
    if spec.get("payload_field"):
        asked[spec["payload_field"]] = spec.get("payload_value")
    return ", asking for " + ", ".join(f"{k} '{v}'" for k, v in asked.items()) if asked else ""


def unlink_in(doc: Doc, choice_id: str | None) -> Doc:
    """``doc`` with no quest listening for the answer ``choice_id`` by the trigger Mesh writes (any other trigger of a step
    stays, and so do the flags of the quest: they are about the quest, true whoever starts it)."""
    out = copy.deepcopy(doc)
    for _qid, _key, entry in quests_of(out) if choice_id else ():
        by_answer = start_of(entry) == "answer"
        for stage in _list(entry.get("stages")):
            if not isinstance(stage, dict):
                continue
            for keys in (_START_KEYS, _DONE_KEYS):
                used, trigger = _trigger_of(stage, keys)
                if _is_link(trigger, choice_id):
                    del stage[used]
        if by_answer and start_of(entry) == "game":  # (no trigger and nothing said means "as the game starts" to the game)
            entry["auto_start"] = False
    return out


# --- where quests (and items) are named by events ---------------------------------------------------------------
_QUEST_KEYS = ("quest_id", "quest")  # what an event filter names a quest by (``quest_completed`` carries ``quest_id``)
_FILTERS = ("event_filter", "payload_filter", "payload", "event_payload")  # where a behaviour holds the payload it asks for


def _filter_names(payload: Any = None, field: Any = None, value: Any = None) -> list[tuple[str, str]]:
    """``(kind, name)`` of what an event filter names: an item (``item_id``, ``item``) or a quest (``quest_id``,
    ``quest``), in the payload it asks for or as the value of a ``payload_field`` of those. The one reader for both."""
    held: Doc = payload if isinstance(payload, dict) else {}
    found: list[tuple[str, str]] = []
    for kind, keys in (("item", _ITEM_KEYS), ("quest", _QUEST_KEYS)):
        names = [held.get(k) for k in keys] + ([value] if field in keys else [])
        found += [(kind, n.strip()) for n in names if isinstance(n, str) and n.strip()]
    return found


def _entities(rooms: Mapping[str, Doc], labels: Mapping[str, str], templates: Iterable[tuple[str, Doc]],
              player: Doc | None) -> Iterator[tuple[str, str, Doc]]:
    """``(where, who, object)`` of every object of the rooms, the templates and the shared player."""
    for key, room in rooms.items():
        for entity in room.get("entities") or []:
            if isinstance(entity, dict):
                yield labels.get(key) or key, both_names(entity, entity.get("id") or "an object"), entity
    for name, entity in templates:
        yield "Templates", name, entity
    if player is not None:
        yield "The player", str(player.get("name") or "Player"), player


def event_uses(rooms: Mapping[str, Doc], labels: Mapping[str, str], templates: Iterable[tuple[str, Doc]] = (),
               player: Doc | None = None, docs: Iterable[tuple[str, Doc]] = ()) -> list[Doc]:
    """Every place an event filter names an item or a quest, as ``{"kind": "item" or "quest", "name", "place", "by", "what"}``:
    in a behaviour's own filter (``payload_field`` and ``payload_value``, ``event_filter``...: ``_settings``), in a trigger
    of a step of a quest or an event it sends (``docs``: ``(where the quests are from, a quests document)``; the project's
    own is ``("", doc)``; ``by``: the quest it is in). One reader, whatever it names."""
    found: list[Doc] = []

    def add(kind: str, name: str, place: str, by: str | None, what: str) -> None:
        use = {"kind": kind, "name": name, "place": place, "by": by, "what": what}
        if use not in found:
            found.append(use)

    for where, who, entity in _entities(rooms, labels, templates, player):
        for behaviour, settings in _settings(entity):
            names = _filter_names(None, settings.get("payload_field"), settings.get("payload_value"))
            for field in _FILTERS:
                names += _filter_names(settings.get(field))
            for kind, name in names:
                add(kind, name, f"{where}: {who} ({behaviour})", None, "an event filter")
    for source, doc in docs:
        for qid, _key, entry in quests_of(doc):
            title = str(entry.get("title") or qid)
            for stage in _list(entry.get("stages")):
                if not isinstance(stage, dict):
                    continue
                step = str(stage.get("title") or stage.get("id") or "a step")
                for what, spec in _triggers(stage):
                    for kind, name in _filter_names(spec.get("payload"), spec.get("payload_field"), spec.get("payload_value")):
                        add(kind, name, f"{source + ' ' if source else ''}Quest '{title}', step '{step}'", qid, what)
    return found


def quest_uses(rooms: Mapping[str, Doc], labels: Mapping[str, str], templates: Iterable[tuple[str, Doc]] = (),
               player: Doc | None = None, doc: Doc | None = None, linked: bool = True) -> list[Doc]:
    """Every place that names a quest, as ``{"quest", "place"}``: a behaviour that names it (``QUEST_SETTINGS``), an event
    filter that does (``event_uses``), a step of another quest, and, with the project's quests ``doc``, an answer a step of
    it listens to (unless not ``linked``). In the rooms, the ``templates`` (``(name, entity)``) and the shared ``player``, read wherever settings
    are written."""
    found: list[Doc] = []
    templates = list(templates)
    for where, who, entity in _entities(rooms, labels, templates, player):
        for behaviour, settings in _settings(entity):
            name = QUEST_SETTINGS.get(behaviour)
            value = settings.get(name) if name else None
            if isinstance(value, str) and value.strip():
                found.append({"quest": value.strip(), "place": f"{where}: {who} ({behaviour})"})
    own = [("", doc)] if doc is not None else []
    for use in event_uses(rooms, labels, templates, player, own):
        if use["kind"] == "quest" and use["by"] != use["name"]:  # (a quest that names itself is no reason to keep it)
            found.append({"quest": use["name"], "place": use["place"]})
    if doc is not None and linked:
        listened = {(qid, cid): None for qid, cid in _listens(doc)}
        for where, who, entity in _entities(rooms, labels, templates, player):
            for choice in answers_of(entity):
                for qid, cid in listened:
                    if choice.get("id") == cid:
                        found.append({"quest": qid, "place": f"{where}: {who} (answer '{choice.get('text')}', linked)"})
    return found


def _listens(doc: Doc) -> list[tuple[str, str]]:
    """``(quest id, answer id)`` of every link of the quests of ``doc``."""
    out: list[tuple[str, str]] = []
    for qid, _key, entry in quests_of(doc):
        for stage in _list(entry.get("stages")):
            for keys in (_START_KEYS, _DONE_KEYS) if isinstance(stage, dict) else ():
                trigger = _trigger_of(stage, keys)[1]
                if _is_link(trigger):
                    out.append((qid, trigger["payload"]["choice_id"]))
    return out


def listened_answers(doc: Doc) -> set[str]:
    """Every answer id a step of the quests ``doc`` listens to (any event of its steps that names a ``choice_id``)."""
    found = {cid for _qid, cid in _listens(doc)}
    for _qid, _key, entry in quests_of(doc):
        for stage in _list(entry.get("stages")):
            for _what, spec in _triggers(stage) if isinstance(stage, dict) else ():
                for source in (spec.get("payload"), spec):
                    cid = source.get("choice_id") if isinstance(source, dict) else None
                    if isinstance(cid, str):
                        found.add(cid)
                if spec.get("payload_field") == "choice_id" and isinstance(spec.get("payload_value"), str):
                    found.add(spec["payload_value"])
    return found


def quests_listening(doc: Doc, choice_id: str | None) -> list[str]:
    """The titles of the quests a step of which listens to the answer id ``choice_id``, in whatever form."""
    return [str(entry.get("title") or qid) for qid, _key, entry in quests_of(doc)
            if choice_id and choice_id in listened_answers({SPEC.key: [{**entry, "id": qid}]})]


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


def quest_item_uses(rooms: Mapping[str, Doc], labels: Mapping[str, str], templates: Iterable[tuple[str, Doc]] = (),
                    player: Doc | None = None, docs: Iterable[tuple[str, Doc]] = ()) -> list[Doc]:
    """Every place an event filter or a quest step names an item, as ``{"item", "place", "who", "kind", "count"}`` (the
    shape ``item_uses`` has): see ``event_uses``."""
    return [{"item": u["name"], "place": u["place"], "who": u["place"], "kind": u["what"], "count": 1}
            for u in event_uses(rooms, labels, templates, player, docs) if u["kind"] == "item"]


def quest_warnings(doc: Doc, uses: list[Doc], quest: str | None = None, answers: Iterable[str] | None = None) -> list[str]:
    """What looks wrong about the quests of ``doc`` (or about the one with the id ``quest``), in plain words: one nothing
    starts (``uses``: ``quest_uses``, the objects that name a quest; without the linked answers: one that finishes a step
    starts nothing), one that waits for an answer nobody has (``answers``: the ids there are; None: not known). Never a
    refusal."""
    there = None if answers is None else set(answers)
    named = {u["quest"] for u in uses}
    out: list[str] = []
    for qid, _key, entry in quests_of(doc):
        if quest is not None and qid != quest:
            continue
        title = entry.get("title") or qid
        first = normalize_stages(entry.get("stages"))[:1]
        if first and start_of(entry) == "answer" and not first[0]["start_event"] and qid not in named:
            out.append(f"Nothing starts the quest '{title}': link an answer to it, or let it start as the game starts.")
        for step, starts, cid in linked_answers(entry):
            if there is not None and cid not in there:
                called = next((s.get("title") for s in _list(entry.get("stages")) if isinstance(s, dict) and s.get("id") == step), step)
                out.append(f"The quest '{title}' waits for an answer nobody gives any more"
                           + (", to start: choose another." if starts else f", in its step '{called}': choose another."))
    return list(dict.fromkeys(out))


def missing_quest_warnings(root: Any, room: Doc, label: str) -> list[str]:
    """The quests a behaviour of ``room`` names (``QUEST_SETTINGS``: exact references only) that the project's quests, or a
    pack's, don't have. None if the quests can't be read (that is for their own file to say). Warnings, never a refusal."""
    from pathlib import Path  # noqa: PLC0415

    spec = project_data.DATA_FILES[project_data.QUESTS]
    known: set[str] = set()
    try:
        for folder in [Path(root), *sorted(p for p in (Path(root) / "packs").glob("*") if p.is_dir())]:
            known |= {qid for qid, _key, _entry in project_data.members(project_data.read(folder, spec)[0], spec)}
    except project_data.DataError:
        return []
    found = [f"{where}: {who} ({behaviour}) names the quest '{named}', but this project has no such quest."
             for where, who, entity in _entities({"room": room}, {"room": label}, (), None)
             for behaviour, settings in _settings(entity)
             if isinstance(named := settings.get(QUEST_SETTINGS.get(behaviour, "")), str) and named.strip() not in known | {""}]
    return list(dict.fromkeys(found))
