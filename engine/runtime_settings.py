from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.swallowed_exceptions import _log_swallow


def _clamp01(value: Any, default: float) -> float:
    try:
        f = float(value)
    except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
        f = float(default)
    if f < 0.0:
        return 0.0
    if f > 1.0:
        return 1.0
    return f


def _clamp_text_scale(value: Any, default: float = 1.0) -> float:
    """Clamp text_scale to [0.5, 3.0]."""
    try:
        f = float(value)
    except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
        f = float(default)
    return max(0.5, min(3.0, f))


def _window_mode(value: Any, default: str) -> str:
    from engine.window_settings import WINDOW_MODES  # noqa: PLC0415

    return value if value in WINDOW_MODES or value == "" else default


def _window_size(value: Any, default: tuple[int, int] | None) -> tuple[int, int] | None:
    from engine.window_settings import MIN_SIZE  # noqa: PLC0415

    if value is None:
        return None
    if (isinstance(value, (list, tuple)) and len(value) == 2 and all(type(v) is int for v in value)
            and value[0] >= MIN_SIZE[0] and value[1] >= MIN_SIZE[1]):
        return int(value[0]), int(value[1])
    return default


@dataclass(slots=True)
class RuntimeSettings:
    """The player's settings (pause menu, main menu). "Soft Shadows" (``soft_shadows_enabled``) was removed after
    Milestone 15: nothing has read it since the per-light shadows (Milestone 12). Older saved settings that still
    contain it load as before; the key is ignored and dropped on the next save. Room and project shadow softness
    (``lighting_shadow_softness``) is a different, working setting."""

    music_volume: float = 1.0
    sfx_volume: float = 1.0
    ambience_volume: float = 1.0
    fog_enabled: bool = False
    text_scale: float = 1.0
    reduced_flicker: bool = False  # calmer flickering lights: gentler, no faulty-lamp stutter (accessibility)
    # The window (engine.window_settings): "" and None are the game's own, and are not written (older files unchanged)
    window_mode: str = ""
    window_size: tuple[int, int] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "music_volume": float(_clamp01(self.music_volume, 1.0)),
            "sfx_volume": float(_clamp01(self.sfx_volume, 1.0)),
            "ambience_volume": float(_clamp01(self.ambience_volume, 1.0)),
            "fog_enabled": bool(self.fog_enabled),
            "text_scale": float(_clamp_text_scale(self.text_scale)),
            "reduced_flicker": bool(self.reduced_flicker),
        }
        mode, size = _window_mode(self.window_mode, ""), _window_size(self.window_size, None)
        if mode:
            payload["window_mode"] = mode
        if size is not None:
            payload["window_size"] = list(size)
        return payload

    @classmethod
    def from_config(cls, cfg: Any | None) -> "RuntimeSettings":
        return cls(
            music_volume=_clamp01(getattr(cfg, "music_volume", 1.0), 1.0),
            sfx_volume=_clamp01(getattr(cfg, "sfx_volume", 1.0), 1.0),
            ambience_volume=_clamp01(getattr(cfg, "ambience_volume", 1.0), 1.0),
            fog_enabled=bool(getattr(cfg, "fog_enabled", False)),
            text_scale=_clamp_text_scale(getattr(cfg, "text_scale", 1.0)),
            reduced_flicker=bool(getattr(cfg, "reduced_flicker", False)),
        )

    @classmethod
    def from_payload(
        cls,
        payload: dict[str, object] | None,
        *,
        base: "RuntimeSettings" | None = None,
    ) -> "RuntimeSettings":
        if base is None:
            base = cls()
        if not isinstance(payload, dict):
            return cls(
                music_volume=base.music_volume,
                sfx_volume=base.sfx_volume,
                ambience_volume=base.ambience_volume,
                fog_enabled=base.fog_enabled,
                text_scale=base.text_scale,
                reduced_flicker=base.reduced_flicker,
                window_mode=base.window_mode,
                window_size=base.window_size,
            )
        return cls(
            music_volume=_clamp01(payload.get("music_volume", base.music_volume), base.music_volume),
            sfx_volume=_clamp01(payload.get("sfx_volume", base.sfx_volume), base.sfx_volume),
            ambience_volume=_clamp01(payload.get("ambience_volume", base.ambience_volume), base.ambience_volume),
            fog_enabled=bool(payload.get("fog_enabled", base.fog_enabled)),
            text_scale=_clamp_text_scale(payload.get("text_scale", base.text_scale)),
            reduced_flicker=bool(payload.get("reduced_flicker", base.reduced_flicker)),
            window_mode=_window_mode(payload.get("window_mode", base.window_mode), base.window_mode),
            window_size=_window_size(payload.get("window_size", base.window_size), base.window_size),
        )

    def apply(self, window: Any) -> None:
        self.music_volume = _clamp01(self.music_volume, 1.0)
        self.sfx_volume = _clamp01(self.sfx_volume, 1.0)
        self.ambience_volume = _clamp01(self.ambience_volume, 1.0)
        self.text_scale = _clamp_text_scale(self.text_scale)

        audio = getattr(window, "audio", None)
        if audio is not None:
            setter = getattr(audio, "set_music_volume", None)
            if callable(setter):
                setter(self.music_volume)
            setter = getattr(audio, "set_sfx_volume", None)
            if callable(setter):
                setter(self.sfx_volume)
            setter = getattr(audio, "set_ambience_volume", None)
            if callable(setter):
                setter(self.ambience_volume)

        lighting = getattr(window, "lighting", None)
        if lighting is not None:
            lighting.reduced_flicker = bool(self.reduced_flicker)

        cfg = getattr(window, "engine_config", None)
        if cfg is not None:
            try:
                cfg.music_volume = float(self.music_volume)
            except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
                _log_swallow("RUNT-001", "engine/runtime_settings.py pass-only blanket swallow")
                pass
            try:
                cfg.sfx_volume = float(self.sfx_volume)
                cfg.ambience_volume = float(self.ambience_volume)
            except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
                _log_swallow("RUNT-002", "engine/runtime_settings.py pass-only blanket swallow")
                pass
            try:
                cfg.fog_enabled = bool(self.fog_enabled)
            except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
                _log_swallow("RUNT-003", "engine/runtime_settings.py pass-only blanket swallow")
                pass

        # Push text scale to the text drawing module
        try:
            from engine.text_draw import set_text_scale
            set_text_scale(self.text_scale)
        except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
            _log_swallow("RUNT-005", "engine/runtime_settings.py pass-only blanket swallow")
            pass

        # The window last (a game's own window only; a failed window call is logged there and changes nothing else)
        from engine.window_settings import apply_window_settings  # noqa: PLC0415

        apply_window_settings(window, self)


def ensure_runtime_settings(window: Any) -> RuntimeSettings:
    settings = getattr(window, "runtime_settings", None)
    if isinstance(settings, RuntimeSettings):
        return settings
    cfg = getattr(window, "engine_config", None)
    settings = RuntimeSettings.from_config(cfg)
    setattr(window, "runtime_settings", settings)
    return settings
