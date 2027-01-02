"""The item operations (``add_item``, ``set_item``, ``remove_item``): what an item is, what may be written for it and what
refuses, as functions on the items document (``assets/data/items.json``: ``{"items": [...]}``). ``Project`` runs them
through ``edit_data`` (undo, grouped edits, dry runs, saving), ``engine.authoring`` offers them to AIs, Studio's forms
call the same ones.

An item as a person sees it: a name, a picture, what it is for (just an item, eat/drink, weapon, worn), the amount that
goes with that (health given back, attack, defence), where it is worn and how many can be carried. Its id is made from
its name once and never changes, so renaming an item changes only the name people see.

``set_item`` writes exactly what it is given and nothing else: a value an item already has changes nothing, and fields
the form doesn't know (tags, bonuses, layers, other effects...) are kept as they are. What a kind of item starts with
(its default amount, its slot) counts only when an item is made or its use is changed on purpose. An entry whose fields
are not what the game reads (``"tags": null``) is kept as it is and its edit refused, in words.

Also here: where the items are used (``item_uses``: the rooms, the templates and the shared player; one reader for every
behaviour setting that names an item, ``ITEM_SETTINGS``) and the one function that words what looks wrong about them
(``item_warnings``), for Studio, AI answers and ``mesh validate`` alike. A warning never refuses an edit. The items packs
bring are not the game's (it reads only the project's file): they are neither listed nor in the way of a name.
"""

from __future__ import annotations

import copy
import math
import re
import unicodedata
from pathlib import Path
from typing import Any, Collection, Iterable, Iterator

from engine.entity_naming import both_names
from engine.inventory import parse_item_specs
from engine.project_ops_base import _UNSET, Doc, OpError, slug

USES = {"nothing": "just an item", "heal": "eat/drink", "weapon": "a weapon", "worn": "worn"}
_ALIASES = {"item": "nothing", "just an item": "nothing", "none": "nothing", "eat/drink": "heal", "food": "heal",
            "drink": "heal", "potion": "heal", "wear": "worn", "armor": "worn", "armour": "worn"}
_EFFECT = {"heal": "heal", "weapon": "damage", "worn": "defense"}  # the effect each use writes
_AMOUNT = {"heal": 5, "weapon": 5, "worn": 2}  # what a form starts with
_AMOUNT_NAME = {"heal": "Heals", "weapon": "Attack", "worn": "Defence"}
_TAGS = {"nothing": [], "heal": ["consumable"], "weapon": ["equipment", "weapon"], "worn": ["equipment"]}
_MANAGED = {"consumable", "equipment", "weapon"}  # tags a use sets (and a change of use takes away)
CARRY = 99  # what "just an item" can carry; equipment starts at one
LIMIT = 1_000_000  # the biggest amount or carrying limit: more is a typing slip, and no game uses it
_SLOT = re.compile(r"[a-z][a-z0-9_]*")
_SLOTTED = ("weapon", "worn")  # the uses that are worn somewhere (a weapon may have a hand)
_SLOT_WORDS = "slot only goes with worn items and weapons."
_PICTURES = (".png", ".gif", ".bmp", ".jpg", ".jpeg", ".webp")
# What the game reads as a list, an object, text, a number or a flag: an entry with another kind of value there is kept
# as it is and not edited (changing it would lose what it holds).
_KINDS: dict[str, tuple[Any, str]] = {"tags": (list, "a list"), "effects": (dict, "an object"), "slot": (str, "text"),
                                      "max_stack": ((int, float), "a number"), "stackable": (bool, "true or false")}


# --- reading an item as a form shows it ------------------------------------------------------------------------
def _effects(entry: Doc) -> Doc:
    found = entry.get("effects")
    return found if isinstance(found, dict) else {}


def _tags(entry: Doc) -> list[Any]:
    """The item's tags: [] for anything but a list (the game reads none then)."""
    found = entry.get("tags")
    return found if isinstance(found, list) else []


def use_of(entry: Doc) -> str:
    effects = _effects(entry)
    if "heal" in effects:
        return "heal"
    if "damage" in effects or "weapon" in _tags(entry):
        return "weapon"
    if entry.get("slot") or "defense" in effects or "equipment" in _tags(entry):
        return "worn"
    return "nothing"


def carry_of(entry: Doc) -> int:
    """How many the game lets a person carry (``engine.inventory``: a stack, or one if it doesn't stack)."""
    try:
        stack = int(entry.get("max_stack", CARRY if entry.get("stackable") else 1))
    except (TypeError, ValueError, OverflowError):
        stack = 1
    return max(1, stack) if entry.get("stackable") else 1


def item_view(entry: Doc) -> Doc:
    """An item as ``read_project`` lists it."""
    use = use_of(entry)
    effects = _effects(entry)
    slot = entry.get("slot")
    return {"id": entry.get("id"), "name": entry.get("name") or entry.get("id"), "use": use,
            "amount": effects.get(_EFFECT[use]) if use in _EFFECT else None,
            "slot": slot if use in _SLOTTED and isinstance(slot, str) else None, "carry": carry_of(entry),
            "description": entry.get("description") or "", "picture": entry.get("icon") or None}


def _items(doc: Doc) -> list[Doc]:
    found = doc.get("items")
    return [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []


# --- checks ------------------------------------------------------------------------------------------------------
def _text(value: Any, what: str, *, lines: bool = False) -> str:
    """Text a person typed, as the file may hold it: no half characters (they can't be written), no control characters
    (a line break in a name), and ``lines``: line breaks and tabs are fine (a description)."""
    if not isinstance(value, str):
        raise OpError(f"{what} must be text, not {value!r}.")
    for ch in value:
        kind = unicodedata.category(ch)
        if kind == "Cs" or (kind == "Cc" and not (lines and ch in "\n\r\t")):
            raise OpError(f"{what} can't hold the character {ch!r}: type plain text{'' if lines else ' on one line'}.")
    return value


def _name(value: Any) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise OpError("An item needs a name.")
    return _text(value, "The name").strip()


def _name_free(doc: Doc, name: str, own: Doc | None) -> None:
    for other in _items(doc):
        if other is not own and str(other.get("name") or other.get("id")).strip().casefold() == name.casefold():
            raise OpError(f"There is already an item called '{other.get('name') or other.get('id')}'; give this one "
                          "another name.")


def _use(value: Any) -> str:
    text = str(value).strip().lower()
    text = _ALIASES.get(text, text)
    if text not in USES:
        raise OpError(f"use must be one of {', '.join(USES)} (just an item, eat/drink, weapon, worn), not {value!r}.")
    return text


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        raise OpError(f"{what} must be a number, not {value!r}.")
    if abs(value) > LIMIT:
        raise OpError(f"{what} can't be more than {LIMIT:,}.")
    return float(value)


def _carry(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise OpError(f"carry must be a whole number of at least 1 (how many can be carried), not {value!r}.")
    if value > LIMIT:
        raise OpError(f"carry can't be more than {LIMIT:,} (how many can be carried).")
    return int(value)


def _picture_path(value: Any) -> str | None:
    """A picture's path as the file keeps it (None: none): a picture file inside the project, by its name."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value.startswith(("/", "\\")) or ":" in value or ".." in value.replace("\\", "/").split("/"):
        raise OpError(f"picture must be a path inside the project (like assets/sprites/pelt.png), not {value!r}.")
    _text(value, "picture")
    if not value.lower().endswith(_PICTURES):
        raise OpError(f"picture must be a picture file ({', '.join(_PICTURES)}), not {value!r}.")
    return value.replace("\\", "/")


def _picture_exists(root: Path | None, path: str | None) -> None:
    if path is not None and root is not None and not (Path(root) / path).is_file():
        raise OpError(f"There is no picture '{path}' in the project.")


def _slot(value: Any) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    if not _SLOT.fullmatch(text):
        raise OpError(f"slot must be a word like armor or accessory, not {value!r}.")
    return text


def _unique_id(name: str, taken: Collection[str]) -> str:
    base = slug(name)
    base = base if base != "room" or name.strip().lower() == "room" else "item"  # (slug's own fallback is for rooms)
    found, n = base, 2
    while found in taken:
        found, n = f"{base}_{n}", n + 1
    return found


def find_item(doc: Doc, ref: Any) -> Doc:
    """The project's item ``ref`` names: its id, or its name when exactly one has it."""
    text = str(ref or "").strip()
    items = [e for e in _items(doc) if isinstance(e.get("id"), str)]
    hit = [e for e in items if e["id"] == text] or [e for e in items if str(e.get("name") or "").strip() == text]
    if len(hit) == 1:
        return hit[0]
    if len(hit) > 1:
        raise OpError(f"{len(hit)} items are called '{text}'; use an id.")
    names = ", ".join(str(e["id"]) for e in items) or "none"
    raise OpError(f"There is no item '{text}'. This project has: {names}.")


def _check_entry(entry: Doc) -> None:
    """Refuse to edit an entry whose fields aren't what the game reads: it is kept exactly as it is."""
    for field, (kind, words) in _KINDS.items():
        value = entry.get(field)
        if field in entry and (not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool)):
            raise OpError(f"The item '{entry.get('name') or entry.get('id')}' has a '{field}' that isn't {words} "
                          f"(it is {value!r}), so it can't be changed here without losing what is there. Fix it in "
                          "assets/data/items.json, then try again.")


# --- the operations ----------------------------------------------------------------------------------------------
def add_item_to(doc: Doc, name: Any, use: Any = "nothing", amount: Any = _UNSET, slot: Any = _UNSET,
                carry: Any = _UNSET, description: Any = "", picture: Any = None, *,
                root: Path | None = None) -> tuple[Doc, str]:
    """``doc`` with a new item last, and its id (made from the name, one no item has)."""
    out = copy.deepcopy(doc)
    name, use = _name(name), _use(use)
    _name_free(out, name, None)
    if amount is _UNSET:
        amount = _AMOUNT.get(use)
    elif use not in _EFFECT:
        raise OpError("amount only goes with eat/drink (heals), a weapon (attack) or worn (defence).")
    if use in _EFFECT:
        _check_amount(use, amount)
    if slot is not _UNSET and use not in _SLOTTED:
        raise OpError(_SLOT_WORDS)
    carry = (1 if use in ("weapon", "worn") else CARRY) if carry is _UNSET else _carry(carry)
    icon = _picture_path(picture)
    _picture_exists(root, icon)
    entry: Doc = {"id": _unique_id(name, {str(e.get("id")) for e in _items(out)}), "name": name,
                  "description": _text(description or "", "The description", lines=True), "icon": icon,
                  "stackable": carry > 1, "max_stack": carry, "tags": list(_TAGS[use]),
                  "effects": {_EFFECT[use]: amount} if use in _EFFECT else {}}
    if use in _SLOTTED and (use == "worn" or slot is not _UNSET):
        entry["slot"] = "armor" if slot is _UNSET else _slot(slot)
    out.setdefault("items", []).append(entry)
    return out, str(entry["id"])


def _check_amount(use: str, amount: Any) -> None:
    value = _number(amount, _AMOUNT_NAME[use])
    if use == "heal" and value <= 0:
        raise OpError("Heals must be above 0 (the health an item gives back).")


def set_item_in(doc: Doc, ref: Any, *, name: Any = _UNSET, use: Any = _UNSET, amount: Any = _UNSET,
                slot: Any = _UNSET, carry: Any = _UNSET, description: Any = _UNSET, picture: Any = _UNSET,
                root: Path | None = None) -> Doc:
    """``doc`` with the settings given changed on the item ``ref`` names, and nothing else: a setting it already has is
    left alone (``doc`` comes back equal), the rest of the entry as it was. Never its id. Only a real change of use
    takes away what the old use put there (its own effect, the slot) and puts the new use's defaults."""
    out = copy.deepcopy(doc)
    entry = find_item(out, ref)
    _check_entry(entry)
    if name is not _UNSET:
        new = _name(name)
        if new != str(entry.get("name") or entry["id"]):
            _name_free(out, new, entry)
            entry["name"] = new
    if description is not _UNSET:
        text = _text(description or "", "The description", lines=True)
        if text != (entry.get("description") or ""):
            entry["description"] = text
    if picture is not _UNSET:
        path = _picture_path(picture)
        if path != (entry.get("icon") or None):
            _picture_exists(root, path)
            entry["icon"] = path
    if carry is not _UNSET:
        stack = _carry(carry)
        if stack != carry_of(entry):
            entry["max_stack"], entry["stackable"] = stack, stack > 1
    if (use, amount, slot) != (_UNSET, _UNSET, _UNSET):
        was = use_of(entry)
        now = was if use is _UNSET else _use(use)
        if amount is not _UNSET and now not in _EFFECT:
            raise OpError("amount only goes with eat/drink (heals), a weapon (attack) or worn (defence).")
        if slot is not _UNSET and now not in _SLOTTED:
            raise OpError(_SLOT_WORDS)
        if amount is not _UNSET:
            _check_amount(now, amount)
        place = _slot(slot) if slot is not _UNSET else _UNSET
        if now != was:
            _change_use(entry, was, now, amount, place)
        else:  # (the use stays: only what was given is written)
            effects = _effects(entry)
            if amount is not _UNSET and (_EFFECT[now] not in effects or effects[_EFFECT[now]] != amount):
                entry["effects"] = {**effects, _EFFECT[now]: amount}
            if place is not _UNSET and entry.get("slot") != place:
                entry["slot"] = place
    return out


def _change_use(entry: Doc, was: str, now: str, amount: Any, slot: Any) -> None:
    """The use is changed on purpose: the old use's own effect and the slot go (a slot given, or a worn item's own, stays), the new use's tags, its effect
    (``amount``; else what the item has of it; else the default) and (worn) its slot (given; else the item's own; else
    armor) come. Every other effect, tag and field stays."""
    effects = dict(_effects(entry))
    if was in _EFFECT:
        effects.pop(_EFFECT[was], None)
    if now in _EFFECT:
        if amount is not _UNSET:
            effects[_EFFECT[now]] = amount
        elif _EFFECT[now] not in effects:
            effects[_EFFECT[now]] = _AMOUNT[now]
    if "effects" in entry or effects:
        entry["effects"] = effects
    tags = [t for t in _tags(entry) if not (isinstance(t, str) and t in _MANAGED)] + _TAGS[now]
    if "tags" in entry or tags:
        entry["tags"] = tags
    own = entry.get("slot")
    if now == "worn":
        entry["slot"] = slot if slot is not _UNSET else (own if isinstance(own, str) and own.strip() else "armor")
    elif slot is not _UNSET:  # (only a weapon can be given one: the others refused it)
        entry["slot"] = slot
    else:  # (no longer worn: the slot Mesh or the person gave for wearing goes, whatever the new use)
        entry.pop("slot", None)


def remove_item_from(doc: Doc, ref: Any, uses: list[Doc]) -> Doc:
    """``doc`` without the item ``ref`` names; refused, with the list of places, while something still uses it."""
    out = copy.deepcopy(doc)
    entry = find_item(out, ref)
    where = list(dict.fromkeys(u["place"] for u in uses if u["item"] == entry["id"]))
    if where:
        raise OpError(f"'{entry.get('name') or entry['id']}' is still used in: {'; '.join(where)}. It wasn't removed: "
                      "take it out of those first, or change what they use.")
    out["items"] = [e for e in out["items"] if e is not entry]
    return out


# --- where items are used, and what looks wrong -----------------------------------------------------------------
# Every behaviour setting that names an item: ``behaviour -> ((setting, shape, how it is worded, what it does), ...)``.
# Shapes: ``id`` (an item id), ``ids`` (one id or a list), ``rows:<key>`` (a list of objects with the id under <key>),
# ``holder`` (what a chest holds: every form ``InventoryHolder`` reads), ``dialogue`` (a conversation's answers).
# tests/test_project_data_items.py checks it against the behaviours' own parameter list, so a new behaviour with an
# item setting is not forgotten.
ITEM_SETTINGS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "Dialogue": (("dialogue", "dialogue", "'s answer", ""),),
    "Vendor": (("stock", "rows:item_id", "'s shop", "sells"), ("sell_whitelist", "ids", "'s shop list", "lists"),
               ("sell_blacklist", "ids", "'s shop list", "lists")),
    "DropTable": (("drops", "rows:item_id", "'s loot", "drops"),),
    "PickupCollectible": (("item_id", "id", " (a pickup)", "gives"), ("item", "id", " (a pickup)", "gives")),
    "RewardChest": (("item_id", "id", " (a treasure chest)", "gives"),),
    "InventoryHolder": (("items", "holder", "'s chest", "holds"),),
}
_CHOICE_FIELDS = (("give_item", "gives"), ("take_item", "asks"), ("require_items", "asks"))


def _ids(value: Any) -> list[tuple[str, int]]:
    """Item ids named by authored data (an id, ``{"id", "count"}`` or a list of these): malformed ones are skipped."""
    pairs: list[tuple[str, int]] = []
    for entry in value if isinstance(value, list) else ([] if value is None else [value]):
        try:
            pairs += parse_item_specs(entry)
        except ValueError:
            continue
    return pairs


def _held(raw: Any) -> list[str]:
    """The item ids a chest holds, in every form ``InventoryHolder`` reads: an id, ``{"id"|"item"|"item_id": ...}``,
    ``["id", n]``, ``{"id": n}`` (an object of ids and amounts) or a list of these."""
    if isinstance(raw, dict):
        entries: list[Any] = [raw] if any(k in raw for k in ("id", "item", "item_id")) else list(raw)
    elif isinstance(raw, (list, tuple)):
        entries = list(raw)
    else:
        entries = [raw] if isinstance(raw, str) else []
    found: list[str] = []
    for entry in entries:
        if isinstance(entry, dict):
            entry = entry.get("id") or entry.get("item") or entry.get("item_id")
        elif isinstance(entry, (list, tuple)):
            entry = entry[0] if entry else None
        if entry is not None and not isinstance(entry, (dict, list, tuple, bool)) and str(entry).strip():
            found.append(str(entry).strip())
    return found


def _named(value: Any, shape: str, kind: str) -> Iterator[tuple[Any, int, str]]:
    """``(item, count, what it does)`` for each item a setting's ``value`` names."""
    if shape == "id":
        yield value, 1, kind
    elif shape == "ids":
        for item, _count in _ids(value):
            yield item, 1, kind
    elif shape.startswith("rows:"):
        for row in value if isinstance(value, list) else ():
            if isinstance(row, dict):
                yield row.get(shape[5:]), 1, kind
    elif shape == "holder":
        for item in _held(value):
            yield item, 1, kind
    elif shape == "dialogue":
        nodes = value.get("nodes") if isinstance(value, dict) else None
        for node in (nodes.values() if isinstance(nodes, dict) else ()):
            for choice in (node.get("choices") or []) if isinstance(node, dict) and isinstance(node.get("choices"), list) else ():
                for field, what in _CHOICE_FIELDS if isinstance(choice, dict) else ():
                    for item, count in _ids(choice.get(field)):
                        yield item, count, what


def _settings(entity: Doc) -> Iterator[tuple[str, Doc]]:
    """``(behaviour, settings)`` for every place an object's behaviour settings can be written: its ``behaviour_config``,
    an object in its ``behaviours`` list (``params`` or beside ``type``) and the object's own fields."""
    config = entity.get("behaviour_config")
    for name, value in (config.items() if isinstance(config, dict) else ()):
        if isinstance(name, str) and isinstance(value, dict):
            yield name, value
    listed = entity.get("behaviours")
    for entry in listed if isinstance(listed, list) else ():
        name = (entry if isinstance(entry, str) else str(entry.get("type") or "") if isinstance(entry, dict) else "").strip()
        if name:
            if isinstance(entry, dict):
                params = entry.get("params")
                yield name, {**{k: v for k, v in entry.items() if k not in ("type", "params")},
                             **(params if isinstance(params, dict) else {})}
            yield name, entity


def setting_in_file(entity: Doc, behaviour: str, setting: str) -> Any:
    """What the file gives ``behaviour``'s ``setting`` in a place Studio doesn't write (beside the behaviour in the
    object's ``behaviours`` list, or a field of the object itself): the game reads it there too. None: nowhere else."""
    config = entity.get("behaviour_config")
    own = config.get(behaviour) if isinstance(config, dict) else None
    return next((settings[setting] for name, settings in _settings(entity)
                 if name == behaviour and settings is not own and settings.get(setting) not in (None, "", [], {})), None)


def item_uses(rooms: dict[str, Doc], labels: dict[str, str], templates: Iterable[tuple[str, Doc]] = (),
              player: Doc | None = None) -> list[Doc]:
    """Every place that names an item, as ``{"item", "place", "who", "kind", "count"}``: the answers that give, take or ask
    for it, shops (stock and the lists of what they buy), drops, chests of every form, pickups and treasure chests; in the
    rooms, in the ``templates`` (``(name, entity)``: what a room's object made from one gets) and in the shared
    ``player``. Settings are read wherever they are written (``_settings``), by the table ``ITEM_SETTINGS``."""
    found: list[Doc] = []

    def scan(entity: Any, label: str, who: str) -> None:
        for behaviour, settings in _settings(entity) if isinstance(entity, dict) else ():
            for setting, shape, how, kind in ITEM_SETTINGS.get(behaviour, ()):
                if setting not in settings:
                    continue
                for item, count, what in _named(settings[setting], shape, kind):
                    if isinstance(item, str) and item.strip():
                        found.append({"item": item.strip(), "place": f"{label}: {who}{how}", "who": f"{label}: {who}",
                                      "kind": what, "count": count})

    for key, room in rooms.items():
        label = labels.get(key) or key
        for entity in room.get("entities") or []:
            if isinstance(entity, dict):
                scan(entity, label, both_names(entity, entity.get("id") or "an object"))
    for name, entity in templates:
        scan(entity, "Templates", name)
    if player is not None:
        scan(player, "The player", str(player.get("name") or "Player"))
    return found


def item_warnings(items: Collection[Doc], uses: list[Doc]) -> list[str]:
    """What looks wrong about how things use ``items`` (the project's entries), in plain words. Never a refusal."""
    known = {str(e.get("id")): e for e in items if isinstance(e, dict)}
    out: list[str] = []
    for use in uses:
        entry = known.get(use["item"])
        if entry is None:
            out.append(f"{use['place']} names the item '{use['item']}', but this project has no such item.")
        elif use["kind"] in ("asks", "gives") and use["count"] > carry_of(entry):  # (a gift that doesn't fit is refused whole)
            out.append(f"{use['who']} {'asks for' if use['kind'] == 'asks' else 'gives'} "
                       f"{entry.get('name') or entry.get('id')} x{use['count']}, but only {carry_of(entry)} can be carried.")
    return list(dict.fromkeys(out))
