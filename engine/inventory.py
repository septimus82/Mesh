"""Inventory and item database helpers for Mesh Engine."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, Tuple, cast

from .logging_tools import get_logger

_LOG = get_logger("engine.inventory")
_ITEM_DB_CACHE: "ItemDatabase | None" = None  # (cleared when the project changes: engine.paths.pin_config/reset)
_WARNED_MISSING: set[str] = set()


def load_item_database(root: str | Path | None = None) -> "ItemDatabase":
    """The game's item database. A project without ``assets/data/items.json`` has no items: an empty database and
    one warning, never an error (#652, owner decision D7), so every grant refuses its unknown item. That empty answer
    isn't cached: the file is read once it exists."""
    global _ITEM_DB_CACHE
    if _ITEM_DB_CACHE is not None:
        return _ITEM_DB_CACHE
    try:
        db = ItemDatabase.load(root)
    except FileNotFoundError as exc:
        if str(exc) not in _WARNED_MISSING:
            _WARNED_MISSING.add(str(exc))
            _LOG.warning("%s: this game has no items, so pickups, shops and drops of items are refused "
                         "(create the file to add items)", exc)
        return ItemDatabase({})
    _ITEM_DB_CACHE = db
    return db


def install_item_database(db: "ItemDatabase | None") -> None:
    """Make ``db`` the game's item database (None: read the project's file again): Mesh Studio's play-test and its rooms
    use the items as edited, saved or not (``Project.data``). Cleared with the rest when the project changes."""
    global _ITEM_DB_CACHE
    _ITEM_DB_CACHE = db


def clear_item_database_cache() -> None:
    """Clear cached item definitions; existing Vendor instances keep stored references until rebuilt."""
    global _ITEM_DB_CACHE
    _ITEM_DB_CACHE = None


@dataclass(slots=True)
class ItemDefinition:
    id: str
    name: str
    description: str
    icon: str | None
    stackable: bool
    max_stack: int
    tags: list[str]
    effects: dict[str, Any]
    # Equipment: the slot (or slot kind) it goes in, default the first slot whose kind is one of its tags; and the
    # slots it occupies as well, e.g. a two-handed weapon blocks ["offhand"].
    slot: str | None = None
    blocks: list[str] = field(default_factory=list)
    # Pictures drawn over the player while equipped: {body sheet path, as the Animator clip names it: layer sheet path}.
    layers: dict[str, str] = field(default_factory=dict)


def heal_effect(effects: dict[str, Any]) -> float | None:
    """How much health using an item with ``effects`` gives back: its ``heal``, a number above 0; else None."""
    heal = effects.get("heal")
    return heal if isinstance(heal, (int, float)) and not isinstance(heal, bool) and 0 < heal < math.inf else None


def _layers(raw: Any) -> dict[str, str]:
    """An item's ``layers`` mapping, its malformed entries left out (item_editor_model.validate_item names them)."""
    if not isinstance(raw, dict):
        return {}
    return {k.strip(): v.strip() for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)
            and k.strip() and v.strip()}


class ItemDatabase:
    def __init__(self, items: Dict[str, ItemDefinition]) -> None:
        self.items = items

    @classmethod
    def load(cls, root: str | Path | None = None) -> "ItemDatabase":
        """The items of the project at ``root``; by default the game project's (engine.paths.project_root), never
        the bare current folder's (#623)."""
        from engine.paths import project_root  # noqa: PLC0415

        data_path = Path(root or project_root()) / "assets" / "data" / "items.json"
        if not data_path.exists():
            raise FileNotFoundError(f"Item database not found at {data_path}")
        return cls.from_document(json.loads(data_path.read_text(encoding="utf-8")))

    @classmethod
    def from_document(cls, raw: Any) -> "ItemDatabase":
        """The items an items document holds (what ``load`` reads from the file; Mesh Studio's unsaved items too)."""
        entries = raw.get("items", []) if isinstance(raw, dict) else []
        items: Dict[str, ItemDefinition] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            item_id = str(entry.get("id", "")).strip()
            if not item_id:
                continue
            if item_id in items:
                raise ValueError(f"Duplicate item id '{item_id}' in items.json")
            stackable = bool(entry.get("stackable", False))
            max_stack = int(entry.get("max_stack", 99 if stackable else 1))
            items[item_id] = ItemDefinition(
                id=item_id,
                name=str(entry.get("name") or item_id),
                description=str(entry.get("description") or ""),
                icon=str(entry.get("icon")) if entry.get("icon") else None,
                stackable=stackable,
                max_stack=max(1, max_stack),
                tags=[str(tag) for tag in entry.get("tags", []) if str(tag).strip()],
                effects=dict(entry.get("effects", {})) if isinstance(entry.get("effects"), dict) else {},
                slot=str(entry["slot"]).strip().lower() if str(entry.get("slot") or "").strip() else None,
                blocks=[str(b).strip().lower() for b in entry.get("blocks", []) if str(b).strip()]
                if isinstance(entry.get("blocks"), list) else [],
                layers=_layers(entry.get("layers")),
            )
        return cls(items)

    def get(self, item_id: str) -> ItemDefinition | None:
        return self.items.get(item_id)

    def suggest(self, target: str) -> str | None:
        from difflib import get_close_matches

        if not target:
            return None
        matches = get_close_matches(target.lower(), [key.lower() for key in self.items], n=1, cutoff=0.65)
        if matches:
            lookup = {key.lower(): key for key in self.items}
            return lookup[matches[0]]
        return None


@dataclass
class Inventory:
    state_bucket: Dict[str, Any]

    def __post_init__(self) -> None:
        items = self.state_bucket.setdefault("items", {})
        if not isinstance(items, dict):
            items = {}
            self.state_bucket["items"] = items
        self._state = items

    @staticmethod
    def _max_stack(item_id: str) -> int | None:
        """How many of ``item_id`` one inventory can hold; None for an id the item database does not know."""
        item = load_item_database().get(item_id)
        if item is None:
            return None
        return item.max_stack if item.stackable else 1

    def can_add(self, item_id: str, count: int = 1) -> bool:
        """True when ``add_item(item_id, count)`` would add all ``count`` items (known id, room in the stack)."""
        max_stack = self._max_stack(item_id)
        return count > 0 and max_stack is not None and self.get_count(item_id) + count <= max_stack

    def refusal(self, item_id: str, count: int = 1) -> str | None:
        """Why ``add_item(item_id, count)`` can't add all ``count`` items, for the player; None when it can."""
        if count <= 0 or self.can_add(item_id, count):
            return None
        item = load_item_database().get(item_id)
        if item is None:
            return f"Unknown item '{item_id}' (not in assets/data/items.json)"
        return f"Can't carry any more {item.name}"

    def add_item(self, item_id: str, count: int = 1) -> bool:
        if count <= 0:
            return False
        max_stack = self._max_stack(item_id)
        if max_stack is None:
            return False
        bucket = int(self._state.get(item_id, 0))
        new_total = min(max_stack, bucket + count)
        self._state[item_id] = new_total
        return new_total > bucket

    def remove_item(self, item_id: str, count: int = 1) -> bool:
        if count <= 0:
            return False
        current = int(self._state.get(item_id, 0))
        if current <= 0:
            return False
        remaining = max(0, current - count)
        if remaining <= 0:
            self._state.pop(item_id, None)
        else:
            self._state[item_id] = remaining
        return True

    def get_count(self, item_id: str) -> int:
        return int(self._state.get(item_id, 0))

    def has_item(self, item_id: str, count: int = 1) -> bool:
        return self.get_count(item_id) >= max(1, count)

    def list_items(self) -> Iterator[Tuple[str, int]]:
        for item_id, amount in sorted(self._state.items()):
            yield item_id, int(amount)

    def clear(self) -> None:
        self._state.clear()


def parse_item_specs(value: Any) -> list[tuple[str, int]]:
    """Items named in authored data as ``(item_id, count)``: an item id, ``{"id": "rope", "count": 2}`` (count
    optional, default 1) or a list of those. ``None`` is no items; anything else malformed raises ValueError."""
    if value is None:
        return []
    out: list[tuple[str, int]] = []
    for entry in value if isinstance(value, list) else [value]:
        raw_id, raw_count = (entry.get("id"), entry.get("count", 1)) if isinstance(entry, dict) else (entry, 1)
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"an item needs an id (a name, or {{\"id\": \"rope\", \"count\": 2}}), not {entry!r}")
        if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 1:
            raise ValueError(f"item '{raw_id}': count must be a whole number of at least 1, not {raw_count!r}")
        out.append((raw_id.strip(), raw_count))
    return out


def get_inventory_bucket(game_state_values: Dict[str, Any]) -> Dict[str, Any]:
    return cast(Dict[str, Any], game_state_values.setdefault("inventory", {}))


def get_or_create_inventory(game_state_values: Dict[str, Any]) -> Inventory:
    bucket = get_inventory_bucket(game_state_values)
    return Inventory(bucket)
