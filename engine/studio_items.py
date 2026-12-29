"""Mesh Studio's items: picked by name and picture wherever something names one, never typed as an id.

One picker (``open_picker``, the right panel "pick_item"): a search box, the project's items with their pictures, and
"+ New item", which makes one on the spot; the new item and what it was made for are one undo step. The rows that use
it: a conversation answer's (takes, gives, costs gold, must have), a pickup's, a chest's, a shop's (what, price, how many
are left) and what an enemy drops (what or how much gold, how often, from how many to how many) in Behaviours, and what
the conversation tester pretends the player has.

The Items panel (``open_items``, from the Objects tools) lists the project's items in that same picker; a click opens an
item's form (the panel "item"): name, picture, what it is for, how strong, where it is worn, how many can be carried,
where it is used, put one in this room, delete.

Every edit is an ``engine.project_ops`` one through Studio's ``_edit``, or ``Project``'s ``add_item``, ``set_item`` or
``remove_item`` (what an AI's edits run). An entry a row can't
show is named ("made in the file") and stays as it is; an entry that is shown keeps whatever else it holds. A number that
can't work is refused beside its box, and stays there to correct.

Owned by the Studio (``Studio.item_forms``); the Studio members it uses are pinned in ``tests/test_studio_units.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from engine import project_ops as ops
from engine.behaviours.dialogue import parse_counter_amounts
from engine.combat_model import drop_odds
from engine.game_state_controller import slot_kind
from engine.prefabs import with_prefab
from engine.project_data import DATA_FILES, ITEMS
from engine.project_data import entries as entries_of
from engine.studio_inspector import LazyRow, _short
from engine.studio_ui import C_ERROR, C_MUTED, C_WARN, S_ACTIVE, S_BUTTON, S_DANGER, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_inspector import Rows

Doc = dict[str, Any]
Box = tuple[str, str, str, Callable[[str], object], int]  # (key, words before it, value, commit, width)
LIMIT = 1_000_000  # (a bigger number is a slip of the keyboard, as for the items themselves)
LABEL_W = 84  # an item row's label
USE_TITLES = {"nothing": "Just an item", "heal": "Eat/drink", "weapon": "Weapon", "worn": "Worn"}
USE_STARTS = {"nothing": "Up to 99 can be carried.", "heal": "Gives 5 health back. Up to 99 can be carried.",
              "weapon": "Attack 5. One can be carried.", "worn": "Defence 2, worn as armor. One can be carried."}
EFFECTS = {"heal": ("heal", "Heals"), "weapon": ("damage", "Attack"), "worn": ("defense", "Defence")}  # by use
SHOWN = {"id", "name", "description", "icon", "stackable", "max_stack", "slot", "tags", "effects"}  # what the form shows, or More names
IN_FILE = "made in the file, kept as it is"


@dataclass(frozen=True)
class Shape:
    """How a list of items is written: the keys that may hold the id and the amount (a new entry uses the first)."""
    ids: tuple[str, ...]
    counts: tuple[str, ...]


ANSWER = Shape(("id",), ("count",))  # an answer's give_item, take_item, require_items (engine.inventory.parse_item_specs)
CHEST = Shape(("id", "item", "item_id"), ("amount", "count"))  # what InventoryHolder reads


def _list_of(raw: Any, shape: Shape) -> list[Any] | None:
    """``raw`` as a list of entries, in every form the game reads; None: something else (only the file can say what)."""
    if raw in (None, "", {}):
        return []
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) or (isinstance(raw, dict) and any(key in raw for key in shape.ids)):
        return [raw]
    if isinstance(raw, dict) and shape is CHEST:  # ({"rope": 2})
        return [{"id": item, "amount": count} for item, count in raw.items()]
    return None


def _read(entry: Any, shape: Shape) -> tuple[str, int] | None:
    """``(item id, how many)`` of one entry; None when a row can't show it."""
    count: Any = 1
    item = entry
    if isinstance(entry, dict):
        item = next((entry[key] for key in shape.ids if entry.get(key)), None)
        count = next((entry[key] for key in shape.counts if key in entry), 1)
    whole = isinstance(count, int) and not isinstance(count, bool) and count >= 1
    return (item.strip(), count) if isinstance(item, str) and item.strip() and whole else None


def _with(entry: Any, shape: Shape, item: str | None = None, count: int | None = None) -> Any:
    """``entry`` with another item or amount, whatever else it holds kept."""
    out = dict(entry) if isinstance(entry, dict) else {shape.ids[0]: entry}
    if item is not None:
        out[next((key for key in shape.ids if entry.get(key)), shape.ids[0]) if isinstance(entry, dict) else shape.ids[0]] = item
    if count is not None:
        out[next((key for key in shape.counts if key in out), shape.counts[0])] = count
    return out[shape.ids[0]] if set(out) == {shape.ids[0]} else out


def _needs(choice: Doc) -> dict[str, float] | None:
    """The counters an answer needs, as the game reads them; None when it can't."""
    try:
        return parse_counter_amounts(choice.get("require_counters"))
    except ValueError:
        return None


def gold_cost(choice: Doc) -> tuple[int, str]:
    """``(what the answer costs in gold, "")``: it needs that much and takes it. 0 when it costs nothing, or when its gold
    is set in another way, which the second value then says."""
    counters = _needs(choice)
    if counters is None:
        return 0, f"What it needs is {IN_FILE}. A number here replaces it."
    needs = counters.get("gold")
    steps = choice.get("inc_counters")
    takes = steps.get("gold") if isinstance(steps, dict) else None
    if needs is None and (takes is None or (isinstance(takes, (int, float)) and takes > 0)):
        return 0, ""
    if isinstance(takes, (int, float)) and needs == -takes and needs >= 1 and float(needs).is_integer():
        return int(needs), ""
    said = [f"needs {needs:g} gold" if needs is not None else "", f"changes gold by {takes}" if takes is not None else ""]
    return 0, f"It {' and '.join(s for s in said if s)} (set in the file or under Counts up). A number here sets both."


def _number(value: Any, whole: bool = True) -> bool:
    """Whether a file's ``value`` is a number a box can show (no true or false, nor one too big to be meant)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) <= 1e15 and (
        not whole or float(value).is_integer())


def stock_of(entry: Any) -> tuple[str, int, int | None] | None:
    """``(item id, price, how many are left)`` of one thing a shop sells (None left: it never runs out); None when a row
    can't show it."""
    if not isinstance(entry, dict) or not isinstance(entry.get("item_id"), str) or not entry["item_id"].strip():
        return None
    price, left = entry.get("price", 0), entry.get("quantity", -1)
    if not _number(price) or price < 0 or not _number(left):
        return None
    return entry["item_id"].strip(), int(price), int(left) if left >= 0 else None


def drop_of(entry: Any) -> tuple[str | int, float, int, int] | None:
    """``(item id, or an amount of gold, chance in percent, fewest, most)`` of one thing dropped, as the game rolls it
    (``combat_model.drop_odds``); None when a row can't show it."""
    if not isinstance(entry, dict) or not all(_number(entry[key], key != "chance") for key in (
            "chance", "quantity", "min_quantity", "max_quantity") if entry.get(key) not in (None, "")):
        return None
    chance, low, high = drop_odds(entry)
    item, gold = entry.get("item_id"), entry.get("gold")
    if isinstance(item, str) and item.strip() and gold is None and low >= 0:
        return item.strip(), round(chance * 100, 4), low, high
    if not item and gold is not None and _number(gold) and gold >= 0 and (low, high) == (1, 1):
        return int(gold), round(chance * 100, 4), 1, 1
    return None


class ItemForms:
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self.pick: Doc | None = None  # the picker: {"title", "choose": callback(item id) -> bool, "back": panel, "scroll"}
        self.query = ""
        self.new: Doc | None = None  # the item being made in it: {"name", "use", "why": what refuses it}
        self._shown: tuple[Rows, int, int] | None = None  # the picker's rows, where its list starts, its width
        self.item: str | None = None  # the item whose form is open (its id)
        self.asking: tuple[str, str] | None = None  # a change of use that would lose something: the use, what is lost
        self.refused = ""  # why it wasn't deleted, or put in the room
        self.last: tuple[str, int] = ("", 0)  # what the list was searched for and scrolled to when an item was opened

    # ---------------------------------------------------------------- the project's items
    def _items(self) -> tuple[list[Doc], str]:
        """The project's items by name, and why there are none when the file can't be read."""
        try:
            found = entries_of(self.studio.project.data_document(ITEMS), DATA_FILES[ITEMS])
        except ops.OpError as err:
            return [], str(err)
        return sorted(found, key=lambda e: str(e.get("name") or e["id"]).casefold()), ""

    def name(self, item: str) -> str:
        """What people call the item (its id when the project has no such item)."""
        return next((str(e.get("name") or item) for e in self._items()[0] if e["id"] == item), item)

    def _known(self, item: str) -> bool:
        items, why = self._items()
        return bool(why) or any(e["id"] == item for e in items)  # (a file that can't be read says nothing against it)

    def _warnings(self, rows: Rows, who: str, kind: str, item: str, count: int, width: int) -> None:
        items, why = self._items()
        use = {"item": item, "place": who, "who": who, "kind": kind, "count": count}
        for text in [] if why else ops.item_warnings(items, [use]):
            rows.add(self.studio._label(text, color=C_WARN, size=9, width=width))

    # ---------------------------------------------------------------- boxes
    def _refused(self, rows: Rows, key: str, width: int) -> None:
        """Under a box's row: why what is typed in it was refused."""
        why = self.studio.why_refused(key)
        if why:
            rows.anchor("refused")  # (Studio scrolls it into view)
            rows.add(self.studio._label(why, color=C_ERROR, size=9, width=width))

    def _whole(self, text: str, what: str, low: int = 1) -> int | None:
        """The whole number typed, from ``low`` up; None once said why not."""
        value = text.strip()
        if value.isdecimal() and value.isascii() and low <= int(value) <= LIMIT:
            return int(value)
        self.studio._say(f"{what} must be a whole number from {low} to {LIMIT:,}, like {max(low, 5)}.", ok=False)
        return None

    # ---------------------------------------------------------------- rows of items
    def _entry_row(self, rows: Rows, label: str, shown: tuple[str, int] | None, key: str, width: int, who: str, kind: str, *,
                   pick: Callable[[str], bool], amount: Callable[[int], object] | None, remove: Callable[[], object]) -> None:
        """One item: what it is (a click picks another), how many (``amount``) and the bin."""
        studio = self.studio
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label(label, color=C_MUTED, size=10, width=LABEL_W))
        room = width - LABEL_W - 4 - 34
        if shown is None:
            row.add(studio._label(IN_FILE.capitalize(), color=C_WARN, size=9, width=room))
        else:
            item, count = shown
            known = self._known(item)
            row.add(studio._button(_short(self.name(item), 21 if amount else 30),
                                   partial(self.open_picker, f"{label.strip()}: which item?", pick),
                                   width=room - (62 if amount else 0), style=S_BUTTON if known else S_DANGER))
            if amount is not None:
                row.add(studio._label("x", color=C_MUTED, size=10, width=10))

                def commit(text: str) -> None:
                    number = self._whole(text, "How many")
                    if number is not None and number != count:
                        amount(number)
                    elif number is not None:
                        studio._rebuild()  # ("05": the number it had)
                row.add(studio._field(str(count), commit, width=44, key=key, number=True))
        row.add(studio._button("", remove, width=30, style=S_DANGER, icon="trash-2"))
        rows.add(row)
        self._refused(rows, key, width)
        if shown is not None:
            self._warnings(rows, who, kind, *shown, width)

    def item_list(self, rows: Rows, label: str, read: Callable[[], Any], put: Callable[[list[Any]], bool], key: str,
                  width: int, who: str, kind: str, shape: Shape = ANSWER, counted: bool = True) -> None:
        """A list of items and (``counted``) how many of each: ``read`` is the list now, ``put`` writes another."""
        entries = _list_of(read(), shape)
        rest = entries or []

        def change(index: int, *item: Any) -> bool:
            before = _list_of(read(), shape) or []  # (as it is when chosen, not as it was when the row was made)
            now = list(before)
            now[index:index + 1] = [_with(now[index], shape, *item)] if item and index < len(now) else [i for i in item[:1] if i]
            if now == before:  # (the item it was: nothing to undo)
                self.studio._rebuild()
                return True
            return put(now)

        for i, entry in enumerate(rest):
            self._entry_row(rows, label if i == 0 else "", _read(entry, shape), f"{key}_{i}", width, who, kind,
                            pick=partial(change, i), amount=partial(change, i, None) if counted else None,
                            remove=partial(change, i))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(self.studio._label("" if rest else label, color=C_MUTED, size=10, width=LABEL_W))
        if entries is None:
            row.add(self.studio._label(IN_FILE.capitalize(), color=C_WARN, size=9, width=width - LABEL_W - 4 - 34))
            row.add(self.studio._button("", partial(put, []), width=30, style=S_DANGER, icon="trash-2"))
            rows.add(row)
            return
        row.add(self.studio._button("+ Another item" if rest else "+ Item", partial(
            self.open_picker, f"{label.strip()}: which item?", lambda item: change(len(rest), item)), width=120))
        rows.add(row)

    # ---------------------------------------------------------------- a conversation's answer
    def _answer(self, target: str, node_id: str, index: int) -> Doc:
        """The answer as the room has it now, whatever it holds ({} once it is gone)."""
        found: Any = self.studio._entity(target)
        for key in ("behaviour_config", "Dialogue", "dialogue", "nodes", node_id, "choices"):
            found = found.get(key) if isinstance(found, dict) else None
        choice = found[index] if isinstance(found, list) and index < len(found) else None
        return choice if isinstance(choice, dict) else {}

    def answer_rows(self, rows: Rows, target: str, node_id: str, index: int, choice: Doc, width: int) -> None:
        """What an answer takes, gives, costs and only needs to be carried."""
        studio = self.studio

        def one(label: str, field: str, kind: str) -> None:
            self.item_list(rows, label, lambda: self._answer(target, node_id, index).get(field), lambda entries: studio._edit(
                lambda s: ops.set_choice(s, target, node_id, index, **{field: entries}), "Answer changed."),
                f"choice_{field}", width, "This answer", kind)

        one("    Takes", "take_item", "asks")
        one("    Gives", "give_item", "gives")
        cost, note = gold_cost(self._answer(target, node_id, index))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label("    Costs gold", color=C_MUTED, size=10, width=LABEL_W))
        row.add(studio._field(str(cost or ""), partial(self._set_cost, target, node_id, index), width=80, key="choice_gold", number=True))
        rows.add(row)
        self._refused(rows, "choice_gold", width)
        others = [f"{k} {v:g}" for k, v in (_needs(choice) or {}).items() if k != "gold"]
        for line in (note, f"It also needs {', '.join(others)} ({IN_FILE})." if others else ""):
            if line:
                rows.add(studio._label(line, color=C_WARN if line == note else C_MUTED, size=9, width=width))
        one("    Must have", "require_items", "asks")
        if choice.get("require_items"):
            rows.add(studio._label("Must have: only asked for, the player keeps it.", color=C_MUTED, size=9, width=width))

    def _set_cost(self, target: str, node_id: str, index: int, text: str) -> None:
        """The answer needs this much gold and takes it: ``require_counters`` and ``inc_counters``, the other counters kept."""
        choice = self._answer(target, node_id, index)
        cost = self._whole(text or "0", "What it costs", 0)
        if cost is None:
            return
        changes = choice.get("inc_counters")
        if changes and not isinstance(changes, dict):
            self.studio._say(f"What it counts up is {IN_FILE}. Type it anew in Counts up first.", ok=False)
            return
        steps = dict(changes or {})
        gives = steps.get("gold")
        if cost and isinstance(gives, (int, float)) and gives > 0:
            self.studio._say(f"This answer gives {gives:g} gold (under Counts up). Take that out first.", ok=False)
            return
        kept = {k: v for k, v in (_needs(choice) or {}).items() if k != "gold"}  # (what else it needs stays)
        steps.pop("gold", None)
        if cost:
            kept["gold"], steps["gold"] = cost, -cost
        self.studio._edit(lambda s: ops.set_choice(s, target, node_id, index, require_counters=kept, add_counters=steps),
                          f"It costs {cost} gold." if cost else "It costs no gold.")

    def counters_text(self, choice: Doc) -> str:
        """The answer's counter changes as "Counts up" shows them: what it costs in gold has a box of its own."""
        paid = gold_cost(choice)[0]
        return ", ".join(f"{k}" if float(v) == 1 else f"{k}{'+' if float(v) > 0 else ''}{float(v):g}"
                         for k, v in (choice.get("inc_counters") or {}).items() if not (paid and k == "gold"))

    def set_counters(self, choice: Doc, save: Callable[..., object], text: str) -> None:
        paid = gold_cost(choice)[0]
        try:
            steps = ops.counter_steps(text)
        except ops.OpError as err:
            self.studio._say(str(err), ok=False)
            return
        if paid and "gold" in steps:
            self.studio._say("What it costs in gold is set in Costs gold. Take that out first to change gold here.", ok=False)
            return
        save(add_counters={**steps, "gold": -paid} if paid else steps)

    # ---------------------------------------------------------------- the conversation tester
    def pretend_rows(self, rows: Rows, talk: Doc, state: Doc, width: int) -> None:
        """What the pretend player carries, for a conversation that asks for items or gold. Nothing here is the game's."""
        choices = [c for node in talk["nodes"].values() for c in node.get("choices") or []]
        held: dict[str, int] = state.setdefault("items", {})
        if any(c.get(key) for c in choices for key in ("take_item", "give_item", "require_items")) or held:
            def put(entries: list[Any]) -> bool:
                held.clear()
                for item, count in filter(None, (_read(entry, ANSWER) for entry in entries)):
                    held[item] = held.get(item, 0) + count
                self.studio._rebuild()
                return True

            self.item_list(rows, "Pretend items", lambda: [{"id": item, "count": count} for item, count in held.items() if count],
                           put, "preview_items", width, "The player", "holds")
        if any("gold" in (_needs(c) or {}) for c in choices):
            def gold(text: str) -> None:
                amount = self._whole(text or "0", "Gold", 0)
                if amount is not None:
                    state.setdefault("counters", {})["gold"] = float(amount)
                    self.studio._rebuild()

            row = gui.UIBoxLayout(vertical=False, space_between=4)
            row.add(self.studio._label("Pretend gold", color=C_MUTED, size=10, width=LABEL_W))
            row.add(self.studio._field(f"{(state.get('counters') or {}).get('gold', 0):g}", gold, width=80, key="preview_gold", number=True))
            rows.add(row)
            self._refused(rows, "preview_gold", width)

    # ---------------------------------------------------------------- pickups and chests (Behaviours)
    def setting_row(self, rows: Rows, entity: Doc, behaviour: str, setting: str, label: str, width: int) -> bool:
        """The row of a behaviour setting that names an item; False: not one of those (Studio shows it as any other)."""
        shape = next((shape for name, shape, _how, _what in ops.ITEM_SETTINGS.get(behaviour, ()) if name == setting), None)
        if behaviour == "PickupCollectible" and setting == "item_amount":
            return True  # (beside its item)
        if shape in (None, "dialogue"):  # (a conversation has its own tab)
            return False
        target = entity["id"]
        if ops.setting_in_file(entity, behaviour, setting) is not None:
            rows.add(self.studio._label(f"{label}: {IN_FILE}.", color=C_WARN, size=9, width=width))
            return True

        def config() -> Doc:
            found = ((self.studio._entity(target) or {}).get("behaviour_config") or {}).get(behaviour)
            return found if isinstance(found, dict) else {}

        def put(name: str, value: Any) -> bool:
            if config().get(name) == value:  # (what it was: nothing to undo)
                self.studio._rebuild()
                return True
            return self.studio._edit(lambda s: ops.set_behaviour_param(s, target, behaviour, name, value), f"{label} changed.")

        key = f"param_{behaviour}_{setting}"
        if shape == "holder":
            self.item_list(rows, label, lambda: config().get(setting), partial(put, setting), key, width, "This object",
                           "gives", CHEST)
            return True
        if shape == "ids":
            self.item_list(rows, label, lambda: config().get(setting), partial(put, setting), key, width, "This shop's list",
                           "lists", counted=False)
            if setting == "sell_whitelist":  # (Vendor.get_sellable_items: of what it sells, never anything else)
                rows.add(self.studio._label("A shop only buys what it also sells above, for part of that price.", color=C_MUTED,
                                            size=9, width=width))
                stock = config().get("stock")
                sold = {entry[0] for entry in map(stock_of, stock) if entry} if isinstance(stock, list) else set()
                for bought in dict.fromkeys(e for e in _list_of(config().get(setting), ANSWER) or [] if isinstance(e, str)):
                    if bought not in sold:
                        rows.add(self.studio._label(f"{self.name(bought)} isn't for sale here, so this shop won't buy it.",
                                                    color=C_WARN, size=9, width=width))
            return True
        if behaviour in ("Vendor", "DropTable"):
            self._things(rows, label, lambda: config().get(setting), partial(put, setting), key, width, shop=behaviour == "Vendor")
            return True
        pickup = behaviour == "PickupCollectible"
        who = "This pickup" if pickup else "This chest"
        if not with_prefab(entity).get("sprite"):  # (engine.interaction: E doesn't reach an object that isn't drawn)
            rows.add(self.studio._label("It has no picture, so the player can't use it: choose one under Look.", color=C_WARN,
                                        size=9, width=width))
        item = config().get(setting)
        if not item:
            older = config().get("item") if pickup else None  # (its older name in the file: the game reads it when this one is empty)
            if older:
                rows.add(self.studio._label(f"It gives {self.name(str(older))}: {IN_FILE}. An item chosen here is given instead.",
                                            color=C_WARN, size=9, width=width))
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            row.add(self.studio._label(label, color=C_MUTED, size=10, width=LABEL_W))
            row.add(self.studio._button("Choose an item...", partial(self.open_picker, f"{who}: which item?",
                                                                     partial(put, setting)), width=width - LABEL_W - 4, style=S_ACTIVE))
            rows.add(row)
            return True
        shown = _read({"id": item, "count": config().get("item_amount", 1) if pickup else 1}, ANSWER)

        def clear() -> None:
            self.studio._edit(lambda s: ops.set_behaviour_param(s, target, behaviour, setting, ""), f"{label} taken out.")

        self._entry_row(rows, label, shown, key, width, who, "gives", pick=partial(put, setting),
                        amount=partial(put, "item_amount") if pickup else None, remove=clear)
        return True

    # ---------------------------------------------------------------- a shop's stock, an enemy's loot
    def _things(self, rows: Rows, label: str, read: Callable[[], Any], put: Callable[[list[Any]], bool], key: str, width: int,
                *, shop: bool) -> None:
        """What a shop sells, or what is dropped: two lines each, what it is and its numbers."""
        studio, raw = self.studio, read()
        entries = list(raw) if isinstance(raw, list) else []

        def change(index: int, **fields: Any) -> bool:
            """These fields of one thing (None: taken out), whatever else it holds kept; a new one at the end."""
            now = list(read() or [])
            old = now[index] if index < len(now) else {}
            now[index:index + 1] = [{k: v for k, v in {**old, **fields}.items() if v is not None or k not in fields}]
            if now == read():  # ("05": the number it had)
                studio._rebuild()
                return True
            return put(now)

        def now(index: int) -> Any:
            held = read() or []
            return held[index] if isinstance(held, list) and index < len(held) else None

        def picked(index: int, item: str) -> bool:
            return change(index, item_id=item)

        def remove(index: int) -> None:
            put([entry for i, entry in enumerate(read() or []) if i != index])

        for i, entry in enumerate(entries):
            title, name = label if i == 0 else "", f"{key}_{i}"
            sold, dropped = stock_of(entry) if shop else None, None if shop else drop_of(entry)
            what = sold[0] if sold else dropped[0] if dropped else None
            if isinstance(what, int):
                self._gold_row(rows, title, what, name, width, partial(change, i), partial(remove, i))
            else:
                self._entry_row(rows, title, None if what is None else (what, 1), name, width, "This shop" if shop else "This",
                                "sells" if shop else "drops", pick=partial(picked, i), amount=None,
                                remove=partial(remove, i))
            if sold:
                self._numbers(rows, name, width, [
                    ("price", "price", str(sold[1]), partial(self._set_whole, partial(change, i), "price", "The price", 0), 52),
                    ("left", "left", "unlimited" if sold[2] is None else str(sold[2]), partial(self._set_left, partial(change, i)), 84)])
            elif dropped:
                chance, low, high = dropped[1:]
                boxes: list[Box] = [("chance", "chance %", f"{chance:g}", partial(self._set_chance, partial(change, i)), 44)]
                if not isinstance(what, int):
                    boxes += [("from", "from", str(low), partial(self._set_span, partial(now, i), partial(change, i), True), 36),
                              ("to", "to", str(high), partial(self._set_span, partial(now, i), partial(change, i), False), 36)]
                self._numbers(rows, name, width, boxes)
                if chance == 0:
                    rows.add(studio._label("A chance of 0 never drops.", color=C_WARN, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label("" if entries else label, color=C_MUTED, size=10, width=LABEL_W))
        if raw and not isinstance(raw, list):
            row.add(studio._label(IN_FILE.capitalize(), color=C_WARN, size=9, width=width - LABEL_W - 4 - 34))
            row.add(studio._button("", partial(put, []), width=30, style=S_DANGER, icon="trash-2"))
            rows.add(row)
            return
        new: Doc = {"price": 10} if shop else {"chance": 1.0}
        row.add(studio._button("+ Another item" if entries else "+ Item", partial(
            self.open_picker, f"{label.strip()}: which item?", lambda item: change(len(entries), item_id=item, **new)), width=120))
        if not shop:
            row.add(studio._button("+ Gold", lambda: change(len(entries), gold=5, chance=1.0), width=80))
        rows.add(row)

    def _gold_row(self, rows: Rows, label: str, gold: int, key: str, width: int, change: Callable[..., bool],
                  remove: Callable[[], object]) -> None:
        studio = self.studio
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label(label, color=C_MUTED, size=10, width=LABEL_W))
        row.add(studio._label("Gold", size=10, width=40))
        row.add(studio._field(str(gold), partial(self._set_whole, change, "gold", "Gold", 1), width=width - LABEL_W - 4 - 34 - 44,
                              key=f"{key}_gold", number=True))
        row.add(studio._button("", remove, width=30, style=S_DANGER, icon="trash-2"))
        rows.add(row)
        self._refused(rows, f"{key}_gold", width)

    def _numbers(self, rows: Rows, key: str, width: int, boxes: list[Box]) -> None:
        """The second line of a thing sold or dropped: its boxes side by side."""
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(self.studio._label("", size=10, width=30))
        for name, words, value, commit, wide in boxes:
            row.add(self.studio._label(words, color=C_MUTED, size=10, width=7 * len(words) + 4))
            row.add(self.studio._field(value, commit, width=wide, key=f"{key}_{name}", number=True))
        rows.add(row)
        for name, *_rest in boxes:
            self._refused(rows, f"{key}_{name}", width)

    def _set_whole(self, change: Callable[..., bool], field: str, what: str, low: int, text: str) -> None:
        number = self._whole(text, what, low)
        if number is not None:
            change(**{field: number})

    def _set_left(self, change: Callable[..., bool], text: str) -> None:
        """How many of it the shop has; empty (or its word) for no end of them."""
        if text.strip().casefold() in ("", "unlimited"):
            change(quantity=None)
        elif text.strip().isdecimal() and 1 <= int(text) <= LIMIT:
            change(quantity=int(text))
        else:
            self.studio._say("How many are left must be a whole number from 1 up, or empty: it never runs out.", ok=False)

    def _set_chance(self, change: Callable[..., bool], text: str) -> None:
        try:
            chance = float(text.strip().removesuffix("%"))
        except ValueError:
            chance = -1.0
        if 0 <= chance <= 100:  # (nan is neither)
            change(chance=round(chance / 100, 6))
        else:
            self.studio._say("The chance must be a number from 0 to 100, like 12.5.", ok=False)

    def _set_span(self, now: Callable[[], Any], change: Callable[..., bool], first: bool, text: str) -> None:
        """From how many, or to how many, beside the other one as it is now (both typed one after the other arrive together,
        "from" first). A "from" past the "to" takes it along, as the first of two boxes typed; a "to" below the "from" can't
        be, and waits to be corrected. What was saved is said."""
        number, dropped = self._whole(text, "How many", 0 if first else 1), drop_of(now())
        if number is None or dropped is None:
            return
        _chance, low, high = dropped[1:]
        if not first and number < low:
            self.studio._say(f"It can't be from {low} to {number}: type a \"to\" of {low} or more, or a smaller \"from\".", ok=False)
            return
        low, high = (number, max(high, number)) if first else (low, number)
        if change(quantity=None, min_quantity=low, max_quantity=high):
            self.studio._say(f"It drops {low} to {high}." if low != high else f"It drops {low}.")

    # ---------------------------------------------------------------- the picker
    def open_picker(self, title: str, choose: Callable[[str], bool]) -> None:
        studio = self.studio
        self.pick = {"title": title, "choose": choose, "back": studio.panel, "scroll": studio.panel_scroll}
        self.query, self.new = "", None
        studio.panel, studio.panel_scroll, studio._focus_after_build = "pick_item", 0, "item_search"
        studio._rebuild()
        studio._say("Click an item, or type its name and press Enter for the first one listed. Esc goes back.")

    def leave(self) -> None:
        """Cancel, or Esc: out of the new item, else out of the picker, back to where it was opened; out of an item's
        form, back to the list."""
        if self.studio.panel == "item":
            self.asking, asked = None, self.asking
            if asked is None:
                self._list_again()
                return
        elif self.new is not None:
            self.new, self.studio._focus_after_build = None, "item_search"
        else:
            self._back()
        self.studio._rebuild()

    def _back(self) -> Doc:
        pick, self.pick, self.new = self.pick or {"back": "inspect", "scroll": 0, "choose": lambda item: True}, None, None
        self.studio.panel, self.studio.panel_scroll = pick["back"], pick["scroll"]
        return pick

    def _take(self, item: str) -> None:
        """The item picked, used where the picker was opened; refused there: back too, with the reason."""
        self.last = (self.query, self.studio.panel_scroll) if self.listing() else self.last
        if not self._back()["choose"](item):
            why = self.studio.message
            self.studio._rebuild()
            self.studio._say(why, ok=False)

    def take_first(self) -> None:
        """Enter in the search box: the first item listed, once something was searched for."""
        found = self._matches()[0]
        if self.query.strip() and found:
            self._take(found[0]["id"])

    def _matches(self) -> tuple[list[Doc], str]:
        items, why = self._items()
        query = self.query.strip().casefold()
        return [e for e in items if query in str(e.get("name") or "").casefold() or query in e["id"].casefold()], why

    def picker(self, rows: Rows, width: int) -> None:
        studio = self.studio
        pick = self.pick or {}
        rows.add(studio._label("New item" if self.new is not None else str(pick.get("title", "Which item?")), bold=True,
                               size=12, width=width))
        if self.new is not None:
            self._new_item(rows, self.new, width)
            return
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("+ New item", self._open_new, width=130))
        row.add(studio._button("Close" if self.listing() else "Cancel", self.leave, width=80))
        rows.add(row)
        search = studio._field(self.query, lambda v: None, width=width - 54, key="item_search")
        search.on_change = lambda _event: self._search(search.text)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label("Search", color=C_MUTED, size=10, width=50))
        row.add(search)
        rows.add(row)
        self._shown = (rows, len(rows.items), width)
        self._fill(rows, width)

    def _fill(self, rows: Rows, width: int) -> None:
        found, why = self._matches()
        if why:
            rows.add(self.studio._label(why, color=C_ERROR, size=10, width=width))
        elif not found:
            query = " ".join(self.query.split())
            rows.add(self.studio._label("No item is called that." if query else "This project has no items yet: make one.",
                                        color=C_MUTED, size=10, width=width))
            if query:
                rows.add(self.studio._button(f"+ Make \"{_short(query, 24)}\"", self._open_new, width=width, style=S_ACTIVE))
        names = [str(e.get("name") or e["id"]).casefold() for e in found]
        for entry, name in zip(found, names, strict=True):
            rows.add(LazyRow(32, partial(self._entry, entry, names.count(name) > 1, width)))

    def _entry(self, entry: Doc, twin: bool, width: int) -> Any:
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        space = gui.UISpace(width=32, height=32)
        if isinstance(entry.get("icon"), str) and entry["icon"]:
            self.studio._thumbs.append((space, str(self.studio.project.root / entry["icon"])))
        row.add(space)
        name = _short(str(entry.get("name") or entry["id"]), 34)
        row.add(self.studio._button(f"{name} ({entry['id']})" if twin else name,  # (two of one name: which is which)
                                    partial(self._take, entry["id"]), width=width - 38))
        return row

    def _search(self, text: str) -> None:
        """What is typed narrows the list at once: only the list's rows are made again, the box stays the one typed in."""
        studio, self.query = self.studio, text
        if self._shown is None:
            return
        rows, start, width = self._shown
        del rows.items[start:]
        self._fill(rows, width)
        studio.panel_scroll = 0
        field = studio._focusable["item_search"]
        at = field.caret.position
        if studio._rewindow("right"):
            field.activate()
            field.caret.position = at
        else:
            studio._focus_after_build = "item_search"
            studio._rebuild()

    # ---------------------------------------------------------------- an item made on the spot
    def _open_new(self) -> None:
        self.new = {"name": " ".join(self.query.split()), "use": "nothing", "why": ""}
        self.studio.panel_scroll, self.studio._focus_after_build = 0, "item_name"
        self.studio._rebuild()
        self.studio._say("Give it a name, choose what it is for, then click Make it. Esc goes back.")

    def _new_item(self, rows: Rows, form: Doc, width: int) -> None:
        studio = self.studio
        rows.add(studio._label("Name", color=C_MUTED))
        rows.add(studio._field(form["name"], self._set_name, width=width, key="item_name"))
        if form["why"]:
            rows.add(studio._label(form["why"], color=C_ERROR, size=9, width=width))
        rows.add(studio._label("What is it for?", color=C_MUTED))
        half = (width - 4) // 2
        uses = list(USE_TITLES.items())
        for pair in (uses[:2], uses[2:]):
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for use, title in pair:
                row.add(studio._button(title, partial(self._set_use, use), width=half,
                                       style=S_ACTIVE if form["use"] == use else S_BUTTON))
            rows.add(row)
        rows.add(studio._label(USE_STARTS[form["use"]], color=C_MUTED, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("Make it", self._make, width=110, style=S_ACTIVE))
        row.add(studio._button("Back", self.leave, width=80))
        rows.add(row)

    def _set_name(self, text: str) -> None:
        """The name typed, checked as leaving any box checks it (the item isn't made yet)."""
        if self.new is None:
            return
        self.new["name"], self.new["why"] = text, ""
        try:
            ops.add_item_to(self.studio.project.data_document(ITEMS), text)
        except ops.OpError as err:
            self.new["why"] = str(err)
        self.studio._rebuild()

    def _set_use(self, use: str) -> None:
        if self.new is not None:
            self.new["use"] = use
        self.studio._rebuild()

    def _make(self) -> None:
        """Make the item and use it where the picker was opened: both or neither, one undo step."""
        studio, form, pick = self.studio, self.new, self.pick
        if form is None or pick is None:
            return
        try:
            with studio.project.transaction():
                made = studio.project.add_item(form["name"], form["use"])
                self._back()
                if not pick["choose"](made):
                    raise ops.OpError(studio.message)
        except ops.OpError as err:
            self.pick, self.new = pick, {**form, "why": str(err)}
            studio.panel, studio.panel_scroll, studio._focus_after_build = "pick_item", 0, "item_name"
            studio._rebuild()
            studio._say(str(err), ok=False)
            return
        studio._rebuild()  # (Undo and Save know of the step only now)
        studio._say(f"New item: {self.name(made)}. {USE_STARTS[form['use']]}")

    # ---------------------------------------------------------------- the Items panel
    def listing(self) -> bool:
        """Whether the picker open is the Items panel's list."""
        return self.studio.panel == "pick_item" and (self.pick or {}).get("choose") == self.open_item

    def open_items(self) -> None:
        """The Items button: the project's items, or (it is a switch, as Flags is) closed again."""
        if self.listing() or self.studio.panel == "item":
            self._back()
            self.studio._rebuild()
            return
        self._list_items()

    def _list_items(self) -> None:
        self.open_picker("Items", self.open_item)
        if self.pick is not None:
            self.pick["back"], self.pick["scroll"] = "inspect", 0
        self.studio._say("Click an item to change it. Esc closes the list.")

    def _list_again(self) -> None:
        """From an item back to the list as it was left: the same search, the same place."""
        query, scroll = self.last
        self._list_items()
        self.query, self.studio.panel_scroll, self.studio._focus_after_build = query, scroll, "item_search"
        self.studio._rebuild()

    def pickup(self) -> Doc | None:
        """The open item as an object the player picks up, as it is now; None when it can't be put in the room: it isn't
        there any more (undone, deleted), or has no picture to be drawn with."""
        view = next((ops.item_view(e) for e in self._items()[0] if e["id"] == self.item), None)
        picture = view["picture"] if view is not None else None
        if view is None or not isinstance(picture, str) or not (self.studio.project.root / picture).is_file():
            return None
        return {"id": view["id"], "display_name": view["name"], "built_in": "pickup", "entity": {"sprite": picture}}

    def open_item(self, item: str) -> bool:
        self.item, self.asking, self.refused = item, None, ""
        self.studio.panel, self.studio.panel_scroll = "item", 0
        self.studio._rebuild()
        return True

    def _set(self, **fields: Any) -> bool:
        """These settings of the open item, one undo step; refused, in words."""
        self.asking, self.refused = None, ""
        try:
            self.studio.project.set_item(str(self.item), **fields)
        except ops.OpError as err:
            self.studio._say(str(err), ok=False)
            return False
        self.studio._after_change("Item changed.")
        return True

    def form(self, rows: Rows, width: int) -> None:
        """The open item: everything a person sets, each box an edit of its own."""
        studio = self.studio
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("< Items", self._list_again, width=90))
        rows.add(row)
        items, why = self._items()
        entry = next((e for e in items if e["id"] == self.item), None)
        if entry is None:
            rows.add(studio._label(why or "This item isn't there (it was undone, or deleted).", color=C_ERROR if why else C_MUTED,
                                   size=10, width=width))
            return
        view = ops.item_view(entry)

        def box(label: str, key: str, text: str, commit: Callable[[str], object], wide: int = 0, number: bool = False) -> None:
            line = gui.UIBoxLayout(vertical=False, space_between=4)
            line.add(studio._label(label, color=C_MUTED, size=10, width=LABEL_W))
            line.add(studio._field(text, commit, width=wide or width - LABEL_W - 4, key=f"item_{key}", number=number))
            rows.add(line)
            self._refused(rows, f"item_{key}", width)

        box("Name", "called", str(view["name"]), lambda text: self._set(name=text))
        self._picture_rows(rows, view["picture"], width)
        rows.add(studio._label("What is it for?", color=C_MUTED, size=10))
        half, uses = (width - 4) // 2, list(USE_TITLES.items())
        for pair in (uses[:2], uses[2:]):
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for use, title in pair:
                row.add(studio._button(title, partial(self._choose_use, use), width=half,
                                       style=S_ACTIVE if view["use"] == use else S_BUTTON))
            rows.add(row)
        if self.asking is not None:
            rows.add(studio._label(self.asking[1], color=C_WARN, size=9, width=width))
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            row.add(studio._button("Change it", partial(self._set, use=self.asking[0]), width=110, style=S_DANGER))
            row.add(studio._button("Keep it as it is", self.leave, width=130))
            rows.add(row)
        if view["use"] in EFFECTS:
            label = EFFECTS[view["use"]][1]
            box(label, "amount", "" if view["amount"] is None else str(view["amount"]), partial(self._set_amount, label), 80, True)
        if view["use"] in ("weapon", "worn"):
            self._slot_rows(rows, view, width)
        box("Can carry", "carry", str(view["carry"]), self._set_carry, 80, True)
        rows.add(gui.UISpace(height=4))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("Put one in this room", self._place, width=170))
        row.add(studio._button("Delete", partial(self._delete, view), width=80, style=S_DANGER))
        rows.add(row)
        if self.refused:
            rows.anchor("refused")
            rows.add(studio._label(self.refused, color=C_ERROR, size=9, width=width))
        self._used_in(rows, entry, width)
        more = studio.expanded == "item_more"
        rows.add(studio._button(("v" if more else ">") + " More", partial(studio._toggle_expand, "item_more"), width=width))
        if more:
            self._more(rows, entry, view, box, width)

    def _picture_rows(self, rows: Rows, picture: Any, width: int) -> None:
        studio = self.studio

        def chosen(path: str | None) -> None:
            studio.panel = "item"  # (from the picture browser, back to the form)
            if not self._set(picture=path):
                studio._rebuild()

        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._label("Picture", color=C_MUTED, size=10, width=LABEL_W - 2))
        if isinstance(picture, str):
            space = gui.UISpace(width=60, height=60)
            studio._thumbs.append((space, str(studio.project.root / picture)))
            row.add(space)
        lost = isinstance(picture, str) and not (studio.project.root / picture).is_file()
        buttons = gui.UIBoxLayout(vertical=True, space_between=4)
        buttons.add(studio._button("Choose picture...", partial(studio._open_picker_images, "Choose the item's picture", chosen,
                                                                "item"), width=150))
        buttons.add(studio._button("Import PNG...", partial(studio._import_picture, chosen), width=150) if not picture else
                    studio._button("No picture", partial(chosen, None), width=150))
        row.add(buttons)
        rows.add(row)
        rows.add(studio._label(f"Its picture isn't in the project any more ({picture}): choose another." if lost else
                               "Shown where it lies on the ground, and in these lists. The bag is a list of names.",
                               color=C_WARN if lost else C_MUTED, size=9, width=width))

    def _choose_use(self, use: str) -> None:
        """Another use: at once, unless it would take something away that was set; then that is said first."""
        try:  # (the item as it is now: a box left by this very click has changed it)
            entry = ops.find_item(self.studio.project.data_document(ITEMS), self.item)
            after = ops.find_item(ops.set_item_in({"items": [entry]}, entry["id"], use=use), entry["id"])
        except ops.OpError as err:
            self._refuse(str(err))
            return
        words = dict(EFFECTS.values())
        had, has = entry.get("effects") or {}, after.get("effects") or {}
        lost = [f"{words.get(name, name)} {value}" for name, value in had.items() if name not in has]
        if entry.get("slot") and "slot" not in after:
            lost.append(f"worn in: {_slot_name(entry['slot'])}")
        if lost:
            self.asking = (use, f"As \"{USE_TITLES[use]}\" it loses this: {', '.join(lost)}.")
            self.studio._rebuild()
        else:
            self._set(use=use)

    def _set_amount(self, label: str, text: str) -> None:
        try:
            amount = float(text.strip())
        except ValueError:
            self.studio._say(f"{label} must be a number, like 2.5.", ok=False)
            return
        self._set(amount=int(amount) if amount.is_integer() else amount)

    def _set_carry(self, text: str) -> None:
        number = self._whole(text, "How many can be carried")
        if number is not None:
            self._set(carry=number)

    def _slot_rows(self, rows: Rows, view: Doc, width: int) -> None:
        """Where it is worn: the places this game has (config ``equipment_slots``), and the item's own."""
        configured = self.studio._project_config().get("equipment_slots")
        slots = [str(s) for s in configured] if isinstance(configured, list) and configured else ["weapon", "armor", "accessory"]
        places = list(dict.fromkeys(slot_kind(slot) for slot in slots))
        now = view["slot"] or ("weapon" if view["use"] == "weapon" else None)
        rows.add(self.studio._label("Worn where?", color=C_MUTED, size=10))
        shown = places + ([now] if now and now not in places + slots else [])
        third = (width - 8) // 3
        for start in range(0, len(shown), 3):
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for place in shown[start:start + 3]:
                row.add(self.studio._button(_slot_name(place), partial(self._set, slot=place), width=third,
                                            style=S_ACTIVE if now and slot_kind(now) == place else S_BUTTON))
            rows.add(row)
        if now and now not in places + slots:
            rows.add(self.studio._label(f"Nobody can wear it there: this game has {', '.join(map(_slot_name, places))}.", color=C_WARN,
                                        size=9, width=width))

    def _place(self) -> None:
        """Arm it for a click in the room: an object with its picture that the player picks up."""
        pickup = self.pickup()
        if pickup is None:
            self._refuse("Choose a picture first: the player can't pick up what isn't drawn.")
        else:
            self.studio.arm_place(pickup)

    def _refuse(self, why: str) -> None:
        self.refused, self.studio._scroll_to = why, "refused"
        self.studio._rebuild()
        self.studio._say(why, ok=False)

    def _delete(self, view: Doc) -> None:
        try:
            self.studio.project.remove_item(view["id"])
        except ops.OpError as err:
            self._refuse(str(err))
            return
        self._list_items()
        self.studio._after_change(f"Deleted {view['name']}. Undo brings it back.")

    def _used_in(self, rows: Rows, entry: Doc, width: int) -> None:
        uses = self.studio.project.item_uses(entry["id"])
        rows.add(self.studio._label("Used in" if uses else "Used in: nothing yet", color=C_MUTED, size=10))
        for place in dict.fromkeys(use["place"] for use in uses):
            rows.add(self.studio._label(f"  {place}", size=9, width=width))
        for text in ops.item_warnings([entry], uses):
            rows.add(self.studio._label(text, color=C_WARN, size=9, width=width))

    def _more(self, rows: Rows, entry: Doc, view: Doc, box: Callable[..., None], width: int) -> None:
        """What few items need: the description, and what only the file can change, by name."""
        text = view["description"]
        if isinstance(text, str) and "\n" not in text:
            box("Description", "about", text, lambda typed: self._set(description=typed))
        else:
            rows.add(self.studio._label(f"Description: {IN_FILE}.", color=C_MUTED, size=9, width=width))
        shown = EFFECTS.get(view["use"], ("", ""))[0]
        effects, tags = entry.get("effects"), entry.get("tags")
        others = [f"{key} {value}" for key, value in effects.items() if key != shown] if isinstance(effects, dict) else []
        others += [f"tag {tag}" for tag in tags if tag not in ("consumable", "equipment", "weapon")] if isinstance(tags, list) else []
        others += [str(key) for key in entry if key not in SHOWN]
        if others:
            rows.add(self.studio._label(f"Also in the file, kept: {_short(', '.join(others), 300)}", color=C_MUTED, size=9, width=width))
        rows.add(self.studio._label(f"Its id, which never changes: {entry['id']}", color=C_MUTED, size=9, width=width))


def _slot_name(slot: Any) -> str:
    """A slot as a person reads it: ``accessory_2`` is Accessory 2."""
    return "The back" if slot == "back" else str(slot).replace("_", " ").capitalize()  # (a button "Back" gets the way back's arrow)
