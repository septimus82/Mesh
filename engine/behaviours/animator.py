"""Simple sprite animation behaviour."""

from __future__ import annotations

import math
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Dict, List

from ..logging_tools import get_logger
from ..paths import on_project_changed
from ..player_identity import is_player
from .base import Behaviour, ParamDef
from .registry import register_behaviour

logger = get_logger(__name__)

FACINGS_4 = ("up", "down", "left", "right")
FACINGS_8 = ("right", "up_right", "up", "up_left", "left", "down_left", "down", "down_right")  # 45 deg sectors, CCW from east
NEAREST_4 = {"up_right": "right", "up_left": "left", "down_left": "left", "down_right": "right"}  # no velocity: as 4-way
STOP_LATCH = 0.12  # s: a diagonal that dropped to one of its own cardinals this recently before a stop is kept...
DIAGONAL_HOLD = 0.1  # s: ...if it had been walked at least this long (a turn's one-frame overlap is not a diagonal)


def _directional_kind(clip: str) -> str | None:
    """``walk`` for ``walk_down_left`` (a facing suffix, longest first), else None."""
    for facing in sorted(FACINGS_8, key=len, reverse=True):
        if clip.endswith("_" + facing) and len(clip) > len(facing) + 1:
            return clip[: -len(facing) - 1]
    return None


def resting_clip(clips: dict[str, Any], idle: str = "idle") -> str:
    """The clip an object with a feet line (``feet_up``) rests in: its idle clip, whichever way it faces, else its first."""
    return idle if idle in clips else next((c for c in clips if _directional_kind(c) == idle), next(iter(clips)))


if TYPE_CHECKING:  # pragma: no cover - typing only
    import arcade

    from engine.behaviour_window import BehaviourWindow


def _sheet_geometry(definition: dict) -> tuple[int, int, int, int]:
    """A sheet clip's (frame_width, frame_height, frames, start)."""
    return (definition.get("frame_width") or definition.get("width") or 32,
            definition.get("frame_height") or definition.get("height") or 32,
            definition.get("frames", 1), definition.get("start", 0))


# Equipment layers: the player's frame with its equipped items' layer frames drawn over it, one Texture per
# (body frame, mirrored, layer frames), shared by every Animator (a room change rebuilds the player's). 256 holds every
# frame of a player's clips in one outfit (8 facings x idle and walk plus combat clips is ~100-200), so playing never
# misses; an outfit change makes new ones and the least recently drawn go.
COMPOSITE_LIMIT = 256
_composites: OrderedDict[tuple, Any] = OrderedDict()
_missing_layer_sheets: set[str] = set()


@on_project_changed
def clear_missing_layer_sheets() -> None:
    """Another project's missing sheet of the same path is warned of again (TD0 B-12)."""
    _missing_layer_sheets.clear()


def _composite(body: Any, layers: list[Any], mirror: bool) -> Any:
    """``body`` with ``layers`` over it, bottom first, at the body frame's size. The body frame's hit box: a sword
    reaching out must not move the hit box, the shadow or the depth sort. Pictures are composited unflipped (a
    flipped arcade Texture flips only when drawn) and the result mirrored in its pixels for a ``flip_x`` clip."""
    key = (body, mirror, *layers)
    texture = _composites.get(key)
    if texture is not None:
        _composites.move_to_end(key)
        return texture
    from PIL import Image, ImageOps  # noqa: PLC0415

    import engine.optional_arcade as optional_arcade  # noqa: PLC0415

    image = body.image.convert("RGBA")
    for layer in layers:
        image = Image.alpha_composite(image, layer.image.convert("RGBA"))
    if mirror:
        image = ImageOps.mirror(image)
    texture = _composites[key] = optional_arcade.arcade.Texture(image, hit_box_points=body.hit_box_points)
    if len(_composites) > COMPOSITE_LIMIT:
        _composites.popitem(last=False)
    return texture


@register_behaviour(
    "Animator",
    description="Cycles sprite textures using named animation states.",
    config_fields=[
        {
            "name": "animations",
            "description": "Mapping of state name to a list of texture paths",
            "type": "object",
            "default": {},
        },
        {
            "name": "animation_state",
            "description": "Initial animation state to play",
            "type": "string",
            "default": "idle",
        },
        {
            "name": "animation_frame_rate",
            "description": "Frames per second for the active animation",
            "type": "float",
            "default": 8.0,
        },
        {
            "name": "enable_auto_state",
            "description": "Automatically switch idle/walk based on movement",
            "type": "bool",
            "default": False,
        },
        {
            "name": "idle_clip",
            "description": "Clip to use when speed is below threshold",
            "type": "string",
            "default": "idle",
        },
        {
            "name": "walk_clip",
            "description": "Clip to use when speed is above threshold",
            "type": "string",
            "default": "walk",
        },
        {
            "name": "speed_threshold",
            "description": "Minimum speed to consider the entity moving",
            "type": "float",
            "default": 1.0,
        },
        {
            "name": "override_duration",
            "description": "Default duration (seconds) for temporary state overrides",
            "type": "float",
            "default": 0.2,
        },
        {
            "name": "directional_mode",
            "description": "Direction handling: 'none', '4-way' or '8-way' for directional idle/walk clips",
            "type": "string",
            "default": "none",
        },
        {
            "name": "facing_default",
            "description": "Initial facing direction (up/down/left/right; 8-way also up_right, down_left...)",
            "type": "string",
            "default": "down",
        },
    ],
)
class SpriteAnimatorBehaviour(Behaviour):
    """Cycles through sprite textures based on animation state."""

    PARAM_DEFS = {
        "animations": ParamDef(dict, default={}, description="Mapping of state name to a list of texture paths"),
        "animation_state": ParamDef(str, default="idle", description="Initial animation state to play"),
        "animation_frame_rate": ParamDef(float, default=8.0, description="Frames per second for the active animation"),
        "enable_auto_state": ParamDef(bool, default=False, description="Auto idle/walk switching based on movement"),
        "idle_clip": ParamDef(str, default="idle", description="Clip to use when idle"),
        "walk_clip": ParamDef(str, default="walk", description="Clip to use when moving"),
        "speed_threshold": ParamDef(float, default=1.0, description="Speed threshold for walk detection"),
        "override_duration": ParamDef(float, default=0.2, description="Default duration for state overrides"),
        "directional_mode": ParamDef(str, default="none", description="Direction handling: none, 4-way or 8-way"),
        "facing_default": ParamDef(str, default="down", description="Initial facing direction"),
    }

    def __init__(self, entity, window: BehaviourWindow, **config) -> None:
        super().__init__(entity, window, **config)

        raw_animations = self.config.get("animations") or {}
        self.animations: Dict[str, List[arcade.Texture]] = {}
        self.animation_configs: Dict[str, dict] = {}

        for name, definition in raw_animations.items():
            textures: List[arcade.Texture] = []

            # Case 1: List of paths (Legacy)
            if isinstance(definition, list):
                for frame_path in definition:
                    t = window.assets.get_texture(frame_path)
                    if t:
                        textures.append(t)
                default_fps = float(self.config.get("animation_frame_rate", 8.0))
                self.animation_configs[name] = {"fps": default_fps, "mode": "loop"}

            # Case 2: Sprite sheet definition
            elif isinstance(definition, dict):
                sheet_path = definition.get("sheet")
                if sheet_path:
                    # Sprite sheet mode
                    try:
                        # We need frame dimensions. If not provided, we might be in trouble or need to guess.
                        # For now, require them or assume square if only one dim provided?
                        # Let's assume the user provides frame_width/height or we fail.
                        # Actually, let's look for 'frame_width' and 'frame_height' in the definition.
                        # If not found, maybe we can infer from 'cols'/'rows' if we load the full image first?
                        # For simplicity, let's require frame_width/height in the JSON for now.

                        # Wait, arcade.load_spritesheet arguments: file_name, sprite_width, sprite_height, sprite_count, columns, margin
                        # My asset manager wrapper: path, frame_width, frame_height, total_frames, start_frame

                        fw, fh, count, start = _sheet_geometry(definition)
                        textures = window.assets.load_sprite_sheet(sheet_path, fw, fh, count, start)
                    except Exception as e:
                        print(f"[Mesh][Animator] Failed to load sheet for '{name}': {e}")
                else:
                    # Maybe explicit list of frames in a dict?
                    # "idle": { "frames": ["path1", "path2"], "fps": 10 }
                    frames = definition.get("frames")
                    if isinstance(frames, list):
                        for frame_path in frames:
                            t = window.assets.get_texture(frame_path)
                            if t:
                                textures.append(t)

                if definition.get("flip_x") and textures:
                    # Mirrored frames: one sheet of right-facing frames also gives walk_left.
                    textures = [texture.flip_left_right() for texture in textures]

                # Store config
                self.animation_configs[name] = {
                    "fps": float(definition.get("fps", self.config.get("animation_frame_rate", 8.0))),
                    "mode": definition.get("mode", "loop"),
                    "next": definition.get("next"), # For 'once' mode, what to play next
                }

            if textures:
                self.animations[name] = textures

        if not self.animations:
            # print("[Mesh][Behaviour:Animator] WARNING: No valid animations provided")
            # Don't disable, maybe they will be added later? But for now, yes.
            self._disabled = True
            return

        self.current_state: str = self.config.get("animation_state") or next(iter(self.animations))
        if self.current_state not in self.animations:
            self.current_state = next(iter(self.animations))

        self.timer: float = 0.0
        self.frame_index: int = 0
        self._disabled = False
        self._finished = False
        self._ping_direction: int = 1

        self._auto_state_enabled = bool(self.config.get("enable_auto_state", False))
        self._idle_clip = str(self.config.get("idle_clip", "idle") or "idle")
        self._walk_clip = str(self.config.get("walk_clip", "walk") or "walk")
        self._speed_threshold = float(self.config.get("speed_threshold", 1.0) or 0.0)
        self._override_default_duration = float(self.config.get("override_duration", 0.2) or 0.0)
        self._current_clip_name: str | None = self.current_state
        self._override_state: str | None = None
        self._override_clip: str | None = None
        self._override_timer: float = 0.0
        self._directional_mode = str(self.config.get("directional_mode", "none") or "none").lower()
        facing_default = str(self.config.get("facing_default", "down") or "down").lower()
        facings = FACINGS_8 if self._directional_mode == "8-way" else FACINGS_4
        self._facing = facing_default if facing_default in facings else "down"
        self._prev_facing: str | None = None  # 8-way: the facing before the latest turn, how long it was held,
        self._prev_held = 0.0  # and how long ago the turn was
        self._facing_age = 0.0
        self._was_moving = False
        self._facing4 = NEAREST_4.get(self._facing, self._facing)  # 8-way: the 4-way facing, for missing clips
        self._last_report: str | None = None  # 8-way: the latest report_facing, and the one a set_facing command
        self._outvoted: str | None = None  # overrode (repeated unchanged, that report doesn't undo the command)
        self._reported = False  # 8-way: a report arrived since the last update (only a per-frame reporter outvotes)
        self._last_pos: tuple[float, float] | None = None
        self._clip_defs = raw_animations
        self._equipment_seen: Any = None  # the equipment the layers below were found for
        self._item_layers: list[dict[str, str]] = []  # the equipped items' layer mappings, lowest first
        self._layer_frames: dict[tuple[str, str], list[Any]] = {}  # (clip, layer sheet) -> its frames
        self._rest: Any = self.animations[resting_clip(self.animations, self._idle_clip)][0]  # its resting picture (feet_up)

        self._apply_frame()

    def pre_update(self, dt: float) -> None:
        """Check for state changes requested by other behaviours."""
        if self._disabled:
            return

        data = getattr(self.entity, "mesh_entity_data", {}) or {}
        desired_state = data.get("animation_state")

        if desired_state and desired_state in self.animations and desired_state != self.current_state:
            self.play(desired_state)

    def update(self, dt: float) -> None:
        if self._disabled:
            return
        if not self._reported:  # no report this frame: not a per-frame reporter (EnemyAI reports per swing)...
            self._outvoted = self._last_report = None  # ...so its next report is news, even if it's the same
        self._reported = False

        if self._override_clip and self._override_timer > 0.0:
            self._override_timer -= dt
            if self._override_timer > 0.0:
                self._set_clip_if_changed(self._override_clip)
                self._was_moving = False  # (no stop latch after an override)
                return
            self._override_clip = None
            self._override_state = None
            self._override_timer = 0.0

        if self._auto_state_enabled:
            vx = getattr(self.entity, "mesh_velocity_x", getattr(self.entity, "change_x", 0.0))
            vy = getattr(self.entity, "mesh_velocity_y", getattr(self.entity, "change_y", 0.0))
            pos = (float(getattr(self.entity, "center_x", 0.0) or 0.0), float(getattr(self.entity, "center_y", 0.0) or 0.0))
            if not (vx or vy) and self._last_pos is not None and dt > 0:
                # Moved without a velocity (Patrol, Wander, a schedule set the position): measure it.
                vx, vy = (pos[0] - self._last_pos[0]) / dt, (pos[1] - self._last_pos[1]) / dt
            self._last_pos = pos
            speed = (vx * vx + vy * vy) ** 0.5
            if self._directional_mode == "4-way" and speed > self._speed_threshold:
                if abs(vx) >= abs(vy):
                    self._facing = "right" if vx > 0 else "left"
                else:
                    self._facing = "up" if vy > 0 else "down"
            elif self._directional_mode == "8-way":
                self._update_facing_8(vx, vy, speed > self._speed_threshold, dt)
            target_clip = self._resolve_directional_clip(speed > self._speed_threshold)
            self._set_clip_if_changed(target_clip, turn=self._directional_mode in ("4-way", "8-way"))

        config = self.animation_configs.get(self.current_state, {})
        fps = config.get("fps", 8.0)
        mode = config.get("mode", "loop")

        if fps <= 0:
            return

        self.timer += dt
        frame_time = 1.0 / fps

        frames = self.animations[self.current_state]
        total_frames = len(frames)

        if self.timer >= frame_time:
            self.timer -= frame_time

            if mode == "loop":
                self.frame_index = (self.frame_index + 1) % total_frames
            elif mode == "once":
                if self.frame_index < total_frames - 1:
                    self.frame_index += 1
                else:
                    self._finished = True
                    # Check if we should transition
                    next_anim = config.get("next")
                    if next_anim and next_anim in self.animations:
                        self.play(next_anim)
            elif mode == "ping-pong":
                if total_frames <= 1:
                    self.frame_index = 0
                    self._ping_direction = 0
                else:
                    next_index = self.frame_index + self._ping_direction
                    if next_index >= total_frames:
                        self._ping_direction = -1
                        next_index = max(0, total_frames - 2)
                    elif next_index < 0:
                        self._ping_direction = 1
                        next_index = 1 if total_frames > 1 else 0
                    self.frame_index = next_index

    def late_update(self, dt: float) -> None:
        """Apply the current frame to the sprite."""
        if self._disabled:
            return
        self._apply_frame()

    def play(self, state_name: str, force: bool = False) -> None:
        if state_name not in self.animations:
            return

        if self.current_state == state_name and not force and not self._finished:
            return

        self.current_state = state_name
        self.frame_index = 0
        self.timer = 0.0
        self._finished = False
        self._ping_direction = 1

        # Update entity data to reflect reality
        data = getattr(self.entity, "mesh_entity_data", {})
        if isinstance(data, dict):
            data["animation_state"] = state_name

    def _set_clip_if_changed(self, clip_name: str, turn: bool = False) -> None:
        """Play ``clip_name`` from its first frame, unless ``turn`` (the directional auto-state) and it is the current
        clip facing another way (``walk_up`` -> ``walk_up_right``, both looping): then the phase carries on, so a turn
        doesn't snap the stride back to its first frame. The frame index scales if the frame counts differ."""
        if not clip_name:
            return
        if self.current_state == clip_name:
            return
        old, index, timer = self.current_state, self.frame_index, self.timer
        self.play(clip_name, force=True)
        self._current_clip_name = clip_name
        if not turn or old not in self.animations or self.current_state != clip_name:  # (a clip that didn't load)
            return
        kind = _directional_kind(old)
        if kind is None or kind != _directional_kind(clip_name):
            return
        if any(self.animation_configs.get(c, {}).get("mode", "loop") != "loop" for c in (old, clip_name)):
            return
        old_n, new_n = len(self.animations[old]), len(self.animations[clip_name])
        if old_n and new_n:
            self.frame_index = index * new_n // old_n
            old_fps, new_fps = (float(self.animation_configs.get(c, {}).get("fps", 8.0)) for c in (old, clip_name))
            self.timer = timer * old_fps / new_fps if old_fps > 0 and new_fps > 0 else 0.0  # the same part of a frame

    def _update_facing_8(self, vx: float, vy: float, moving: bool, dt: float) -> None:
        """8-way: face the nearest 45 degree sector of the velocity while moving. On a stop, undo a diagonal's drop to
        one of its own cardinals in the last STOP_LATCH seconds: keyboard diagonals end with one key released a frame
        or two before the other, which would otherwise leave the character facing a cardinal. Only a diagonal walked
        for DIAGONAL_HOLD or longer: a keyboard turn passes through a diagonal for a frame too. Only moving time since
        the last stop counts: standing on a diagonal (or being set to one) is not walking it."""
        if moving:
            self._facing_age += dt
            facing = FACINGS_8[round(math.atan2(vy, vx) / (math.pi / 4)) % 8]
            if abs(vx) >= abs(vy):  # the 4-way facing exactly as 4-way picks it, for sheets without diagonals
                self._facing4 = "right" if vx > 0 else "left"
            else:
                self._facing4 = "up" if vy > 0 else "down"
            if facing != self._facing:
                self._prev_facing, self._prev_held = self._facing, self._facing_age
                self._facing, self._facing_age = facing, 0.0
                self._outvoted = None  # walked away from a commanded facing: reports count again
        elif self._was_moving and self._facing_age < STOP_LATCH and self._prev_facing and \
                self._prev_held >= DIAGONAL_HOLD and "_" in self._prev_facing and \
                self._facing in self._prev_facing.split("_"):
            self._facing = self._prev_facing  # (_facing4 stays the cardinal just walked, as 4-way would show it)
        if self._was_moving and not moving:
            self._facing_age = 0.0  # a stop ends the walk: the next turn starts counting afresh
        self._was_moving = moving

    def _resolve_directional_clip(self, moving: bool) -> str:
        base = self._walk_clip if moving else self._idle_clip
        if self._directional_mode == "8-way":
            kind = "walk" if moving else "idle"
            for name in (f"{kind}_{self._facing}", f"{kind}_{self._facing4}"):
                if name in self.animations:
                    return name
            return base
        if self._directional_mode != "4-way":
            return base
        clip_name = f"{'walk' if moving else 'idle'}_{self._facing}"
        if clip_name in self.animations:
            return clip_name
        return base

    def set_facing(self, facing: str) -> None:
        """Face ``facing`` (a command: a cutscene, a script, an AI). 8-way also takes the diagonals."""
        facing_norm = str(facing or "").lower()
        if self._directional_mode == "8-way":
            if facing_norm in FACINGS_8:
                self._face_8(facing_norm)
                self._outvoted = self._last_report
            return
        if facing_norm not in FACINGS_4:
            return
        self._facing = facing_norm

    def report_facing(self, facing: str) -> None:
        """A 4-way facing another behaviour worked out from the movement (PlayerController every frame, EnemyAI).
        In 8-way a cardinal the current diagonal already contains keeps the diagonal ("right" while walking up_right
        must not turn the character), and the report a set_facing command overrode, repeated unchanged, doesn't undo
        the command (until the report changes or the character walks); otherwise the same as set_facing."""
        facing_norm = str(facing or "").lower()
        if self._directional_mode != "8-way":
            self.set_facing(facing)
            return
        self._last_report, self._reported = facing_norm, True
        if facing_norm == self._outvoted:
            return  # PlayerController's stale facing, repeated every frame while standing: the command stands
        self._outvoted = None
        if facing_norm in FACINGS_8 and ("_" in facing_norm or facing_norm not in self._facing.split("_")):
            self._face_8(facing_norm)

    def _face_8(self, facing: str) -> None:
        self._facing, self._facing4 = facing, NEAREST_4.get(facing, facing)
        self._facing_age = 0.0  # a facing given, not walked: nothing for the stop latch to restore

    def request_state_override(
        self,
        state_name: str,
        clip_name: str | None = None,
        duration: float | None = None,
    ) -> None:
        """Request a temporary animation state override."""
        if not state_name:
            return
        clip = clip_name or state_name
        if duration is None:
            duration = self._override_default_duration
        if duration is None or duration <= 0:
            self._override_state = None
            self._override_clip = None
            self._override_timer = 0.0
            self._set_clip_if_changed(clip)
            return
        self._override_state = state_name
        self._override_clip = clip
        self._override_timer = float(duration)

    def _apply_frame(self) -> None:
        textures = self.animations.get(self.current_state)
        if not textures:
            return

        idx = max(0, min(self.frame_index, len(textures) - 1))
        texture = textures[idx]
        sprite: Any = self.entity
        data = getattr(sprite, "mesh_entity_data", None)
        if isinstance(data, dict) and data.get("feet_up") is not None:  # (engine.physics_model.feet_line)
            clip = self._clip_defs.get(self.current_state)
            sprite.mesh_clip_feet = (float(self._rest.width), float(self._rest.height),
                                     clip.get("feet_up") if isinstance(clip, dict) else None)
        # (every frame, every animated sprite: with no layered item worn, nothing more is asked and nothing allocated;
        # only then, whether this sprite is the player: the finder's per-tick memo)
        if self._worn_layers() and is_player(self.entity, getattr(self.window, "scene_controller", None)):
            texture = self._with_equipment_layers(texture, idx)
        if self.entity.texture is texture:
            return
        self.entity.texture = texture
        # Arcade keeps the old hit box when the texture changes: a sprite made from the whole sheet kept the
        # sheet's, so its feet (shadow, depth sorting) sat far below the frame shown. As engine/animation.py.
        sync_hit_box = getattr(self.entity, "sync_hit_box_to_texture", None)
        if callable(sync_hit_box):
            sync_hit_box()

    def _with_equipment_layers(self, body: Any, idx: int) -> Any:
        """The player's frame with the layers of the items equipped in configured slots, in slot order, for this
        clip's sheet; ``body`` itself when none maps it. An equipment change (equip, unequip, a save loaded) shows
        on the next frame applied. Allocates nothing while the equipment is unchanged and has no layers."""
        if not self._worn_layers():
            return body
        definition = self._clip_defs.get(self.current_state)
        if not isinstance(definition, dict) or not definition.get("sheet"):
            return body  # (a clip of picture paths: no layers)
        sheet = definition["sheet"]
        layers = []
        for mapping in self._item_layers:
            path = mapping.get(sheet)
            frames = self._frames_of_layer(definition, path) if path else ()
            if idx < len(frames) and frames[idx].image.size == body.image.size:
                layers.append(frames[idx])
        return _composite(body, layers, bool(definition.get("flip_x"))) if layers else body

    def _worn_layers(self) -> list[dict[str, str]]:
        """The equipped items' layer mappings, found again when the equipment changes (equip, unequip, a save loaded)."""
        controller = self.window.game_state_controller
        equipment = getattr(getattr(controller, "state", None), "equipment", None)
        if equipment != self._equipment_seen:
            self._item_layers = self._equipped_layers(controller)
            self._equipment_seen = dict(equipment) if isinstance(equipment, dict) else equipment
        return self._item_layers

    def _equipped_layers(self, controller: Any) -> list[dict[str, str]]:
        """The layer mappings of the items in the configured slots, first slot first (a save's inert slots never)."""
        if controller is None or not callable(getattr(controller, "equipment_slots", None)):
            return []
        from engine.inventory import load_item_database  # noqa: PLC0415

        equipment = controller.get_equipment()
        held = [equipment[s] for s in controller.equipment_slots() if equipment.get(s)]
        if not held:
            return []  # (nothing equipped: the item database isn't read, so a broken one can't touch the Animator)
        try:
            db = load_item_database()
            defs = [db.get(item_id) for item_id in held]
        except (OSError, ValueError, TypeError) as exc:  # (a broken items.json: equip_item refuses too)
            logger.warning("[Mesh][Animator] No equipment layers, the item database failed to load: %s", exc)
            return []
        return [d.layers for d in defs if d is not None and d.layers]

    def _frames_of_layer(self, definition: dict, path: str) -> list[Any]:
        """A layer sheet's frames for the current clip, loaded with the clip's own grid (unflipped: see _composite)."""
        key = (self.current_state, path)
        frames = self._layer_frames.get(key)
        if frames is None:
            from engine.paths import resolve_path  # noqa: PLC0415

            if resolve_path(path).is_file():
                frames = list(self.window.assets.load_sprite_sheet(path, *_sheet_geometry(definition)))
            else:
                frames = []
                if path not in _missing_layer_sheets:
                    _missing_layer_sheets.add(path)
                    logger.warning("[Mesh][Animator] Equipment layer sheet '%s' not found: that item shows no layer", path)
            self._layer_frames[key] = frames
        return frames
