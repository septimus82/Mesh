"""Save/Load system for Mesh Engine."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .diagnostics import Diagnostic
from .diagnostics import add_exception as diag_add_exception
from .diagnostics import error as diag_error
from .diagnostics import info as diag_info
from .diagnostics import warn as diag_warn
from .save_runtime import io as save_io
from .save_runtime import payloads as save_payloads
from .save_runtime import storage as save_storage
from .save_runtime.entity_state import IDENTITY_DIAGNOSTIC_CODES, PendingSavedEntities, saved_entities_context
from .save_runtime.restore_policy import SLOT_POLICY, SNAPSHOT_POLICY
from .save_runtime.save_diagnostics import SaveDiagnosticsAggregator
from .save_runtime.ux_codes import (
    LOAD_APPLY_FAILED,
    LOAD_FALLBACK_TO_START_SCENE,
    LOAD_NOT_FOUND,
    LOAD_PARSE_FAILED,
    LOAD_ROOM_MISSING,
    LOAD_SCHEMA_INVALID,
    SAVE_IO_PERMISSION,
    SAVE_SERIALIZE_FAILED,
    SAVE_SLOT_INVALID,
    SAVE_SLOT_NEWER_SCHEMA,
    SAVE_V2_BACKUP_FAILED,
    SAVE_WRITE_FAILED,
)

if TYPE_CHECKING:
    from .game import GameWindow


_DIAG_SOURCE = "engine.save_manager"

# D2: the save formats from before slots, saves/save_1.json (engine.savegame.SaveGameV1) and quick.json (the quick
# snapshot). Nothing writes them now: a Load list shows each one found as a row of its own (these names, never a slot's:
# a slot name holds no ":"), loaded by its own loader. Their files are never written, moved or deleted, and their names
# are never slots.
OLDER_SAVES = {"older:save_1": "Older save (save_1)", "older:quick": "Older quick save"}
_OLDER_STEMS = frozenset({"save_1", "quick"})


def _classify_save_exception(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, PermissionError):
        return SAVE_IO_PERMISSION, "Check write permissions for the save directory."
    if isinstance(exc, (TypeError, ValueError)):
        return SAVE_SERIALIZE_FAILED, "The save payload is invalid. Retry after restarting the scene."
    return SAVE_WRITE_FAILED, "Retry saving after checking disk space and write permissions."


_SLOT_RE = re.compile(r"(\d+)")


def _slot_index(slot_name: str | None) -> int | None:
    raw = str(slot_name or "").strip()
    if not raw:
        return None
    match = _SLOT_RE.search(raw)
    if match is None:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def _diag_context(
    *,
    operation: str,
    save_path: Path | str | None,
    slot_name: str | None = None,
    pointer: str = "$",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(save_path, Path):
        normalized_path = save_path.as_posix()
    else:
        normalized_path = str(save_path or "").replace("\\", "/")
    context: dict[str, Any] = {
        "operation": str(operation),
        "pointer": str(pointer),
        "save_path": normalized_path,
    }
    slot = _slot_index(slot_name)
    if slot is not None:
        context["slot"] = int(slot)
    if extra:
        for key in sorted(extra.keys()):
            context[str(key)] = extra[key]
    return context


def _game_root(window: Any) -> Path | None:
    """The folder holding the game's config.json (an export's own folder), however the game was started: the project
    root a GameWindow pins (``engine.paths.project_root``), read from the window's own config (#623)."""
    base = getattr(getattr(window, "engine_config", None), "_config_base_dir", None)
    return Path(base).resolve() if isinstance(base, str) and base else None


def _config_values(window: Any) -> dict[str, Any]:
    config = getattr(window, "engine_config", None)
    return {key: getattr(config, key, None) for key in ("game_id", "title", "start_scene", "world_file")}


def _older_reads(name: str, path: Path) -> bool:
    """Whether an older save reads with its own loader (read only: nothing recorded, nothing written)."""
    if name == "older:quick":
        return save_io.is_valid_payload_file(path, policy=SNAPSHOT_POLICY)
    from .persistence_io import read_json  # noqa: PLC0415
    from .savegame import SaveGameV1  # noqa: PLC0415

    try:
        raw = read_json(path)
    except (OSError, ValueError):  # (unreadable, not JSON, not UTF-8: it doesn't read)
        return False
    return isinstance(raw, dict) and SaveGameV1.from_payload(raw) is not None


def _slot_file(path: Path) -> bool:
    """Whether a file under an older save's name is a save slot all the same (D2: a slot is a slot, #903 F1): a slot
    written as ``save_1`` or ``quick`` before D2 is that same file. A slot payload carries its ``meta``; the first save
    format and the quick snapshot have none."""
    from .persistence_io import read_json  # noqa: PLC0415

    try:
        raw = read_json(path)
    except (OSError, ValueError):  # (unreadable, not JSON, not UTF-8: not a slot)
        return False
    return isinstance(raw, dict) and isinstance(raw.get("meta"), dict)


class SaveManager:
    """Manages saving and loading game state to disk."""

    def __init__(self, window: GameWindow, save_dir: str | Path | None = None) -> None:
        """``save_dir`` given: saves go there. Otherwise where the game keeps them (engine.save_runtime.storage): per
        player for an exported game, ``saves`` in its project folder for a project."""
        self.window = window
        self._last_loaded_signature: tuple[str, int] | None = None
        self._last_saved_signature: str | None = None
        if save_dir is None:
            self.relocate()
            return
        self.legacy_dir: Path | None = None
        self.save_dir = Path(save_dir)
        self._ensure_save_dir()

    def relocate(self) -> None:
        """Where the window's game keeps its saves, again (its project changed: the main menu's project switch)."""
        location = save_storage.resolve(_game_root(self.window), _config_values(self.window))
        self.save_dir = Path(location.save_dir)
        # An older export's saves in its installation, or a project's in the folder it ran in (#623): read, never written.
        self.legacy_dir = location.legacy_dir
        self._ensure_save_dir()

    def _ensure_save_dir(self) -> bool:
        """Make the save folder; False (said once, the game carries on) when it can't be made."""
        try:
            self.save_dir.mkdir(parents=True, exist_ok=True)
            return True
        except OSError as exc:
            code, hint = _classify_save_exception(exc)
            diag_warn(code, f"The save folder '{self.save_dir}' can't be created: {exc}", _DIAG_SOURCE,
                      location=self.save_dir.as_posix(), hint=hint)
            sys.stderr.write(f"[Mesh][Save] WARNING: can't create the save folder '{self.save_dir}': {exc}\n")
            return False

    def _load_path(self, slot_name: str) -> Path:
        """The file a load of ``slot_name`` reads: the per-user one when it is a valid save, else an older export's
        copy in its installation when that one is valid, else whichever exists (so the failure names it)."""
        path = self.get_save_path(slot_name)
        legacy = self.legacy_dir / path.name if self.legacy_dir is not None else None
        if legacy is None or not legacy.is_file():
            return path
        for candidate in (path, legacy):
            if save_io.is_valid_payload_file(candidate, policy=SLOT_POLICY):
                return candidate
        return path if path.is_file() else legacy

    def _is_legacy(self, path: Path) -> bool:
        return self.legacy_dir is not None and path.parent == self.legacy_dir

    def get_save_path(self, slot_name: str) -> Path:
        """Return the full path for a given save slot."""
        raw_name = str(slot_name or "").strip()
        clean_name = "".join(c for c in raw_name if c.isalnum() or c in "_-")
        fallback_name = clean_name or "autosave"
        fallback_path = self.save_dir / f"{fallback_name}.json"
        if not clean_name:
            diag_warn(
                SAVE_SLOT_INVALID,
                f"Invalid save slot '{raw_name}'. Using default slot name 'autosave'.",
                _DIAG_SOURCE,
                context=_diag_context(
                    operation="save_or_load",
                    save_path=fallback_path,
                    slot_name=raw_name,
                    pointer="$/slot",
                ),
                hint="Use letters, numbers, '_' or '-' in slot names.",
            )
            clean_name = "autosave"
        elif clean_name != raw_name:
            diag_warn(
                SAVE_SLOT_INVALID,
                f"Save slot '{raw_name}' was normalized to '{clean_name}'.",
                _DIAG_SOURCE,
                context=_diag_context(
                    operation="save_or_load",
                    save_path=fallback_path,
                    slot_name=raw_name,
                    pointer="$/slot",
                    extra={"normalized_slot": clean_name},
                ),
                hint="Use letters, numbers, '_' or '-' in slot names to avoid normalization.",
            )
        return self.save_dir / f"{clean_name}.json"

    def save_game(self, slot_name: str, compact: bool = False, *, quiet: bool = False) -> bool:
        """Save the current game state to a slot. ``quiet``: no "Game saved" toast (a game's own autosave, #806 E49);
        a save that fails still says so."""
        if self.waiting_for_switched_room("Saved"):
            return False
        scene = getattr(self.window, "scene_controller", None)
        if scene is not None and getattr(scene, "current_scene_path", "") is None and not getattr(scene, "room_path", ""):
            # No room (none entered yet, or D3's safe state after a New Game or Load whose room couldn't be entered):
            # a save would record no room, or this game's state in another game's room.
            print(f"[Mesh][Save] Save to '{slot_name}' refused: no room is loaded")
            self._toast("Not saved: no room is loaded. Start or load a game first")
            return False
        path = self.get_save_path(slot_name)
        if path.stem.lower() in _OLDER_STEMS:  # (D2: that file is an older save, kept as it is; any case on Windows)
            print(f"[Mesh][Save] Save to '{slot_name}' refused: '{path.name}' is an older save, kept as it is")
            self._toast(f"Not saved: '{path.stem}' is kept as it is (an older save's name). Save to another slot")
            return False
        try:
            serialize_diags: list[Diagnostic] = []
            snapshot, content_hash = save_payloads.build_slot_payload(
                self.window,
                slot_name,
                compact=compact,
                timestamp=self._get_timestamp(),
                diagnostics=serialize_diags,
            )

            self._ensure_save_dir()  # (it may have been removed while the game ran)
            # A v2 save is never overwritten until a verified copy of it exists (B-01): no copy, no save.
            try:
                backup = save_io.ensure_v2_backup(path)
            except save_io.NewerSaveError as exc:
                diag_error(
                    SAVE_SLOT_NEWER_SCHEMA,
                    f"Slot '{slot_name}' was not saved: {exc}.",
                    _DIAG_SOURCE,
                    location=path.as_posix(),
                    context=_diag_context(operation="save", save_path=path, slot_name=slot_name, pointer="$/save_schema_version"),
                    hint="The newer save is unchanged. Update the game, or save to another slot.",
                )
                sys.stderr.write(f"[Mesh][Save] ERROR: {SAVE_SLOT_NEWER_SCHEMA}: {exc}\n")
                self._toast("The game wasn't saved: that slot holds a save from a newer game version. Try another slot.")
                return False
            except save_io.V2BackupError as exc:
                diag_error(
                    SAVE_V2_BACKUP_FAILED,
                    f"Slot '{slot_name}' was not saved: its older save could not be backed up first ({exc}).",
                    _DIAG_SOURCE,
                    location=path.as_posix(),
                    context=_diag_context(operation="save", save_path=path, slot_name=slot_name, pointer="$"),
                    hint="The old save is unchanged. Free disk space or save to another slot.",
                )
                sys.stderr.write(f"[Mesh][Save] ERROR: {SAVE_V2_BACKUP_FAILED}: {exc}\n")
                self._toast("The game wasn't saved over the old save: its backup failed. Try another slot.")
                return False
            if backup is not None:
                sys.stderr.write(f"[Mesh][Save] Older save backed up to '{backup}'\n")
            # Atomic write so partial saves never corrupt the existing slot file.
            # Keep the same JSON formatting (indent=2, sort_keys=True) with standardized trailing newline.
            save_io.write_json_pretty_atomic(path, snapshot, serialize_diags)

            # Said only once the file is written: a player who saves twice should hear it twice.
            if not quiet:
                self._toast("Game saved")
            self._last_saved_signature = content_hash

            sys.stderr.write(f"[Mesh][Save] Game saved to '{path}'\n")
            return True
        except Exception as exc:
            code, hint = _classify_save_exception(exc)
            diag_error(
                code,
                f"Failed to save slot '{slot_name}': {exc}",
                _DIAG_SOURCE,
                location=path.as_posix(),
                context=_diag_context(
                    operation="save",
                    save_path=path,
                    slot_name=slot_name,
                    pointer="$",
                ),
                hint=hint,
            )
            sys.stderr.write(f"[Mesh][Save] ERROR: Failed to save game: {exc}\n")
            self._toast(f"Couldn't save the game: {hint or exc}")
            return False

    def _entities_restored(self, path: Path, aggregator: SaveDiagnosticsAggregator, result: Any, diags: list[Diagnostic]) -> None:
        """The saved room now exists and its objects' states were restored: say which could not be matched (the load
        attempt's diagnostics, the log, and once to the player; the records stay in the save as unresolved)."""
        if diags or any(d.code in IDENTITY_DIAGNOSTIC_CODES for d in aggregator.finalize_sorted()):
            fresh = SaveDiagnosticsAggregator()  # (the first apply, to the room being left, said it about the wrong room)
            fresh.add(d for d in aggregator.finalize_sorted() if d.code not in IDENTITY_DIAGNOSTIC_CODES)
            fresh.add(diags)
            save_io.record_load_attempt(kind="slot_apply", path=path, ok=True, aggregator=fresh)
        if result.unresolved:
            self._toast(f"Loaded. {len(result.unresolved)} object states from this save could not be matched; see the log")

    def _toast(self, message: str) -> None:
        hud = getattr(self.window, "player_hud", None)
        enqueue = getattr(hud, "enqueue_toast", None)
        if callable(enqueue):
            enqueue(message)

    def waiting_for_switched_room(self, action: str) -> bool:
        """#721: after a main-menu project switch, until a room of the new project loads (the legacy editor holds scene
        loads; a Cancel at its unsaved-changes prompt drops the request), the previous project's room is still the one
        built. A save would record its objects in the new project's slot, so saving and loading wait: refused, said."""
        if getattr(self.window, "switch_room_pending", False) is not True:
            return False
        print(f"[Mesh][Save] {action} refused: the switched-to project's start room hasn't loaded yet")
        self._toast(f"Not {action.lower()}: the new project's room hasn't loaded yet. Close the editor or start the "
                    "game from the main menu first")
        return True

    def load_game(self, slot_name: str) -> bool:
        """Load a game state from a slot."""
        if self.waiting_for_switched_room("Loaded"):
            return False
        editor = getattr(self.window, "editor_controller", None)
        active = getattr(editor, "active", False) if editor is not None else False
        if isinstance(active, bool) and active:
            blocker = getattr(editor, "confirm_unsaved_changes", None)
            if callable(blocker):
                blocked = blocker("Load Game", lambda: self._load_game_impl(slot_name))
                if isinstance(blocked, bool) and blocked:
                    return True
        return self._load_game_impl(slot_name)

    def _load_game_impl(self, slot_name: str) -> bool:
        if slot_name in OLDER_SAVES:
            return self._load_older(slot_name)
        path = self._load_path(slot_name)
        legacy = self._is_legacy(path)  # (an older export's save: nothing is ever written next to it)
        if not path.exists():
            diag_warn(
                LOAD_NOT_FOUND,
                f"Save slot '{slot_name}' was not found.",
                _DIAG_SOURCE,
                location=path.as_posix(),
                context=_diag_context(
                    operation="load",
                    save_path=path,
                    slot_name=slot_name,
                    pointer="$",
                ),
                hint="Start a new game and save once before using Continue/Load.",
            )
            sys.stderr.write(f"[Mesh][Save] Save file '{path}' not found\n")
            self._fallback_to_start_scene(slot_name=slot_name, failed_path=path, reason_code=LOAD_NOT_FOUND)
            return False

        try:
            ok, payload_or_error = save_io.load_slot_payload(path, policy=SLOT_POLICY, sidecars=not legacy)
            if not ok:
                msg = str(payload_or_error or "")
                code = self._derive_load_failure_code(msg)
                hint = self._derive_load_failure_hint(code)
                if code == LOAD_NOT_FOUND:
                    diag_warn(
                        code,
                        f"Load failed for slot '{slot_name}'.",
                        _DIAG_SOURCE,
                        location=path.as_posix(),
                        context=_diag_context(
                            operation="load",
                            save_path=path,
                            slot_name=slot_name,
                            pointer="$",
                            extra={"error": msg},
                        ),
                        hint=hint,
                    )
                else:
                    diag_error(
                        code,
                        f"Load failed for slot '{slot_name}'.",
                        _DIAG_SOURCE,
                        location=path.as_posix(),
                        context=_diag_context(
                            operation="load",
                            save_path=path,
                            slot_name=slot_name,
                            pointer="$",
                            extra={"error": msg},
                        ),
                        hint=hint,
                    )
                if msg:
                    sys.stderr.write(msg + "\n")
                self._fallback_to_start_scene(slot_name=slot_name, failed_path=path, reason_code=code)
                return False
            data = cast(dict[str, Any], payload_or_error)
            missing_room = self._missing_room(data)
            if missing_room is not None:  # (#390: a newer save has no copy of its room; refused before anything changes)
                diag_error(
                    LOAD_ROOM_MISSING,
                    f"Save slot '{slot_name}' was made in the room '{missing_room}', which this game no longer has.",
                    _DIAG_SOURCE,
                    location=path.as_posix(),
                    context=_diag_context(operation="load", save_path=path, slot_name=slot_name,
                                          pointer="$.meta.scene_path", extra={"room": missing_room}),
                    hint="Restore the room (or its old name) and load again; the save file is kept unchanged.",
                )
                sys.stderr.write(f"[Mesh][Save] Save '{path}' needs the room '{missing_room}', which is missing\n")
                self._fallback_to_start_scene(slot_name=slot_name, failed_path=path, reason_code=LOAD_ROOM_MISSING)
                return False

            # 1. Reset global state
            # We need to ensure the state is clean before loading the scene,
            # otherwise the scene load might merge with existing state.
            # However, SceneController.load_scene merges state.
            # So we should extract the state from the save and force-set it.
            apply_diags = SaveDiagnosticsAggregator()
            applied = save_payloads.apply_loaded_payload(
                self.window,
                data,
                mode="slot",
                policy=SLOT_POLICY,
                diagnostics=apply_diags,
                source=path.as_posix(),
            )
            save_io.record_load_attempt(
                kind="slot_apply",
                path=path,
                ok=bool(applied),
                aggregator=apply_diags,
            )
            if not applied:
                if SLOT_POLICY.write_sidecars_on_failure and not legacy:
                    save_io.write_diagnostics_sidecars(path, apply_diags)
                primary = apply_diags.primary()
                pointer = "$"
                inner_code = ""
                if primary is not None:
                    context = primary.context if isinstance(primary.context, dict) else {}
                    pointer = str(context.get("pointer", "$") or "$")
                    inner_code = str(primary.code or "")
                diag_error(
                    LOAD_APPLY_FAILED,
                    f"Failed to apply loaded save slot '{slot_name}'.",
                    _DIAG_SOURCE,
                    location=path.as_posix(),
                    context=_diag_context(
                        operation="load",
                        save_path=path,
                        slot_name=slot_name,
                        pointer=pointer,
                        extra={"apply_code": inner_code},
                    ),
                    hint="Start a new game, then create a fresh save in this slot.",
                )
                sys.stderr.write(save_io.format_load_error("[Mesh][Save]", apply_diags) + "\n")
                self._fallback_to_start_scene(slot_name=slot_name, failed_path=path, reason_code=LOAD_APPLY_FAILED)
                return False

            # The saved objects' states (health, timers...) belong to the saved room, which only loads on
            # the next frame: applied above, they reached the room being left. Apply them again once it exists.
            normalized, _ = save_payloads.normalize_save_payload(data, source=path.as_posix())
            saved_entities = normalized.get("saved_entities")
            scene_controller = getattr(self.window, "scene_controller", None)
            if isinstance(saved_entities, dict) and isinstance(saved_entities.get("entities"), list) and scene_controller is not None:
                context = saved_entities_context(normalized)
                scene_controller._pending_saved_entities = PendingSavedEntities(
                    records=saved_entities["entities"],
                    scene_path=context["scene_path"],
                    snapshot=context["snapshot"],
                    carried=context["carried"],
                    first_seen=context["first_seen"],
                    source=path.as_posix(),
                    on_done=lambda result, diags: self._entities_restored(path, apply_diags, result, diags),
                )

            # 2. Determine which scene to load
            # If the save file IS a valid scene (which build_scene_snapshot produces),
            # we can load it directly as a scene.
            # However, SceneController.load_scene expects a path to a file on disk.
            # We can pass the path to the save file itself!

            # But wait, load_scene reads the file again.
            # That's fine.

            # Every load the player asks for is confirmed (a repeated load used to say nothing).
            self._last_loaded_signature = (str(path), path.stat().st_mtime_ns)
            if hasattr(self.window, "player_hud"):
                self.window.player_hud.clear_toasts()
                self.window.player_hud.enqueue_toast("Game loaded")

            sys.stderr.write(f"[Mesh][Save] Loading save from '{path}'\n")
            self.window.request_scene_change(str(path))

            return True
        except Exception as exc:
            diag_add_exception(
                LOAD_APPLY_FAILED,
                exc,
                _DIAG_SOURCE,
                location=path.as_posix(),
                context=_diag_context(
                    operation="load",
                    save_path=path,
                    slot_name=slot_name,
                    pointer="$",
                ),
                severity="error",
                hint="Start a new game and create a fresh save slot.",
            )
            sys.stderr.write(f"[Mesh][Save] ERROR: Failed to load game: {exc}\n")
            self._fallback_to_start_scene(slot_name=slot_name, failed_path=path, reason_code=LOAD_APPLY_FAILED)
            return False

    def _derive_load_failure_code(self, message: str) -> str:
        message_lower = str(message or "").lower()
        if "not found" in message_lower:
            return LOAD_NOT_FOUND

        snapshot = save_io.get_save_runtime_diagnostics_snapshot()
        attempt = snapshot.get("last_load_attempt", {})
        rows: list[dict[str, Any]] = []
        if isinstance(attempt, dict):
            diagnostics = attempt.get("diagnostics", {})
            if isinstance(diagnostics, dict):
                raw_rows = diagnostics.get("diagnostics", [])
                if isinstance(raw_rows, list):
                    rows = [row for row in raw_rows if isinstance(row, dict)]

        raw_codes = [str(row.get("code", "") or "").strip().lower() for row in rows]
        if any(code == "save.load.schema_validation_error" for code in raw_codes):
            return LOAD_SCHEMA_INVALID
        if any(code == "save.load.schema_migration_error" for code in raw_codes):
            return LOAD_SCHEMA_INVALID
        if any(code == "save.load.read_error" for code in raw_codes):
            return LOAD_PARSE_FAILED
        if any(code == "save.load.invalid_root" for code in raw_codes):
            return LOAD_PARSE_FAILED
        if any(code == "save.load.format_migration_error" for code in raw_codes):
            return LOAD_SCHEMA_INVALID
        return LOAD_PARSE_FAILED

    @staticmethod
    def _derive_load_failure_hint(code: str) -> str:
        if code == LOAD_NOT_FOUND:
            return "Start a new game and save once before using Continue/Load."
        if code == LOAD_SCHEMA_INVALID:
            return "This save is incompatible with the current version. Create a new save."
        return "The save data appears corrupted. Restore from a backup or create a new save."

    def _missing_room(self, data: dict[str, Any]) -> str | None:
        """The room a newer save needs and this game can't read (None if it has it, or the save has its own copy)."""
        from .scene_runtime.saved_world import needs_its_room

        if not needs_its_room(data):
            return None
        meta = data.get("meta")
        room = str(meta.get("scene_path") or "") if isinstance(meta, dict) else ""
        loader = getattr(self.window, "scene_loader", None)
        if not room or loader is None or not hasattr(loader, "saved_room"):
            return room or "(unnamed)"
        return None if loader.saved_room(room) is not None else room

    def _fallback_to_start_scene(self, *, slot_name: str, failed_path: Path, reason_code: str) -> None:
        # Only a "Continue" with no game running should fall back to the start scene.
        # Mid-game, a failed load must not throw the player back to the beginning.
        scene = getattr(self.window, "scene_controller", None)
        if getattr(scene, "current_scene_path", None):
            hud = getattr(self.window, "player_hud", None)
            if hud is not None and hasattr(hud, "enqueue_toast"):
                hud.enqueue_toast("No saved game yet: save first (Esc, then Save Game; or F5)" if reason_code == LOAD_NOT_FOUND
                                  else "Couldn't load that save: its room is missing from the game"
                                  if reason_code == LOAD_ROOM_MISSING
                                  else "Couldn't load that save: it may be damaged or from another version")
            return
        from .game_runtime.scene_flow import window_start_scene  # noqa: PLC0415

        target_scene = window_start_scene(self.window)
        requester = getattr(self.window, "request_scene_change", None)
        if not target_scene or not callable(requester):
            return
        try:
            requester(target_scene)
            diag_info(
                LOAD_FALLBACK_TO_START_SCENE,
                f"Load failed for slot '{slot_name}'. Falling back to start scene.",
                _DIAG_SOURCE,
                location=target_scene,
                context=_diag_context(
                    operation="load",
                    save_path=failed_path,
                    slot_name=slot_name,
                    pointer="$",
                    extra={
                        "reason_code": str(reason_code or ""),
                        "target_scene": target_scene,
                    },
                ),
                hint="Try a different slot or delete the corrupt save.",
            )
        except Exception as exc:  # noqa: BLE001  # REASON: fallback-to-start-scene diagnostics should still return a controlled load failure when recovery reporting fails
            diag_add_exception(
                LOAD_FALLBACK_TO_START_SCENE,
                exc,
                _DIAG_SOURCE,
                location=target_scene,
                context=_diag_context(
                    operation="load",
                    save_path=failed_path,
                    slot_name=slot_name,
                    pointer="$",
                    extra={"target_scene": target_scene},
                ),
                severity="warning",
                hint="Try starting a new game manually from the main menu.",
            )

    def list_saves(self) -> list[str]:
        """Return a list of available save slots (an older export's ones in its installation included)."""
        folders = [d for d in (self.save_dir, self.legacy_dir) if d is not None and d.is_dir()]
        # get_save_path keeps only alphanumerics, "_" and "-": a slot's stem never holds a ".", so
        # "<slot>.json.diagnostics.json" sidecars are not slots (backups/temp files don't end in .json). Nor are the
        # older saves (OLDER_SAVES: their own rows, from older_saves), unless the file under that name is a slot.
        return sorted({f.stem for d in folders for f in d.glob("*.json")
                       if "." not in f.stem and (f.stem.lower() not in _OLDER_STEMS or _slot_file(f))})

    def older_saves(self) -> dict[str, Path]:
        """The older saves there are (``OLDER_SAVES``' names), each where its own loader reads it. A slot under that
        name is a slot (``list_saves``), not an older save."""
        from .savegame import quick_snapshot_path, resolve_savegame_path  # noqa: PLC0415

        found = {"older:save_1": resolve_savegame_path(reading=True),
                 "older:quick": quick_snapshot_path(self, reading=True)}
        return {name: path for name, path in found.items() if path.is_file() and not _slot_file(path)}

    def continue_save(self) -> str | None:
        """What Continue loads (D2): the newest slot that loads, newest by the time saved inside it, then by the file's
        time. A slot that doesn't (unreadable, from a newer version, its room gone) is passed over, never removed. With
        no such slot, the newest older save that reads (``OLDER_SAVES``)."""
        best: tuple[tuple[str, int], str] | None = None
        for slot in self.list_saves():
            path = self._load_path(slot)
            ok, data, _diags = save_io.load_and_validate_payload(
                path, source=str(path), strict_schema=SLOT_POLICY.strict_schema,
                aggregator=SaveDiagnosticsAggregator(), policy=SLOT_POLICY)
            if not ok or not isinstance(data, dict) or self._missing_room(data) is not None:
                continue
            meta = data.get("meta")
            key = (str(meta.get("timestamp") or "") if isinstance(meta, dict) else "", path.stat().st_mtime_ns)
            if best is None or key > best[0]:
                best = (key, slot)
        if best is not None:
            return best[1]
        older = [(path.stat().st_mtime_ns, name) for name, path in self.older_saves().items() if _older_reads(name, path)]
        return max(older)[1] if older else None

    def _load_older(self, name: str) -> bool:
        """An older save, by its own loader (``OLDER_SAVES``): read, never written."""
        from . import savegame  # noqa: PLC0415

        path = self.older_saves().get(name)
        if path is None:
            sys.stderr.write(f"[Mesh][Save] Load refused: the {OLDER_SAVES[name].lower()} is no longer there\n")
            loaded = False
        elif name == "older:quick":
            loaded = savegame.load_quick_snapshot(self.window, path)
        else:
            save = savegame.load_savegame(path)
            loaded = save is not None and savegame.apply_savegame(self.window, save.to_payload())
        self._toast("Game loaded" if loaded else f"Couldn't load the {OLDER_SAVES[name].lower()}: see the log")
        return loaded

    def _get_timestamp(self) -> str:
        import datetime
        return datetime.datetime.now().isoformat()
