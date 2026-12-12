"""#685: a mesh_net client finds its own avatar, not a peer's, as the player (HUD, death, AI targets...).

Every avatar in a client is made from the room's player template (mesh_net/scene_client.py SceneView._spawn), so each
carries its "player" tag; the scene finder took the first, which is a peer's when the peer's avatar was spawned first.
Through the real SceneView._spawn and the real scene finder."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.scene_entity_store_controller import SceneEntityStoreController
from mesh_net.scene_client import SceneView

pytestmark = pytest.mark.fast


def test_a_client_finds_its_own_avatar_when_a_peers_spawned_first() -> None:
    made: list[Any] = []

    def create(data: dict[str, Any]) -> SimpleNamespace:  # (the attributes entity_factory sets that the finder reads)
        return SimpleNamespace(mesh_id=data["id"], mesh_tag=data.get("tag"), mesh_tags=[data["tag"]],
                               mesh_entity_data=data, mesh_behaviours_runtime=[])

    view = SimpleNamespace(template={"tag": "player", "behaviours": ["Animator"], "x": 0.0, "y": 0.0}, _keep=lambda *_a: None)
    view.scene = SimpleNamespace(_create_sprite=create, entities=SimpleNamespace(enqueue_spawn=lambda s, **_k: made.append(s)))
    peer = SceneView._spawn(view, 2, False)  # (a peer's avatar first, as the server's snapshot can list it)
    own = SceneView._spawn(view, 1, True)
    controller = SimpleNamespace(all_sprites=made)
    found = SceneEntityStoreController(controller).find_primary_player_sprite(controller)
    assert found is own, f"found {found.mesh_id}, not this window's own avatar (peer {peer.mesh_id})"
