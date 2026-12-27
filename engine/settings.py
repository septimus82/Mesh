from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import engine.optional_arcade as optional_arcade

from . import input_hints, json_io
from .logging_tools import get_logger
from .swallowed_exceptions import _log_swallow

logger = get_logger(__name__)

DEFAULT_SETTINGS_PATH = Path("artifacts") / "settings.json"
SETTINGS_PATH_ENV = "MESH_SETTINGS_PATH"
EXPORTED_KEYS_FILE = "keys.json"  # an exported game's, in its player's own folder


@dataclass(slots=True)
class SettingsV1:
    keybinds: dict[str, int] = field(default_factory=dict)
    sfx_volume: float = 1.0
    music_volume: float = 1.0

    def to_payload(self) -> dict[str, Any]:
        return {
            "keybinds": {str(k): int(v) for k, v in (self.keybinds or {}).items()},
            "sfx_volume": float(self.sfx_volume),
            "music_volume": float(self.music_volume),
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> "SettingsV1":
        if not isinstance(payload, dict):
            return cls()

        keybinds_raw = payload.get("keybinds")
        keybinds: dict[str, int] = {}
        if isinstance(keybinds_raw, dict):
            for action, code in keybinds_raw.items():
                name = str(action).strip()
                if not name:
                    continue
                try:
                    keybinds[name] = int(code)
                except Exception:
                    _log_swallow("SETT-001", "engine/settings.py blanket swallow", once=True)
                    continue

        def _clamp01(value: Any, default: float) -> float:
            try:
                f = float(value)
            except Exception:
                _log_swallow("SETT-002", "engine/settings.py blanket swallow", once=True)
                f = float(default)
            if f < 0.0:
                return 0.0
            if f > 1.0:
                return 1.0
            return f

        return cls(
            keybinds=keybinds,
            sfx_volume=_clamp01(payload.get("sfx_volume", 1.0), 1.0),
            music_volume=_clamp01(payload.get("music_volume", 1.0), 1.0),
        )


def resolve_settings_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(SETTINGS_PATH_ENV)
    if env:
        return Path(env)
    exported = _exported_keys()
    return exported[0] if exported is not None else DEFAULT_SETTINGS_PATH


def _exported_keys() -> tuple[Path, Path] | None:
    """An exported game never writes its installation (engine.runtime_settings_storage): (the file in its player's own
    folder, the one it kept in its installation before)."""
    from .runtime_settings_storage import exported_file  # noqa: PLC0415

    return exported_file(EXPORTED_KEYS_FILE, DEFAULT_SETTINGS_PATH)


def load_settings(path: str | Path | None = None) -> SettingsV1:
    """The file's content; for an exported game the old file in its installation as long as the player's own says nothing
    of keys (it does once they were put back: an empty ``keybinds``)."""
    candidates, exported = [resolve_settings_path(path)], _exported_keys()
    if exported is not None and candidates[0] == exported[0]:
        candidates.append(exported[1])
    for candidate in candidates:
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except Exception:
            _log_swallow("SETT-003", "engine/settings.py blanket swallow", once=True)
            continue
        if isinstance(raw, dict) and ("keybinds" in raw or candidate == candidates[-1]):
            return SettingsV1.from_payload(raw)
    return SettingsV1()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    json_io.write_json_atomic(path, payload)


def save_settings(path: str | Path | None, settings: SettingsV1) -> None:
    resolved = resolve_settings_path(path)
    _write_json_atomic(resolved, settings.to_payload())


def apply_settings(window: Any, settings: SettingsV1) -> None:
    audio = getattr(window, "audio", None)
    if audio is not None:
        setter = getattr(audio, "set_sfx_volume", None)
        if callable(setter):
            setter(float(settings.sfx_volume))
        setter = getattr(audio, "set_music_volume", None)
        if callable(setter):
            setter(float(settings.music_volume))

    cfg = getattr(window, "engine_config", None)
    if cfg is not None:
        try:
            setattr(cfg, "sfx_volume", float(settings.sfx_volume))
        except Exception:
            _log_swallow("SETT-001", "engine/settings.py pass-only blanket swallow")
            pass
        try:
            setattr(cfg, "music_volume", float(settings.music_volume))
        except Exception:
            _log_swallow("SETT-002", "engine/settings.py pass-only blanket swallow")
            pass

    input_controller = getattr(window, "input_controller", None)
    apply_keybinds(getattr(input_controller, "manager", None), cfg, settings.keybinds)


def apply_keybinds(manager: Any, cfg: Any, keybinds: dict[str, int]) -> None:
    """Each action of ``keybinds`` on its one key, instead of the keys it had; the config's names kept in step."""
    if manager is None:
        return

    get_bindings = getattr(manager, "get_bindings", None)
    unbind = getattr(manager, "unbind", None)
    bind = getattr(manager, "bind", None)
    if not callable(get_bindings) or not callable(unbind) or not callable(bind):
        return

    from engine.input_runtime.bindings import YIELDING_ACTIONS  # noqa: PLC0415

    existing = get_bindings()
    for action, key_code in sorted((keybinds or {}).items()):
        action_name = str(action)
        if not action_name:
            continue
        old_keys = list((existing or {}).get(action_name, []))
        for old_key in old_keys:
            try:
                unbind(action_name, int(old_key))
            except Exception:
                _log_swallow("SETT-004", "engine/settings.py blanket swallow", once=True)
                continue
        try:
            bind(action_name, int(key_code))
        except Exception:
            _log_swallow("SETT-005", "engine/settings.py blanket swallow", once=True)
            continue
        for other in YIELDING_ACTIONS:  # (interact_next: its default R yields to a key the player chose for another)
            if other != action_name and int(key_code) in (existing or {}).get(other, []):
                unbind(other, int(key_code))

    _config_follows(manager, cfg)


def _config_follows(manager: Any, cfg: Any) -> None:
    """Keep config bindings in sync (names), but do not auto-save config.json."""
    if optional_arcade.arcade is None:
        return
    try:
        from engine.input_runtime.bindings import snapshot_bindings

        snapshot = snapshot_bindings(manager, arcade_module=optional_arcade.arcade)
        if cfg is not None:
            setattr(cfg, "input_bindings", snapshot)
    except Exception:
        _log_swallow("SETT-006", "engine/settings.py blanket swallow", once=True)
        return


class SavedKeys:
    """The keys a player changed (Settings, Controls), kept in the file of the settings window games once had
    (``SETTINGS_PATH_ENV``): one key an action. They count at every start; the file's volumes don't: those are the pause
    menu's settings' (engine.runtime_settings), which even the file's defaults used to overwrite. ``choose`` changes a
    key, ``forget`` gives the game's own back."""

    def __init__(self, manager: Any, cfg: Any, settings: SettingsV1, path: str | Path | None = None) -> None:
        self._manager, self._cfg, self._settings, self._path = manager, cfg, settings, resolve_settings_path(path)
        self._own: dict[str, list[int]] = manager.get_bindings() if manager is not None else {}  # the game's, before the player's
        self._in_force: dict[str, int] = dict(settings.keybinds)  # (as saved, unless the file couldn't be written)
        apply_keybinds(manager, cfg, self._in_force)
        input_hints.set_own_keys(self._in_force)

    def differ(self) -> bool:
        """Whether the player has or saved a key that is not the game's own."""
        return any(self._own.get(action, []) != [key]
                   for keys in (self._settings.keybinds, self._in_force) for action, key in keys.items())

    def rows(self) -> list[tuple[str, str, str]]:
        """What the Controls page lists: (action, its words, its keys in words), of the actions this game gives a key."""
        from engine.input_runtime.bindings import PLAYER_ACTIONS, key_words  # noqa: PLC0415

        now = self._manager.get_bindings() if self._manager is not None else {}
        return [(action, words, ", ".join(key_words(key) or "?" for key in sorted(now[action])))
                for action, words in PLAYER_ACTIONS.items() if now.get(action)]

    def choose(self, action: str, key: int, others: dict[int, str]) -> tuple[bool, str]:
        """Put ``action`` on ``key``, at once and from now on: whether that was done, and what to tell the player.

        An action of the page that has the key takes another of its own, else the key ``action`` had: none is ever left
        without one. A key of the engine's, of an action of the game's own, or of ``others`` ({key: whose}) is refused."""
        from engine.input_runtime.bindings import (  # noqa: PLC0415
            FIXED_ACTIONS,
            PLAYER_ACTIONS,
            YIELDING_ACTIONS,
            key_words,
            taken_keys,
        )

        now, name, taken = self._manager.get_bindings(), key_words(key), taken_keys()
        if not name:
            return False, "That key can't be used. Press another."
        if key in now.get(action, []):
            return True, f"{PLAYER_ACTIONS[action]} is on {name} already."
        if key in taken:
            return False, f"{name} is a key of the game itself. Press another."
        whose = others.get(key) or next(
            (PLAYER_ACTIONS.get(other, other.replace("_", " ")) for other, keys in now.items() if key in keys
             and (other in FIXED_ACTIONS or other not in (*PLAYER_ACTIONS, *YIELDING_ACTIONS))
             and not other.startswith("editor_")), "")
        if whose:
            return False, f"{name} is the key for {whose}. Press another."
        keys, told = {**self._in_force, action: key}, [f"{PLAYER_ACTIONS[action]} is now {name}."]
        for other in PLAYER_ACTIONS:
            if other == action or key not in now.get(other, []):
                continue
            left = [k for k in (*now[other], *now.get(action, [])) if k != key and k not in taken and k not in others]
            if not left:
                return False, f"{name} is the only key for {PLAYER_ACTIONS[other]}. Press another."
            keys[other] = left[0]
            told.append(f"{PLAYER_ACTIONS[other]} is now {key_words(left[0])}.")
        self._put_in_force(keys)
        if not self._save(keys):
            told.append("Not saved: only until you close the game.")
        return True, " ".join(told)

    def clash(self) -> str:
        """A key the player saved that the game now gives another action too (an update did): his choice counts, both
        hear the key, and the page says it. "" when there is none."""
        from engine.input_runtime.bindings import PLAYER_ACTIONS, key_words  # noqa: PLC0415

        now = self._manager.get_bindings() if self._manager is not None else {}
        for key in self._in_force.values():
            both = [PLAYER_ACTIONS.get(action, action.replace("_", " ")) for action in dict.fromkeys((*PLAYER_ACTIONS, *sorted(now)))
                    if key in now.get(action, []) and not action.startswith("editor_")]
            if len(both) > 1:
                return f"{key_words(key)} is on {' and '.join(both)}: change one, or take the game's own keys back."
        return ""

    def switch_off(self) -> None:
        """The game's own keys, whatever was saved (the file is left alone): for a game without the page."""
        if self._in_force:
            self._put_in_force({})

    def _put_in_force(self, keys: dict[str, int]) -> None:
        """``keys`` over the game's own, as at a start."""
        from engine.input_runtime.bindings import YIELDING_ACTIONS  # noqa: PLC0415

        now = self._manager.get_bindings()
        for action in {*self._settings.keybinds, *self._in_force, *keys, *YIELDING_ACTIONS}:
            for key in now.get(action, []):
                self._manager.unbind(action, key)
            for key in self._own.get(action, []):
                self._manager.bind(action, key)
        self._in_force = dict(keys)
        apply_keybinds(self._manager, self._cfg, self._in_force)
        input_hints.set_own_keys(self._in_force)
        input_hints.set_keyboard_hints(getattr(self._cfg, "input_bindings", None))

    def _save(self, keys: dict[str, int]) -> bool:
        """Only the file's ``keybinds``: its other content is left alone."""
        from .runtime_settings_storage import set_aside  # noqa: PLC0415

        try:
            saved: Any = {}
            if self._path.exists():
                try:
                    saved = json.loads(self._path.read_text(encoding="utf-8"))
                except ValueError:
                    saved = None
                if not isinstance(saved, dict):  # (damaged: kept beside it, as the pause menu's settings do)
                    set_aside(self._path)
                    saved = {}
            _write_json_atomic(self._path, {**saved, "keybinds": keys})
        except (OSError, ValueError, TypeError):
            logger.warning("[Mesh][Settings] the keys could not be saved to %s", self._path, exc_info=True)
            return False
        self._settings.keybinds = dict(keys)
        return True

    def forget(self) -> bool:
        """The game's own keys at once, and no saved ones from now on (the file's other content is left alone); False
        when the file couldn't be written: the saved ones are back at the next start."""
        self._put_in_force({})
        return self._save({})
