"""The data documents of a Studio project: JSON files beside the rooms, each an object holding a list of entries with ids
(the items, ``assets/data/items.json``, and the quests, ``assets/data/quests.json``, which the game also reads as an object
holding its quests by id; a file of that shape joins by a row in ``DATA_FILES``, with the same saving). What doesn't fit
it needs its own rule first. The templates (``assets/prefabs.json``) are a bare list that holds the shared player's entry
too: Studio holds it as ``{"prefabs": [...]}`` (``bare``), and the shared player is one entry of it like any other.

``Project.data`` holds each document as read, when first needed (``read``). Saving never writes the document Studio
holds: ``merged_bytes`` puts only the entries that changed since it was read onto the file *as it is at that moment*,
as text, so what a person made stays as they made it: the order of the entries and of the fields inside one, spacing,
line endings, a final newline, and fields Mesh doesn't know. An entry nobody changed is not a byte different. An
unreadable or damaged file is never taken for an empty one: ``DataError``, in plain words, and nothing is written.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.json_io import read_document

Doc = dict[str, Any]
ITEMS = "assets/data/items.json"
QUESTS = "assets/data/quests.json"
PREFABS = "assets/prefabs.json"
_GONE = object()


class DataError(ValueError):
    """A data file can't be read or written as it is; ``str(err)`` says why and what to do, for a person or an AI.
    ``code`` is the reason a refused save reports."""

    code = "data_file_unreadable"


class EntryClash(DataError):
    """An entry made here has the id of one something else put on the file meanwhile: it would have replaced it."""

    code = "data_entry_clash"


@dataclass(frozen=True)
class DataFile:
    rel: str  # project-relative path
    key: str  # the list of entries inside the document (the file is an object holding it)
    what: str  # what the entries are, in plain words ("items")
    keyed: bool = False  # the entries may also be an object holding them by id ({"wolf": {...}}), as the game reads quests
    bare: bool = False  # the file is the list itself ([...]): held as ``{key: [...]}``, written as the list


DATA_FILES: dict[str, DataFile] = {ITEMS: DataFile(ITEMS, "items", "items"),
                                   QUESTS: DataFile(QUESTS, "quests", "quests", keyed=True),
                                   PREFABS: DataFile(PREFABS, "prefabs", "templates", bare=True)}


def members(doc: Any, spec: DataFile) -> list[tuple[str, str | None, Doc]]:
    """``(id, key, entry)`` of every entry of ``doc`` that has an id (the others are not Mesh's to change; they are kept
    as they are): ``key`` is None for an entry of a list, and the entry's name in an object holding them by id, where the
    entry's own ``id`` wins and a blank or missing one is the key (as the game reads quests)."""
    found = doc.get(spec.key) if isinstance(doc, dict) else None
    if isinstance(found, list):
        return [(e["id"], None, e) for e in found if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"].strip()]
    if spec.keyed and isinstance(found, dict):
        out: list[tuple[str, str | None, Doc]] = []
        for key, e in found.items():
            if not isinstance(e, dict):
                continue
            own = e.get("id")
            if "id" in e and not isinstance(own, str):
                continue  # (an id that is no text: kept as it is)
            eid = own if isinstance(own, str) and own.strip() else key
            if isinstance(eid, str) and eid.strip():
                out.append((eid, key, e))
        return out
    return []


def keys_of(doc: Any, spec: DataFile) -> set[str]:
    """Every name an object holding the entries by id has (whatever it holds under it: a null, a number); none for a list."""
    found = doc.get(spec.key) if isinstance(doc, dict) else None
    return {str(k) for k in found} if spec.keyed and isinstance(found, dict) else set()


def entries(doc: Any, spec: DataFile) -> list[Doc]:
    """The entries of ``doc`` that have an id, each with it (one held by its key in an object holding them by id, with no
    id of its own, comes as a copy that has it)."""
    return [e if e.get("id") == eid else {"id": eid, **{k: v for k, v in e.items() if k != "id"}}
            for eid, _key, e in members(doc, spec)]


def add_entries(doc: Doc, spec: DataFile, new: list[Doc]) -> None:
    """Put ``new`` (entries with ids) last in ``doc`` (in its list, or its object holding them by id), those it has not."""
    held = {eid for eid, _key, _e in members(doc, spec)}
    for entry in new:
        if entry["id"] in held:
            continue
        found = doc.get(spec.key)
        if isinstance(found, dict):
            name, n = entry["id"], 2
            while name in found:  # (a name something holds already, a null too, is never written over: the entry keeps its id)
                name, n = f"{entry['id']}_{n}", n + 1
            found[name] = entry
        else:
            doc.setdefault(spec.key, []).append(entry)
        held.add(entry["id"])


def _unreadable(spec: DataFile, why: str) -> DataError:
    return DataError(f"{spec.rel} can't be used as it is ({why}), so {spec.what} can't be changed and nothing was "
                     f"written: it would have been replaced. Fix or restore that file, then try again.")


def read(root: Path, spec: DataFile, *, twice_ok: bool = False) -> tuple[Doc, bool]:
    """``(document, whether the file exists)``. No file is no entries (it is made on the first save). A file that can't be
    read, isn't JSON, isn't an object holding a list of entries, or has two entries with one id raises ``DataError`` (the
    templates' file passes ``twice_ok``: two with one id are for the template operations to refuse, so that a save of the
    shared player and the rooms still works)."""
    try:
        doc = read_document(root / spec.rel)
    except FileNotFoundError:
        return {spec.key: []}, False
    except (OSError, ValueError) as err:
        raise _unreadable(spec, str(err).replace(str(root / spec.rel), spec.rel)) from err
    if spec.bare:
        if not isinstance(doc, list):
            raise _unreadable(spec, f"it holds {type(doc).__name__}, not a list of {spec.what}")
        doc = {spec.key: doc}
    held = doc.get(spec.key, []) if isinstance(doc, dict) else None
    if not isinstance(held, list) and not (spec.keyed and isinstance(held, dict)):
        raise _unreadable(spec, f'it isn\'t an object holding a list called "{spec.key}"' + (" (or an object of them)" if spec.keyed else ""))
    ids = [e["id"] for e in entries(doc, spec)]
    twice = next((i for i in ids if ids.count(i) > 1), None)
    if twice is not None and not twice_ok:
        raise _unreadable(spec, f"two of its {spec.what} have the id '{twice}'")
    return doc, True


def outside_entries(root: Path, spec: DataFile, doc: Doc) -> list[Doc]:
    """The entries on the file now that ``doc`` doesn't have: put there by something else (after a save, the ones its merge
    kept). [] if the file can't be read."""
    try:
        current, _existed = read(root, spec)
    except DataError:
        return []
    have = {e["id"] for e in entries(doc, spec)}
    return [e for e in entries(current, spec) if e["id"] not in have]


def _deeper(depth: int, key: str) -> bool:
    """Whether to merge inside ``key`` at this depth: a template's ``entity`` (0), its ``behaviour_config`` (1) and each
    behaviour's settings (2): as deep as "use for all" compares."""
    return key == "entity" if depth == 0 else key == "behaviour_config" if depth == 1 else depth == 2


def _merge(have: Doc, old: Doc, entry: Doc, depth: int = 0) -> Doc:
    """``have`` (the entry on the file now) with what Studio changed from ``old`` to ``entry`` put onto it, field by field; a
    template's ``entity`` field by field too, down to one setting of one behaviour (another tool changing its picture, its loot
    or giving it a behaviour while Studio changes its health: all stay)."""
    merged = {k: v for k, v in have.items() if k in entry or k not in old}
    for k, v in entry.items():
        if k in old and old[k] == v:
            continue
        inner = have.get(k)
        if _deeper(depth, k) and isinstance(v, dict) and isinstance(old.get(k), dict) and isinstance(inner, dict):
            merged[k] = _merge(inner, old[k], v, depth + 1)
        else:
            merged[k] = v
    return merged


def merged_bytes(root: Path, spec: DataFile, base: Doc, doc: Doc) -> bytes | None:
    """The bytes of the file with the entries that differ between ``base`` (as read, or as last saved) and ``doc`` (as
    Studio holds it) put onto the file as it is now: changed fields of a changed entry, added entries last, removed
    entries gone. None if nothing differs. A file deleted meanwhile is written whole from ``doc``; one damaged or emptied
    meanwhile is refused (``DataError``), and so is an entry made here whose id the file has since got from something else
    (``EntryClash``): nothing is written over what Studio never saw."""
    was, now = {e["id"]: e for e in entries(base, spec)}, {e["id"]: e for e in entries(doc, spec)}
    changed = {i: e for i, e in now.items() if was.get(i) != e}
    gone = {i for i in was if i not in now}
    if not changed and not gone:
        return None
    try:
        raw = (root / spec.rel).read_bytes()
    except FileNotFoundError:
        return (json.dumps(doc[spec.key] if spec.bare else doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except OSError as err:
        raise _unreadable(spec, str(err)) from err
    current, _existed = read(root, spec, twice_ok=spec.bare)  # (as it is now: damaged by someone since it was read, it is refused)
    have = {e["id"]: e for e in entries(current, spec)}
    put: dict[str, Doc] = {}
    for i, entry in changed.items():
        if i not in have:
            put[i] = entry
            continue
        if i not in was:  # (made here, and the file has one with that id since: never written over it unseen)
            if have[i] != entry:
                raise EntryClash(f"{spec.rel} has an entry with the id '{i}' ('{have[i].get('name') or i}') that "
                                 f"something else added since Studio read the file, and the one made here would have "
                                 "replaced it, so nothing was written. Remove the one made here and add it again under "
                                 "another name, or reopen the project.")
            continue
        old = was.get(i, {})
        merged = _merge(have[i], old, entry)
        if merged != have[i]:
            put[i] = merged
    drop = {i for i in gone if i in have}
    if not put and not drop:
        return None  # (the file already has what Studio would put on it)
    text = raw.decode("utf-8")
    bom = text.startswith("\ufeff")
    text = _splice(text.lstrip("\ufeff"), spec, put, drop, [i for i in changed if i not in have], current)
    return (("\ufeff" if bom else "") + text).encode("utf-8")


# --- the text of the file ----------------------------------------------------------------------------------------
_DECODER = json.JSONDecoder()
_SPACE = " \t\r\n"


def _skip(text: str, i: int) -> int:
    while i < len(text) and text[i] in _SPACE:
        i += 1
    return i


def _find_list(text: str, key: str | None) -> int | None:
    """Where the list (or object of entries) called ``key`` starts in the file's top-level object (the text was parsed
    already: well formed)."""
    if key is None:  # (the file is the list itself)
        return _skip(text, 0)
    i = _skip(text, 0) + 1
    found = None
    while True:
        i = _skip(text, i)
        if text[i] == "}":
            return found
        name, i = _DECODER.raw_decode(text, i)
        i = _skip(text, i) + 1  # (the colon)
        i = _skip(text, i)
        if name == key and text[i] in "[{":
            found = i
        _value, i = _DECODER.raw_decode(text, i)
        i = _skip(text, i)
        if text[i] == ",":
            i += 1


def _splice(text: str, spec: DataFile, put: dict[str, Doc], drop: set[str], added: list[str], current: Doc) -> str:
    """``text`` with the entries in ``put`` replaced where they stand, those in ``drop`` taken out, and those in ``added``
    (ids; their entries are in ``put``) put last. Everything else is left byte for byte."""
    new_line = "\r\n" if "\r\n" in text else "\n"
    start = _find_list(text, None if spec.bare else spec.key)
    if start is None:  # (no such list yet: the object as it was read, the list last)
        out = dict(current)
        out[spec.key] = [*out.get(spec.key, []), *(put[i] for i in added)]
        return json.dumps(out, ensure_ascii=False, indent=2).replace("\n", new_line) + (new_line if text.endswith("\n") else "")
    keyed = text[start] == "{"  # (an object holding the entries by id: each span is a member, ``"key": entry``)
    spans: list[tuple[int, int, Any]] = []  # (where the member starts, where it ends, its entry)
    values: list[int] = []  # (where each entry itself starts)
    keys: list[str | None] = []
    i = _skip(text, start + 1)
    while text[i] != ("}" if keyed else "]"):
        at, name = i, None
        if keyed:
            name, i = _DECODER.raw_decode(text, i)
            i = _skip(text, _skip(text, i) + 1)  # (the colon)
        value, end = _DECODER.raw_decode(text, i)
        spans.append((at, end, value))
        values.append(i)
        keys.append(name)
        i = _skip(text, end)
        nxt = _skip(text, i + 1) if text[i] == "," else i
        i = nxt
    close = i
    line_indent = text[text.rfind("\n", 0, start) + 1:start]
    line_indent = line_indent[:len(line_indent) - len(line_indent.lstrip(" \t"))]

    def indent_of(at: int) -> str:
        before = text[text.rfind("\n", 0, at) + 1:at]
        return before if not before.strip() else ""

    multiline = [s for s, e, _v in spans if "\n" in text[s:e]]
    if spans and not multiline:
        unit, base = None, ""  # (every entry on one line, as the file has them)
    else:
        base = indent_of(spans[0][0]) if spans else line_indent + ("\t" if "\n\t" in text else "  ")
        second = text[text.index("\n", multiline[0]) + 1:] if multiline else ""
        inner = second[:len(second) - len(second.lstrip(" \t"))]
        unit = inner[len(base):] if inner.startswith(base) and len(inner) > len(base) else ("\t" if "\t" in base else "  ")

    def render(entry: Doc, key: str | None = None, had_id: bool = False) -> str:
        if key is not None and entry.get("id") == key and not had_id:  # (the key is its id: as it was written, it has none)
            entry = {k: v for k, v in entry.items() if k != "id"}
        shown = json.dumps(entry, ensure_ascii=False, indent=unit)
        return shown.replace("\n", new_line + base)

    def own_id(n: int) -> str | None:
        value = spans[n][2]
        if not isinstance(value, dict):
            return None
        own = value.get("id")
        if keyed:
            if "id" in value and not isinstance(own, str):
                return None  # (an id that is no text: kept)
            return own if isinstance(own, str) and own.strip() else keys[n]
        return own if isinstance(own, str) else None  # (an id that is no text: kept)

    pieces: list[list[str | None]] = []
    for n, (s, e, value) in enumerate(spans):
        eid = own_id(n)
        if eid in drop:
            continue
        last = n + 1 == len(spans)
        if eid in put and eid not in added:
            had_id = isinstance(value.get("id"), str) and bool(value["id"].strip())
            shown = text[s:values[n]] + render(put[eid], keys[n], had_id)
        else:
            shown = text[s:e]
        pieces.append([shown, None if last else text[e:spans[n + 1][0]]])
    if keyed:
        twice = next((i for i in added if i in {k for k in keys if k is not None}), None)
        if twice is not None:  # (a name the file has since got from something else: never written twice, never over it)
            raise EntryClash(f"{spec.rel} has an entry named '{twice}' that something else added since Studio read the file, "
                             "and the one made here would have been written under the same name, so nothing was written. "
                             "Add it again under another name, or reopen the project.")
    pieces += [[(json.dumps(i, ensure_ascii=False) + ": " if keyed else "") + render(put[i], i if keyed else None), None]
               for i in added]
    default = next((p[1] for p in pieces if p[1]), None) or ("," + (new_line + base if unit is not None or not spans else " "))
    lead = text[start + 1:spans[0][0]] if spans else (new_line + base)
    trail = text[spans[-1][1]:close] if spans else (new_line + line_indent)
    body = "".join(str(p[0]) + (str(p[1] or default) if n + 1 < len(pieces) else "") for n, p in enumerate(pieces))
    return text[:start + 1] + (lead + body + trail if pieces else "") + text[close:]
