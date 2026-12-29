"""The room's 2D environment ops (T3c S2): authoring of a room's weather, water, fire, sound, light and wind. Each op
is the document edit around its feature's own rule (``engine.scene_particles``, ``engine.water``,
``engine.sound_emitters``, ``engine.fire``, ``engine.lighting.flicker``, ``engine.wind``), checked as the game reads it.

``engine.project_ops`` is the op namespace (``authoring``, Studio, tools and tests read ``ops.<name>``): it re-exports
every name here as the same object, permanently. This module imports ``engine.project_ops_base`` and, lazily, the
feature modules above; never ``engine.project_ops`` (that would put it in its import cycle). Its runtime counterpart is
``engine.environment`` (T3b) and the effect modules.
"""

from __future__ import annotations

import copy
import re
from contextlib import contextmanager
from typing import Any, Iterator

from engine.project_ops_base import (
    _UNSET,
    Doc,
    OpError,
    _behaviour_config,
    _checked,
    _drop_behaviour,
    _number,
    _put_show_when,
    entity_behaviours,
    find_entity,
)

# --- environmental particles (Milestone 18A) ---------------------------------------------------------------------

def set_particles(scene: Doc, effects: Any) -> Doc:
    """The room's environmental particles (``settings.particles``; engine.scene_particles): a list of up to 4 effects
    such as ``[{"preset": "rain", "count": 3000, "wind": [1.0, 0.0]}]``. An empty list (or None) removes them.
    HD-2D rooms draw them in their 3D world; 2D rooms over their map. Checked as the game reads them.

    Each effect: ``preset`` ("rain", "snow" or "wind": windborne leaves), and optionally ``count`` (0-20000),
    ``speed`` (0-5, times the preset's fall or drift), ``wind`` ([east, north] m/s, each -30..30), ``gust`` (0-1),
    ``lifetime`` (0.5-60 s, how long a leaf is seen), ``seed`` (a whole number: another pattern), ``area``
    ([across 4-120, along 4-120, high 1-40] m about the camera), ``opacity`` (0-1), ``enabled`` (true/false),
    ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``, as a structure's: shown only while the game's
    flags allow, followed live; rain's weather sound with it)."""
    from engine.scene_particles import SceneParticlesError, parse_particles  # noqa: PLC0415

    try:
        parse_particles(effects)
    except SceneParticlesError as exc:
        raise OpError(str(exc)) from exc
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if effects:
        out.setdefault("settings", {})["particles"] = copy.deepcopy(list(effects))
    elif settings:
        settings.pop("particles", None)
    return _checked(scene, out)


def set_weather_exposure(scene: Doc, exposure: Any) -> Doc:
    """Whether the room is out in the weather (``settings.weather_exposure``): "outdoor" (the default: rain and snow
    show, landing on its ground and structures) or "indoor" (no rain or snow, whatever asks; other particles the
    room asks for, such as windborne leaves, still show)."""
    from engine.scene_particles import SceneParticlesError, parse_exposure  # noqa: PLC0415

    try:
        parse_exposure(exposure)
    except SceneParticlesError as exc:
        raise OpError(str(exc)) from exc
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if exposure == "indoor":
        out.setdefault("settings", {})["weather_exposure"] = "indoor"
    elif settings:
        settings.pop("weather_exposure", None)
    return _checked(scene, out)


def set_wet_ground(scene: Doc, wet: bool) -> Doc:
    """Whether the room's ground is wet without rain, after the rain (``settings.wet_ground``): footprints of
    characters with SurfaceFX are wet prints on stone, wood, earth, sand and snow. Rain falling wets it anyway."""
    if not isinstance(wet, bool):
        raise OpError(f"wet must be true or false (got {wet!r})")
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if wet:
        out.setdefault("settings", {})["wet_ground"] = True
    elif settings:
        settings.pop("wet_ground", None)
    return _checked(scene, out)


# --- water surfaces (Milestone 19A) -----------------------------------------------------------------------------

def water_of(entity: Doc) -> Doc | None:
    """The object's water (``WaterSurface``) as its settings complete from its preset, colour as "#rrggbb"; None if
    it isn't water."""
    from engine.water import CLASSIC, PRESETS, WaterError, colour_hex, parse_water  # noqa: PLC0415

    config = (entity.get("behaviour_config") or {}).get("WaterSurface")
    if "WaterSurface" not in entity_behaviours(entity):
        return None
    error = None
    try:
        w = parse_water(config if isinstance(config, dict) else {})
    except WaterError as exc:  # hand-edited into something the game can't use: shown as its preset, with the reason
        error = str(exc)
        w = PRESETS.get(str((config or {}).get("preset")), PRESETS["puddle"]) if isinstance(config, dict) else PRESETS["puddle"]
    out: Doc = {"preset": w.preset, "width": w.width, "height": w.height, "colour": colour_hex(w.colour),
                "opacity": w.opacity, "shape": w.shape, "waves": w.waves, "reflection": w.reflection,
                "rain_ripples": w.rain_ripples, "walkable": w.walkable, "step_sound": w.step_sound,
                "rotation": w.rotation, "seed": w.seed, "passable": w.passable, "wade_depth": w.wade_depth}
    if w.preset not in CLASSIC:  # Stage 19B's material
        out.update(shore=w.shore, shore_width=w.shore_width, deep_colour=colour_hex(w.deep_colour), depth=w.depth,
                   ripples=w.ripples)
    if error:
        out["error"] = error
    return out


def set_water(scene: Doc, entity_id: str, *, preset: Any = _UNSET, width: Any = _UNSET, height: Any = _UNSET,
              colour: Any = _UNSET, opacity: Any = _UNSET, shape: Any = _UNSET, waves: Any = _UNSET,
              reflection: Any = _UNSET, rain_ripples: Any = _UNSET, walkable: Any = _UNSET,
              step_sound: Any = _UNSET, rotation: Any = _UNSET, seed: Any = _UNSET, shore: Any = _UNSET,
              shore_width: Any = _UNSET, deep_colour: Any = _UNSET, depth: Any = _UNSET, ripples: Any = _UNSET,
              passable: Any = _UNSET, wade_depth: Any = _UNSET) -> Doc:
    """Make the object a water surface, or change it: ``preset`` "muddy_puddle" (shallow and brown, a ring of wet mud),
    "natural_pond" (an irregular pond, a grassy earth bank, clear shallows and a deep middle), "stone_pool" (lined with
    stones) or Stage 19A's simple "puddle" and "pond" (no bank); ``width``/``height`` (px, 8-8192); ``shape``
    ("ellipse", "rect" or "natural": irregular, ``seed`` 1-9999 picking which); ``rotation`` (degrees); ``colour``
    (its shallow colour, "#rrggbb"); ``opacity`` (0.05-1); ``waves`` and ``reflection`` (0-1); ``rain_ripples`` (true:
    the room's rain rings it); ``walkable`` (false: it blocks movement, made solid with a box round it);
    ``step_sound`` (a sound file played on each step through it, "" none); and, for the three new presets only,
    ``shore`` ("none", "mud", "grass" or "stone"), ``shore_width`` (px, 0-64), ``deep_colour`` ("#rrggbb"), ``depth``
    (0-1: how soon it gets deep away from its edge) and ``ripples`` (0-1: how strongly rain and footsteps ring it).
    ``passable`` (R4B: how characters may go into it, whatever it looks like): "auto" (by ``walkable``, as before),
    "wade" (waded up to ``wade_depth`` m over the floor, 0.1-1.5: with the sculpted ground as its shore, the depth of
    its water there; on flat ground, or in a 2D room, which has no depth, simply walked) or "block" (not entered: in
    an HD-2D room that walks its floors in 3D, exactly where its water is, a bridge over it dry; elsewhere, and for
    other movers, by the box round it).
    Only what is given changes; a preset given anew starts from that preset's look (its size kept unless given). In
    an HD-2D room the object's elevation is the water's level; ``set_water_reflections`` sets how the room's water
    mirrors."""
    from engine.water import LOOK_19B, WaterError, parse_water  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "WaterSurface", create=True)
    assert config is not None
    was_blocking = _water_blocks(config)
    if preset is not _UNSET and preset != config.get("preset"):
        from engine.water import PRESETS  # noqa: PLC0415

        for key in ("colour", "opacity", "shape", "waves", "reflection", "seed", *LOOK_19B):  # the new preset's look
            config.pop(key, None)
        old = PRESETS.get(str(config.get("preset", "puddle")))
        if old is not None and (config.get("width"), config.get("height")) in ((old.width, old.height), (None, None)):
            config.pop("width", None)  # still the old preset's own size: the new one's
            config.pop("height", None)
    given = {"preset": preset, "width": width, "height": height, "colour": colour, "opacity": opacity, "shape": shape,
             "waves": waves, "reflection": reflection, "rain_ripples": rain_ripples, "walkable": walkable,
             "step_sound": step_sound, "rotation": rotation, "seed": seed, "shore": shore, "shore_width": shore_width,
             "deep_colour": deep_colour, "depth": depth, "ripples": ripples, "passable": passable,
             "wade_depth": wade_depth}
    for key, value in given.items():
        if value is not _UNSET:
            config[key] = round(float(value), 2) if key in ("width", "height", "rotation", "shore_width") \
                and isinstance(value, (int, float)) and not isinstance(value, bool) else value
    config.setdefault("preset", "puddle")
    try:
        water = parse_water(config)
    except WaterError as exc:
        raise OpError(str(exc)) from exc
    config.setdefault("width", water.width)
    config.setdefault("height", water.height)
    _sync_water_solid(entity, water, was_blocking)
    return _checked(scene, out)


def _water_blocks(config: Any) -> bool:
    """Whether a WaterSurface config blocks characters (engine.water.blocks), as its behaviour reads it; one that
    can't be read: as before R4B, by its ``walkable``."""
    from engine.water import WaterError, blocks, parse_water  # noqa: PLC0415

    if not isinstance(config, dict):
        return False
    try:
        return blocks(parse_water(config))
    except WaterError:
        return config.get("walkable") is False


def _sync_water_solid(entity: Doc, water: Any, was_blocking: bool) -> None:
    """A pond characters can't walk into is solid, with the box round its outline as it is turned (what a 2D room,
    and any mover that doesn't walk an HD-2D room's floors, meets); one that stops blocking loses what blocking
    added (a solid the creator set by hand on water that never blocked is kept)."""
    from engine.water import blocks, extent  # noqa: PLC0415

    components = dict(entity.get("components") or {}) if isinstance(entity.get("components"), dict) else {}
    if not blocks(water):
        if was_blocking:  # it blocked because it was water that couldn't be walked through: not any more
            entity.pop("solid", None)
            components.pop("collider", None)
    else:
        entity["solid"] = True
        w, h = extent(water)
        components["collider"] = {"kind": "box", "offset_x": 0.0, "offset_y": 0.0, "w": w, "h": h}
    if components:
        entity["components"] = components
    else:
        entity.pop("components", None)


# --- sound emitters and weather sounds (Milestone 21B) -----------------------------------------------------------

def _sound_path(value: Any) -> str:
    return str(value or "").strip().replace(chr(92), "/")


def _settings_of(scene: Doc) -> Doc:
    raw = scene.get("settings")
    return raw if isinstance(raw, dict) else {}


def _particles_of(scene: Doc) -> list[Any]:
    raw = _settings_of(scene).get("particles")
    return raw if isinstance(raw, list) else []


def sound_emitter_of(entity: Doc) -> Doc | None:
    """The object's sound (``SoundEmitter``) completed from the defaults (engine.sound_emitters); None if it isn't a
    sound emitter. A setting the game can't use shows the defaults, with ``error`` saying why."""
    from engine.sound_emitters import DEFAULT, EmitterError, parse_emitter  # noqa: PLC0415

    if "SoundEmitter" not in entity_behaviours(entity):
        return None
    config = (entity.get("behaviour_config") or {}).get("SoundEmitter")
    error = None
    try:
        e = parse_emitter(config if isinstance(config, dict) else {})
    except EmitterError as exc:
        error, e = str(exc), DEFAULT
    out: Doc = {"sound": e.sound, "volume": e.volume, "radius": e.radius, "distance": e.distance, "stereo": e.stereo,
                "loop": e.loop, "enabled": e.enabled, "fade_in": e.fade_in, "fade_out": e.fade_out,
                "occlusion": e.occlusion}
    if error:
        out["error"] = error
    return out


def set_sound_emitter(scene: Doc, entity_id: str, *, sound: Any = _UNSET, volume: Any = _UNSET, radius: Any = _UNSET,
                      distance: Any = _UNSET, stereo: Any = _UNSET, loop: Any = _UNSET, enabled: Any = _UNSET,
                      fade_in: Any = _UNSET, fade_out: Any = _UNSET, occlusion: Any = _UNSET) -> Doc:
    """Make the object a sound emitter, or change it (engine.sound_emitters): ``sound`` (a project sound file, .wav
    .ogg or .mp3; "" none yet), ``volume`` (0-1, at full strength), ``radius`` (px: full strength within it),
    ``distance`` (px: heard up to it; more than ``radius``), ``stereo`` (heard from its side), ``loop`` (plays round;
    false: once each time the player comes near), ``enabled``, ``fade_in`` / ``fade_out`` (s, 0-30), ``occlusion``
    (true: quieter while a wall stands between it and the player; a 2D room's wall tiles, an HD-2D room's walls a
    person can't see over). Only what is given changes. It has no picture in the game; in an HD-2D room its
    ``elevation`` is its height."""
    from engine.sound_emitters import EmitterError, parse_emitter  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "SoundEmitter", create=True)
    assert config is not None
    given = {"sound": sound, "volume": volume, "radius": radius, "distance": distance, "stereo": stereo, "loop": loop,
             "enabled": enabled, "fade_in": fade_in, "fade_out": fade_out, "occlusion": occlusion}
    for key, value in given.items():
        if value is _UNSET:
            continue
        if key == "occlusion" and value is False:
            config.pop(key, None)  # (off is no setting: the room reads as one made before Milestone 21C1 does)
            continue
        if key == "sound":
            value = _sound_path(value)
        elif key in ("radius", "distance") and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = round(float(value), 1)
        elif key in ("volume", "fade_in", "fade_out") and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = round(float(value), 3)
        config[key] = value
    try:
        parse_emitter(config)
    except EmitterError as exc:
        raise OpError(str(exc)) from exc
    return _checked(scene, out)


def weather_sounds_of(scene: Doc) -> Doc:
    """The room's weather sounds (``settings.weather_sounds``) completed: rain and wind files ("" none), their
    volumes, and ``indoors`` (an indoor room hears them, quietly, as the weather outside)."""
    from engine.sound_emitters import EmitterError, WeatherSounds, parse_weather_sounds  # noqa: PLC0415

    try:
        w = parse_weather_sounds(_settings_of(scene).get("weather_sounds"))
    except EmitterError:
        w = WeatherSounds()
    return {"rain": w.rain, "wind": w.wind, "rain_volume": w.rain_volume, "wind_volume": w.wind_volume,
            "indoors": w.indoors}


def indoor_weather(scene: Doc) -> Doc:
    """What of the weather is heard in the room, for Mesh Studio's Sound panel and AI tools to say: ``indoor`` (its
    ``weather_exposure``), ``enabled`` (its weather sounds' ``indoors``), ``rain`` and ``wind`` (heard from outside:
    the room is indoors, hears outside, and has that weather set with a sound for it), and ``message`` (one
    sentence: what is heard, or why nothing is)."""
    sounds = weather_sounds_of(scene)
    settings = _settings_of(scene)
    indoor = settings.get("weather_exposure") == "indoor"
    rain_set = rain_strength(scene)
    wind = settings.get("wind")
    speed = wind.get("speed") if isinstance(wind, dict) else None
    wind_set = isinstance(speed, (int, float)) and not isinstance(speed, bool) and speed > 0
    rain = indoor and sounds["indoors"] and rain_set != "off" and bool(sounds["rain"])
    wind_heard = indoor and sounds["indoors"] and wind_set and bool(sounds["wind"])
    if not indoor:
        message = "Outdoors: the rain and wind are heard as they fall and blow."
    elif not sounds["indoors"]:
        message = ("Indoors: no rain falls or is heard in here." + (
            " The wind set here is heard at full strength, as outdoors." if wind_set and sounds["wind"] else "")
            + " Turn on Hear outside weather indoors to hear this room's rain and wind quietly, as the weather outside.")
    elif rain or wind_heard:
        heard = [name for name, on in (("rain", rain), ("wind", wind_heard)) if on]
        message = f"Indoors: the {' and '.join(heard)} set here {'is' if len(heard) == 1 else 'are'} heard quietly, as the weather outside."
        missing = [f"the {name} has no sound chosen" for name, is_set, on in (
            ("rain", rain_set != "off", rain), ("wind", wind_set, wind_heard)) if is_set and not on]
        if missing:
            message += f" Not heard: {' and '.join(missing)}."
    else:
        why = [f"the {name} has no sound chosen" for name, is_set in (("rain", rain_set != "off"), ("wind", wind_set))
               if is_set]
        message = ("Nothing will be heard from outside yet: " + (" and ".join(why) if why else
                   "this room has no rain or wind set, so there is no weather outside to hear") + ".")
    return {"indoor": indoor, "enabled": sounds["indoors"], "rain": rain, "wind": wind_heard, "message": message}


def set_weather_sounds(scene: Doc, *, rain: Any = _UNSET, wind: Any = _UNSET, rain_volume: Any = _UNSET,
                       wind_volume: Any = _UNSET, indoors: Any = _UNSET) -> Doc:
    """The sounds of the room's weather (``settings.weather_sounds``): ``rain`` and ``wind`` (sound files, "" none)
    and their volumes (0-1). The rain is heard as loud as the rain falls (its particles), the wind as hard as the
    room's wind blows where the player is. ``indoors`` (true or false; Milestone 21C2), for a room whose
    ``weather_exposure`` is "indoor": hear the room's own rain and wind settings, quietly, as the weather outside it
    (no rain falls in an indoor room, and without this none is heard). Only what is given changes; nothing left: the
    key is removed."""
    from engine.sound_emitters import EmitterError, parse_weather_sounds  # noqa: PLC0415

    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    now = dict(settings.get("weather_sounds") or {}) if isinstance(settings, dict) and isinstance(
        settings.get("weather_sounds"), dict) else {}
    for key, value in {"rain": rain, "wind": wind, "rain_volume": rain_volume, "wind_volume": wind_volume}.items():
        if value is not _UNSET:
            now[key] = _sound_path(value) if key in ("rain", "wind") else value
    if indoors is False:
        now.pop("indoors", None)  # (off is no setting: the room reads as one made before Milestone 21C2 does)
    elif indoors is not _UNSET:
        now["indoors"] = indoors
    try:
        parse_weather_sounds(now)
    except EmitterError as exc:
        raise OpError(str(exc)) from exc
    if any(now.get(k) for k in ("rain", "wind", "indoors")):
        out.setdefault("settings", {})["weather_sounds"] = now
    elif isinstance(settings, dict):
        settings.pop("weather_sounds", None)
    return _checked(scene, out)


RAIN_STRENGTHS = {"off": 0, "light": 1200, "steady": 3000, "heavy": 6000}  # drops (the rain preset's default: 3000)


def rain_strength(scene: Doc) -> str:
    """The room's rain as ``set_rain`` sets it: "off", "light", "steady" or "heavy" (the nearest, for hand-set rain)."""
    rain = next((e for e in _particles_of(scene) if isinstance(e, dict) and e.get("preset") == "rain"
                 and e.get("enabled", True) is not False), None)
    if rain is None:
        return "off"
    count = rain.get("count", 3000)
    count = float(count) if isinstance(count, (int, float)) and not isinstance(count, bool) else 3000.0
    return min((k for k in RAIN_STRENGTHS if k != "off"), key=lambda k: abs(RAIN_STRENGTHS[k] - count))


def set_rain(scene: Doc, strength: Any, show_when: Any = _UNSET) -> Doc:
    """The room's rain: ``strength`` "off", "light", "steady" or "heavy" (its ``rain`` particle effect, shown; snow and
    leaves the room has are kept, and so are its rain's own settings: ``set_weather``). It falls in the room's wind;
    its sound is ``set_weather_sounds``' rain. ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``, as a
    structure's; null or ``{}`` clears): it falls, and is heard, only while the game's flags allow, followed live."""
    if strength not in RAIN_STRENGTHS:
        raise OpError(f"Rain must be one of {', '.join(RAIN_STRENGTHS)} (got {strength!r}).")
    if strength == "off":
        if show_when is not _UNSET:
            raise OpError("Rain that is off has no show_when: choose light, steady or heavy.")
        return set_weather(scene, "rain", strength="none")
    return set_weather(scene, "rain", strength=strength, enabled=True, first=True, show_when=show_when)


# --- weather particles in Studio (Milestone 23C): rain, snow and windborne leaves -------------------------------

WEATHER_KINDS = {"rain": "Rain", "snow": "Snow", "wind": "Windborne leaves"}  # preset -> what Studio calls it
WEATHER_STRENGTHS: dict[str, dict[str, int]] = {  # particles in the box about the camera ("steady": the preset's own)
    "rain": {k: v for k, v in RAIN_STRENGTHS.items() if k != "off"},
    "snow": {"light": 800, "steady": 2000, "heavy": 4500},
    "wind": {"light": 150, "steady": 400, "heavy": 900},
}
_PLAIN_WEATHER = {"preset", "count", "enabled"}  # what ``set_weather`` writes; anything else is the room's own
# (``show_when`` too, which set_rain / set_weather also write: Studio names it under "Kept as set", the one sign
# in its weather panel that the effect is shown by flags)


def weather_of(scene: Doc) -> list[Doc]:
    """The room's rain, snow and windborne leaves as Studio shows them, in that order: ``preset``, ``present``,
    ``enabled``, ``strength`` ("none", or the nearest of "light", "steady", "heavy"), ``count``, ``custom`` (its own
    settings beyond those, kept by every change: speed, area, seed...) and ``extra`` (more effects of that kind the
    room has, also kept)."""
    effects = [e for e in _particles_of(scene) if isinstance(e, dict)]
    out = []
    for preset, steps in WEATHER_STRENGTHS.items():
        mine = [e for e in effects if e.get("preset") == preset]
        if not mine:
            out.append({"preset": preset, "present": False, "enabled": False, "strength": "none", "count": 0,
                        "custom": [], "extra": 0})
            continue
        count = mine[0].get("count", steps["steady"])
        count = int(count) if isinstance(count, (int, float)) and not isinstance(count, bool) else steps["steady"]
        out.append({"preset": preset, "present": True, "enabled": mine[0].get("enabled", True) is not False,
                    "strength": min(steps, key=lambda k: abs(steps[k] - count)), "count": count,
                    "custom": sorted(set(mine[0]) - _PLAIN_WEATHER), "extra": len(mine) - 1})
    return out


def set_weather(scene: Doc, preset: Any, *, strength: Any = _UNSET, enabled: Any = _UNSET, first: bool = False,
                show_when: Any = _UNSET) -> Doc:
    """The room's rain (``preset`` "rain"), snow ("snow") or windborne leaves ("wind"; not the room's wind itself,
    ``set_wind``, which they all move in): ``strength`` "none" (taken away: every effect of that kind), or "light",
    "steady" or "heavy" (added if the room has none: at the end, or ``first``); ``enabled`` (false: kept, but not
    shown); ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``, as a structure's; null or ``{}``
    clears: shown only while the game's flags allow). Only what is given changes, and only the room's first effect of
    that kind: its other settings (speed, area, seed...), its other effects and its weather sounds are kept. A room
    has at most 4 effects."""
    from engine.scene_particles import MAX_EFFECTS  # noqa: PLC0415

    if preset not in WEATHER_STRENGTHS:
        raise OpError(f"Weather is one of {', '.join(WEATHER_STRENGTHS)} (got {preset!r}).")
    steps = WEATHER_STRENGTHS[preset]
    if strength is not _UNSET and strength != "none" and strength not in steps:
        raise OpError(f"{WEATHER_KINDS[preset]}: none, {', '.join(steps)} (got {strength!r}).")
    if enabled is not _UNSET and not isinstance(enabled, bool):
        raise OpError(f"{WEATHER_KINDS[preset]} is shown or not: true or false (got {enabled!r}).")
    effects = [copy.deepcopy(e) for e in _particles_of(scene)]
    if strength == "none":
        if show_when is not _UNSET:
            raise OpError(f"{WEATHER_KINDS[preset]} taken away has no show_when.")
        return set_particles(scene, [e for e in effects if not (isinstance(e, dict) and e.get("preset") == preset)])
    mine = next((e for e in effects if isinstance(e, dict) and e.get("preset") == preset), None)
    if mine is None:
        if strength is _UNSET:
            raise OpError(f"This room has no {WEATHER_KINDS[preset].lower()}: choose how much first.")
        if len(effects) >= MAX_EFFECTS:
            raise OpError(f"A room has at most {MAX_EFFECTS} weather effects, and this one has {len(effects)}: "
                          "take one away first.")
        mine = {"preset": preset}
        if first:
            effects.insert(0, mine)
        else:
            effects.append(mine)
    if strength is not _UNSET:
        mine["count"] = steps[str(strength)]
    if enabled is True:
        mine.pop("enabled", None)  # (shown: as an effect is by default)
    elif enabled is False:
        mine["enabled"] = False
    if show_when is not _UNSET:
        _put_show_when(mine, show_when)  # (its shape checked as the game reads it: set_particles)
    return set_particles(scene, effects)


# --- campfires (Milestone 23B) ----------------------------------------------------------------------------------

def campfire_of(entity: Doc) -> Doc | None:
    """The object's campfire (``Campfire``) completed from the defaults (engine.fire), with ``sound``: its crackle
    (a ``SoundEmitter`` on the same object; "" none); None if it isn't a campfire. A setting the game can't use shows
    the defaults, a number over or under its limit the limit (as in play), with ``error`` saying why."""
    from engine.fire import DEFAULTS, FireError, parse_fire  # noqa: PLC0415

    if "Campfire" not in entity_behaviours(entity):
        return None
    config = (entity.get("behaviour_config") or {}).get("Campfire")
    clamped: list[str] = []
    try:
        f = parse_fire(config if isinstance(config, dict) else {}, clamped)
        error = "; ".join(clamped)
        out: Doc = {"enabled": f.enabled, "size": f.size, "flame": f.flame, "smoke": f.smoke, "light": f.light,
                    "light_radius": f.light_radius, "logs": f.logs, "sparks": f.sparks, "smoke_amount": f.smoke_amount,
                    "offset_x": f.offset_x, "offset_y": f.offset_y, "offset_up": f.offset_up}
    except FireError as exc:
        error, out = str(exc), dict(DEFAULTS)
    emitter = sound_emitter_of(entity)
    out["sound"] = str(emitter.get("sound") or "") if emitter is not None else ""
    if error:
        out["error"] = error
    return out


def set_campfire(scene: Doc, entity_id: str, *, enabled: Any = _UNSET, size: Any = _UNSET, smoke: Any = _UNSET,
                 light: Any = _UNSET, light_radius: Any = _UNSET, flame: Any = _UNSET, sound: Any = _UNSET,
                 logs: Any = _UNSET, sparks: Any = _UNSET, offset_x: Any = _UNSET, offset_y: Any = _UNSET,
                 offset_up: Any = _UNSET, smoke_amount: Any = _UNSET) -> Doc:
    """Make the object a campfire (HD-2D rooms draw it), or change it: ``enabled`` (false: cold logs, no flame, embers,
    smoke, light or sound), ``size`` (the flames, 0.5-1.5), ``flame`` (false: no logs or flames drawn, its embers, smoke and light stay),
    ``logs`` (false: no logs drawn, its flames stay: a fire in a brazier's bowl), ``sparks`` (false: no embers or sparks),
    ``offset_x``, ``offset_y`` (-50 to 50) and ``offset_up`` (-10 to 100), metres: where its light, sparks and smoke start
    from where the object stands (a chimney's top: ``flame`` false, ``sparks`` false, ``light`` 0, ``offset_up`` 6),
    ``smoke``, ``smoke_amount`` (0-4: 1 a campfire's wisp, 3 a chimney's column), ``light`` (its light's strength, 0-3) and
    ``light_radius`` (px, 32-1280); ``sound``: its crackle, a project sound file played from it (a ``SoundEmitter`` on
    the same object, off while the fire is; "" takes it away). Only what is given changes."""
    from engine.fire import FireError, parse_edited  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "Campfire", create=True)
    assert config is not None
    given = {"enabled": enabled, "size": size, "flame": flame, "smoke": smoke, "light": light,
             "light_radius": light_radius, "logs": logs, "sparks": sparks, "offset_x": offset_x, "offset_y": offset_y,
             "offset_up": offset_up, "smoke_amount": smoke_amount}
    for key, value in given.items():
        if value is not _UNSET:
            config[key] = round(float(value), 3) if isinstance(value, (int, float)) and not isinstance(value, bool) \
                else value
    try:
        fire = parse_edited(config, [key for key, value in given.items() if value is not _UNSET])
    except FireError as exc:
        raise OpError(str(exc)) from exc
    if sound is not _UNSET and not _sound_path(sound):
        _drop_behaviour(entity, "SoundEmitter")
    elif sound is not _UNSET:
        crackle = _behaviour_config(entity, "SoundEmitter", create=True)
        assert crackle is not None
        crackle.update({"sound": _sound_path(sound)})
        for key, value in (("volume", 0.6), ("radius", 48.0), ("distance", 256.0)):
            crackle.setdefault(key, value)
    crackle = _behaviour_config(entity, "SoundEmitter", create=False)
    if crackle is not None:  # (heard only while it burns)
        crackle["enabled"] = fire.enabled
    return _checked(scene, out)


def set_water_reflections(scene: Doc, mode: Any) -> Doc:
    """How the room's puddles and ponds mirror what stands above them (HD-2D rooms): "full" (a copy of the frame:
    8 bytes a screen pixel), "half" (a half-size copy, a quarter of that memory, for modest hardware) or "sky" (the
    sky's colour only: no copy, the cheapest)."""
    from engine.water import REFLECTIONS  # noqa: PLC0415

    if mode not in REFLECTIONS:
        raise OpError(f"Water reflections are {', '.join(REFLECTIONS)} (got {mode!r}).")
    out = copy.deepcopy(scene)
    hd2d = (out.get("settings") or {}).get("hd2d") if isinstance(out.get("settings"), dict) else None
    if not isinstance(hd2d, dict):
        raise OpError("Water reflections are an HD-2D room's setting; this room isn't HD-2D.")
    if mode == "full":
        hd2d.pop("water_reflections", None)  # the default: no key, as older rooms have
    else:
        hd2d["water_reflections"] = mode
    return _checked(scene, out)


def remove_water(scene: Doc, entity_id: str) -> Doc:
    """Stop the object being water (and blocking movement because of it)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    blocking = _water_blocks((entity.get("behaviour_config") or {}).get("WaterSurface"))
    _drop_behaviour(entity, "WaterSurface")
    found = entity.get("components")
    components: Doc = found if isinstance(found, dict) else {}
    if blocking:  # its solidity was the water's
        components.pop("collider", None)
        entity.pop("solid", None)
        if not components:
            entity.pop("components", None)
    return _checked(scene, out)


# --- lighting -------------------------------------------------------------------------------
# Room lighting lives in the scene: ``lights`` (point lights the LightManager draws) and three room settings,
# each of which falls back to the project's when the room doesn't set it: ``lighting_enabled``,
# ``lighting_ambient_color`` (how light the room is away from the lamps) and ``lighting_shadows_mode``.

LIGHT_COLOURS: dict[str, str] = {"Warm": "#ffcc88", "White": "#ffffff", "Cold": "#88bbff",
                                 "Red": "#ff5555", "Green": "#66ff77", "Purple": "#bb77ff"}
AMBIENT_PRESETS: dict[str, list[int]] = {"Day": [255, 255, 255, 255], "Dusk": [150, 120, 140, 255],
                                         "Night": [60, 70, 110, 255], "Cave": [30, 30, 40, 255],
                                         "Black": [6, 6, 10, 255]}
FLICKER_DEFAULTS: Doc = {"flicker_amount": 0.2, "flicker_speed": 5.0}  # a torch; amount 0 would not move at all


def lights(scene: Doc) -> list[Doc]:
    value = scene.get("lights")
    return value if isinstance(value, list) else []


def _light(scene: Doc, index: int) -> Doc:
    items = lights(scene)
    if not 0 <= index < len(items) or not isinstance(items[index], dict):
        raise OpError("That light is no longer in this room.")
    return items[index]


def rgb(value: Any) -> list[int]:
    """A colour as ``[r, g, b]``: from ``"#rrggbb"`` or a list (anything else reads as white)."""
    if isinstance(value, str) and len(value.strip().lstrip("#")) == 6:
        try:
            text = value.strip().lstrip("#")
            return [int(text[i:i + 2], 16) for i in (0, 2, 4)]
        except ValueError:
            pass
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            return [max(0, min(255, int(c))) for c in value[:3]]
        except (TypeError, ValueError):
            pass
    return [255, 255, 255]


def _colour(value: Any) -> str | list[int]:
    if isinstance(value, str) and value in LIGHT_COLOURS:
        return LIGHT_COLOURS[value]
    if isinstance(value, (list, tuple)):
        if len(value) not in (3, 4):
            raise OpError("A colour needs red, green and blue.")
        return [int(_number(c, "Each colour part", 0, 255)) for c in value]
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        return value.strip().lower()
    raise OpError(f"Unknown colour: {value!r}.")


SHADOW_SOFTNESS = ("sharp", "soft", "softer")  # shadow edges (engine/lighting/light_compositor.SOFTNESS)


SHADOW_QUALITY = ("low", "normal", "high")  # soft-edge smoothness against cost (light_compositor.QUALITY_SAMPLES)


def set_room_lighting(scene: Doc, *, enabled: Any = _UNSET, ambient: Any = _UNSET, shadows: Any = _UNSET,
                      softness: Any = _UNSET, edge: Any = _UNSET, shadow_strength: Any = _UNSET, quality: Any = _UNSET,
                      character_shadows: Any = _UNSET) -> Doc:
    """Change the room's lighting settings; ``None`` removes one, so the room follows the project again.

    ``softness`` is how soft shadow edges are: ``"sharp"``, ``"soft"`` or ``"softer"``. Fine-tuning:
    ``edge`` (the soft edge's width, 0-48 px, instead of the preset's), ``shadow_strength`` (0-1: how much
    of a lamp a wall blocks), ``quality`` (``"low"``, ``"normal"``, ``"high"``: smoother soft edges cost
    more) and ``character_shadows`` (whether characters cast shadows from lamps in this room).
    """
    out = copy.deepcopy(scene)
    settings = out.setdefault("settings", {})
    if not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if enabled is not _UNSET:
        if enabled is None:
            settings.pop("lighting_enabled", None)
        else:
            settings["lighting_enabled"] = bool(enabled)
    if ambient is not _UNSET:
        if ambient is None:
            settings.pop("lighting_ambient_color", None)
        else:
            value = AMBIENT_PRESETS.get(ambient) if isinstance(ambient, str) else ambient
            if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
                raise OpError(f"Unknown room light: {ambient!r}.")
            settings["lighting_ambient_color"] = [int(_number(c, "Each colour part", 0, 255)) for c in value[:3]] + [255]
    if shadows is not _UNSET:
        if shadows is None:
            settings.pop("lighting_shadows_mode", None)
        elif shadows in ("hard", "none"):
            settings["lighting_shadows_mode"] = shadows
        else:
            raise OpError("Shadows are either 'hard' or 'none'.")
    if softness is not _UNSET:
        if softness is None:
            settings.pop("lighting_shadow_softness", None)
        elif softness in SHADOW_SOFTNESS:
            settings["lighting_shadow_softness"] = softness
            settings.pop("lighting_shadow_edge", None)  # a preset chosen: its own edge again
        else:
            raise OpError("Shadow edges are 'sharp', 'soft' or 'softer'.")
    if edge is not _UNSET:
        if edge is None or edge == "":
            settings.pop("lighting_shadow_edge", None)
        else:
            settings["lighting_shadow_edge"] = round(_number(edge, "The shadow edge", 0, 48), 1)
    if shadow_strength is not _UNSET:
        value = None if shadow_strength in (None, "") else round(_number(shadow_strength, "The shadow strength", 0, 1), 2)
        if value is None or value == 1.0:
            settings.pop("lighting_shadow_strength", None)  # full strength is the default
        else:
            settings["lighting_shadow_strength"] = value
    if quality is not _UNSET:
        if quality is None or quality == "normal":
            settings.pop("lighting_shadow_quality", None)  # normal is the default
        elif quality in SHADOW_QUALITY:
            settings["lighting_shadow_quality"] = quality
        else:
            raise OpError("Shadow quality is 'low', 'normal' or 'high'.")
    if character_shadows is not _UNSET:
        if character_shadows is None or character_shadows is True:
            settings.pop("lighting_character_shadows", None)  # on is the default
        else:
            settings["lighting_character_shadows"] = False
    return _checked(scene, out)


def add_light(scene: Doc, x: float, y: float, *, color: Any = "Warm", radius: Any = 160) -> tuple[Doc, int]:
    """Place a point light; returns the scene and the new light's index."""
    out = copy.deepcopy(scene)
    if not isinstance(out.get("lights"), list):
        out["lights"] = []
    out["lights"].append({"x": float(round(x)), "y": float(round(y)), "radius": _number(radius, "Size", 8, 4000),
                          "color": _colour(color), "mode": "soft"})
    return _checked(scene, out), len(out["lights"]) - 1


def set_light(scene: Doc, index: int, *, x: Any = _UNSET, y: Any = _UNSET, radius: Any = _UNSET, color: Any = _UNSET,
              flicker_enabled: Any = _UNSET, flicker_amount: Any = _UNSET, flicker_speed: Any = _UNSET,
              enabled: Any = _UNSET, shadows: Any = _UNSET, flicker: Any = _UNSET, flicker_strength: Any = _UNSET,
              flicker_brightness: Any = _UNSET, flicker_reach: Any = _UNSET, flicker_irregularity: Any = _UNSET,
              mode: Any = _UNSET, elevation: Any = _UNSET, intensity: Any = _UNSET) -> Doc:
    """Change a light: position, size (radius), colour (a name, "#rrggbb" or [r, g, b]), flicker, on/off,
    whether walls block it (``shadows``; on unless set off, when the room has shadows on), and its falloff
    (``mode``: "soft" or "hard"). In an HD-2D room a lamp hangs ``elevation`` px above the ground (1.5 m when
    unset) and shines with ``intensity`` (1 = normal).

    ``flicker`` is a preset: "steady" (none), "candle", "torch", "fire", "faulty" or "custom";
    ``flicker_strength`` scales it (1 = as the preset). Custom flicker: ``flicker_speed`` (wavers a
    second), ``flicker_brightness`` (0-1), ``flicker_reach`` (0-0.5), ``flicker_irregularity`` (0-1).
    Changing one of those on a named preset makes a custom copy of it. ``flicker_enabled`` alone (from before
    presets) still works: on fills in a torch-like amount and speed if the light has none. Anything else the
    light carries (keys from older editors) is kept.
    """
    from engine.lighting.flicker import FLICKER_NAMES, FLICKER_PRESETS, FLICKER_RANGES  # noqa: PLC0415

    fields = {"x": x, "y": y, "radius": radius, "color": color, "flicker_enabled": flicker_enabled,
              "flicker_amount": flicker_amount, "enabled": enabled, "shadows": shadows, "elevation": elevation,
              "intensity": intensity}
    out = copy.deepcopy(scene)
    light = _light(out, index)
    if mode is not _UNSET:
        if mode not in ("soft", "hard"):
            raise OpError("A light's mode is 'soft' or 'hard'.")
        light["mode"] = mode
    if flicker is not _UNSET:
        if flicker not in FLICKER_NAMES:
            raise OpError(f"Flicker is one of: {', '.join(FLICKER_NAMES)}.")
        light["flicker_enabled"] = flicker != "steady"
        if flicker != "steady":
            if (flicker == "custom" and light.get("flicker_preset") in FLICKER_PRESETS
                    and "flicker_brightness" not in light):  # a custom of the owner's own is kept
                _custom_from(light, FLICKER_PRESETS[light["flicker_preset"]])
            light["flicker_preset"] = flicker
    custom = {"speed": flicker_speed, "brightness": flicker_brightness, "reach": flicker_reach,
              "irregularity": flicker_irregularity}
    if any(value is not _UNSET for value in custom.values()):
        if light.get("flicker_preset") in FLICKER_PRESETS:  # tuning a preset: a custom copy of it
            _custom_from(light, FLICKER_PRESETS[light["flicker_preset"]])
            light["flicker_preset"] = "custom"
        for name, value in custom.items():
            if value is not _UNSET:
                low, high = FLICKER_RANGES[name]
                light[f"flicker_{name}"] = round(_number(value, f"Flicker {name}", low, high), 3)
    if flicker_strength is not _UNSET:
        light["flicker_strength"] = round(_number(flicker_strength, "Flicker strength", 0, 3), 2)
        if light["flicker_strength"] == 1.0:
            light.pop("flicker_strength")
    for key, value in fields.items():
        if value is _UNSET:
            continue
        if key in ("x", "y"):
            light[key] = float(round(_number(value, key, -100000, 100000)))
        elif key == "radius":
            light[key] = float(round(_number(value, "Size", 8, 4000)))
        elif key == "elevation":
            light[key] = round(_number(value, "Height", 0, 4000), 2)
        elif key == "intensity":
            light[key] = round(_number(value, "Brightness", 0, 10), 2)
        elif key == "color":
            light["color"] = _colour(value)
            light.pop("color_rgba", None)  # an older editor's override would hide the new colour
        elif key == "shadows":
            if value:
                light.pop("shadows", None)  # the default: no key, as older lights have
            else:
                light["shadows"] = False
        elif key in ("flicker_enabled", "enabled"):
            light[key] = bool(value)
            if key == "flicker_enabled" and value:
                for name, default in FLICKER_DEFAULTS.items():
                    if not light.get(name):
                        light[name] = default
        elif key == "flicker_amount":
            light[key] = _number(value, "Flicker amount", 0, 1)
    return _checked(scene, out)


def _custom_from(light: Doc, profile: Any) -> None:
    """Write a preset's values into the light's custom flicker settings (so "custom" starts from it)."""
    light["flicker_speed"] = profile.speed
    light["flicker_brightness"] = profile.brightness
    light["flicker_reach"] = profile.reach
    light["flicker_irregularity"] = profile.irregularity


def flicker_name(light: Doc) -> str:
    """The light's flicker as the Lighting panel names it: a preset, "custom", or "steady"."""
    if not light.get("flicker_enabled"):
        return "steady"
    preset = light.get("flicker_preset")
    return preset if isinstance(preset, str) and preset not in ("", "steady") else "custom"


def duplicate_light(scene: Doc, index: int, *, dx: float = 32, dy: float = -32) -> tuple[Doc, int]:
    """Copy a light a little to the side; returns the scene and the copy's index."""
    out = copy.deepcopy(scene)
    copied = copy.deepcopy(_light(out, index))
    copied.pop("id", None)
    copied["x"], copied["y"] = float(copied.get("x", 0)) + dx, float(copied.get("y", 0)) + dy
    out["lights"].append(copied)
    return _checked(scene, out), len(out["lights"]) - 1


def remove_light(scene: Doc, index: int) -> Doc:
    """Delete a light (later lights move down one index; a batch refuses a remove that would move or drop a light it added earlier)."""
    out = copy.deepcopy(scene)
    _light(out, index)
    del out["lights"][index]
    return _checked(scene, out)


# --- the room's wind (Milestone 20E) ----------------------------------------------------------------------

def set_wind(scene: Doc, speed: Any = _UNSET, direction: Any = _UNSET, gust: Any = _UNSET) -> Doc:
    """The room's wind (``settings.wind``; engine.wind): only what is given changes. ``speed`` m/s (0-30; 0 calm:
    the key removed), ``direction`` degrees it blows toward (0 east, 90 north), ``gust`` 0-1 (how much it swells
    and drops). Its rain, snow and leaves fall in it (an effect with its own ``wind`` keeps that), its plants sway in
    it. (A room's wind that can't be read counts as calm here.)"""
    from engine.wind import WindError, parse_wind, stored  # noqa: PLC0415

    try:
        now = parse_wind((scene.get("settings") or {}).get("wind") if isinstance(scene.get("settings"), dict) else None)
    except WindError:
        now = parse_wind(None)
    given = {"speed": speed, "direction": direction, "gust": gust}
    try:
        wind = parse_wind({"speed": now.speed, "direction": now.direction, "gust": now.gust,
                           **{k: v for k, v in given.items() if v is not _UNSET}})
    except WindError as exc:
        raise OpError(str(exc)) from exc
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    saved = stored(wind)
    if saved:
        out.setdefault("settings", {})["wind"] = saved
    elif settings:
        settings.pop("wind", None)
    return _checked(scene, out)


# --- an environment behaviour's settings, set one at a time (engine.project_ops.set_behaviour_param) -------------

@contextmanager
def _check_behaviour_config(entity: Doc, behaviour: str, param: str = "") -> Iterator[None]:
    """Around the generic settings editor's change (``set_behaviour_param``) of one setting (``param``) of the object's
    ``behaviour``: once it is made, check an environment behaviour's settings as the game reads them, raising OpError if
    it can't use them. A sound's (``SoundEmitter``), a campfire's (``Campfire``), footstep effects' (``SurfaceFX``) and
    water's (``WaterSurface``), which is then made solid or not as ``set_water`` makes it, from whether it blocked
    before the change (read on entering). Any other behaviour: nothing to do. A change that raises is not checked."""
    was_blocking = behaviour == "WaterSurface" and _water_blocks((entity.get("behaviour_config") or {}).get(behaviour))
    yield
    if behaviour == "SoundEmitter":  # a sound's settings too (Milestone 21B)
        from engine.sound_emitters import EmitterError, parse_emitter  # noqa: PLC0415

        try:
            parse_emitter(entity["behaviour_config"][behaviour])
        except EmitterError as exc:
            raise OpError(str(exc)) from exc
    if behaviour == "Campfire":  # what the game couldn't use as given is refused as set_campfire does (T3c D1)
        from engine.fire import DEFAULTS, FireError, parse_edited  # noqa: PLC0415

        try:  # (the game reads only its settings: behaviours/campfire.py)
            parse_edited({k: v for k, v in entity["behaviour_config"][behaviour].items() if k in DEFAULTS}, [param])
        except FireError as exc:
            raise OpError(str(exc)) from exc
    if behaviour == "SurfaceFX":  # footstep effects: checked as the game reads them
        from engine.surface_fx import SurfaceFxError, parse_settings  # noqa: PLC0415

        try:
            parse_settings(entity["behaviour_config"][behaviour])
        except SurfaceFxError as exc:
            raise OpError(str(exc)) from exc
    if behaviour == "WaterSurface":  # water's settings are checked as the game reads them (Milestone 19A)
        from engine.water import WaterError, parse_water  # noqa: PLC0415

        try:
            water = parse_water(entity["behaviour_config"][behaviour])
        except WaterError as exc:
            raise OpError(str(exc)) from exc
        _sync_water_solid(entity, water, was_blocking)  # (R4B: blocking or not, as set_water makes it)
