"""T3d PR-D2 (defects.md D2): Studio's right-click menu asks the engine's player rule before it offers "Copy".

It used its own rule (``tag != "player"``), so a player marked any other canonical way got a "Copy" that then
refused. Also closes the gap in TD2-S5's ``test_no_layer_keeps_a_player_rule_of_its_own``: its ``AD_HOC`` grep
matches ``==``/``in`` but not ``!=`` (that TD2 test stays unmodified; the ``!=`` form is checked here).
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.player_identity import is_player_payload

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]

PLAYERS = {  # the canonical rule's variants (test_player_identity_contract.ONE), the id without "player" in it
    "tag player": {"id": "hero", "tag": "player"},
    "tag Player": {"id": "hero", "tag": "Player"},
    "tags [player]": {"id": "hero", "tags": ["player"]},  # (the tags marking alone: REVIEW_977 P3-1)
    "tags [Player]": {"id": "hero", "tags": ["Player"]},
    "prefab_id player only": {"id": "hero", "prefab_id": "player"},
    "PlayerController only": {"id": "hero", "behaviours": ["PlayerController"]},
}
NOT_PLAYERS = {
    "npc": {"id": "sam", "tag": "npc", "tags": ["villager", "players_friend"], "behaviours": ["Wander"]},
    "untagged crate": {"id": "crate", "solid": True},
}


def _menu(entity: dict[str, Any]) -> list[str]:
    """The labels Studio._open_menu offers when the mouse is over ``entity`` (a 2D room)."""
    from engine.studio import Studio

    fake = SimpleNamespace(hd2d=SimpleNamespace(active=False), selected=None, menu=None)
    fake._entity_at = lambda wx, wy: entity["id"]
    fake._entity = lambda entity_id: entity if entity_id == entity["id"] else None
    fake.select = lambda entity_id: setattr(fake, "selected", entity_id)
    fake._rebuild = lambda: None
    for name in ("_focus", "_edit_what_they_say", "_open_picker", "copy_selected", "delete_selected"):
        setattr(fake, name, lambda *a: None)
    Studio._open_menu(fake, 640.0, 360.0, 100.0, 100.0)  # type: ignore[arg-type]
    return [label for label, _ in fake.menu[2]]


def _copy_refuses(entity: dict[str, Any]) -> bool:
    """What choosing "Copy" does: Studio.copy_selected refuses the player."""
    from engine.studio import Studio

    said: list[bool] = []
    fake = SimpleNamespace(selected=entity["id"], clipboard=None, _entity=lambda entity_id: entity,
                           _say=lambda text, ok=True: said.append(ok))
    Studio.copy_selected(fake)  # type: ignore[arg-type]
    return said == [False] and fake.clipboard is None


@pytest.mark.parametrize("variant", sorted(PLAYERS))
def test_the_menu_offers_no_copy_for_the_player(variant: str) -> None:
    entity = dict(PLAYERS[variant])
    assert is_player_payload(entity) and _copy_refuses(entity)
    labels = _menu(entity)
    assert "Copy" not in labels, f"{variant}: the menu offers Copy, which then refuses: {labels}"
    assert {"Rename", "Delete"} <= set(labels)


@pytest.mark.parametrize("variant", sorted(NOT_PLAYERS))
def test_the_menu_still_offers_copy_for_anything_else(variant: str) -> None:
    entity = dict(NOT_PLAYERS[variant])
    assert not _copy_refuses(entity)
    assert "Copy" in _menu(entity)


# The "!=" forms of TD2-S5's AD_HOC grep (its "==" forms, negated).
AD_HOC_NOT = re.compile(r'(tag|mesh_tag)\W*!=\W*"player"|\.lower\(\) != "player"|"mesh_tag", (""|None)\) != "player"')
HOME = {"engine/player_identity.py"}
# Recorded residuals outside PR-D2's slice (follow-up D2-F1 in T3d defects.md): solid-object checks that skip a
# lowercase-tagged player only. Exact: a fixed site must leave this list.
KNOWN = {
    ("engine/project_ops.py", 'if e.get("solid") and e.get("tag") != "player":'),
    ("engine/route_check.py", 'if isinstance(entity, dict) and entity.get("solid") and entity.get("tag") != "player":'),
}


def test_no_layer_keeps_a_negated_player_rule_of_its_own() -> None:
    found = set()
    for top in ("engine", "mesh_cli", "mesh_net"):
        for path in sorted((REPO / top).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            if rel in HOME:
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if AD_HOC_NOT.search(line):
                    found.add((rel, line.strip()))
    assert found == KNOWN
