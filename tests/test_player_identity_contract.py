"""Who is the player: one rule, every layer (TD2-S5; B-01, C-10; owner decision D1). The contract test.

The rule (engine/player_identity.py): ``player`` in any case as the tag or in the tags list; kept for compatibility, a
Studio room's thin ``prefab_id: "player"`` reference (authored data) and a PlayerController (lowest priority); never a
multiplayer peer's avatar. Phase A (d557b14d) recorded that the 12 rules this replaced disagreed on every variant.

Each layer is asked as its code asks: the helpers' real callers where they can run here, and for each site that
decides inline, that it still calls the helper (``SITES``); B-01's grep finds no rule of its own anywhere.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from engine import project_ops as ops
from engine.entity_paint_mode import is_player_entity
from engine.player_identity import REMOTE_AVATAR, find_player_sprite, is_player, is_player_payload, primary_player_payload
from engine.scene_entity_gating import is_player_entity_payload
from engine.scene_entity_store_controller import SceneEntityStoreController
from engine.tooling.health_defaults import _is_player as health_defaults_is_player
from engine.tooling_runtime.macro_apply_report import _find_player_pos
from mesh_net.scene_room import ignored

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]

# --- the variants -----------------------------------------------------------------------------------------------
ONE = {  # one authored entity each; an id without "player" in it, so no id-based fallback fires by accident
    "tag player": {"id": "hero", "x": 5.0, "y": 7.0, "tag": "player"},
    "tag Player": {"id": "hero", "x": 5.0, "y": 7.0, "tag": "Player"},
    "tags [player]": {"id": "hero", "x": 5.0, "y": 7.0, "tags": ["player"]},
    "tags [Player]": {"id": "hero", "x": 5.0, "y": 7.0, "tags": ["Player"]},
    "prefab_id player only": {"id": "hero", "x": 5.0, "y": 7.0, "prefab_id": "player"},
    "PlayerController only": {"id": "hero", "x": 5.0, "y": 7.0, "behaviours": ["PlayerController"]},
}
TWO = [{"id": "hero_a", "x": 1.0, "y": 1.0, "tag": "player"}, {"id": "hero_b", "x": 2.0, "y": 2.0, "tag": "player"}]
# Every scanned project's shared player prefab (project_ops.player_prefab_entry): what a thin reference resolves to.
SHARED_PLAYER = {"tag": "player", "behaviours": ["PlayerController", "CameraFollow"]}


class PlayerController:  # (the runtime rule matches the running behaviour by class name)
    pass


def resolved(entity: dict[str, Any]) -> dict[str, Any]:
    """As engine.prefabs.PrefabManager.resolve: the prefab's entity, then the room's own fields over it."""
    return {**SHARED_PLAYER, **entity} if entity.get("prefab_id") == "player" else dict(entity)


def sprite_of(entity: dict[str, Any]) -> SimpleNamespace:
    """The attributes the runtime rule reads, as entity_factory._create_sprite sets them from the resolved entity."""
    data = resolved(entity)
    tags = [t for t in data.get("tags") or [] if isinstance(t, str) and t]
    if isinstance(data.get("tag"), str) and data["tag"] and data["tag"] not in tags:
        tags.insert(0, data["tag"])
    return SimpleNamespace(mesh_id=data.get("id"), mesh_tag=data.get("tag"), mesh_tags=tags, mesh_entity_data=data,
                           mesh_behaviours=[b for b in data.get("behaviours") or [] if isinstance(b, str)],
                           mesh_behaviours_runtime=[PlayerController() for b in data.get("behaviours") or []
                                                    if b == "PlayerController"])


def room(*sprites: Any) -> SimpleNamespace:
    """A scene controller as the finder sees it, with its real entity store."""
    controller = SimpleNamespace(all_sprites=list(sprites))
    controller.entities = SceneEntityStoreController(controller)
    controller._find_player_sprite = lambda: controller.entities.find_primary_player_sprite(controller)
    return controller


def _pasting_refused(entity: dict[str, Any]) -> bool:
    try:
        ops.paste_entity({"entities": []}, "room", entity, 0.0, 0.0)
    except ops.OpError:
        return True
    return False


def _runs_as_template(entity: dict[str, Any]) -> bool:
    """mesh_net: a room's server runs the player template's CameraFollow; anyone else's is ignored."""
    probe = {**entity, "behaviours": [*(entity.get("behaviours") or []), "CameraFollow"]}
    return "CameraFollow" not in ignored({"entities": [probe]})


# layer -> its question, over one authored entity
PAYLOAD: dict[str, Callable[[dict[str, Any]], bool]] = {
    "the payload rule (is_player_payload)": is_player_payload,
    "flags, room memory, saved world (scene_entity_gating)": is_player_entity_payload,
    "palette and scene authoring (entity_paint_mode)": is_player_entity,
    "Studio and AI room edits (project_ops.paste_entity)": _pasting_refused,
    "health migration (tooling.health_defaults)": health_defaults_is_player,
    "macro reports and verify (macro_apply_report)": lambda e: _find_player_pos({"entities": [e]}) == (5.0, 7.0),
    "mesh_net server template (scene_room.ignored)": _runs_as_template,
}
# layer -> its question, over the room's running sprites (the entity, resolved)
RUNTIME: dict[str, Callable[[Any], bool]] = {
    "the scene finder (HUD, death, AI targets, saves)": lambda s: room(s)._find_player_sprite() is s,
    "Health, Combat, Animator (is_player)": lambda s: is_player(s, room(s)),
    "HD-2D reseat (find_player_sprite)": lambda s: find_player_sprite(room(s)) is s,
    "a ticked room, asked twice (the per-tick memo)": lambda s: _ticked_twice(s),
}


def _ticked_twice(sprite: Any) -> bool:
    """The finder and is_player in a room the scene's update has ticked: the second answers come from the memo."""
    controller = room(sprite)
    controller.mesh_tick = 1
    return all(find_player_sprite(controller) is sprite and is_player(sprite, controller) for _ in range(2))

# Each site that decides inline, and the helper call it must hold (a site going back to its own rule fails here).
SITES = [
    ("engine/behaviours/health.py", 'if self._use_player_stats and is_player(entity, getattr(window, "scene_controller", None)):'),
    ("engine/behaviours/health.py", "if self._use_player_stats and is_player(self.entity, getattr(self.window, \"scene_controller\", None)):"),
    ("engine/behaviours/combat.py", 'and is_player(entity, getattr(window, "scene_controller", None)):'),
    ("engine/behaviours/combat.py", 'if is_player(self.entity, getattr(self.window, "scene_controller", None)):'),
    ("engine/behaviours/animator.py", 'if self._worn_layers() and is_player(self.entity, getattr(self.window, "scene_controller", None)):'),
    ("engine/hd2d/runtime.py", "if sprite is player or hasattr(sprite, \"mesh_hd2d_floor\"):"),
    ("engine/scene_entity_store_controller.py", "return None if ctrl is None else find_player_sprite(ctrl)"),
    ("engine/studio.py", "if is_player_payload(entity):\n"),
    ("engine/studio.py", "player = primary_player_payload(ops.entities(target_scene))"),
    ("engine/studio.py", "player = find_player_sprite(self.window.scene_controller)"),
    ("engine/studio_inspector.py", "elif is_player_payload(entity) and self.project.player is None:"),
    ("engine/studio_project.py", "entity = primary_player_payload(ops.entities(self._room(self.start_key())))"),
    ("engine/studio_hd2d.py", "player = primary_player_payload(ops.entities(scene))"),
    ("engine/project_ops.py", "box = player_box(player or primary_player_payload(entities(scene)))"),
    ("engine/project_ops.py", 'return None if player is None or player.get("prefab_id") else player'),
    ("engine/project_ops.py", "if is_player_payload(entity):  # picture by the edge)"),
    ("engine/project_ops.py", "elif is_player_payload(e):  # (stored, or as editors see it)"),
    ("engine/hd2d/starter_village.py", "if is_player_payload(e))"),
    ("engine/hd2d/starter_village.py", "if is_player_payload(e):\n"),
    ("engine/project_templates.py", 'player = next(e for e in village["entities"] if is_player_payload(e))'),
    ("engine/mcp_server/tools.py", "players = [e for e in resolved if is_player_payload(e)]"),
    ("engine/validators/spawn_placeholder_safety_validator.py", "if is_player_payload(entity):"),
    ("mesh_cli/verify_steps/pipeline.py", "player = primary_player_payload(entities) if isinstance(entities, list) else None"),
    ("engine/tooling_runtime/macro_apply_report.py", "player = primary_player_payload(entities) if isinstance(entities, list) else None"),
    ("engine/ui_overlays/providers.py", "e = primary_player_payload(ents) if isinstance(ents, list) else None"),
    ("engine/hd2d/renderer.py", "player = find_player_sprite(getattr(self.window, \"scene_controller\", None))"),
    ("mesh_cli/episode.py", "if not player_entity_id and (player_tagged(None, entity.mesh_tags) or is_player_payload(raw)"),
    ("tooling/scene_snapshot.py", "hero = find_player_sprite(window.scene_controller)\n"),
    ("mesh_net/scene_room.py", 'templates = [e for e in scene["entities"] if is_player_payload(e)]'),
    ("mesh_net/scene_room.py", "if is_player_payload(e):\n            runs.update(RUN_BY_TEMPLATE)"),
    ("mesh_net/scene_room.py", "players = [e for e in entities if is_player_payload(e)]"),
    ("mesh_net/scene_client.py", 'template = next(s for s in sprites if is_player_payload(getattr(s, "mesh_entity_data", None)))'),
    ("mesh_net/scene_client.py", "data[REMOTE_AVATAR] = True"),
    ("engine/scene_controller_parts/entity_factory.py", "if entity_data.get(REMOTE_AVATAR) is True:"),
]
# B-01's acceptance grep, and the forms it misses (a lowered tag, a tags list, the prefab id) outside the helpers.
AD_HOC = re.compile(r'(tag|mesh_tag)\W*(==|in)\W*"player"|\.lower\(\) == "player"|"player" in (tags|\w+\.mesh_tags)'
                    r'|"mesh_tag", (""|None)\) == "player"')
HOME = {"engine/player_identity.py"}


@pytest.mark.parametrize("layer", sorted(PAYLOAD))
@pytest.mark.parametrize("variant", sorted(ONE))
def test_every_payload_layer_says_every_variant_is_the_player(layer: str, variant: str) -> None:
    assert PAYLOAD[layer](dict(ONE[variant])) is True


@pytest.mark.parametrize("layer", sorted(RUNTIME))
@pytest.mark.parametrize("variant", sorted(ONE))
def test_every_runtime_layer_says_every_variant_is_the_player(layer: str, variant: str) -> None:
    assert RUNTIME[layer](sprite_of(dict(ONE[variant]))) is True


def test_a_non_player_is_the_player_by_no_layer() -> None:
    npc = {"id": "sam", "x": 5.0, "y": 7.0, "tag": "npc", "tags": ["villager", "players_friend"],
           "behaviours": ["Wander"]}
    assert [name for name, rule in PAYLOAD.items() if rule(dict(npc))] == []
    assert [name for name, rule in RUNTIME.items() if rule(sprite_of(dict(npc)))] == []


def test_two_tagged_players_only_the_first_is_the_player() -> None:
    """C-10's risk, decided: Health, Combat and the Animator gave both player stats and equipment; now only the one
    the finder takes. Authored data still calls both the player (a room with two can't be shared: mesh_net)."""
    a, b = (sprite_of(dict(e)) for e in TWO)
    controller = room(a, b)
    assert controller._find_player_sprite() is a and find_player_sprite(controller) is a
    assert (is_player(a, controller), is_player(b, controller)) == (True, False)
    assert [is_player_payload(dict(e)) for e in TWO] == [True, True]


def test_a_tagged_player_wins_over_an_earlier_player_controller() -> None:
    escort, hero = sprite_of({"id": "escort", "behaviours": ["PlayerController"]}), sprite_of({"id": "hero", "tag": "Player"})
    controller = room(escort, hero)
    assert controller._find_player_sprite() is hero
    assert (is_player(escort, controller), is_player(hero, controller)) == (False, True)


def test_a_rooms_player_is_picked_in_the_runtime_finders_order() -> None:
    """TD2-S5b item 3: the payload side picks the player as the runtime finder does (a tagged one first, a
    PlayerController-only one last), so Studio's pickers, the macro report and the palette preview agree with the game
    about which of a room's entities is its player. Before, the first of either kind won."""
    escort = {"id": "escort", "x": 1.0, "y": 2.0, "behaviours": ["PlayerController"]}
    for hero in ONE.values():
        if "behaviours" in hero:
            continue
        entities = [dict(escort), dict(hero)]
        assert primary_player_payload(entities) is entities[1], hero
        # (a room sharing the player has no player of its own: its PlayerController escort isn't one)
        assert ops.legacy_player({"entities": entities}) is (None if hero.get("prefab_id") else entities[1]), hero
        assert _find_player_pos({"entities": entities}) == (5.0, 7.0), hero
        assert room(*(sprite_of(e) for e in entities))._find_player_sprite().mesh_id == "hero", hero  # (the game's)
    assert primary_player_payload([dict(escort)])["id"] == "escort"  # (alone, a PlayerController is the player)
    assert primary_player_payload([{"id": "npc", "tag": "npc"}]) is None
    assert primary_player_payload(dict(e) for e in TWO)["id"] == "hero_a"  # (any iterable; the first of two)


def test_a_sprite_being_built_is_judged_as_the_finder_will_judge_it() -> None:
    """Health and Combat take the player's stats in their constructors, inside _create_sprite, before the room's sprites
    join all_sprites: then the sprites queued to spawn decide, in the order the finder will see them."""
    a, b = (sprite_of(dict(e)) for e in TWO)
    controller = room()  # (loading: only tiles in all_sprites)
    assert is_player(a, controller) is True  # (the first player built)
    controller.entities.enqueue_spawn(a, layer_name="entities", is_solid=False)
    assert is_player(b, controller) is False  # (another is queued first)
    building = sprite_of({"id": "hero", "behaviours": ["PlayerController"]})
    building.mesh_behaviours_runtime = []  # (its PlayerController isn't made yet: its names say it will be)
    assert is_player(building, room()) is True


def test_a_peers_avatar_is_the_player_by_no_runtime_layer() -> None:
    """S5-1: every client avatar carries the template's tag, and every avatar's Animator took the local player's
    equipment. An avatar mesh_net marks (REMOTE_AVATAR) is never the player (#685's own test:
    tests/test_mesh_net_own_avatar.py)."""
    own, peer = sprite_of({"id": "net_player_1", "tag": "player"}), sprite_of({"id": "net_player_2", "tag": "player"})
    setattr(peer, REMOTE_AVATAR, True)
    controller = room(peer, own)
    assert (controller._find_player_sprite(), find_player_sprite(controller)) == (own, own)
    assert (is_player(peer, controller), is_player(own, controller)) == (False, True)
    assert is_player(peer, room(peer)) is False  # (even alone: before its own avatar arrives)


def test_every_site_that_decides_inline_calls_the_helpers() -> None:
    for path, text in SITES:
        assert text in (REPO / path).read_text(encoding="utf-8"), f"{path} no longer asks the player rule: {text!r}"


def test_no_layer_keeps_a_player_rule_of_its_own() -> None:
    """B-01's acceptance: its grep over engine, mesh_cli and mesh_net, plus the forms it misses, finds nothing outside
    engine/player_identity.py."""
    found = []
    for top in ("engine", "mesh_cli", "mesh_net"):
        for path in sorted((REPO / top).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            if rel in HOME:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if AD_HOC.search(line):
                    found.append(f"{rel}:{number}: {line.strip()}")
    assert found == []
