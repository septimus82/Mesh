"""A Mesh game window playing a scene hosted by ``python -m mesh_net.server --coop`` (or ``--project``).

Run ``python -m mesh_net.scene_client`` in two terminals (with the server's ``--project DIR --scene ROOM``, and its
``--strip-unsupported`` if it has it, for a project's room: the window plays a disposable copy of that project).
The room loads through the ordinary scene loader and draws through the ordinary renderer and camera. The server owns every rule, so the window keeps only the
presentation behaviours (KEEP) and places what each snapshot says: one avatar per connected player, made from
the scene's player definition, plus the state of the gate, the lever, the enemy and its drop.
"""

from __future__ import annotations

import argparse
import asyncio
import math
from pathlib import Path
from typing import Any

from engine.animation_state import request_animation_state
from engine.behaviours.combat import _try_rumble
from engine.interaction import DEFAULT_INTERACT_MAX_DIST

from . import protocol as wire
from .demo import Arena, open_arena
from .lan import add_client_arguments, client_target
from .scene_room import (
    DEGRADED,
    FACING_NAMES,
    FACINGS,
    HITBOX_S,
    Feedback,
    Prediction,
    SceneRoom,
    check_progress,
    check_state,
    coop_files,
    parse_input,
    strip_unknown,
)

KEEP = ("Animator",)  # draws the picture the server's movement implies
FOLLOW = "CameraFollow"  # the local player's avatar keeps the scene's own camera behaviour
SIZE = (640, 360)
PEER_TINT = (255, 214, 140)
DROP_COLOR = (240, 200, 70, 255)
USED_TINT = (128, 128, 128)
FLASH_TINT = (255, 96, 96)  # an enemy the server confirms hit, for FLASH_S
FLASH_S = 0.15
HIT_SOUND = "assets/sounds/hit.wav"  # (engine.behaviours.hitbox's, as are its volume and profile)
# Marks drawn as scene sprites, so both the 2D renderer and HD-2D's billboards show them (HD-2D ignores a tint).
# A swing (OD4: the window's own at once, a peer's when its state arrives): a white slash over the hitbox, in the
# facing direction, for the hitbox's life. A hit the server confirmed: a red burst on the enemy, for FLASH_S. They
# never share a shape or a colour, so a swing is never mistaken for a hit.
MARK_PX = 48
SWING_RGBA, SWING_EDGE = (255, 255, 255, 245), (70, 150, 255, 255)
HIT_RGBA, HIT_CORE = (255, 48, 32, 255), (255, 220, 90, 255)


class JoinRefused(RuntimeError):
    """This window can't join the room: it would play it differently from the server (check_window_world)."""


def check_window_world(window: Any, room: SceneRoom) -> None:
    """The join guard for an HD-2D room (M1-A-2): this window plays it only on the collision world the server runs.

    The room's identity already holds the collision digest of what this client's own files build (SceneRoom), which
    the server's must match; but the window's own build can still fall back to 2D (engine.hd2d.runtime.configure_scene:
    a texture missing, the driver refusing) or differ. So the window joins only with a World (``hd2d_world``, no
    ``hd2d_error``) whose digest is the room's. A 2D room needs nothing."""
    if room.digest is None:
        return
    world, error = getattr(window, "hd2d_world", None), getattr(window, "hd2d_error", None)
    if world is None or error:
        raise JoinRefused(f"this window plays the HD-2D room in 2D ({error or 'no collision world'}): it can't join "
                          "a room the server runs on 3D floors")
    if world.collision_digest() != room.digest:
        raise JoinRefused("this window's HD-2D collision world differs from the room the server runs")


class SceneView:
    """One room's presentation in a GameWindow: the loaded scene with only the presentation behaviours (KEEP), one
    avatar per player the server reports, and the gate, lever, enemy and drop states it sends. A world client
    (mesh_net.world_client) builds one per room it enters."""

    def __init__(self, window: Any, arcade: Any, room: SceneRoom) -> None:
        check_window_world(window, room)  # (before anything changes in the window)
        self.window, self.arcade = window, arcade
        self.room, self.identity = room, room.identity
        sc = self.scene = window.scene_controller
        sprites = [s for s in sc.all_sprites if getattr(s, "mesh_id", None)]
        loaded = sorted(s.mesh_id for s in sprites)
        if loaded != room.ids:
            raise RuntimeError(f"the loaded room's objects differ from its scene file's: missing "
                               f"{sorted(set(room.ids) - set(loaded))}, extra {sorted(set(loaded) - set(room.ids))}")
        self.sprites = {s.mesh_id: s for s in sprites}
        template = next(s for s in sprites if getattr(s, "mesh_tag", None) == "player")
        self.template = dict(template.mesh_entity_data)
        sc.entities.enqueue_despawn(template)  # every player is an avatar the server reports, this one included
        del self.sprites[template.mesh_id]
        for sprite in self.sprites.values():
            self._keep(sprite, KEEP)
        sc.entities.apply_pending_ops(sc)
        self.doors, self.levers = sorted(room.doors), sorted(room.levers)
        self.colors = {i: tuple(self.sprites[i].color) for i in self.levers}
        self.avatars: dict[int, Any] = {}
        self.drops: dict[str, Any] = {}
        self.enemy_colors = {i: tuple(self.sprites[i].color) for i in room.enemies}
        self.flashes: dict[str, float] = {}  # enemy -> seconds of its hit flash left
        self.marks: list[list[Any]] = []  # [sprite, seconds left, the sprite it stays on or None]: swings and hits
        self.own_swing: tuple[Any, float, float] | None = None  # the window's last own swing mark, and where from
        self.textures: dict[str, Any] = {}

    def check(self, msg: wire.Message) -> None:
        check_state(msg, self.identity, self.room)
        named = {*msg["open"], *msg["used"], *msg["drops"], *(r[0] for r in msg["enemies"]), *(r[0] for r in msg["loot"])}
        if not named <= self.sprites.keys():
            raise wire.Invalid("the server names objects this room does not have")

    def _keep(self, sprite: Any, names: tuple[str, ...]) -> None:
        sprite.mesh_behaviours = [b for b in sprite.mesh_behaviours if b in names]
        self.scene._rebuild_behaviours_for_sprite(sprite)

    @staticmethod
    def drops_at(state: wire.Message) -> dict[str, tuple[float, float]]:
        """Where each drop in ``state`` lies: its enemy's row in that same state (where it died; SceneRoom._take
        measures from there), never the enemy's sprite, which Playback shows two ticks behind (#616 review)."""
        return {r[0]: (r[3], r[4]) for r in state["enemies"] if r[0] in state["drops"]}

    def near_drop(self, x: float, y: float, state: wire.Message) -> bool:
        return any(math.hypot(x - dx, y - dy) <= DEFAULT_INTERACT_MAX_DIST for dx, dy in self.drops_at(state).values())

    def _texture(self, kind: str) -> Any:
        """A mark's picture, drawn once per view (no art: the packaged player has no attack clip): ``swing0`` to
        ``swing3``, a crescent bulging the way of FACINGS[k] (the picture itself turned, as HD-2D's billboards ignore a
        sprite's angle), or ``hit``, a burst."""
        if kind not in self.textures:
            from PIL import Image, ImageDraw  # noqa: PLC0415

            image = Image.new("RGBA", (MARK_PX, MARK_PX), (0, 0, 0, 0))
            draw, c = ImageDraw.Draw(image), MARK_PX / 2
            if kind.startswith("swing"):  # bulging right, then turned a quarter anticlockwise per facing
                draw.arc((1, 1, MARK_PX - 2, MARK_PX - 2), -75, 75, fill=SWING_EDGE, width=10)
                draw.arc((3, 3, MARK_PX - 4, MARK_PX - 4), -66, 66, fill=SWING_RGBA, width=6)
                image = image.rotate(90 * int(kind[5:]))
            else:  # a burst: eight rays round a bright core
                for k in range(8):
                    a = k * math.pi / 4
                    draw.line((c, c, c + math.cos(a) * (c - 2), c + math.sin(a) * (c - 2)), fill=HIT_RGBA, width=5)
                draw.ellipse((c - 9, c - 9, c + 9, c + 9), fill=HIT_CORE, outline=HIT_RGBA, width=3)
            self.textures[kind] = self.arcade.Texture(image, hash=f"mesh_net_{kind}_mark")
        return self.textures[kind]

    def _mark(self, kind: str, x: float, y: float, body: Any, seconds: float, on: Any = None) -> Any:
        """A ``kind`` mark centred at (x, y), at ``body``'s height and floor (HD-2D draws it there), for ``seconds``
        (``on``: a sprite it stays on while it lasts)."""
        mark = self.arcade.Sprite(self._texture(kind))
        mark.center_x, mark.center_y = x, y
        mark.mesh_id = mark.mesh_name = f"{kind.rstrip('0123')}_mark"
        mark.mesh_entity_data = {"elevation": (getattr(body, "mesh_entity_data", None) or {}).get("elevation", 0.0)}
        mark.mesh_hd2d_floor = getattr(body, "mesh_hd2d_floor", None)
        self.scene.entities.enqueue_spawn(mark, layer_name="entities", is_solid=False)
        self.marks.append([mark, seconds, on])
        return mark

    def swing(self, eid: int, own: bool, facing: int = 3) -> None:
        """Combat.attack's presentation on the avatar of ``eid``: its attack animation and sound, for the local player
        (``own``) the rumble, and the swing's mark: a slash over the hitbox the server makes (the room's reach ahead in
        ``facing``, an index into FACINGS), for its life. Presentation only: whether it hits, the server says
        (``flash``)."""
        sprite = self.avatars.get(eid)
        if sprite is None:
            return
        fx, fy = FACINGS[facing]
        mark = self._mark(f"swing{facing}", sprite.center_x + fx * self.room.reach,
                          sprite.center_y + fy * self.room.reach, sprite, HITBOX_S)
        if own:  # (where the server will strike from: the avatar as the press showed it)
            self.own_swing = (mark, sprite.center_x, sprite.center_y)
        if getattr(sprite, "mesh_animator", None):
            request_animation_state(sprite, str(self.room.combat["attack_anim"]), priority=10, ttl=0.5)
        audio = getattr(self.window, "audio", None)
        if audio is not None:
            audio.play_world_sfx(str(self.room.combat["attack_sound"]), world_pos=(float(sprite.center_x),
                                 float(sprite.center_y)), window=self.window, base_volume=0.5, profile="attack")
        if own:
            _try_rumble(self.window, 0.2, 0.03)

    def aim(self, facing: int) -> None:
        """Turn the window's own last swing, while it shows, to ``facing``: the way the server will strike once it has
        read the input the attack rides (a direction pressed after Space, before the send, turns it first)."""
        if self.own_swing is None or not any(m is self.own_swing[0] for m, *_ in self.marks):
            return
        mark, x, y = self.own_swing
        fx, fy = FACINGS[facing]
        mark.texture = self._texture(f"swing{facing}")
        mark.center_x, mark.center_y = x + fx * self.room.reach, y + fy * self.room.reach

    def flash(self, enemy: str) -> None:
        """A hit the server confirmed (the enemy's hit count rose): the enemy flashes and the Hitbox's hit sound plays."""
        sprite = self.sprites[enemy]
        sprite.color = FLASH_TINT
        self.flashes[enemy] = FLASH_S
        self._mark("hit", sprite.center_x, sprite.center_y - 2, sprite, FLASH_S, on=sprite)  # (drawn in front of it)
        audio = getattr(self.window, "audio", None)
        if audio is not None:
            audio.play_world_sfx(HIT_SOUND, world_pos=(float(sprite.center_x), float(sprite.center_y)),
                                 window=self.window, base_volume=0.6, profile="melee")

    def _spawn(self, eid: int, own: bool) -> Any:
        data = {**self.template, "id": f"net_player_{eid}", "name": f"Player {eid}"}
        sprite = self.scene._create_sprite(data)
        self._keep(sprite, KEEP + ((FOLLOW,) if own else ()))
        if not own:
            sprite.color = PEER_TINT
        self.scene.entities.enqueue_spawn(sprite, layer_name=data.get("layer") or "entities", is_solid=False)
        return sprite

    def sync(self, state: wire.Message | None, positions: dict[int, tuple[float, float, float, str | None]],
             own: int | None, dt: float, enemies: dict[str, tuple[float, float, float, str | None]] | None = None) -> None:
        """Make the room look like ``state``, its players at ``positions`` and its enemies at ``enemies`` (x, y,
        elevation, floor: a snapshot row's, mesh_net.protocol; Playback's, two ticks behind) (``own``: the local
        player's avatar)."""
        for enemy in list(self.flashes):
            self.flashes[enemy] -= dt
            if self.flashes[enemy] <= 0:
                del self.flashes[enemy]
                self.sprites[enemy].color = self.enemy_colors[enemy]
        for entry in list(self.marks):
            entry[1] -= dt
            if entry[1] <= 0:
                self.marks.remove(entry)
                self.scene.entities.enqueue_despawn(entry[0])
        for eid in [e for e in self.avatars if e not in positions]:
            self.scene.entities.enqueue_despawn(self.avatars.pop(eid))
        for eid, at in positions.items():
            sprite = self.avatars.get(eid)
            if sprite is None:
                sprite = self.avatars[eid] = self._spawn(eid, eid == own)
                sprite.center_x, sprite.center_y = at[:2]
                self._face(sprite, next((r[3] for r in state["players"] if r[0] == eid), None) if state else None)
            self._place(sprite, at, dt)
        for enemy, at in (enemies or {}).items():  # (M4-4: walking on the server; shown as peers are, never predicted)
            self._place(self.sprites[enemy], at, dt)
        for mark, _, on in self.marks:  # (a hit's burst stays on its enemy, walking or not)
            if on is not None:
                mark.center_x, mark.center_y = on.center_x, on.center_y - 2
                mark.mesh_entity_data["elevation"] = (getattr(on, "mesh_entity_data", None) or {}).get("elevation", 0.0)
                mark.mesh_hd2d_floor = getattr(on, "mesh_hd2d_floor", None)
        renderer = getattr(self.window, "hd2d_renderer", None)
        if renderer is not None:  # (every frame: a room change or a resume brings a new renderer and avatar)
            renderer.camera_target = self.avatars.get(own) if own is not None else None
        if state is None:
            return
        for door in self.doors:
            self.sprites[door].visible = door not in state["open"]
        for lever in self.levers:
            self.sprites[lever].color = USED_TINT if lever in state["used"] else self.colors[lever]
        for enemy, hp, *_ in state["enemies"]:  # (its hit count: Feedback; its placement: ``enemies``)
            self.sprites[enemy].visible = hp > 0
        for enemy in [e for e in self.drops if e not in state["drops"]]:
            self.scene.entities.enqueue_despawn(self.drops.pop(enemy))
        for enemy, (x, y) in self.drops_at(state).items():
            if enemy not in self.drops:
                drop = self.drops[enemy] = self.arcade.SpriteCircle(6, DROP_COLOR)
                drop.center_x, drop.center_y = x, y
                drop.mesh_id = drop.mesh_name = f"drop:{enemy}"
                self.scene.entities.enqueue_spawn(drop, layer_name="entities", is_solid=False)

    @staticmethod
    def _face(sprite: Any, facing: int | None) -> None:
        """A new avatar faces the way its row says (an arrival's facing, E18: the server turned it as single-player
        does); from then on its Animator turns it by how it moves. (Its Animator's set_facing, as
        PlayerController.face sets it in single-player.)"""
        if facing is None:
            return
        for behaviour in getattr(sprite, "mesh_behaviours_runtime", None) or ():
            if callable(setter := getattr(behaviour, "set_facing", None)):
                setter(FACING_NAMES[facing])

    def _place(self, sprite: Any, at: tuple[float, float, float, str | None], dt: float) -> None:
        """A body where the server's row puts it (x, y, elevation, floor), its Animator walking or standing by how far
        it moved since the last frame."""
        x, y, elevation, floor = at
        vx, vy = ((x - sprite.center_x) / dt, (y - sprite.center_y) / dt) if dt > 0 else (0.0, 0.0)
        sprite.center_x, sprite.center_y = x, y
        sprite.mesh_velocity_x, sprite.mesh_velocity_y = vx, vy  # the Animator walks or stands by these
        if self.room.world is not None:  # HD-2D: where the server stands it (what the renderer draws from)
            sprite.mesh_entity_data["elevation"] = elevation
            sprite.mesh_hd2d_floor = floor

    def draw(self, dt: float) -> None:
        self.scene.entities.apply_pending_ops(self.scene)
        self.scene.update(dt)  # the kept behaviours: animation, and the local avatar's camera follow
        renderer = getattr(self.window, "hd2d_renderer", None)
        if renderer is not None:  # (single-player's tick does this: the HD-2D camera moves toward its target)
            renderer.update(dt)
        lighting = getattr(self.window, "lighting", None)
        if lighting is not None:
            lighting.update(dt)
        self.window.on_draw()


class SceneArena(Arena):
    feedback: Feedback
    prediction: Prediction

    def __init__(self, window: Any, arcade: Any, root: Path, scene: str, strip: bool = False) -> None:
        """``strip``: the room as the server's ``--strip-unsupported`` plays it (SceneRoom): a DEGRADED diagnostic,
        printed line by line and shown first in the window's caption."""
        super().__init__(window, arcade)
        # what the server builds, from own files
        room = SceneRoom(root / scene, root, strip=strip)
        self.view = SceneView(window, arcade, room)
        self.marker = f"{DEGRADED} | " if strip else ""
        for line in room.stripped:
            print(f"{DEGRADED}: {line}", flush=True)
        for line in room.ignored:
            print(f"Mesh does NOT run online (drawn here, doing nothing): {line}", flush=True)
        self.identity = self.view.identity
        self.checks = {"check": self.view.check, "check_input": parse_input, "progress": check_progress}
        self.feedback = Feedback()
        self.prediction = Prediction()
        self.last: float | None = None

    # (the room's presentation, as tooling/net_scene_probe.py reads it)
    scene = property(lambda self: self.view.scene)
    sprites = property(lambda self: self.view.sprites)
    avatars = property(lambda self: self.view.avatars)
    drops = property(lambda self: self.view.drops)

    def press(self, symbol: int, modifiers: int) -> bool:
        client = self.client
        if symbol == self.arcade.key.SPACE and client and symbol not in self.action_keys:
            self.action_keys.add(symbol)
            tick = self.feedback.press(self.clock())  # (in the cooldown: no swing, and nothing sent)
            if tick is not None:
                # the server judges its cooldown on this tick, as the window did, and its targets where the window
                # showed them (Playback's cursor at the frame on screen: M4-5's view tick)
                self.act("attack", tick, self.playback.cursor)
                own = next(r for r in client.state["players"] if r[0] == client.entity)
                # at once, facing as the server will (Prediction): the server confirms only a hit
                self.view.swing(client.entity, own=True, facing=self.prediction.facing(own[3]))
            return True
        if symbol == self.arcade.key.E and client and symbol not in self.action_keys:
            self.action_keys.add(symbol)
            # (where the window shows itself: the server runs it from there, Prediction)
            body = self.prediction.body
            own = next(r for r in client.state["players"] if r[0] == client.entity)
            x, y = (body.center_x, body.center_y) if body else (own[1], own[2])
            self.act("take" if self.view.near_drop(x, y, client.state) else "use")
            return True
        return super().press(symbol, modifiers)

    def on_state(self, state: wire.Message, entity: int, fresh: bool) -> None:
        """Others' swings and every hit, as the server's counters confirm them, and the own avatar reconciled; a
        welcome is a new baseline, and a new prediction."""
        if fresh:
            self.feedback.baseline(state, self.view.room.cooldown, self.clock())
            self.prediction.start(self.view.room, state, entity)
            return
        self.prediction.reconcile(state, entity)
        swung, hit = self.feedback.update(state, entity, self.clock())
        rows = {r[0]: r for r in state["players"]}
        for eid in swung:
            self.view.swing(eid, own=False, facing=rows[eid][3])  # (facing as that state has it: its attack's)
        for enemy in hit:
            self.view.flash(enemy)

    def aim(self) -> None:
        client = self.client
        if client is not None:
            own = next(r for r in client.state["players"] if r[0] == client.entity)
            self.view.aim(self.prediction.facing(own[3]))

    def describe(self, state: wire.Message, entity: int) -> str:
        enemies = ", ".join(f"{self.sprites[r[0]].mesh_name} {r[1]:g}" for r in state["enemies"])
        loot = sum(1 for _, holder in state["loot"] if holder == entity)
        gate = "open" if state["open"] else "locked"
        return f"P{entity} | gate {gate} | {enemies} | loot {loot} | E use/take, Space attack, F2 leave"

    def draw(self, now: float) -> None:
        """Remote players and enemies two ticks behind, as Playback plays them; the local one where it predicts
        itself."""
        dt = 0.0 if self.last is None else min(0.1, now - self.last)
        self.last = now
        client = self.client
        state = client.state if client else None
        positions = self.playback.positions(now) if state else {}
        if client and state and self.prediction.body is not None:
            positions[client.entity] = self.prediction.shown(dt)
        enemies = self.playback.enemies(now) if state else {}
        self.view.sync(state, positions, client.entity if client else None, dt, enemies)
        self.view.draw(dt)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=46870)
    parser.add_argument("--project", type=Path, help="play a room of this Mesh project (with --scene), as the server's "
                                                     "--project hosts it; from a disposable copy of its files")
    parser.add_argument("--scene", help="with --project: the room, a room key of the project's world file or a scene "
                                        "path in the project")
    parser.add_argument("--strip-unsupported", action="store_true",
                        help="with --project: as the server's, a DEGRADED diagnostic (never real play), marked so in "
                             "the window's title and caption")
    add_client_arguments(parser)
    args = parser.parse_args()
    if (args.project is None) != (args.scene is None):
        parser.error("--project and --scene go together")
    if args.strip_unsupported and args.project is None:
        parser.error("--strip-unsupported needs --project")
    server, secret = client_target(parser, args)
    with project_arena(args.project, args.scene, args.strip_unsupported) as arena:
        arena.server, arena.secret = server, secret
        asyncio.run(arena.run(args.port))


def project_arena(project: Path | None, scene: str | None, strip: bool = False, size: tuple[int, int] = SIZE) -> Any:
    """The window (open_arena) for the packaged co-op room, or for ``scene`` of ``project`` (mesh_net.world.project_copy:
    inside the project) on a disposable copy of its files; ``strip``: as the server's --strip-unsupported, a DEGRADED
    diagnostic (printed, and in the window's title)."""
    if project is None:
        return open_arena(coop_files(), size, SceneArena)
    from .world import project_copy  # noqa: PLC0415

    files, rel, skipped = project_copy(project.resolve(), str(scene))
    for line in skipped:
        print(f"Mesh did not copy: {line}", flush=True)
    for line in strip_unknown(files, rel) if strip else ():  # (as the server's copy: mesh_net.server.project_room)
        print(f"{DEGRADED}: {line}: taken off, so it runs nowhere (here and on the server)", flush=True)
    title = f"Mesh local room - {DEGRADED}, not for real play" if strip else "Mesh local room"
    return open_arena(files, size, lambda window, arcade, root, loaded: SceneArena(window, arcade, root, loaded, strip),
                      rel, title)


if __name__ == "__main__":
    main()
