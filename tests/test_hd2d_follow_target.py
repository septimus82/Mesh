"""HD-2D online M3-1: the renderer follows an explicitly set sprite (``Hd2dRenderer.camera_target``) and otherwise the
first sprite with the camera's tag; a net client's SceneView sets its own avatar. The unit cases need no graphics; the
real-window case builds the floors demo's crossing in a hidden window. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade
from engine.hd2d.renderer import PIXELS_PER_METRE, Hd2dRenderer

REPO = Path(__file__).resolve().parents[1]


def sprite(tag: str | None) -> Any:
    return SimpleNamespace(mesh_tag=tag, visible=True)


def renderer(sprites: list[Any], target: Any = None) -> Any:
    """What ``followed`` reads: the scene's sprites (the drawable ones) and the camera's tag."""
    window = SimpleNamespace(scene_controller=SimpleNamespace(all_sprites=sprites))
    return SimpleNamespace(settings=SimpleNamespace(camera=SimpleNamespace(follow="player")), window=window,
                           camera_target=target, _sprites=lambda: [s for s in sprites if s.visible])


@pytest.mark.fast
def test_unset_target_follows_the_first_tagged_sprite() -> None:
    first, second = sprite("player"), sprite("player")
    assert Hd2dRenderer.followed(renderer([sprite(None), first, second])) is first
    assert Hd2dRenderer.followed(renderer([sprite(None)])) is None


@pytest.mark.fast
def test_an_explicit_target_wins_over_the_tag() -> None:
    first, second = sprite("player"), sprite("player")
    assert Hd2dRenderer.followed(renderer([first, second], second)) is second
    other = sprite(None)  # (it need not carry the tag)
    assert Hd2dRenderer.followed(renderer([first, other], other)) is other


@pytest.mark.fast
def test_an_invisible_target_is_still_followed() -> None:
    first, hidden = sprite("player"), sprite("player")
    hidden.visible = False  # (not drawn, so not among the tag rule's candidates; the camera must not jump to a peer)
    assert Hd2dRenderer.followed(renderer([first, hidden], hidden)) is hidden


@pytest.mark.fast
def test_a_removed_target_falls_back_to_the_tag() -> None:
    first, gone = sprite("player"), sprite("player")
    assert Hd2dRenderer.followed(renderer([first], gone)) is first
    assert Hd2dRenderer.followed(renderer([], gone)) is None



def follower(sprites: list[Any], follow: str) -> Any:
    shown = renderer(sprites)
    shown.settings.camera.follow = follow
    return shown


@pytest.mark.fast
def test_the_default_follow_is_the_games_player_by_the_one_rule() -> None:
    """TD2-S5b: the default "player" follow asks engine.player_identity's finder, so a "Player"-tagged or tags-only hero
    is followed (an exact mesh_tag match missed both) and a multiplayer peer's avatar never is."""
    from engine.player_identity import REMOTE_AVATAR

    capital = sprite("Player")
    assert Hd2dRenderer.followed(renderer([sprite(None), capital])) is capital
    tags_only = sprite(None)
    tags_only.mesh_tags = ["hero", "player"]
    assert Hd2dRenderer.followed(renderer([sprite("npc"), tags_only])) is tags_only
    peer, own = sprite("player"), sprite("player")
    setattr(peer, REMOTE_AVATAR, True)
    assert Hd2dRenderer.followed(renderer([peer, own])) is own
    assert Hd2dRenderer.followed(renderer([peer])) is None
    hidden = sprite("Player")
    hidden.visible = False  # (the player not drawn: not followed, as any tag's sprite)
    assert Hd2dRenderer.followed(renderer([hidden])) is None


@pytest.mark.fast
def test_an_explicit_other_follow_tag_keeps_its_exact_match() -> None:
    boat, other = sprite("Boat"), sprite("boat")
    assert Hd2dRenderer.followed(follower([boat, other], "boat")) is other
    assert Hd2dRenderer.followed(follower([sprite("player")], "boat")) is None


GL = pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                        reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")


def crossing_files() -> dict[str, bytes]:
    import json

    sys.path.insert(0, str(REPO / "tooling"))
    try:
        import hd2d_floors_demo
    finally:
        sys.path.remove(str(REPO / "tooling"))
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        built = hd2d_floors_demo.build(Path(tmp) / "proj")
        files = {p.relative_to(built).as_posix(): p.read_bytes() for p in built.rglob("*") if p.is_file()}
    config = json.loads(files["config.json"])
    files["config.json"] = json.dumps({**config, "master_volume": 0.0}).encode()  # (never heard)
    return files


def hidden_view(files: dict[str, bytes], body: Any) -> None:
    """``body(window, view)`` for a hidden window holding the crossing, as a client's SceneView presents it."""
    from unittest.mock import patch

    from mesh_net.demo import open_arena
    from mesh_net.scene_client import SceneView
    from mesh_net.scene_room import SceneRoom

    original = optional_arcade.arcade.Window.__init__

    def hidden(window: Any, *args: Any, **kwargs: Any) -> None:
        original(window, *args, **{**kwargs, "visible": False})

    def make(window: Any, arcade: Any, root: Path, scene: str) -> Any:
        return SceneView(window, arcade, SceneRoom(root / scene, root))

    with patch.object(optional_arcade.arcade.Window, "__init__", hidden), open_arena(files, (640, 480), make) as view:
        body(view.window, view)


@pytest.mark.integration
@GL
@pytest.mark.parametrize("own", [1, 2])
def test_a_client_window_follows_its_own_avatar(own: int) -> None:
    """Two player-tagged avatars far apart in one HD-2D room: the window of the client that is ``own`` looks at its
    own, whichever is first. A client with no avatar of its own follows nobody: the default follow is the game's
    player, never a peer's avatar (TD2-S5b item 1; it followed the first tagged avatar, a peer's)."""
    pytest.importorskip("arcade")
    positions = {1: (160.0, 300.0, 0.0, "ground"), 2: (700.0, 300.0, 0.0, "ground")}  # (x, y, elevation, floor)

    def check(window: Any, view: Any) -> None:
        renderer = window.hd2d_renderer
        assert renderer is not None and renderer.camera_target is None
        view.sync(None, positions, None, 0.1)
        view.scene.entities.apply_pending_ops(view.scene)  # (what the client's draw does next)
        assert renderer.camera_target is None
        assert renderer.followed() is None, "no explicit target and no avatar of its own: never a peer's"
        view.sync(None, positions, own, 0.1)
        mine, other = view.avatars[own], view.avatars[3 - own]
        mine_x, other_x = mine.center_x / PIXELS_PER_METRE, other.center_x / PIXELS_PER_METRE
        assert renderer.camera_target is mine and renderer.followed() is mine
        for _ in range(80):  # (only what the client does each frame: the camera must move by itself)
            view.sync(None, positions, own, 0.1)
            view.draw(0.1)
        assert renderer.camera.target[0] == pytest.approx(mine_x, abs=0.05)
        assert abs(renderer.camera.target[0] - other_x) > 5
        walked = {**positions, own: (450.0, 300.0, 0.0, "ground")}  # (the avatar walks: only the client's frames may move the camera)
        for _ in range(80):
            view.sync(None, walked, own, 0.1)
            view.draw(0.1)
        assert abs(renderer.camera.target[0] - mine_x) > 5
        assert renderer.camera.target[0] == pytest.approx(450.0 / PIXELS_PER_METRE, abs=0.05)
        view.scene.entities.enqueue_despawn(mine)  # (destroyed under the renderer, still set: no stale sprite, no peer)
        view.scene.entities.apply_pending_ops(view.scene)
        assert renderer.camera_target is mine and renderer.followed() is None
        view.sync(None, {3 - own: positions[3 - own]}, own, 0.1)  # (and the client drops it: unset)
        assert renderer.camera_target is None and renderer.followed() is None

    hidden_view(crossing_files(), check)

