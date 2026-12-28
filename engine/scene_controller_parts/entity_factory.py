# mypy: ignore-errors
from __future__ import annotations

from contextlib import nullcontext
from typing import Any, cast

import engine.optional_arcade as optional_arcade
from engine.player_identity import REMOTE_AVATAR, sprites_changed
from engine.scene_runtime import room_memory
from engine.swallowed_exceptions import _log_swallow


def _apply_collision_poly(self, sprite: Any, poly: Any) -> None:
    import os

    import engine.scene_controller_core as scene_controller_module
    from engine.geometry_tools import sanitize_poly  # noqa: PLC0415

    points: list[tuple[float, float]] = []
    if isinstance(poly, list):
        points = sanitize_poly(poly)
    try:
        set_hit_box = getattr(sprite, "set_hit_box", None)
        if not callable(set_hit_box):
            return
        if points:
            if os.environ.get("MESH_POLY_DEBUG") == "1":
                cx = sum(p[0] for p in points) / len(points)
                cy = sum(p[1] for p in points) / len(points)
                if abs(cx) > 1e-3 or abs(cy) > 1e-3:
                    scene_controller_module.logger.info(
                        "[Mesh][Poly] collision_poly centroid offset for %s: (%.3f, %.3f)",
                        getattr(sprite, "mesh_name", "<unnamed>"),
                        cx,
                        cy,
                    )
            set_hit_box(points)
        else:
            set_hit_box()
    except Exception:  # noqa: BLE001  # REASON: invalid collision polygon application should skip only that sprite hitbox update
        scene_controller_module.logger.debug(
            "Failed to apply collision polygon on %s",
            getattr(sprite, "mesh_name", "?"),
            exc_info=True,
        )
        return


_ENTITY_SPRITE_CLASSES: dict[type, type] = {}


def _end_behaviours(sprite: Any) -> None:
    """Tell the sprite's behaviours it is gone (``on_destroy``), once, and end every event-bus subscription they
    made (#637: several release theirs only in ``destroy()``/``dispose()``, which nothing calls)."""
    sprites_changed()  # (every removal of an entity ends its behaviours here: who is the player may change)
    if getattr(sprite, "_mesh_behaviours_ended", False):
        return
    sprite._mesh_behaviours_ended = True
    # (the scene's record holds the same functions and runs them again on leaving the room: each is idempotent)
    unsubscribes = getattr(sprite, "mesh_behaviour_unsubscribes", None) or []
    sprite.mesh_behaviour_unsubscribes = []
    for unsubscribe in unsubscribes:
        unsubscribe()
    _run_on_destroy(sprite, lambda behaviour: True)


def is_engines_own(behaviour: Any) -> bool:
    """A behaviour the engine ships: its class is defined in the ``engine`` package. A game's own, a subclass of an
    engine behaviour in a game included, is defined in the game's module."""
    return type(behaviour).__module__.partition(".")[0] == "engine"


def _run_on_destroy(sprite: Any, wanted: Any) -> None:
    import engine.scene_controller_core as scene_controller_module

    for behaviour in list(getattr(sprite, "mesh_behaviours_runtime", None) or ()):
        on_destroy = getattr(behaviour, "on_destroy", None)
        if not wanted(behaviour) or not callable(on_destroy):
            continue
        try:
            on_destroy()
        except Exception:  # noqa: BLE001  # REASON: one behaviour's failing teardown must not stop the others or the removal
            scene_controller_module.logger.warning(
                "on_destroy failed for %s on %s", type(behaviour).__name__, getattr(sprite, "mesh_name", "?"), exc_info=True
            )


def _entity_sprite_class(base: type) -> type:
    """The scene's entity sprite: ``remove_from_sprite_lists`` (also ``kill()``: death, pickup, expiry) ends its
    behaviours. Moving a sprite between layers goes through the list's own ``remove`` and is not an ending."""
    cls = _ENTITY_SPRITE_CLASSES.get(base)
    if cls is None:

        class MeshEntitySprite(base):
            def remove_from_sprite_lists(self) -> None:
                super().remove_from_sprite_lists()
                _end_behaviours(self)

            if hasattr(base, "sync_hit_box_to_texture") and not hasattr(base, "set_hit_box"):  # (arcade 3 dropped it)
                mesh_hit_poly = False

                def set_hit_box(self, points: Any = None) -> None:
                    """Collide by ``points`` (px from the centre; mirrored, scaled and turned with the sprite: the
                    entity's ``collision_poly``) whatever picture is shown; without any, by the picture again."""
                    had, self.mesh_hit_poly = self.mesh_hit_poly, bool(points)
                    if points:
                        if self.mesh_entity_data.get("flip_x"):
                            points = [(-x, y) for x, y in points]
                        hitbox = optional_arcade.arcade.hitbox
                        self.hit_box = hitbox.HitBox(points, position=self.position, scale=self.scale)
                    elif had:
                        super().sync_hit_box_to_texture()

                def sync_hit_box_to_texture(self) -> None:  # (every animation frame asks)
                    if not self.mesh_hit_poly:
                        super().sync_hit_box_to_texture()

        cls = _ENTITY_SPRITE_CLASSES[base] = MeshEntitySprite
    return cls


def create_sprite(self, entity: dict[str, Any]) -> Any | None:
    """Make the object ``entity`` describes (a room object's fields; ``prefab_id`` is filled in), or None. A game that
    spawns one during play puts it in the room with ``add_sprite_to_layer``. It lasts while the player stays in the
    room, through any number of saves and loads there (``sprite.mesh_unsaved = True`` keeps it out of saves); leaving
    the room ends it, and coming back builds the room from its file: remember it in a flag or variable to spawn it
    again. An ``id`` of its own must not be one the room uses (one that is gone included: the room's object is back once
    the player leaves and returns). Under the id of a spawned object that is gone, it starts as new."""
    import engine.scene_controller_core as scene_controller_module
    from engine.behaviours.utils import without_gate_flags  # noqa: PLC0415

    room_memory.forget_gone(self, entity)
    conditions = getattr(self, "live_conditions", None)
    kept = conditions is not None and conditions.keeps(entity)  # (the room's own object: its flags say whether it is there)
    if entity.get("prefab_id"):
        entity = scene_controller_module.get_prefab_manager().resolve(entity)

    report = self.window.scene_loader.validate_entity(entity)
    validation_ok = report.ok if hasattr(report, "ok") else bool(report)
    if not validation_ok:
        return None
    sprite_path = entity.get("sprite") or "assets/placeholder.png"
    try:
        texture = self.window.assets.get_texture(sprite_path)
        if texture is None:
            print(
                f"[Mesh][Scene] WARNING: No texture available for '{sprite_path}', skipping entity",
            )
            return None

        if entity.get("flip_x") and hasattr(texture, "flip_left_right"):
            texture = texture.flip_left_right()  # a mirrored picture (facing the other way)
        sprite = _entity_sprite_class(scene_controller_module.optional_arcade.arcade.Sprite)()
        sprite.texture = texture
        # Logic-only entities (arrival spots, triggers) keep the placeholder for their
        # hitbox but are never drawn: players shouldn't see grey squares. An object with its picture hidden
        # (a passage, a door over painted map art) is there to touch and use, but never drawn either.
        hidden_picture = entity.get("picture_hidden") is True
        sprite.visible = bool(entity.get("sprite")) or hidden_picture
        cast(Any, sprite).mesh_drawn = bool(entity.get("sprite")) and not hidden_picture
        sprite.center_x = float(entity.get("x", 0))
        sprite.center_y = float(entity.get("y", 0))
        sprite.scale = float(entity.get("scale", 1.0))
        sprite.angle = float(entity.get("rotation", 0))

        entity_data = dict(entity)
        raw_behaviour_configs = scene_controller_module.prepare_behaviour_configs(
            entity_data.get("behaviours", []),
            include_metadata=True,
        )
        raw_behaviour_configs = [
            scene_controller_module.prune_optional_behaviour_defaults(entry)
            for entry in raw_behaviour_configs
        ]
        clean_behaviour_configs = [
            scene_controller_module.strip_behaviour_metadata(entry)
            for entry in raw_behaviour_configs
        ]
        entity_data["behaviours"] = clean_behaviour_configs
        behaviour_config_root = scene_controller_module.build_behaviour_config_map(
            without_gate_flags(entity_data) if kept else entity_data,
            raw_behaviour_configs,
        )
        entity_data["behaviour_config"] = behaviour_config_root

        sprite_any = cast(Any, sprite)
        sprite_any.mesh_name = (
            entity_data.get("mesh_name")
            or entity_data.get("name")
            or entity_data.get("prefab_id")
        )
        sprite_any.mesh_entity_data = entity_data
        sprite_any.mesh_live_gated = kept  # (its behaviours don't take the object's flags for their own: see merge_entity_data)
        sprite_any.mesh_behaviours = [
            cfg.get("type") for cfg in clean_behaviour_configs
        ]
        sprite_any.mesh_behaviour_configs = clean_behaviour_configs
        sprite_any.mesh_behaviours_runtime = []
        sprite_any.mesh_tag = entity_data.get("tag")
        # Behaviours that filter by target_tags (TriggerVolume, Interactable...) read the list,
        # and event payloads name the entity by mesh_id; neither was ever set, so they matched nothing.
        raw_tags = entity_data.get("tags")
        tags = [t for t in raw_tags if isinstance(t, str) and t] if isinstance(raw_tags, list) else []
        if isinstance(entity_data.get("tag"), str) and entity_data["tag"] and entity_data["tag"] not in tags:
            tags.insert(0, entity_data["tag"])
        sprite_any.mesh_tags = tags
        sprite_any.mesh_id = entity_data.get("id")
        if entity_data.get(REMOTE_AVATAR) is True:  # (a multiplayer peer's avatar, mesh_net's: never the player, its
            setattr(sprite, REMOTE_AVATAR, True)  # behaviours' build below included; TD2-S5d)

        self._apply_collision_poly(sprite, entity_data.get("collision_poly"))
        self._attach_animator(sprite, entity_data)

        self._rebuild_behaviours_for_sprite(sprite)
        spawned_name = scene_controller_module.format_elite_label(
            str(entity_data.get("name") or entity.get("name") or "<unnamed>"),
            entity_data,
        )
        print(
            "[Mesh][Scene] [+] Spawned "
            f"'{spawned_name}' at ({sprite.center_x}, {sprite.center_y})",
        )
        if not bool(getattr(self, "_suppress_spawn_toasts", False)):
            scene_controller_module.maybe_enqueue_boss_spawn_toast(
                self.window,
                entity_data,
                self.current_scene_path,
                seconds=3.0,
            )
            scene_controller_module.maybe_enqueue_miniboss_spawn_toast(
                self.window,
                entity_data,
                self.current_scene_path,
                seconds=3.0,
            )
        return sprite
    except Exception:
        if getattr(self.window, "strict_mode", False):
            raise
        _log_swallow("scene_create_sprite", "Failed to create sprite")
        return None


def _rebuild_behaviours_for_sprite(self, sprite: Any) -> None:
    import engine.scene_controller_core as scene_controller_module

    # (every sprite's behaviours are made here, _create_sprite's and add_sprite_to_layer's: before they are, as they
    # may ask who the player is, and a sprite made or given a PlayerController may change it)
    sprites_changed()
    names = [
        str(name)
        for name in getattr(sprite, "mesh_behaviours", [])
        if isinstance(name, str) and name.strip()
    ]
    entity_data = self._ensure_entity_data_dict(sprite)  # (TD2-S5b test_player_identity_memo._BuildingRoom stubs the private name: T3a keeps it here)
    config_root = scene_controller_module.ensure_behaviour_config_root(entity_data)

    # The event-bus subscriptions its behaviours make belong to this scene: the next scene load ends them (they
    # used to outlive the room, so every visit added another listener to each event). Rebuilt: the old ones end now.
    for unsubscribe in getattr(sprite, "mesh_behaviour_unsubscribes", None) or ():
        unsubscribe()
    bus = self.window.event_bus
    record = getattr(bus, "record_subscriptions", None)
    with record() if callable(record) else nullcontext([]) as made:
        built = False
        try:
            runtime_instances = _create_behaviour_instances(self, sprite, names, config_root)
            built = True
        finally:  # (D3: a build that fails leaves no listener behind, tracked by nothing, for ever)
            for unsubscribe in made if not built else ():
                unsubscribe()
    cast(Any, sprite).mesh_behaviour_unsubscribes = list(made)
    for unsubscribe in made:
        self.track_scene_subscription(unsubscribe)
    cast(Any, sprite).mesh_behaviours_runtime = runtime_instances
    cast(Any, sprite)._mesh_behaviours_ended = False  # fresh behaviours: their ending is still to come


def _create_behaviour_instances(self, sprite: Any, names: list[str], config_root: dict[str, Any]) -> list[Any]:
    import engine.scene_controller_core as scene_controller_module

    runtime_instances: list[Any] = []
    for index, behaviour_name in enumerate(names):
        config_for_behaviour = dict(config_root.get(behaviour_name, {}) or {})
        behaviour = scene_controller_module.create_behaviour(
            behaviour_name,
            sprite,
            self.window,
            config=config_for_behaviour,
        )
        if behaviour is None:
            continue
        setattr(behaviour, "mesh_behaviour_type", behaviour_name)
        setattr(behaviour, "mesh_behaviour_index", index)
        room_memory.bind_facts(self, sprite, behaviour)  # (what already happened to it here, before its first update)
        runtime_instances.append(behaviour)
    return runtime_instances


def _attach_animator(self, sprite: Any, entity_data: dict[str, Any]) -> None:
    import engine.scene_controller_core as scene_controller_module

    factory = self.window.animation_factory
    if factory is None:
        return
    try:
        animator = factory.build_for_entity(
            sprite,
            entity_data,
            debug=bool(getattr(self.window, "show_debug", False)),
            event_sink=lambda payload, spr=sprite: self._handle_animation_event(spr, payload),
        )
    except Exception as exc:
        scene_controller_module.logger.error("Failed to build animator: %s", exc, exc_info=True)
        return
    if animator is not None:
        entity_data.setdefault("default_animation", animator.current_state)
        sync_hit_box = getattr(sprite, "sync_hit_box_to_texture", None)
        if callable(sync_hit_box):
            try:
                sync_hit_box()
            except Exception:  # noqa: BLE001  # REASON: hitbox refresh after animator attach is best-effort
                _log_swallow("SCEN-002", "engine/scene_controller_parts/entity_factory.py hitbox sync after animator")


def _behaviour_config_copy(self, sprite: Any) -> dict[str, dict[str, Any]]:
    entity_data = getattr(sprite, "mesh_entity_data", None)
    if not isinstance(entity_data, dict):
        return {}
    root = entity_data.get("behaviour_config")
    if not isinstance(root, dict):
        return {}
    snapshot: dict[str, dict[str, Any]] = {}
    for key, value in root.items():
        if isinstance(key, str) and isinstance(value, dict):
            snapshot[key] = dict(value)
    return snapshot


def _get_behaviour_configs_for_sprite(self, sprite: Any) -> list[dict[str, Any]]:
    import engine.scene_controller_core as scene_controller_module

    raw_configs = getattr(sprite, "mesh_behaviour_configs", [])
    normalized: list[dict[str, Any]] = []
    if isinstance(raw_configs, list):
        for entry in raw_configs:
            normalized_entry = scene_controller_module.normalize_behaviour_entry(entry)
            if normalized_entry is not None:
                normalized.append(normalized_entry)
    cast(Any, sprite).mesh_behaviour_configs = normalized
    return normalized


_create_sprite = create_sprite  # alias for the tests that still use the old name


def _ensure_entity_data_dict(self, sprite: Any) -> dict[str, Any]:
    return self.entities.ensure_entity_data_dict(sprite)


def _ensure_behaviour_config_root(self, entity_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    import engine.scene_controller_core as scene_controller_module

    return scene_controller_module.ensure_behaviour_config_root(entity_data)


def add_sprite_to_layer(self, sprite: Any, layer_name: str = "entities") -> None:
    """Put a sprite ``create_sprite`` made into the room (how long it stays: see there)."""
    import engine.scene_controller_core as scene_controller_module

    if layer_name not in self.layers:
        self.layers[layer_name] = scene_controller_module.optional_arcade.arcade.SpriteList()
    self.layers[layer_name].append(sprite)
    # (built anew, as always; the engine's own behaviours made by create_sprite end first: a torch built twice would
    # take two lights. A game's own are left as they were: no on_destroy at the spawn)
    if getattr(sprite, "_mesh_behaviours_ended", True) is False:  # (one taken out and put back has ended already)
        _run_on_destroy(sprite, is_engines_own)
    self._rebuild_behaviours_for_sprite(sprite)


def bind_entity_factory_methods(cls) -> None:
    cls._apply_collision_poly = _apply_collision_poly
    cls.create_sprite = create_sprite
    cls._create_sprite = create_sprite  # alias for the tests that still use the old name
    cls._rebuild_behaviours_for_sprite = _rebuild_behaviours_for_sprite
    cls._attach_animator = _attach_animator
    cls._behaviour_config_copy = _behaviour_config_copy
    cls._get_behaviour_configs_for_sprite = _get_behaviour_configs_for_sprite
    cls._ensure_entity_data_dict = _ensure_entity_data_dict  # kept for the tests that still call it: callers use controller.entities.ensure_entity_data_dict
    cls._ensure_behaviour_config_root = _ensure_behaviour_config_root  # kept for the tests: callers use engine.behaviours.utils.ensure_behaviour_config_root
    cls.add_sprite_to_layer = add_sprite_to_layer
