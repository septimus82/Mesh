"""Who is the player, by every rule the engine has (TD2-S5, B-01 / C-10, owner decision D1): the variant matrix.

Phase A records what each existing rule says today about each variant, so the disagreement is on file before any rule
changes; Phase B turns ``TODAY`` into the contract every layer must meet. A rule written inline at its sites is
evaluated here as the expression those sites hold, and the test first checks each site still holds that exact text
(``_pinned``), so a site that changes its rule fails here instead of drifting from the matrix silently.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from engine.entity_paint_mode import is_player_entity
from engine.project_ops import legacy_player
from engine.scene_entity_gating import is_player_entity_payload
from engine.scene_entity_store_controller import SceneEntityStoreController
from engine.tooling.health_defaults import _is_player as health_defaults_is_player
from engine.tooling_runtime.macro_apply_report import _find_player_pos
from engine.validators.spawn_placeholder_safety_validator import _non_empty_str

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]

# --- the variants -----------------------------------------------------------------------------------------------
# One authored entity each (an ``id`` that doesn't contain "player", so no id-based rule fires by accident).
ONE = {
    "tag player": {"id": "hero", "x": 5.0, "y": 7.0, "tag": "player"},
    "tag Player": {"id": "hero", "x": 5.0, "y": 7.0, "tag": "Player"},
    "tags [player]": {"id": "hero", "x": 5.0, "y": 7.0, "tags": ["player"]},
    "tags [Player]": {"id": "hero", "x": 5.0, "y": 7.0, "tags": ["Player"]},
    "prefab_id player only": {"id": "hero", "x": 5.0, "y": 7.0, "prefab_id": "player"},
    "PlayerController only": {"id": "hero", "x": 5.0, "y": 7.0, "behaviours": ["PlayerController"]},
}
# Two authored players: which one a rule takes (finders take the first; a predicate accepts both).
TWO = [{"id": "hero_a", "x": 1.0, "y": 1.0, "tag": "player"}, {"id": "hero_b", "x": 2.0, "y": 2.0, "tag": "player"}]
# A mesh_net client's room: every avatar is spawned from the room's player template (mesh_net/scene_client.py
# SceneView._spawn), so each carries tag "player". The peer's was spawned first; the local avatar is net_player_1.
LOCAL, PEER = "net_player_1", "net_player_2"


class PlayerController:  # (find_primary_player_sprite matches the runtime behaviour by class name)
    pass


def sprite_of(entity: dict[str, Any]) -> SimpleNamespace:
    """The runtime attributes the identity rules read, as entity_factory._create_sprite sets them (pinned below). A
    ``prefab_id`` entity is shown unresolved: what the reference alone contributes (every scanned project's shared
    ``player`` prefab carries ``tag: "player"`` and PlayerController, so resolved it is the "tag player" row)."""
    tags = [t for t in entity.get("tags") or [] if isinstance(t, str) and t]
    if isinstance(entity.get("tag"), str) and entity["tag"] and entity["tag"] not in tags:
        tags.insert(0, entity["tag"])
    behaviours = [PlayerController() for b in entity.get("behaviours") or [] if b == "PlayerController"]
    return SimpleNamespace(mesh_id=entity.get("id"), mesh_tag=entity.get("tag"), mesh_tags=tags,
                           mesh_entity_data=entity, mesh_behaviours_runtime=behaviours)


def _pinned(path: str, *texts: str) -> None:
    source = (REPO / path).read_text(encoding="utf-8")
    for text in texts:
        assert text in source, f"{path} no longer holds the rule this matrix evaluates: {text!r}"


# --- the rules, as they are today ---------------------------------------------------------------------------------
# name -> (layer, where, predicate over one authored entity or one runtime sprite)
Payload = Callable[[dict[str, Any]], bool]
Runtime = Callable[[Any], bool]

EXACT_TAG_SITES = [  # payload: e.get("tag") == "player", case-sensitive, tags and prefab_id ignored
    ("engine/studio.py", 'if entity.get("tag") == "player":'),
    ("engine/studio.py", 'player = next((e for e in ops.entities(target_scene) if e.get("tag") == "player"), None)'),
    ("engine/studio_inspector.py", 'elif entity.get("tag") == "player" and self.project.player is None:'),
    ("engine/studio_project.py", 'if entity.get("tag") == "player":'),
    ("engine/project_ops.py", 'if entity.get("tag") == "player":'),
    ("engine/project_ops.py", 'next((e for e in entities(scene) if e.get("tag") == "player"), None)'),
    ("engine/hd2d/starter_village.py", 'if e.get("tag") == "player")'),
    ("engine/project_templates.py", 'if e.get("tag") == "player")'),
    ("engine/mcp_server/tools.py", 'players = [e for e in resolved if str(e.get("tag") or "") == "player"]'),
    ("mesh_net/scene_room.py", 'templates = [e for e in scene["entities"] if e.get("tag") == "player"]'),
    ("mesh_net/scene_room.py", 'players = [e for e in entities if e.get("tag") == "player"]'),
]
TAG_OR_PREFAB_SITES = [  # payload: exact tag, or the shared player's prefab_id
    ("engine/project_ops.py", 'if entity.get("tag") == "player" or entity.get("prefab_id") == PLAYER_PREFAB:'),
    ("engine/project_ops.py", 'elif e.get("prefab_id") == "player" or e.get("tag") == "player":'),
    ("engine/studio_hd2d.py", 'player = next((e for e in ops.entities(scene) if e.get("tag") == "player"'),
]
PREFAB_OR_TAGS_SITES = [  # payload: prefab_id, or exact "player" in tags; the tag field ignored
    ("mesh_cli/verify_steps/pipeline.py", 'if pid == "player" or (isinstance(tags, list) and "player" in tags):'),
    ("engine/tooling_runtime/macro_apply_report.py",
     'if pid == "player" or (isinstance(tags, list) and "player" in tags):'),
]
EXACT_MESH_TAG_SITES = [  # runtime: sprite.mesh_tag == "player", case-sensitive, mesh_tags ignored
    ("engine/behaviours/health.py", 'if self._use_player_stats and getattr(entity, "mesh_tag", "") == "player":'),
    ("engine/behaviours/health.py", 'if self._use_player_stats and getattr(self.entity, "mesh_tag", "") == "player":'),
    ("engine/behaviours/combat.py", 'and getattr(entity, "mesh_tag", "") == "player":'),
    ("engine/behaviours/combat.py", 'if getattr(self.entity, "mesh_tag", "") == "player":'),
    ("engine/behaviours/animator.py", 'if getattr(self.entity, "mesh_tag", None) == "player":'),
    ("engine/hd2d/runtime.py", 'if getattr(sprite, "mesh_tag", None) == "player" or hasattr(sprite, "mesh_hd2d_floor"):'),
    ("mesh_net/scene_client.py", 'template = next(s for s in sprites if getattr(s, "mesh_tag", None) == "player")'),
]
ENTITY_DATA_TAG_SITES = [  # runtime: the sprite's authored data's exact tag
    ("engine/studio.py", 'if (getattr(s, "mesh_entity_data", None) or {}).get("tag") == "player"), None)'),
    ("tooling/scene_snapshot.py", 'if (getattr(sprite, "mesh_entity_data", None) or {}).get("tag") == "player":'),
]
EPISODE_SITE = ("mesh_cli/episode.py",
                'if not player_entity_id and ("player" in entity.mesh_tags or "player" in entity_id.lower()):')
SHARED_PLAYER_PREFAB_TAGS = ["player"]  # project_ops.player_prefab_entry: the shared player's prefab-level tags


def _episode(entity: dict[str, Any]) -> bool:
    # mesh_cli/episode.py builds mesh_tags from the *prefab's* tags only (the entity's tag and tags are ignored), then
    # falls back to an id containing "player".
    prefab_tags = SHARED_PLAYER_PREFAB_TAGS if entity.get("prefab_id") == "player" else []
    return "player" in prefab_tags or "player" in str(entity.get("id")).lower()


def _finder(sprites: list[Any]) -> Any:
    return SceneEntityStoreController(SimpleNamespace(all_sprites=sprites)).find_primary_player_sprite(None)


PAYLOAD_RULES: dict[str, tuple[str, Payload]] = {
    "R2 is_player_entity_payload": ("scene_entity_gating (flags, room memory, saved world, #750)",
                                    is_player_entity_payload),
    "R3 is_player_entity": ("entity_paint_mode (palette, scene_runtime authoring: 91 refs)", is_player_entity),
    "R4 exact tag": ("Studio, project_ops, starter, templates, MCP lint, mesh_net templates (R7)",
                     lambda e: e.get("tag") == "player"),
    "R4b exact tag or prefab_id": ("project_ops HD-2D/arrivals, studio_hd2d",
                                   lambda e: e.get("tag") == "player" or e.get("prefab_id") == "player"),
    "R4c legacy_player": ("project_ops.legacy_player (exact tag, no prefab_id)",
                          lambda e: legacy_player({"entities": [e]}) is e),
    "R5 prefab_id or tags": ("macro_apply_report, verify pipeline", lambda e: _find_player_pos({"entities": [e]})
                             == (5.0, 7.0)),
    "R6 health_defaults": ("tooling.health_defaults (exact tag or prefab_id)", health_defaults_is_player),
    "spawn validator": ("validators.spawn_placeholder_safety (stripped exact tag)",
                        lambda e: _non_empty_str(e.get("tag")) == "player"),
    "R8 episode": ("mesh_cli.episode (prefab-level tags, or id)", _episode),
}
RUNTIME_RULES: dict[str, tuple[str, Runtime]] = {
    "R1 find_primary_player_sprite": ("scene finder: HUD, death, AI targets, saves... (34 refs)",
                                      lambda s: _finder([s]) is s),
    "R9 exact mesh_tag": ("Health, Combat, Animator equipment, HD-2D reseat, mesh_net client template",
                          lambda s: getattr(s, "mesh_tag", None) == "player"),
    "entity data tag": ("Studio play-mode dialogue box, tooling.scene_snapshot",
                        lambda s: (getattr(s, "mesh_entity_data", None) or {}).get("tag") == "player"),
}

# What each rule says today: Y the player, n not. Columns follow ONE.
TODAY = {
    #                                 tag   Tag   tags  Tags  prefab PC
    "R2 is_player_entity_payload":   "Y     Y     Y     Y     Y      Y",
    "R3 is_player_entity":           "Y     Y     Y     Y     Y      n",
    "R4 exact tag":                  "Y     n     n     n     n      n",
    "R4b exact tag or prefab_id":    "Y     n     n     n     Y      n",
    "R4c legacy_player":             "Y     n     n     n     n      n",
    "R5 prefab_id or tags":          "n     n     Y     n     Y      n",
    "R6 health_defaults":            "Y     n     n     n     Y      n",
    "spawn validator":               "Y     n     n     n     n      n",
    "R8 episode":                    "n     n     n     n     Y      n",
    "R1 find_primary_player_sprite": "Y     Y     n     n     n      Y",
    "R9 exact mesh_tag":             "Y     n     n     n     n      n",
    "entity data tag":               "Y     n     n     n     n      n",
}
# Scene-level variants: which entity each finder takes. Two authored players: every payload finder takes the first,
# except mesh_net's SceneRoom, which refuses (exactly one template); every per-entity rule accepts both. A mesh_net
# client: R1 takes whichever avatar is first in all_sprites, today the peer's (#685).
TODAY_TWO_PLAYERS = {"R1 find_primary_player_sprite": "hero_a", "R4 exact tag (next(...) sites)": "hero_a",
                     "mesh_net SceneRoom": "refused: needs exactly one player template"}
TODAY_REMOTE_AVATAR = {"R1 find_primary_player_sprite": PEER, "R9 exact mesh_tag": f"{PEER}, {LOCAL}"}


def _row(text: str) -> list[bool]:
    return [cell == "Y" for cell in text.split()]


def test_every_inline_rule_is_still_where_the_matrix_says() -> None:
    for path, text in (EXACT_TAG_SITES + TAG_OR_PREFAB_SITES + PREFAB_OR_TAGS_SITES + EXACT_MESH_TAG_SITES
                       + ENTITY_DATA_TAG_SITES + [EPISODE_SITE]):
        _pinned(path, text)
    _pinned("engine/scene_controller_parts/entity_factory.py", 'sprite_any.mesh_tag = entity_data.get("tag")',
            'if isinstance(entity_data.get("tag"), str) and entity_data["tag"] and entity_data["tag"] not in tags:')
    _pinned("mesh_cli/episode.py", 'tags = prefab.get("tags", []) if isinstance(prefab, dict) else []')


@pytest.mark.parametrize("rule", sorted(PAYLOAD_RULES))
def test_what_each_payload_rule_says_today(rule: str) -> None:
    said = [bool(PAYLOAD_RULES[rule][1](dict(entity))) for entity in ONE.values()]
    assert said == _row(TODAY[rule]), dict(zip(ONE, said))


@pytest.mark.parametrize("rule", sorted(RUNTIME_RULES))
def test_what_each_runtime_rule_says_today(rule: str) -> None:
    said = [bool(RUNTIME_RULES[rule][1](sprite_of(dict(entity)))) for entity in ONE.values()]
    assert said == _row(TODAY[rule]), dict(zip(ONE, said))


def test_two_tagged_players_today() -> None:
    sprites = [sprite_of(dict(e)) for e in TWO]
    assert _finder(sprites).mesh_id == TODAY_TWO_PLAYERS["R1 find_primary_player_sprite"]
    assert next(e for e in TWO if e.get("tag") == "player")["id"] == TODAY_TWO_PLAYERS["R4 exact tag (next(...) sites)"]
    for name, (_where, rule) in PAYLOAD_RULES.items():  # every per-entity rule agrees with itself on both
        assert rule(dict(TWO[0])) == rule(dict(TWO[1])), name


def test_a_remote_avatar_tagged_player_today() -> None:
    template = {"tag": "player", "behaviours": ["Animator"]}  # (mesh_net SceneView._spawn: {**template, "id": ...})
    peer, local = sprite_of({**template, "id": PEER}), sprite_of({**template, "id": LOCAL})
    sprites = [peer, local]
    assert _finder(sprites).mesh_id == TODAY_REMOTE_AVATAR["R1 find_primary_player_sprite"]  # #685: not the local one
    assert ", ".join(s.mesh_id for s in sprites if RUNTIME_RULES["R9 exact mesh_tag"][1](s)) == (
        TODAY_REMOTE_AVATAR["R9 exact mesh_tag"])  # both avatars' Animators take the player's equipment path


def test_the_matrix_today_disagrees(capsys: pytest.CaptureFixture[str]) -> None:
    """The whole matrix, printed (``-s``) for the Phase A report; and the finding itself: no variant but "tag player"
    is the player by every rule, and even that one isn't by R5 and R8."""
    rules = {**{k: v[1] for k, v in PAYLOAD_RULES.items()}, **{k: v[1] for k, v in RUNTIME_RULES.items()}}
    unanimous = []
    with capsys.disabled():
        print("\n" + " | ".join(["rule".ljust(31), *ONE]))
        for name, rule in rules.items():
            cells = [bool(rule(dict(e) if name in PAYLOAD_RULES else sprite_of(dict(e)))) for e in ONE.values()]
            print(" | ".join([name.ljust(31), *("Y" if c else "n" for c in cells)]))
        for i, variant in enumerate(ONE):
            if all(_row(TODAY[name])[i] for name in rules):
                unanimous.append(variant)
    assert unanimous == []
