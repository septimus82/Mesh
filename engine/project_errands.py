"""Errands: somebody asks the player to bring something and gives something for it (Studio's "Bring me something", ``add_errand``
for AIs). An errand is no kind of thing of its own in the files: it is a quest whose start and whose end are answers of one person,
and three ordinary lines of theirs. ``errands_in`` finds them, also ones made by hand; ``add`` makes one and ``let_go`` takes one's
lines away, each out of the operations there are (``engine.project_ops``, ``Project``'s for quests), for the caller's transaction.

What a person said before stays: "Not now" and "Not yet" lead to it. An opening of theirs with an answer a quest listens to comes
before the errand (else that quest could never go on); their other openings wait until it is done, which is said.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from engine import project_ops as ops
from engine.behaviours.dialogue import CHOICE_EFFECTS, Dialogue
from engine.inventory import parse_item_specs
from engine.player_identity import is_player_payload
from engine.prefabs import with_prefab
from engine.project_data import ITEMS, QUESTS
from engine.project_ops_data import _settings

if TYPE_CHECKING:
    from engine.studio_project import Project

Doc = dict[str, Any]


@dataclass(frozen=True)
class Errand:
    """A quest one person gives and ends: where, whom, their lines that ask and that wait (``ask``, ``waits``), the line after (``thanks``),
    what is taken, given and paid, the flags the quest sets, and ``made``: the lines that are still as ``add`` makes them but for their
    words, by id (none: an errand made by hand)."""
    quest: str
    title: str
    room: str
    entity_id: str
    who: str
    ask: str
    waits: str
    thanks: str | None
    takes: list[tuple[str, int]]
    gives: list[tuple[str, int]]
    gold: Any
    started: list[str]
    done: list[str]
    made: dict[str, str]

    def words(self, items: list[Doc]) -> str:
        """"Al asks for 2 x Wolf Pelt and gives 5 gold"."""
        names = {str(e.get("id")): str(e.get("name") or e.get("id")) for e in items}

        def told(things: list[tuple[str, int]]) -> list[str]:
            return [names.get(item, item) if count == 1 else f"{count} x {names.get(item, item)}" for item, count in things]

        pay = told(self.gives) + ([f"{self.gold} gold"] if self.gold else [])
        return f"{self.who} asks for {' and '.join(told(self.takes)) or 'nothing'} " + (f"and gives {' and '.join(pay)}" if pay else "for nothing but thanks")


def errands_in(rooms: Mapping[str, Doc], quests: Doc) -> list[Errand]:
    """The errands of these rooms, in the quests' order."""
    said: dict[str, tuple[str, Doc, str, Doc]] = {}
    for key, room in rooms.items():
        for entity in ops.entities(room):
            for node_id, node in ops.conversation(entity)["nodes"].items():
                for choice in node.get("choices") or []:
                    if isinstance(choice.get("id"), str):
                        said[choice["id"]] = (key, entity, node_id, choice)
    out = []
    for qid, _key, quest in ops.quests_of(quests):
        linked = ops.linked_answers(quest)
        if [starts for _step, starts, _cid in linked] != [True, False] or any(cid not in said for _step, _starts, cid in linked):
            continue
        (room_key, person, ask, _yes), (other_room, other, waits, gives) = (said[cid] for _step, _starts, cid in linked)
        if (room_key, person.get("id")) == (other_room, other.get("id")):
            view = ops.quest_view(qid, quest)
            out.append(Errand(qid, str(view["title"]), room_key, str(person.get("id")),
                              str(with_prefab(person).get("name") or "somebody"), ask, waits,
                              gives.get("next"), _items(gives.get("take_item")), _items(gives.get("give_item")), view["gold"], view["start_flags"],
                              view["flags"], _made(ops.conversation(person), ask, waits, gives.get("next"), view)))
    return out


def _made(talk: Doc, ask: str, waits: str, thanks: Any, view: Doc) -> dict[str, str]:
    """``Errand.made``: known by the line that waits, where an answer takes something, and by its opening; a line with other answers
    than its two isn't one of them."""
    if not any(c.get("take_item") for c in talk["nodes"][waits].get("choices") or []):
        return {}
    if not any(isinstance(r, dict) and r.get("node") == waits and ops.flags_of(r.get("require_flags")) == view["start_flags"]
               and ops.flags_of(r.get("forbid_flags")) == view["flags"] for r in talk["starts"]):
        return {}
    nodes = talk["nodes"]
    out = [node for node in (ask, waits) if len(nodes[node].get("choices") or []) == 2]
    if waits in out and thanks in nodes and thanks not in out and not nodes[thanks].get("choices") and not nodes[thanks].get("next"):
        out.append(thanks)
    return {node: str(nodes[node].get("text") or "") for node in out}


def _items(value: Any) -> list[tuple[str, int]]:
    try:
        return parse_item_specs(value)
    except ValueError:
        return []


def _now(project: Project, room: str, entity_id: str) -> Doc:
    return ops.conversation(ops.find_entity(project.scene(room), entity_id))


def add(project: Project, entity_id: str, item: str, count: Any, give: Any, give_count: Any, gold: Any, title: Any, room: str) -> str:
    """``Project.add_errand``: the quest, the person's three lines and their openings."""
    person = with_prefab(ops.find_entity(project.scene(room), entity_id))  # (as the game has them)
    if is_player_payload(person):
        raise ops.OpError("The player can't be asked by the player: choose somebody else.")
    items = project.data_document(ITEMS)

    def named(ref: Any, many: Any) -> tuple[str, str]:
        entry = ops.find_item(items, ref)
        name = str(entry.get("name") or entry["id"])
        if isinstance(many, bool) or not isinstance(many, int) or many < 1:
            raise ops.OpError(f"How many {name} must be a whole number from 1, not {many!r}.")
        if many > ops.carry_of(entry):
            raise ops.OpError(f"Only {ops.carry_of(entry)} {name} can be carried, not {many}. Ask for fewer, or change how many can be carried.")
        return str(entry["id"]), name if many == 1 else f"{many} x {name}"

    (wanted, what), who = named(item, count), str(person.get("name") or "somebody")
    pay, paid = named(give, give_count) if give else ("", "")
    reward = " and ".join(text for text in (paid, f"{gold} gold" if gold else "") if text)
    settings: Doc = {}
    for behaviour, found in reversed(list(_settings(person))):
        settings.update(found if behaviour == "Dialogue" else {})
    speaks, once = Dialogue.heard(settings, who)

    def edit(op: Any, **how: Any) -> None:
        project.edit_scene(partial(op, entity_id=entity_id, **how), room)

    def line(text: str) -> str:
        made: list[str] = []

        def add_it(scene: Doc) -> Doc:
            out, new = ops.add_line(scene, entity_id, text=text, link=False)
            made.append(new)
            return out

        project.edit_scene(add_it, room)
        return made[0]

    edit(ops.set_conversation)  # (their conversation as the room's own: a template's words, an old list of lines)
    talk = _now(project, room, entity_id)
    if speaks and not talk["nodes"]:
        raise ops.OpError(f"What {who} says is made in the file in a way Mesh can't change without losing it, so nothing was changed.")
    earlier = [e for e in errands_in({room: project.scene(room)}, project.data_document(QUESTS)) if e.entity_id == entity_id]
    before = talk["start"] if talk["start"] not in [e.ask for e in earlier] else None  # (what they said before, to be led to)
    old, ahead = talk["starts"], _ahead(project, talk)
    always = next((r for r in old[:ahead] if isinstance(r, dict)
                   and not ops.flags_of(r.get("require_flags")) and not ops.flags_of(r.get("forbid_flags"))), None)
    if always is not None:
        raise ops.OpError(f"{who} always opens with {_line(talk, always)}, so this would never be asked: say when that opening applies first.")
    asks = f"Can you bring me {what}?" + (f" I'll give you {reward}." if reward else "")
    fresh = not talk["nodes"]
    if fresh:
        edit(ops.set_dialogue_text, text=asks)
        ask = str(_now(project, room, entity_id)["start"])
    else:
        ask = line(asks)
    waits, thanks = line(f"Do you have {what}?"), line("Thank you!")
    for node, words in ((ask, "I'll do it"), (ask, "Not now"), (waits, "Here you are"), (waits, "Not yet")):
        edit(ops.add_choice, node_id=node, text=words)
    if before is not None:
        for node in (ask, waits):
            edit(ops.set_choice, node_id=node, index=1, next_line=before)
    edit(ops.set_choice, node_id=waits, index=0, next_line=thanks, take_item={"id": wanted, "count": count},
         **({"give_item": {"id": pay, "count": give_count}} if pay else {}))
    quest = project.add_quest(title or f"Bring {what}", steps=[{"title": f"Bring {what}", "text": f"Bring {what} to {who}."}], gold=gold or 0)
    project.link_answer(entity_id, ask, 0, quest, "start", room)
    view = ops.quest_view(quest, ops.find_quest(project.data_document(QUESTS), quest)[2])
    project.link_answer(entity_id, waits, 0, quest, view["steps"][0]["id"], room)
    started, done = view["start_flags"], view["flags"]
    rules = [{"node": waits, "require_flags": started, "forbid_flags": done},
             *([] if fresh else [{"node": ask, "require_flags": [flag for e in earlier for flag in e.done], "forbid_flags": started}]),
             *([{"node": thanks, "require_flags": done}] if before is None else [])]
    edit(ops.set_start_rules, rules=[*old[:ahead], *rules, *old[ahead:]])
    if earlier:
        project.notices.append(f"{who} asks for this once {' and '.join(repr(e.title) for e in earlier)} {'are' if len(earlier) > 1 else 'is'} done.")
    others = set(talk["nodes"]) - {str(node) for e in earlier for node in (e.ask, e.waits, e.thanks)}
    sooner, after = ([r for r in part if isinstance(r, dict) and str(r.get("node")) in others] for part in (old[:ahead], old[ahead:]))
    hiding = [(r, title) for r in sooner for title in [_hides(project, r)] if title]
    first, later = [_line(talk, r) for r in sooner if r not in [h for h, _title in hiding]], [_line(talk, r) for r in after]
    for rule, title in hiding:
        project.notices.append(f"Once '{title}' is taken, {who} always opens with {_line(talk, rule)}, also when it is done, and never asks for this. "
                               f"Pick \"{title} is finished\" under \"and not set\" of that opening.")
    if first:
        project.notices.append(f"{who} opens with {' or '.join(first)} first, where that applies: a quest waits for an answer there.")
    if later:
        project.notices.append(f"Until this is done, {who} doesn't open with {' or '.join(later)}.")
    if speaks and once:
        _have_again(project, room, entity_id, who, talk)
    return quest


def _ahead(project: Project, talk: Doc) -> int:
    """How many of the openings stay before an errand's: up to the last one with an answer a quest listens to."""
    listened, nodes = project.listened_answers(), talk["nodes"]
    return max((n for n, rule in enumerate(talk["starts"], 1) if isinstance(rule, dict)
                and any(isinstance(c.get("id"), str) and c["id"] in listened
                        for c in (nodes.get(str(rule.get("node"))) or {}).get("choices") or [])), default=0)


def _hides(project: Project, rule: Doc) -> str:
    """The title of a quest this opening waits for the start of, and doesn't end with ("": none): it applies for ever then."""
    needs, never = set(ops.flags_of(rule.get("require_flags"))), set(ops.flags_of(rule.get("forbid_flags")))
    views = [ops.quest_view(qid, quest) for qid, _key, quest in ops.quests_of(project.data_document(QUESTS))]
    return next((str(v["title"]) for v in views if needs & set(v["start_flags"]) and v["flags"] and not never & set(v["flags"])), "")


def _line(talk: Doc, rule: Doc) -> str:
    text = " ".join(str((talk["nodes"].get(str(rule.get("node"))) or {}).get("text") or "").split())
    return f"'{text if len(text) <= 60 else text[:59] + '…'}'"


def _have_again(project: Project, room: str, entity_id: str, who: str, talk: Doc) -> None:
    """The talk can be had again and again (else the player couldn't come back); an old answer that gave or changed something, which
    "Only once" held to one time, is "Choice once" now."""
    project.edit_scene(partial(ops.set_conversation, entity_id=entity_id, once=False), room)
    held = [(node_id, n, choice) for node_id, node in talk["nodes"].items() for n, choice in enumerate(node.get("choices") or [])
            if not choice.get("once") and any(choice.get(key) for key in (*CHOICE_EFFECTS, "emit_event"))]
    for node_id, n, _choice in held:
        project.edit_scene(partial(ops.set_choice, entity_id=entity_id, node_id=node_id, index=n, once=True), room)
    project.notices.append(f"{who} can be talked to again and again now (\"Only once\" is off): else the player couldn't come back."
                           + (f" What {who} gave once is still given once: {', '.join(repr(str(c.get('text'))) for _node, _n, c in held)} "
                              f"{'are' if len(held) > 1 else 'is'} \"Choice once\" now." if held else ""))


def let_go(project: Project, errand: Errand) -> None:
    """The lines and openings made for an errand go, before its quest does: a line somebody gave other answers stays, only its
    opening goes; one made by hand stays as it is. What waited for this errand waits for what this one waited for."""
    if not errand.made:
        return
    room, who = errand.room, errand.entity_id
    talk = _now(project, room, who)
    waited = next((ops.flags_of(r.get("require_flags")) for r in talk["starts"] if isinstance(r, dict) and r.get("node") == errand.ask), [])
    rules = []
    for rule in talk["starts"]:
        if isinstance(rule, dict) and rule.get("node") in (errand.ask, errand.waits, errand.thanks):
            continue
        needs = ops.flags_of(rule.get("require_flags")) if isinstance(rule, dict) else []
        if set(errand.done) & set(needs):
            rule = {**rule, "require_flags": list(dict.fromkeys([*(f for f in needs if f not in errand.done), *waited]))}
        rules.append(rule)
    project.edit_scene(partial(ops.set_start_rules, entity_id=who, rules=rules), room)
    if set(errand.made) == set(talk["nodes"]):  # (they had nothing else to say)
        project.edit_scene(partial(ops.remove_behaviour, entity_id=who, behaviour="Dialogue"), room)
        return
    for node in errand.made:
        project.edit_scene(partial(ops.remove_line, entity_id=who, node_id=node), room)
