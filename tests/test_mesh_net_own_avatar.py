"""#685: a mesh_net client finds its own avatar, not a peer's, as the player (HUD, death, AI targets...).

Every avatar in a client is made from the room's player template (mesh_net/scene_client.py SceneView._spawn), so each
carries its "player" tag; the scene finder took the first, which is a peer's when the peer's avatar was spawned first.
Through the real SceneView._spawn and the real scene finder."""
from __future__ import annotations

from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from engine.scene_entity_store_controller import SceneEntityStoreController
from mesh_net.scene_client import SceneView

pytestmark = pytest.mark.fast


def test_a_client_finds_its_own_avatar_when_a_peers_spawned_first() -> None:
    made: list[Any] = []

    def create(data: dict[str, Any]) -> SimpleNamespace:  # (the attributes entity_factory sets that the finder reads)
        return SimpleNamespace(mesh_id=data["id"], mesh_tag=data.get("tag"), mesh_tags=[data["tag"]],
                               mesh_entity_data=data, mesh_behaviours_runtime=[],
                               mesh_remote_avatar=data.get("mesh_remote_avatar") is True)

    view = SimpleNamespace(template={"tag": "player", "behaviours": ["Animator"], "x": 0.0, "y": 0.0}, _keep=lambda *_a: None)
    view.scene = SimpleNamespace(_create_sprite=create, entities=SimpleNamespace(enqueue_spawn=lambda s, **_k: made.append(s)))
    peer = SceneView._spawn(view, 2, False)  # (a peer's avatar first, as the server's snapshot can list it)
    own = SceneView._spawn(view, 1, True)
    controller = SimpleNamespace(all_sprites=made)
    found = SceneEntityStoreController(controller).find_primary_player_sprite(controller)
    assert found is own, f"found {found.mesh_id}, not this window's own avatar (peer {peer.mesh_id})"


def test_a_peers_avatar_is_never_the_player_while_it_is_built(monkeypatch: pytest.MonkeyPatch) -> None:
    """TD2-S5d (#911 review P4): SceneView._spawn marks a peer's avatar REMOTE_AVATAR through its data, so the real
    _create_sprite sets it before the avatar's behaviours are built (Health's and Combat's stats, the Animator's
    equipment ask who the player is there), not after."""
    import engine.scene_controller_core as core
    from engine.player_identity import REMOTE_AVATAR, is_player
    from engine.scene_controller_parts import entity_factory

    monkeypatch.setattr(core, "optional_arcade", SimpleNamespace(arcade=SimpleNamespace(Sprite=SimpleNamespace)))
    monkeypatch.setattr(entity_factory, "_entity_sprite_class", lambda base: base)  # (a plain sprite: no arcade here)
    asked: list[tuple[str, bool]] = []
    window = SimpleNamespace(scene_loader=SimpleNamespace(validate_entity=lambda _e: True),
                             assets=SimpleNamespace(get_texture=lambda _p: object()))
    scene = SimpleNamespace(window=window, layers={"entities": []}, solid_sprites=[], all_sprites=[],
                            _suppress_spawn_toasts=True, current_scene_path=None,
                            _apply_collision_poly=lambda *_a: None, _attach_animator=lambda *_a: None)
    scene.entities = SceneEntityStoreController(scene)
    scene._rebuild_behaviours_for_sprite = lambda s: asked.append((s.mesh_id, is_player(s, scene)))
    scene._create_sprite = MethodType(entity_factory._create_sprite, scene)
    view = SimpleNamespace(template={"tag": "player", "behaviours": [], "x": 0.0, "y": 0.0}, scene=scene,
                           _keep=lambda *_a: None)
    peer = SceneView._spawn(view, 2, False)  # (before this window's own avatar: the room has no player yet)
    own = SceneView._spawn(view, 1, True)
    assert asked == [("net_player_2", False), ("net_player_1", True)]
    assert getattr(peer, REMOTE_AVATAR, False) is True and getattr(own, REMOTE_AVATAR, False) is not True
