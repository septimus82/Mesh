"""The item operations (``add_item``, ``set_item``, ``remove_item``): what an item is, what may be written for it and what
refuses, as functions on the items document (``assets/data/items.json``: ``{"items": [...]}``). ``Project`` runs them
through ``edit_data`` (undo, grouped edits, dry runs, saving), ``engine.authoring`` offers them to AIs, Studio's forms
call the same ones.

An item as a person sees it: a name, a picture, what it is for (just an item, eat/drink, weapon, worn), the amount that
goes with that (health given back, attack, defence), where it is worn and how many can be carried. Its id is made from
its name once and never changes, so renaming an item changes only the name people see. Fields the form doesn't know
(tags, bonuses, layers...) are kept as they are.

Also here: where the items are used in the rooms (``item_uses``) and the one function that words what looks wrong
about them (``item_warnings``), for Studio, AI answers and ``mesh validate`` alike. A warning never refuses an edit.
"""

from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any, Collection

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
_SLOT = re.compile(r"[a-z][a-z0-9_]*")


# --- reading an item as a form shows it ------------------------------------------------------------------------
def _effects(entry: Doc) -> Doc:
    found = entry.get("effects")
    return found if isinstance(found, dict) else {}


def use_of(entry: Doc) -> str:
    effects = _effects(entry)
    if "heal" in effects:
        return "heal"
    if "damage" in effects or "weapon" in (entry.get("tags") or []):
        return "weapon"
    if entry.get("slot") or "defense" in effects or "equipment" in (entry.get("tags") or []):
        return "worn"
    return "nothing"


def carry_of(entry: Doc) -> int:
    """How many the game lets a person carry (``engine.inventory``: a stack, or one if it doesn't stack)."""
    try:
        stack = int(entry.get("max_stack", CARRY if entry.get("stackable") else 1))
    except (TypeError, ValueError):
        stack = 1
    return max(1, stack) if entry.get("stackable") else 1


def item_view(entry: Doc, *, pack: str | None = None) -> Doc:
    """An item as ``read_project`` lists it (``read_only`` and ``pack`` for one that comes from a pack)."""
    use = use_of(entry)
    effects = _effects(entry)
    return {"id": entry.get("id"), "name": entry.get("name") or entry.get("id"), "use": use,
            "amount": effects.get(_EFFECT[use]) if use in _EFFECT else None,
            "slot": entry.get("slot") if use == "worn" else None, "carry": carry_of(entry),
            "description": entry.get("description") or "", "picture": entry.get("icon") or None,
            "read_only": pack is not None, "pack": pack}


def _items(doc: Doc) -> list[Doc]:
    found = doc.get("items")
    return [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []


# --- checks ------------------------------------------------------------------------------------------------------
def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OpError("An item needs a name.")
    return value.strip()


def _name_free(doc: Doc, name: str, own: Doc | None, packs: Collection[Doc]) -> None:
    for other in [*_items(doc), *packs]:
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
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise OpError(f"{what} must be a number, not {value!r}.")
    return float(value)


def _carry(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise OpError(f"carry must be a whole number of at least 1 (how many can be carried), not {value!r}.")
    return int(value)


def _picture(root: Path | None, value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value.startswith(("/", "\\")) or ":" in value or ".." in value.replace("\\", "/").split("/"):
        raise OpError(f"picture must be a path inside the project (like assets/sprites/pelt.png), not {value!r}.")
    if root is not None and not (Path(root) / value).is_file():
        raise OpError(f"There is no picture '{value}' in the project.")
    return value.replace("\\", "/")


def _slot(value: Any) -> str:
    text = str(value).strip().lower()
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


def find_item(doc: Doc, ref: Any, packs: Collection[tuple[str, Doc]] = ()) -> Doc:
    """The project's item ``ref`` names: its id, or its name when exactly one has it. One that comes from a pack is
    read-only: refused, naming the pack."""
    text = str(ref or "").strip()
    items = [e for e in _items(doc) if isinstance(e.get("id"), str)]
    hit = [e for e in items if e["id"] == text] or [e for e in items if str(e.get("name") or "").strip() == text]
    if len(hit) == 1:
        return hit[0]
    if len(hit) > 1:
        raise OpError(f"{len(hit)} items are called '{text}'; use an id.")
    for pack, entry in packs:
        if text in (entry.get("id"), entry.get("name")):
            raise OpError(f"'{text}' comes from the pack '{pack}', which is read-only: it can't be changed or removed "
                          "here.")
    names = ", ".join(str(e["id"]) for e in items) or "none"
    raise OpError(f"There is no item '{text}'. This project has: {names}.")


# --- the operations ----------------------------------------------------------------------------------------------
def _write_use(entry: Doc, use: str, amount: Any, slot: Any, retag: bool = True) -> None:
    """Put what ``use`` means on ``entry``: its effect, the tags a use sets (``retag``: when the use is new) and, worn,
    its slot."""
    effects = dict(entry["effects"]) if isinstance(entry.get("effects"), dict) else {}
    for key in set(_EFFECT.values()) - {_EFFECT.get(use)}:
        effects.pop(key, None)
    if use in _EFFECT:
        effects[_EFFECT[use]] = amount
    entry["effects"] = effects
    if retag:
        tags = [t for t in (entry.get("tags") or []) if isinstance(t, str) and t not in _MANAGED]
        entry["tags"] = [*tags, *_TAGS[use]]
    if use == "worn":
        entry["slot"] = slot
    else:
        entry.pop("slot", None)


def add_item_to(doc: Doc, name: Any, use: Any = "nothing", amount: Any = _UNSET, slot: Any = _UNSET,
                carry: Any = _UNSET, description: Any = "", picture: Any = None, *, root: Path | None = None,
                packs: Collection[Doc] = ()) -> tuple[Doc, str]:
    """``doc`` with a new item last, and its id (made from the name, one no item has: the pack's too)."""
    out = copy.deepcopy(doc)
    name, use = _name(name), _use(use)
    _name_free(out, name, None, packs)
    if amount is _UNSET:
        amount = _AMOUNT.get(use)
    elif use not in _EFFECT:
        raise OpError("amount only goes with eat/drink (heals), a weapon (attack) or worn (defence).")
    if use in _EFFECT:
        _check_amount(use, amount)
    if slot is not _UNSET and use != "worn":
        raise OpError("slot only goes with worn items.")
    carry = (1 if use in ("weapon", "worn") else CARRY) if carry is _UNSET else _carry(carry)
    entry: Doc = {"id": _unique_id(name, {str(e.get("id")) for e in [*_items(out), *packs]}), "name": name,
                  "description": str(description or ""), "icon": _picture(root, picture), "stackable": carry > 1,
                  "max_stack": carry, "tags": [], "effects": {}}
    _write_use(entry, use, amount, "armor" if slot is _UNSET else _slot(slot))
    out.setdefault("items", []).append(entry)
    return out, str(entry["id"])


def _check_amount(use: str, amount: Any) -> None:
    value = _number(amount, _AMOUNT_NAME[use])
    if use == "heal" and value <= 0:
        raise OpError("Heals must be above 0 (the health an item gives back).")


def set_item_in(doc: Doc, ref: Any, *, name: Any = _UNSET, use: Any = _UNSET, amount: Any = _UNSET,
                slot: Any = _UNSET, carry: Any = _UNSET, description: Any = _UNSET, picture: Any = _UNSET,
                root: Path | None = None, packs: Collection[tuple[str, Doc]] = ()) -> Doc:
    """``doc`` with the settings given changed on the item ``ref`` names (the rest as it was). Never its id."""
    out = copy.deepcopy(doc)
    entry = find_item(out, ref, packs)
    if name is not _UNSET:
        _name_free(out, _name(name), entry, [e for _p, e in packs])
        entry["name"] = _name(name)
    if description is not _UNSET:
        entry["description"] = str(description or "")
    if picture is not _UNSET:
        entry["icon"] = _picture(root, picture)
    if carry is not _UNSET:
        entry["max_stack"], entry["stackable"] = _carry(carry), _carry(carry) > 1
    if (use, amount, slot) != (_UNSET, _UNSET, _UNSET):
        was, view = use_of(entry), item_view(entry)
        now = was if use is _UNSET else _use(use)
        if amount is not _UNSET and now not in _EFFECT:
            raise OpError("amount only goes with eat/drink (heals), a weapon (attack) or worn (defence).")
        if slot is not _UNSET and now != "worn":
            raise OpError("slot only goes with worn items.")
        keep = view["amount"] if now == was else None
        value = amount if amount is not _UNSET else (keep if keep is not None else _AMOUNT.get(now))
        if now in _EFFECT:
            _check_amount(now, value)
        _write_use(entry, now, value, _slot(slot) if slot is not _UNSET else (view["slot"] or "armor"), now != was)
    return out


def remove_item_from(doc: Doc, ref: Any, uses: list[Doc], packs: Collection[tuple[str, Doc]] = ()) -> Doc:
    """``doc`` without the item ``ref`` names; refused, with the list of places, while a room still uses it."""
    out = copy.deepcopy(doc)
    entry = find_item(out, ref, packs)
    where = list(dict.fromkeys(u["place"] for u in uses if u["item"] == entry["id"]))
    if where:
        raise OpError(f"'{entry.get('name') or entry['id']}' is still used in: {'; '.join(where)}. It wasn't removed: "
                      "take it out of those first, or change what they use.")
    out["items"] = [e for e in out["items"] if e is not entry]
    return out


# --- where items are used, and what looks wrong -----------------------------------------------------------------
def _ids(value: Any) -> list[tuple[str, int]]:
    """Item ids named by authored data (an id, ``{"id", "count"}`` or a list of these): malformed ones are skipped."""
    pairs: list[tuple[str, int]] = []
    for entry in value if isinstance(value, list) else ([] if value is None else [value]):
        try:
            pairs += parse_item_specs(entry)
        except ValueError:
            continue
    return pairs


def item_uses(rooms: dict[str, Doc], labels: dict[str, str]) -> list[Doc]:
    """Every place a room names an item, as ``{"item", "place", "who", "kind", "count"}``: the answers that give, take or
    ask for it, shops, drops, chests and pickups."""
    found: list[Doc] = []

    def add(item: Any, label: str, who: str, how: str, kind: str, count: int = 1) -> None:
        if isinstance(item, str) and item.strip():
            found.append({"item": item.strip(), "place": f"{label}: {who}{how}", "who": f"{label}: {who}", "kind": kind,
                          "count": count})

    for key, room in rooms.items():
        label = labels.get(key) or key
        for entity in room.get("entities") or []:
            if not isinstance(entity, dict) or not isinstance(entity.get("behaviour_config"), dict):
                continue
            who, config = str(entity.get("name") or entity.get("id") or "an object"), entity["behaviour_config"]
            dialogue = config.get("Dialogue")
            graph = dialogue.get("dialogue") if isinstance(dialogue, dict) else None
            nodes = graph.get("nodes") if isinstance(graph, dict) else None
            for node in (nodes.values() if isinstance(nodes, dict) else ()):
                for choice in (node.get("choices") or []) if isinstance(node, dict) else ():
                    if isinstance(choice, dict):
                        for field, kind in (("give_item", "gives"), ("take_item", "asks"), ("require_items", "asks")):
                            for item, count in _ids(choice.get(field)):
                                add(item, label, who, "'s answer", kind, count)
            shop = config.get("Vendor")
            for row in (shop.get("stock") or []) if isinstance(shop, dict) and isinstance(shop.get("stock"), list) else ():
                add(row.get("item_id") if isinstance(row, dict) else None, label, who, "'s shop", "sells")
            loot = config.get("DropTable")
            for row in (loot.get("drops") or []) if isinstance(loot, dict) and isinstance(loot.get("drops"), list) else ():
                add(row.get("item_id") if isinstance(row, dict) else None, label, who, "'s loot", "drops")
            pickup = config.get("PickupCollectible")
            if isinstance(pickup, dict):
                add(pickup.get("item_id"), label, who, " (a pickup)", "gives")
            chest = config.get("InventoryHolder")
            for row in (chest.get("items") or []) if isinstance(chest, dict) and isinstance(chest.get("items"), list) else ():
                add(row.get("id") if isinstance(row, dict) else row, label, who, "'s chest", "holds")
    return found


def item_warnings(items: Collection[Doc], uses: list[Doc]) -> list[str]:
    """What looks wrong about how rooms use ``items`` (the project's entries), in plain words. Never a refusal."""
    known = {str(e.get("id")): e for e in items if isinstance(e, dict)}
    out: list[str] = []
    for use in uses:
        entry = known.get(use["item"])
        if entry is None:
            out.append(f"{use['place']} names the item '{use['item']}', but this project has no such item.")
        elif use["kind"] == "asks" and use["count"] > carry_of(entry):
            out.append(f"{use['who']} asks for {entry.get('name') or entry.get('id')} x{use['count']}, but only "
                       f"{carry_of(entry)} can be carried.")
    return list(dict.fromkeys(out))
