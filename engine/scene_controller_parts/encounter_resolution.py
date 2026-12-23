# mypy: ignore-errors
from __future__ import annotations

from typing import Any, Dict

from engine.encounter_spawns import resolve_budgeted_spawns, resolve_legacy_spawns, room_encounter


def _exists(path: str) -> bool:
    from pathlib import Path  # noqa: PLC0415

    from engine.paths import resolve_path  # noqa: PLC0415

    try:
        return Path(resolve_path(path)).is_file()
    except (OSError, ValueError):  # a path that can't be resolved isn't there
        return False


def _apply_theme_runtime(self, scene_data: Dict[str, Any]) -> None:
    import engine.scene_controller_core as scene_controller_module

    settings = scene_data.get("settings", {})
    found = room_encounter(settings, scene_controller_module.get_theme_manager)
    if found is None:
        return
    encounter_set, theme = found

    if "music" not in settings and encounter_set.ambient_audio_key:
        audio_map = {
            "forest_ambience": "assets/music/forest_ambience.mp3",
            "lava_rumble": "assets/music/lava_rumble.mp3",
            "void_hum": "assets/music/void_hum.mp3",
        }
        track = audio_map.get(encounter_set.ambient_audio_key)
        if track is not None and _exists(track):  # (none of these files ships yet: then the music carries on)
            settings["music"] = track

    if "lights" not in scene_data and theme.lighting_hint:
        lighting_map = {
            "green_dim": [{"type": "ambient", "color": [50, 100, 50], "intensity": 0.4}],
            "red_glow": [{"type": "ambient", "color": [100, 50, 50], "intensity": 0.5}],
            "purple_dark": [{"type": "ambient", "color": [60, 20, 80], "intensity": 0.3}],
        }
        if theme.lighting_hint in lighting_map:
            scene_data["lights"] = lighting_map[theme.lighting_hint]

    if settings.get("use_theme_spawns") and encounter_set.enemy_prefab_ids:
        self._resolve_budgeted_spawns(scene_data, encounter_set, theme)


def _resolve_legacy_spawns(self, scene_data: Dict[str, Any], encounter_set: Any, theme: Any) -> None:
    """The free resolver on its own. A room without a budget reaches it through ``_resolve_budgeted_spawns``, which calls
    the shared function, not this method: overriding this changes nothing there."""
    resolve_legacy_spawns(scene_data, encounter_set, theme, scene_path=self.current_scene_path)


def _resolve_budgeted_spawns(self, scene_data: Dict[str, Any], encounter_set: Any, theme: Any) -> None:
    import engine.scene_controller_core as scene_controller_module

    resolve_budgeted_spawns(
        scene_data, encounter_set, theme,
        scene_path=self.current_scene_path,
        find_preset=lambda preset_id: scene_controller_module.get_theme_manager().get_encounter_preset(preset_id),
        profiles=lambda: getattr(getattr(self.window, "engine_config", None), "encounter_budget_profiles", None),
        prefabs=scene_controller_module.get_prefab_manager,
    )


def bind_encounter_resolution_methods(cls) -> None:
    cls._apply_theme_runtime = _apply_theme_runtime
    cls._resolve_legacy_spawns = _resolve_legacy_spawns
    cls._resolve_budgeted_spawns = _resolve_budgeted_spawns
