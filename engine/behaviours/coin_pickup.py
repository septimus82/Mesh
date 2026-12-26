"""CoinPickup: a coin a DropTable scattered (``coins``, #806 E44). It bounces where it landed, spinning, and the player
collects it by walking into it: its value goes to its counter with a floating "+N". Never saved: it is gone on a room
change and no save or room memory holds it (``mesh_unsaved``)."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence, cast

import engine.optional_arcade as optional_arcade
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.world import World, _on_level, same_level
from engine.hud_model import find_player
from engine.i18n import tr
from engine.log_utils import get_logger
from engine.paths import resolve_path

from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

_LOG = get_logger("engine.behaviours.coin_pickup")

# Saltwake's tuning: three hops (px high, seconds long), each h * 4t(1 - t), then at rest REST px over the floor.
HOPS: tuple[tuple[float, float], ...] = ((26.0, 0.42), (11.0, 0.28), (4.0, 0.18))
REST = 3.0
STAGGER = 0.07  # s between one coin of a drop and the next
PICKUP_AFTER = 0.3  # s into its bounce before it can be collected (it pops out of the enemy first)
SCATTER = (8.0, 22.0)  # px from where the enemy fell (nearest, farthest): DropTable ``scatter``'s default
TRIES = 6  # landing spots tried before one falls on the enemy's spot
HALF = 0.15  # m: half a coin, what has to fit where it lands (HD-2D)
MAX_COINS = 40  # per drop; the rest of the money is paid at once
TEXT_COLOR = (255, 221, 110)


def split(amount: int, values: Sequence[int]) -> list[int]:
    """The coins ``amount`` is paid in, biggest first: 123 with 100, 10 and 1 is [100, 10, 10, 1, 1, 1]. What no coin
    is small enough for is left out (the caller pays it at once)."""
    out: list[int] = []
    for value in sorted({v for v in values if v > 0}, reverse=True):
        count, amount = divmod(amount, value)
        out += [value] * count
    return out


def parse_scatter(raw: Any) -> tuple[float, float]:
    """A DropTable ``scatter``: ``[nearest, farthest]`` px (either order, none below 0), else SCATTER (with a
    warning when something unusable was given)."""
    if raw is None:
        return SCATTER
    try:
        near, far = sorted(max(0.0, float(v)) for v in raw if not isinstance(v, bool))
        if math.isfinite(far):
            return near, far
    except (TypeError, ValueError):
        pass
    _LOG.warning("DropTable scatter %r is not [nearest, farthest] px: using %s", raw, list(SCATTER))
    return SCATTER


def hop(t: float) -> float:
    """How high (px) a coin is over its floor ``t`` s into its bounce."""
    for height, length in HOPS:
        if t < length:
            s = max(0.0, t) / length
            return REST + height * 4.0 * s * (1.0 - s)
        t -= length
    return REST


def _sheet(sprite: str) -> dict[str, Any]:
    """The strip ``sprite`` is, from its sidecar ``<name>.json`` (``{"w", "h", "frames", "fps"}``), or {} (a still)."""
    path = resolve_path(Path(sprite).with_suffix(".json").as_posix())
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _LOG.warning("Coin sheet %s unreadable, the coin is drawn still: %s", path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def coin_entity(tier: dict[str, Any], spot: dict[str, Any], currency: str, delay: float) -> dict[str, Any]:
    """The object a coin of ``tier`` (a DropTable ``coins`` entry) is, at ``spot`` (x, y, elevation px). Its sprite is
    a horizontal strip spun as clip ``spin`` when the tier, or the sprite's sidecar .json, gives ``w``, ``h`` and
    ``frames`` over 1 (``fps``: 10)."""
    sheet = {**_sheet(tier["sprite"]), **{k: tier[k] for k in ("w", "h", "frames", "fps") if k in tier}}
    entity: dict[str, Any] = {
        "name": "Coin", "x": float(spot["x"]), "y": float(spot["y"]), "elevation": float(spot.get("elevation", 0.0)),
        "sprite": tier["sprite"], "scale": float(tier.get("scale", 1.0)), "layer": "entities",
        "behaviours": ["CoinPickup"],
        "behaviour_config": {"CoinPickup": {"value": int(tier["value"]), "currency": currency,
                                            "sound": str(tier.get("sound") or ""), "delay": float(delay)}},
    }
    try:
        w, h, frames, fps = int(sheet["w"]), int(sheet["h"]), int(sheet["frames"]), float(sheet.get("fps", 10.0))
    except (KeyError, TypeError, ValueError):
        return entity
    if frames > 1 and w > 0 and h > 0 and fps > 0:
        entity["sprite_sheet"] = {"frame_width": w, "frame_height": h}
        entity["animations"] = {"spin": {"frames": list(range(frames)), "fps": fps, "loop": True}}
    return entity


def land(window: BehaviourWindow, coin: Any, spot: dict[str, Any], rng: random.Random,
         scatter: tuple[float, float] = SCATTER) -> None:
    """Put ``coin`` ``scatter`` px (nearest, farthest) out from ``spot`` (x, y, elevation px[, floor]) in a random direction, where it fits:
    clear of the room's 2D solids (with an HD-2D World: those on the level it lands on, as World.move has them) and,
    with a World, on a floor World.stand takes within a step of the spot's (that floor is its ``mesh_hd2d_floor``).
    Where no try fits (a corner), on the spot itself, on the spot's floor."""
    world = getattr(window, "hd2d_world", None)
    solids = list(getattr(window.scene_controller, "solid_sprites", None) or ())
    x0, y0, z0 = float(spot["x"]), float(spot["y"]), float(spot.get("elevation", 0.0))
    for _ in range(TRIES):
        angle, reach = rng.uniform(0.0, 2.0 * math.pi), rng.uniform(*scatter)
        x, y = x0 + reach * math.cos(angle), y0 + reach * math.sin(angle)
        coin.center_x, coin.center_y = x, y
        z, floor, level = z0, spot.get("floor"), solids
        if isinstance(world, World):
            found = world.stand(x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, z0 / PIXELS_PER_METRE, HALF, HALF)
            if found is None:
                continue
            z, floor = round(found[0] * PIXELS_PER_METRE, 3), found[1]
            level = [s for s in solids if _on_level(s, found[0], world.body, world.step)]
        if not any(optional_arcade.arcade.check_for_collision(coin, solid) for solid in level):
            coin.mesh_entity_data["elevation"] = z
            if isinstance(floor, str):
                coin.mesh_hd2d_floor = floor
            return
    coin.center_x, coin.center_y = x0, y0
    coin.mesh_entity_data["elevation"] = z0
    if isinstance(spot.get("floor"), str):
        coin.mesh_hd2d_floor = spot["floor"]


@register_behaviour(
    "CoinPickup",
    description="A coin a DropTable dropped: bounces, then the player collects it by touch.",
    config_fields=[
        {"name": "value", "type": "int", "default": 1, "description": "What it adds to its counter."},
        {"name": "currency", "type": "string", "default": "gold", "description": "The counter it adds to."},
        {"name": "sound", "type": "string", "default": "", "description": "Sound played when it is collected."},
        {"name": "delay", "type": "float", "default": 0.0, "description": "Seconds hidden before it pops out."},
    ],
)
class CoinPickup(Behaviour):
    """Bounces (HOPS: in an HD-2D room as its elevation, in 2D as its height on screen) after ``delay`` s hidden, then
    rests REST px up; from PICKUP_AFTER s into its bounce the player touching it on its level collects it."""

    PARAM_DEFS = {
        "value": ParamDef(int, default=1, description="What it adds to its counter."),
        "currency": ParamDef(str, default="gold", description="The counter it adds to."),
        "sound": ParamDef(str, default="", description="Sound played when it is collected."),
        "delay": ParamDef(float, default=0.0, description="Seconds hidden before it pops out."),
    }

    def __init__(self, entity: Any, window: BehaviourWindow, **config: Any) -> None:
        super().__init__(entity, window, **config)
        self.value = max(0, int(self.config.get("value", 1) or 0))
        self.currency = str(self.config.get("currency") or "gold")
        self.sound = str(self.config.get("sound") or "")
        self.age = -max(0.0, float(self.config.get("delay", 0.0) or 0.0))
        self._floor: float | None = None  # elevation (HD-2D) or centre y (2D) it rests on: read once it has landed
        self._hd2d = False
        self.taken = False
        if self.age < 0:
            entity.visible = False

    def update(self, dt: float) -> None:
        if self.taken:
            return
        data = cast(Any, self.entity).mesh_entity_data
        if self._floor is None:  # (an HD-2D room is one with its renderer: it may have no World, engine.hd2d.runtime)
            self._hd2d = getattr(self.window, "hd2d_renderer", None) is not None
            self._floor = float(data.get("elevation", 0.0)) if self._hd2d else float(self.entity.center_y)
        self.age += dt
        if self.age < 0:
            return
        self.entity.visible = True
        if self._hd2d:
            data["elevation"] = self._floor + hop(self.age)
        else:
            self.entity.center_y = self._floor + hop(self.age)
        if self.age >= PICKUP_AFTER:
            self._collect_if_touched()

    def _collect_if_touched(self) -> None:
        player = find_player(self.window)
        if player is None or not optional_arcade.arcade.check_for_collision(self.entity, player):
            return
        if not same_level(getattr(self.window, "hd2d_world", None), self.entity, player):
            return
        if not self.window.should_collide(self.entity, player):
            return
        self.taken = True
        self.window.game_state_controller.add_counter(self.currency, self.value)
        overlay = self.window.damage_numbers_overlay
        if overlay is not None:
            overlay.show_text(self.entity, tr("UI_COIN_PICKED_UP", amount=self.value), TEXT_COLOR)
        audio = self.window.audio
        if self.sound and audio is not None:
            audio.play_sound(self.sound)
        self.entity.remove_from_sprite_lists()
