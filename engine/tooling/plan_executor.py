import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypedDict

from engine import json_io
from engine.path_norm import normalize_scene_path
from engine.paths import resolve_path
from engine.tooling import plan_history, polish, scaffold
from engine.tooling.plan_types import Action, Plan
from engine.tooling.room_references import RENAME, ROOTS, Rooms, changed_names, changed_paths
from engine.tooling.validate_all import UnifiedValidator

BACKUP_DIR = Path(".mesh/plan_backups")
# 2 (#462 P1): the manifest records what the plan left at each file (``after``); an undo restores nothing unless every
# file is still exactly that. A manifest without a version predates the record and is never restored.
MANIFEST_VERSION = 2
MADE_FOLDERS = "made_folders.json"  # (a file in a backup: the folders the plan made, which an undo removes if empty)
UNDO_STARTED = "undo_started"  # (a file in a backup whose undo began and isn't finished: the next one carries on)
# Each action that reads a file, and the argument that names it (it writes the same file back; ``validate`` only reads).
READS = {**dict.fromkeys(["add_npc", "add_npc_dialogue", "add_transition", "add_puzzle_switch_door", "validate"], "scene_path"),
         **dict.fromkeys(["create_quest", "polish_scene"], "path"),
         **dict.fromkeys(["wire_world", "auto_wire_transitions"], "world_path")}
SANDBOX_PROFILE = "sandbox_test"  # (``execute``'s profile in ``PlanTester``'s throwaway copy of the project)

class PlanExecutionSummary(TypedDict):
    files_created: list[str]
    files_modified: list[str]
    actions_executed: int

class BackupManager:
    def __init__(self):
        self.backup_root = BACKUP_DIR
        self.current_backup_path: Optional[Path] = None
        self.manifest: Dict[str, List[str]] = {"modified": [], "created": []}
        self._folders: list[str] = []  # (those the plan makes for its new files: MADE_FOLDERS)
        self._names: set[str] = set()  # (every name the plan's files have, or get when they are written: backup_file)

    def start_backup(self, plan_id: str):
        ts = int(time.time())
        name = f"{ts}_{plan_id}"
        self.current_backup_path = self.backup_root / name
        self.current_backup_path.mkdir(parents=True, exist_ok=True)
        self.manifest = {"modified": [], "created": []}
        self._names = set()
        self._folders = []

    @staticmethod
    def _from_here(real: Path) -> str:
        """``real`` (resolved) relative to the current folder if it is in it, else as it is. By its exact letters: in a
        case-sensitive folder ``Game`` isn't ``game``, though ``Path`` says so on Windows."""
        return str(real).removeprefix(os.path.join(Path.cwd().resolve(), ""))

    @classmethod
    def _one_name(cls, path: Path) -> str:
        """The one name of a file, whatever its spelling (absolute, ``..``, slashes, letter case on Windows, through a
        linked folder): the file system's own, so two names are one file only if they are the same string. (``Path``
        can't tell: on Windows it calls ``k`` and the Kelvin sign equal, and NTFS doesn't. Nor can ``samefile``: two
        hard-linked names are two files once a plan writes one.) A file that isn't there keeps the name it was given. A
        link that is itself the file isn't followed: a plan's write replaces the link, not what it points to."""
        if os.name == "nt":
            path = Path(os.path.abspath(path))  # (Windows drops the dots and spaces a name ends in)
        return cls._from_here(path.parent.resolve() / path.name if path.is_symlink() else path.resolve())

    @staticmethod
    def _copy_of(backup: Path, entry: str) -> Path:
        """Where ``backup`` keeps its copy of the file recorded as ``entry`` (its folders kept)."""
        path = Path(entry)
        return backup / "files" / (path.relative_to(path.anchor) if path.is_absolute() else path)

    def backup_file(self, path: Path):
        if not self.current_backup_path:
            return

        name = self._one_name(path)
        known = name in self._names
        # (its write names the file as this action spells it: on Windows CAVE.json over cave.json renames it)
        self._names |= {name, self._from_here(path.parent.resolve() / path.name)}
        if known:
            return  # (touched earlier in this plan: its state before the plan is already recorded, never a later one)
        if not path.exists():
            for entry in self.manifest["modified"]:  # (gone meanwhile, so the file system can't say if they are one file)
                if Path(entry) == Path(name) and not os.path.lexists(entry):
                    raise FileNotFoundError(f"'{entry}', which this plan changed, is gone, and '{name}' may be the same "
                                            "file: it isn't written, since an undo couldn't tell them apart")
            self.manifest["created"].append(name)
            self._folders += [str(folder) for folder in Path(name).parents if not folder.exists() and str(folder) not in self._folders]
            return
        dest = self._copy_of(self.current_backup_path, name)
        if os.path.lexists(dest):  # (another file's copy: a.json and A.json, two files in a case-sensitive folder)
            # The same file, and its copy goes beside ``files``. (The folder's name as it was opened: through a link,
            # ``..`` goes to the link's folder.)
            name = str(Path("..", Path.cwd().name, name))
            dest = self._copy_of(self.current_backup_path, name)
            if os.path.lexists(dest):
                raise FileExistsError(f"'{name}' isn't written: the backup already has another file's copy in its place")
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(path, dest)
        except PermissionError:
            # Fallback to copy if metadata copy fails (common on Windows)
            shutil.copy(path, dest)
        self.manifest["modified"].append(name)

    def finish_backup(self, completed: bool = True):
        """Write the manifest, with what the plan left at every file it created or modified (``after``: each one's
        ``fingerprint`` now, while its writer still holds the project). ``completed``: False for a plan that stopped
        with an error (what it left before it stopped is recorded the same way)."""
        if self.current_backup_path:
            manifest_path = self.current_backup_path / "manifest.json"
            if self._folders:
                json_io.write_json_atomic(self.current_backup_path / MADE_FOLDERS, self._folders)
            entries = [*self.manifest["created"], *self.manifest["modified"]]
            json_io.write_json_atomic(manifest_path, {
                "version": MANIFEST_VERSION, "completed": completed, **self.manifest,
                "after": {entry: self.fingerprint(Path(entry)) for entry in entries}})

    def changed_files(self) -> list[str]:
        """The files of the plan being backed up that aren't as they were before it, now (every file it touched, if one
        can't be read: a plan that stopped reports its own error, never this)."""
        if self.current_backup_path is None:
            return []
        try:
            return self._not_as_before(self.current_backup_path, self.manifest)
        except OSError:
            return [*self.manifest["created"], *self.manifest["modified"]]

    @classmethod
    def _not_as_before(cls, backup: Path, manifest: dict[str, Any]) -> list[str]:
        """Every file that isn't as it was before the plan: one it created that is there, or one it modified whose
        bytes aren't its copy's."""
        return [*(entry for entry in manifest["created"] if os.path.lexists(entry)),
                *(entry for entry in manifest["modified"]
                  if cls.fingerprint(Path(entry)) != cls.fingerprint(cls._copy_of(backup, entry)))]

    @classmethod
    def _first_states(cls, manifest: dict[str, Any], backup: Path) -> tuple[dict[str, list[str]], int, list[str]]:
        """``(the manifest's files, each once; how many it had again; why any can't be restored)``. Before a file had one
        name (``_one_name``), a plan could record it twice under two spellings, in the order it did: the first is its
        state from before the plan, a later one a copy taken partway through. A file it created is one from then on,
        whatever was recorded after. Two entries that share one place in the backup (two spellings, or two files whose
        names differ only in letter case) have one copy, the later one: the first's state is lost."""
        created = {cls._one_name(Path(entry)): entry for entry in manifest.get("created", [])}
        modified: dict[str, str] = {}
        copies: dict[str, str] = {}
        again, problems = 0, []
        for entry in manifest.get("modified", []):
            name, copy = cls._one_name(Path(entry)), str(cls._copy_of(backup, entry).resolve())
            again += name in created or name in modified
            if name in created:
                continue
            if copy in copies:
                problems.append(f"it has one copy for both {copies[copy]} and {entry}, taken partway through the plan: what "
                                f"{copies[copy]} was before the plan is lost (an older Mesh wrote the later copy over the "
                                "first)")
            copies.setdefault(copy, entry)
            modified.setdefault(name, entry)
        return {"created": list(created.values()), "modified": list(modified.values())}, again, problems

    @staticmethod
    def _cant_restore(path: Path) -> str | None:
        """Why ``path`` couldn't be deleted or replaced now (read-only, or open in another program), or None. Changes
        nothing."""
        try:
            if path.exists():
                with path.open("r+b"):
                    pass
                if os.name == "nt":  # (a file another program holds open can be written, but not deleted or replaced)
                    os.rename(path.resolve(), path.resolve())
            folder = next(parent for parent in Path(os.path.abspath(path)).parents if parent.is_dir())
            return None if os.access(folder, os.W_OK) else f"nothing can be written in {folder}"
        except OSError as exc:
            return f"it is read-only or open in another program: {exc.strerror}"

    @staticmethod
    def _put_back(src: Path, dst: Path) -> None:
        """Replace ``dst`` with the backup's copy at once, never half written; it gets its own letter case back too."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f".{dst.name}.undo.tmp")  # (one name: a rerun replaces what a killed undo left)
        try:
            try:
                shutil.copy2(src, tmp)
            except PermissionError:
                shutil.copy(src, tmp)
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def fingerprint(path: Path) -> dict[str, Any]:
        """What is at ``path`` now: ``{"exists": False}``, or ``{"exists": True, "sha256": <its bytes' SHA-256>}``
        (None for something there that isn't a file: no undo restores over it)."""
        if not os.path.lexists(path):
            return {"exists": False}
        return {"exists": True, "sha256": hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None}

    @staticmethod
    def _unverified(manifest: dict[str, Any]) -> list[str]:
        """Why a manifest (one with a ``version``) can't say what the plan left behind: an unknown version, or no
        valid ``after`` record for one of its files. Empty if every file has one."""
        if manifest.get("version") != MANIFEST_VERSION:
            return [f"its manifest is version {manifest.get('version')!r}, which this Mesh can't check"]
        after = manifest.get("after")
        if not isinstance(after, dict) or not isinstance(manifest.get("completed"), bool):
            return ["its manifest has no complete record of what the plan left behind"]
        problems = []
        for kind in ("created", "modified"):
            entries = manifest.get(kind)
            for entry in entries if isinstance(entries, list) else []:
                record = after.get(entry) if isinstance(entry, str) else None
                if (isinstance(record, dict) and record.keys() == {"exists"} and record["exists"] is False) or (
                        isinstance(record, dict) and record.keys() == {"exists", "sha256"} and record["exists"] is True
                        and (record["sha256"] is None or (isinstance(record["sha256"], str)
                                                          and re.fullmatch(r"[0-9a-f]{64}", record["sha256"])))):
                    continue
                if isinstance(entry, str):  # (an entry that isn't a path: ``_unsafe_entries`` says so)
                    problems.append(f"its manifest has no valid record of what the plan left at {entry}")
        return problems

    @classmethod
    def _changed_since(cls, manifest: dict[str, Any], entries: list[str]) -> list[str]:
        """Every one of ``entries`` whose state isn't the one the plan left (``after``), and how."""
        changed = []
        for entry in dict.fromkeys(entries):
            left, now = manifest["after"][entry], cls.fingerprint(Path(entry))
            if now != left:
                how = ("it is gone" if not now["exists"] else "something is there now; the plan left nothing"
                       if not left["exists"] else "its contents changed")
                changed.append(f"{entry} ({how})")
        return changed

    @classmethod
    def _unsafe_entries(cls, manifest: Any, backup: Path, owner: Any = None) -> list[str]:
        """Why the backup can't be restored, checked for every entry before anything is deleted or restored (#462 R4):

        - each destination must be covered by ``owner`` (the ``Ownership`` held: ``owns``, inside its project and in no
          project nested in it, links and ``..`` resolved), when one is held;
        - a created file's path, if anything is there, must be a file (the restore deletes it), never a folder;
        - a modified file's path, if anything is there, must be a file (the restore replaces it), and every folder
          above it that exists must be a folder;
        - each modified file's copy must be a file inside the backup.

        A destination that doesn't exist is fine (a created file already gone; a modified one is put back). Empty if all
        are restorable."""
        if not isinstance(manifest, dict):
            return ["the manifest isn't an object"]
        problems: list[str] = []
        for kind in ("created", "modified"):
            entries = manifest.get(kind, [])
            if not isinstance(entries, list):
                problems.append(f"its '{kind}' list isn't a list")
                continue
            for entry in entries:
                if not isinstance(entry, str) or not entry.strip():
                    problems.append(f"a '{kind}' entry isn't a path: {entry!r}")
                    continue
                dst = Path(entry)
                if owner is not None and not owner.owns(dst):
                    problems.append(f"{entry} isn't a file of this project ({owner.root}): outside it, or in another project")
                    continue
                if dst.is_dir() or (os.path.lexists(dst) and not dst.is_file()):
                    problems.append(f"{entry} is a folder (or not a file) now, not the file the plan {kind}")
                    continue
                if kind == "modified":
                    blocked = next((str(folder) for folder in Path(os.path.abspath(dst)).parents
                                    if os.path.lexists(folder) and not folder.is_dir()), None)
                    src = cls._copy_of(backup, entry)
                    if blocked is not None:
                        problems.append(f"{entry} can't be put back: {blocked} is a file, not a folder")
                    elif not src.resolve().is_relative_to(backup.resolve()) or not src.is_file():
                        problems.append(f"the backup has no copy of {entry} (or its copy isn't a file)")
        return problems

    @classmethod
    def _remove_folders(cls, backup: Path, owner: Any) -> None:
        """Remove the folders the plan made (``MADE_FOLDERS``) that are empty now, and no other: not one that holds
        anything, was there before, is a link now, or isn't this project's. A backup without the record: none."""
        try:
            folders = json_io.read_json(backup / MADE_FOLDERS)
        except (OSError, ValueError):
            return
        named = [Path(entry) for entry in folders if isinstance(entry, str)] if isinstance(folders, list) else []
        for folder in sorted(named, key=lambda path: len(path.parts), reverse=True):  # (the innermost first)
            if (folder.is_dir() and not folder.is_symlink() and cls._one_name(folder) == str(folder)
                    and (owner is None or owner.owns(folder))):
                with contextlib.suppress(OSError):  # (rmdir removes only an empty folder)
                    folder.rmdir()

    def restore_last_backup(self, owner: Any = None) -> bool:
        """Restore the newest backup. ``owner``: the ``Ownership`` its caller holds (#462 R4). Every entry is checked
        first: the manifest must record what the plan left at each file (``_unverified``; one without that record, from
        before #462 P1, is never restored), each must be restorable (``_unsafe_entries``), and each must still be
        exactly what the plan left (``_changed_since``: work done since is never erased). A file recorded twice is
        restored to its first state (``_first_states``). Any problem refuses the whole undo, nothing changed. Before each
        deletion or restoration the destination is checked against ``owner`` again: if the project changed meanwhile,
        the undo stops there (nothing further is written). An undo that stopped partway (``UNDO_STARTED``) carries on: a
        file it already put back is accepted as it is. True only once every file is checked to be as it was before the
        plan (``_not_as_before``)."""
        if not self.backup_root.exists():
            print("[Mesh][Undo] No backups found.")
            return False

        backups = sorted([d for d in self.backup_root.iterdir() if d.is_dir()], key=lambda x: x.name, reverse=True)
        if not backups:
            print("[Mesh][Undo] No backups found.")
            return False

        target = backups[0]
        print(f"[Mesh][Undo] Restoring backup: {target.name}")

        manifest_path = target / "manifest.json"
        if not manifest_path.exists():
            print("[Mesh][Undo] Corrupt backup (missing manifest).")
            return False

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"[Mesh][Undo] Not restored: nothing was changed, because its manifest can't be read ({exc}).")
            return False
        copies = target / "files"
        waiting: list[str] = []  # (what an undo that has begun writing still has to put back)
        if isinstance(manifest, dict) and "version" not in manifest:  # (#462 P1: from before the record existed)
            print("[Mesh][Undo] Not restored: nothing was changed, because this backup was made before Mesh recorded "
                  "what a plan leaves behind, so it can't tell whether those files were changed since: restoring it "
                  f"could erase later work. To undo it by hand, the files as they were before the plan are in {copies}"
                  f" (it changed: {', '.join(map(str, manifest.get('modified') or [])) or 'none'}; it created: "
                  f"{', '.join(map(str, manifest.get('created') or [])) or 'none'}).")
            return False

        try:
            # Every check before anything is deleted or restored; any problem refuses the whole undo (#462 R4, P1):
            # the manifest says what the plan left at every file, every destination is restorable, and every file is
            # still exactly what the plan left (so nothing done since is erased).
            problems = (["the manifest isn't an object"] if not isinstance(manifest, dict) else
                        self._unverified(manifest) or self._unsafe_entries(manifest, target, owner))
            files, again, lost = ({}, 0, []) if problems else self._first_states(manifest, target)
            problems += lost
            if problems:
                print("[Mesh][Undo] Not restored: nothing was changed, because " + "; ".join(problems) + "."
                      + (f" The copies it does have are in {copies}, to take back by hand." if lost else ""))
                return False
            started = target / UNDO_STARTED
            resumed = started.exists()
            changed = self._changed_since(manifest, self._not_as_before(target, files) if resumed else
                                          [*manifest.get("created", []), *manifest.get("modified", [])])
            if changed:
                print("[Mesh][Undo] Not restored: nothing was changed, because files changed after the plan finished, "
                      f"and undoing it would erase that: {'; '.join(changed)}. (Something edited, replaced or removed "
                      "them since, or this plan was undone already.) The files as they were before the plan are in "
                      f"{copies}, to take back by hand if you want any of them.")
                return False
            stuck = [f"{entry} ({why})" for entry in [*files["created"], *files["modified"]]
                     if (why := self._cant_restore(Path(entry)))]
            if stuck:
                print(f"[Mesh][Undo] Not restored: nothing was changed, because these can't be put back now: "
                      f"{'; '.join(stuck)}. Make them writable, or close what has them open, and run "
                      "mesh undo-last-plan again.")
                return False
            if resumed:
                print("[Mesh][Undo] An earlier undo of this plan stopped partway: carrying on.")
            if not manifest["completed"]:
                print("[Mesh][Undo] That plan stopped with an error: undoing what it changed before it stopped.")
            if again:
                print(f"[Mesh][Undo] This backup recorded {again} file(s) twice: each goes back to the "
                      "state recorded first, from before the plan.")

            def still_ours(path: Path) -> bool:
                if owner is None or owner.owns(path):
                    return True
                print(f"[Mesh][Undo] Stopped: {path} isn't this project's any more (it changed during the undo); "
                      "nothing further was written.")
                return False

            waiting = [*files["created"], *files["modified"]]
            if waiting and not still_ours(Path(waiting[0])):  # (before the mark: that is a write in the project too)
                return False
            started.touch()
            # 1. Delete created files
            for created in files["created"]:
                p = Path(created)
                if not still_ours(p):
                    return False
                if p.exists():
                    print(f"  - Deleting {p}")
                    p.unlink()
                waiting.remove(created)

            # 2. Restore modified files
            for modified in files["modified"]:
                dst = Path(modified)
                src = self._copy_of(target, modified)

                if not still_ours(dst):
                    return False
                print(f"  - Restoring {dst}")
                self._put_back(src, dst)
                waiting.remove(modified)

            wrong = self._not_as_before(target, files)
            if wrong:
                print(f"[Mesh][Undo] Not fully restored: these files aren't as they were before the plan: "
                      f"{', '.join(wrong)}. Their copies from before it are in {copies}, to take back by hand.")
                return False
            self._remove_folders(target, owner)
            started.unlink()
            print("[Mesh][Undo] Restore complete.")
            # Optionally delete the backup folder or mark as restored?
            # For now, keep it.
            return True

        except Exception as e:
            print(f"[Mesh][Undo] Error restoring backup: {e}")
            if waiting:
                print(f"[Mesh][Undo] The undo stopped partway: still as the plan left them: {', '.join(waiting)}. The others "
                      "are put back. Once the error is dealt with, run mesh undo-last-plan again: it carries on from here.")
            return False

class PlanExecutor:
    def __init__(self, dry_run: bool = False, safe_paths_only: bool = False, writer: Optional[Callable[[Path, str], None]] = None,
                 owner: Any = None):
        """``owner``: the ``project_ownership.Ownership`` its caller holds (#462 R4): a file it doesn't cover
        (``owns``: outside its project, in a project nested in it, or once that project changed) is refused before
        it is written."""
        self.dry_run = dry_run
        self.owner = owner
        self.safe_paths_only = safe_paths_only
        self._writer = writer
        # Back-compat: some callers access `executor.writer` directly.
        self.writer = writer
        self._captured_write_paths: set[str] = set()
        self.captured_writes: list[str] = []
        self.backup_mgr = BackupManager()
        self.summary: PlanExecutionSummary = {"files_created": [], "files_modified": [], "actions_executed": 0}
        self.current_plan: Optional[Plan] = None
        self._listed: Optional[set[str]] = None  # (AI-safe: the files meta.touches lists, by BackupManager._one_name)
        self._ahead: Optional[dict[str, str]] = None  # (a look-ahead's writes, by the same name: _look_ahead)

    def _normalize_captured_path(self, path: Path) -> str:
        text = str(path)
        if os.path.isabs(text):
            try:
                text = os.path.relpath(text, start=str(Path.cwd()))
            except ValueError:
                text = path.as_posix().replace(":", "").lstrip("/")
        text = text.replace("\\", "/")
        if text.startswith("./"):
            text = text[2:]
        return text

    def _write_file(self, path: Path, content: str):
        if self._writer is not None:
            self._captured_write_paths.add(self._normalize_captured_path(path))
            self._writer(path, content)
            return

        name = BackupManager._one_name(path)
        if self._listed is not None:
            if name not in self._listed:  # (_look_ahead refuses it before anything is written; this is the backstop)
                raise PermissionError(f"'{name}' isn't written: this AI-safe plan's meta.touches doesn't list it")
            self._listed.add(BackupManager._from_here(path.parent.resolve() / path.name))  # (its letter case after this)
        real = Path(name).name
        if real.lower() != path.name.lower():  # (a short 8.3 name: writing it would make a second file of that name)
            path = path.with_name(real)
        json_io.write_text_atomic(path, content, encoding="utf-8")

    def _coming(self, path: Path) -> Optional[str]:
        """What a look-ahead has written at ``path`` so far, or None (always None in a real run)."""
        if self._ahead is None:
            return None
        name = BackupManager._one_name(path)
        if name not in self._ahead and not os.path.lexists(path):
            for other in self._ahead:  # (neither is there yet, so the file system can't say if they are one file)
                if Path(other) == Path(name):
                    raise ValueError(f"the plan names '{other}' and '{name}': use one spelling, since they may be one file")
        return self._ahead.get(name)

    def _read(self, path: Path, list_key: str | None = None) -> dict[str, Any]:
        coming = self._coming(path)
        return json_io.read_object(path, list_key) if coming is None else json.loads(coming)

    def _there(self, path: Path) -> bool:
        return self._coming(path) is not None or path.exists()

    def _look_ahead(self, plan: Plan) -> None:
        """Refuse an AI-safe plan, before anything is written, that would write a file its ``meta.touches`` doesn't list,
        replace a room, or change which file a room reference means (``room_references``, after each action). The plan's
        own actions run on the real project, at the real paths, with their writes kept in memory (``_ahead``), where the
        actions after them read them: so this is what the real run writes, auto-wire's rooms too. No action deletes a
        file."""
        ahead: dict[str, str] = {}
        run = PlanExecutor(safe_paths_only=self.safe_paths_only, owner=self.owner,
                           writer=lambda path, content: ahead.__setitem__(BackupManager._one_name(path), content))
        run.current_plan, run._listed, run._ahead = plan, self._listed, ahead
        with contextlib.redirect_stdout(io.StringIO()):
            for action in plan.actions:
                before = PlanExecutor()
                before._ahead = dict(ahead)
                world = Path(action.args["world_path"]) if action.type == "wire_world" else None
                if world is not None and not run._there(world):  # (the action would say so and carry on, wiring nothing)
                    raise ValueError(f"AI-safe apply refused, nothing was changed: the world '{world.as_posix()}' isn't there")
                run._run_action(action)
                # (what the action names a room in is read as the action reads it, never looked up another way)
                was, now = (Rooms(state._coming, BackupManager._one_name, None if world is None else state._read(world))
                            for state in (before, run))
                made = [name for name in ahead.keys() - before._ahead.keys() if not os.path.lexists(name)]
                if action.type == "init_pack":  # (a manifest is read in its pack's folder, never found through the roots)
                    made = []
                why = changed_names(was, now) if world is not None else changed_paths(
                    was, now, made, ROOTS if action.type == "create_quest" else RENAME) if made else None
                if why:
                    raise ValueError(f"AI-safe apply refused, nothing was changed: {why}")
        unlisted = sorted(ahead.keys() - (self._listed or set()))
        if unlisted:
            raise ValueError("AI-safe apply refused, nothing was changed: the plan would also write files its "
                             f"meta.touches doesn't list: {', '.join(unlisted)}. List them if they are meant to change.")

    def _dump_json(self, payload: Any) -> str:
        return json_io.dumps_stable(payload) + "\n"

    def undo_last(self, owner: Any = None) -> bool:
        """Restore the newest backup; ``owner``: the ``Ownership`` the caller holds (#462 R4), every entry checked first."""
        return self.backup_mgr.restore_last_backup(owner)

    def execute(self, plan: Plan, profile: str = "default", ai_safe: bool = False):
        self.current_plan = plan
        capture_mode = self._writer is not None
        self._captured_write_paths = set()
        self.captured_writes = []
        self._listed = None

        # Enforce meta.touches for AI-safe plans
        if ai_safe:
            meta = plan.inputs.get("meta", {})
            touches = meta.get("touches")
            if not touches or not isinstance(touches, list):
                raise ValueError("AI-safe apply requires plan.meta.touches (non-empty).")

            # Verify touches match actions
            targets = self._collect_action_targets(plan)
            missing = sorted(list(targets - set(touches)))
            if missing:
                raise ValueError(f"AI-safe apply requires plan.meta.touches to include all action targets. Missing: {missing}")
            self._listed = {BackupManager._one_name(Path(entry)) for entry in touches if isinstance(entry, str)}
            if not capture_mode:
                self._look_ahead(plan)

        if not self.dry_run and not capture_mode:
            for target in sorted(self._collect_action_targets(plan)):  # (before its backup is begun, in _track_file's
                self._check_owned(Path(target))                       #  order; each write checks again, for what
                self._check_records_here(Path(target))                #  this doesn't list)
            self._check_readable(plan)
            # Generate a plan ID hash
            plan_id = hashlib.md5(json_io.dumps_stable(asdict(plan)).encode()).hexdigest()[:8]
            self.backup_mgr.start_backup(plan_id)

        print(f"[Mesh][Executor] Executing plan ({len(plan.actions)} actions)...")

        try:
            for action in plan.actions:
                print(f"  > {action.description}")
                self._run_action(action)
                self.summary["actions_executed"] += 1
        except Exception as e:
            print(f"[Mesh][Executor] ERROR: {e}")
            if not self.dry_run and not capture_mode and self.records_allowed():
                undo = "To undo them, run: mesh undo-last-plan"
                try:
                    self.backup_mgr.finish_backup(completed=False)
                except Exception as record_error:  # (never masks the plan's own error; no manifest = undo refuses)
                    print(f"[Mesh][Executor] The stopped plan's manifest couldn't be written ({record_error}), so it "
                          "can't be undone automatically.")
                    undo = f"The files from before the plan are in {self.backup_mgr.current_backup_path}"
                if profile != SANDBOX_PROFILE:  # (a sandbox is thrown away: the project itself is untouched)
                    changed = self.backup_mgr.changed_files()
                    print(f"[Mesh][Executor] The plan stopped partway, so it is half applied. Nothing was rolled back: "
                          f"these files are still changed: {', '.join(changed)}. {undo}" if changed else
                          "[Mesh][Executor] The plan stopped before it changed any file.")
            raise e

        self.captured_writes = sorted(self._captured_write_paths)
        if ai_safe and capture_mode:
            meta = plan.inputs.get("meta", {})
            touches_raw = meta.get("touches") or []
            touches_norm = {
                self._normalize_captured_path(Path(p))
                for p in touches_raw
                if isinstance(p, str)
            }
            missing = sorted(self._captured_write_paths - touches_norm)
            if missing:
                raise ValueError(f"touches mismatch: missing {missing}")

        if not self.dry_run and not capture_mode and self.records_allowed():
            self.backup_mgr.finish_backup()
            plan_history.record_history(plan, dict(self.summary), profile)

        return self.summary

    def _check_safety(self, path: Path):
        if not self.safe_paths_only:
            return
        if self.current_plan is None:
            return

        # Resolve absolute path to check against roots
        abs_path = path.resolve()
        cwd = Path.cwd().resolve()

        # 1. Allowlist
        allowlist = [
            cwd / "assets/data/quests.json",
            cwd / "assets/data/events.json",
            cwd / "assets/prefabs.json",
            cwd / "assets/data/items.json"
        ]
        if abs_path in allowlist:
            return

        # 2. Pack Root
        # We try to guess pack root from plan inputs
        pack_id = self.current_plan.inputs.get("pack")
        if pack_id:
            pack_root = cwd / "packs" / pack_id
            if self._is_subpath(abs_path, pack_root):
                return

        # 3. World File
        # We check if any action in the plan targets this world?
        # Or just check if the path matches 'into_world' input?
        into_world = self.current_plan.inputs.get("into_world")
        if into_world:
            world_path = (cwd / into_world).resolve()
            if abs_path == world_path:
                return

        # 4. Scenes directory (if not in pack)
        # If no pack is specified, maybe we allow writing to scenes/?
        # The requirement says "refuse to modify files outside: target pack root... target world file... shared data".
        # It implies if no pack is specified, we might be restricted?
        # But 'new-region' writes to 'scenes/'.
        # If safe mode is on, and no pack is specified, maybe we allow 'scenes/'?
        # Let's be strict. If safe mode is on, you MUST be in a pack or allowlist.
        # Wait, the user prompt says "target pack root (if specified)".
        # If NOT specified, what is the safe root? The workspace root? That defeats the purpose.
        # Maybe "scenes/" is implicitly allowed?
        # Let's allow "scenes/" and "worlds/" for now if no pack is specified.
        if not pack_id:
             if self._is_subpath(abs_path, cwd / "scenes") or self._is_subpath(abs_path, cwd / "worlds"):
                 return

        raise Exception(f"Safety Violation: Access denied to '{path}'. Allowed: Packs, World, or Shared Data.")

    def _is_subpath(self, path: Path, parent: Path) -> bool:
        try:
            path.relative_to(parent)
            return True
        except ValueError:
            return False

    def _check_readable(self, plan: Plan) -> None:
        """Every file the plan will read and write back can be read (``json_io.read_object``), found out before the first
        write; each action reads it again. Not a room the plan makes first: nothing reads what was there."""
        made: set[str] = set()

        def check(path: Path, list_key: str | None = None, repeated_ok: bool = False) -> dict[str, Any]:
            there = path.exists() and BackupManager._one_name(path) not in made
            return json_io.read_object(path, list_key, repeated_ok=repeated_ok) if there else {}

        for action in plan.actions:
            path = action.args.get(READS.get(action.type, "path"))
            if not isinstance(path, str):
                continue
            if action.type == "create_scene":
                made.add(BackupManager._one_name(Path(path)))
            elif action.type in READS:
                wires = action.type == "auto_wire_transitions"  # (it only reads the world, and finds it in the content roots)
                data = check(resolve_path(path) if wires else Path(path),
                             "quests" if action.type == "create_quest" else None, wires or action.type == "validate")
                scenes = data.get("scenes") if wires else None
                for entry in scenes.values() if isinstance(scenes, dict) else ():
                    if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                        check(resolve_path(entry["path"]), repeated_ok=True)  # (one it changes is checked when it is)

    def _run_action(self, action: Action):
        t = action.type
        a = action.args

        if self.dry_run:
            return

        if t == "init_pack":
            self._init_pack(a)
        elif t == "create_scene":
            self._create_scene(a)
        elif t == "add_npc":
            self._add_npc(a)
        elif t == "create_quest":
            self._create_quest(a)
        elif t == "wire_world":
            self._wire_world(a)
        elif t == "polish_scene":
            self._polish_scene(a)
        elif t == "validate":
            self._validate(a)
        elif t == "auto_wire_transitions":
            self._auto_wire_transitions(a)
            return
        elif t == "add_puzzle_switch_door":
            self._add_puzzle_switch_door(a)
        elif t == "add_transition":
            self._add_transition(a)
        elif t == "add_npc_dialogue":
            self._add_npc_dialogue(a)
        else:
            print(f"  [Warning] Unknown action type: {t}")

    def records_allowed(self) -> bool:
        """Whether the plan's own records (its backup's manifest, its history, in ``.mesh``) may still be written: the
        lock held still covers them (#462 R4 remediation B). Not once the project changed during the plan."""
        if self.owner is None or self.owner.owns(Path(".mesh") / "plan_history"):
            return True
        print("[Mesh][Executor] The project changed during the plan, so its backup and history weren't written.")
        return False

    def _check_owned(self, path: Path) -> None:
        if self.owner is not None and not self.owner.owns(path):
            raise PermissionError(f"'{path}' isn't in the project being changed ({self.owner.root}): nothing of it is "
                                  "written, since only that project is held against other writers.")

    def _check_records_here(self, path: Path) -> None:
        """S9-D4: a plan's backup and history are kept in the current folder (``.mesh``), where ``undo-last-plan`` and
        ``plan-history`` run there find them. A file of another Mesh project is refused, never changed with its undo
        record in this one: run the command from that project."""
        from engine.project_ownership import owner_of  # noqa: PLC0415  # (lazy: only when writing)

        # (#917 T1c: ``owner_of``, not the config.json-only ``project_root``: a packs/-only project is a project too, so
        # ``plan test-ai`` / ``plan test --sandbox``, which run in a temp folder, can't write one through an absolute path)
        there, here = owner_of(path), owner_of(Path.cwd())
        if there is not None and there != here:
            kept = f"the current folder's project ({here})" if here else "the current folder, which is in no project"
            raise PermissionError(f"'{path}' is in the project {there}, but this command keeps its undo backup and "
                                  f"history in {kept}: run it from {there}; nothing of it is written")

    def _track_file(self, path: Path):
        self._check_owned(path)
        self._check_safety(path)
        if not self.dry_run:
            if self._writer is None or self._ahead is not None:
                self._check_records_here(path)
            if self._writer is None:
                self.backup_mgr.backup_file(path)
            if path.exists():
                if str(path) not in self.summary["files_modified"]:
                    self.summary["files_modified"].append(str(path))
            else:
                if str(path) not in self.summary["files_created"]:
                    self.summary["files_created"].append(str(path))

    def _init_pack(self, args: Dict[str, Any]):
        path = Path(args["path"])
        manifest = path / "manifest.json"

        self._track_file(manifest)  # (checked before its folder is made)
        if not self._there(manifest):  # (writing it makes its folder)
            content = self._dump_json({
                "id": args["id"],
                "name": args["id"],
                "wip": args.get("wip", True)
            })
            self._write_file(manifest, content)

    def _create_scene(self, args: Dict[str, Any]):
        path = Path(args["path"])
        if self._listed is not None and (os.path.lexists(path) or self._there(path)):
            raise FileExistsError(f"the room '{path}' already exists, and an AI-safe plan can't replace it: give the new "
                                  "room another name, or change the one that is there")
        self._track_file(path)
        if self._writer is None:
            path.parent.mkdir(parents=True, exist_ok=True)

        # Use generate_scene_data instead of create_scene to support write seam
        scene_data = scaffold.generate_scene_data(str(path), args["template"], args)
        if scene_data:
            content = self._dump_json(scene_data)
            self._write_file(path, content)
            print(f"[Mesh][Scaffold] Created new scene at '{path}' using template '{args['template']}'")
        else:
            print(f"[Mesh][Executor] Failed to generate scene data for '{path}'")

    def _add_npc(self, args: Dict[str, Any]):
        path = Path(args["scene_path"])
        self._track_file(path)

        data = self._read(path)

        role = args.get("role", "guard")
        template = scaffold.get_npc_template(role)

        if template:
            npc = template.copy()
            npc["x"] = args.get("x", 300)
            npc["y"] = args.get("y", 300)
            if "name" in args:
                npc["name"] = args["name"]
            if "tags" in args:
                npc.setdefault("tags", []).extend(args["tags"])
        else:
            behaviours = ["Dialogue"]
            behaviour_config = {
                "Dialogue": {"role": role}
            }

            if args.get("quest_id"):
                behaviours.append("QuestGiver")
                behaviour_config["QuestGiver"] = {"quest_id": args["quest_id"]}

            npc = {
                "name": args.get("name", "NPC"),
                "x": args.get("x", 300),
                "y": args.get("y", 300),
                "sprite": "assets/placeholder.png",
                "tag": "npc",
                "tags": args.get("tags", []),
                "behaviours": behaviours,
                "behaviour_config": behaviour_config
            }

        data.setdefault("entities", []).append(npc)

        self._write_file(path, self._dump_json(data))

    def _create_quest(self, args: Dict[str, Any]):
        path = Path(args["path"])
        self._track_file(path)
        if self._writer is None:
            path.parent.mkdir(parents=True, exist_ok=True)

        data = self._read(path, "quests") if self._there(path) else {"quests": []}

        if not any(q["id"] == args["id"] for q in data.get("quests", [])):
            data.setdefault("quests", []).append({
                "id": args["id"],
                "title": args["title"],
                "type": args["type"],
                "steps": []
            })
            self._write_file(path, self._dump_json(data))

    def _wire_world(self, args: Dict[str, Any]):
        world_path = Path(args["world_path"])
        if not self._there(world_path):
            print(f"Warning: World '{world_path}' not found, skipping wiring.")
            return

        self._track_file(world_path)
        world = self._read(world_path)

        scene_id = args["scene_id"]
        scene_path = normalize_scene_path(args["scene_path"])  # a world names scenes with '/', whatever the plan wrote

        # Add scene
        if "scenes" not in world:
            world["scenes"] = {}
        named = world["scenes"].get(scene_id)
        named = str(named.get("path") or "") if isinstance(named, dict) else ""
        # (AI-safe: the same room keeps its entry, label and tags too; another room's name is refused, see _look_ahead)
        if self._listed is None or not named or (
                BackupManager._one_name(resolve_path(named)) != BackupManager._one_name(resolve_path(scene_path))):
            world["scenes"][scene_id] = {"path": scene_path}

        # Link
        link_from = args.get("link_from")
        if link_from and link_from in world["scenes"]:
            if "links" not in world:
                world["links"] = []
            # Check if link exists
            exists = any(
                link["from"] == link_from and link["to"] == scene_id
                for link in world["links"]
            )
            if not exists:
                world["links"].append({"from": link_from, "to": scene_id})
                world["links"].append({"from": scene_id, "to": link_from})

        self._write_file(world_path, self._dump_json(world))

    def _polish_scene(self, args: Dict[str, Any]):
        path = Path(args["path"])
        self._track_file(path)

        if args.get("compact_only"):
            # Use shared logic
            compacted = polish.generate_polished_scene_data(path, self._coming(path))
            self._write_file(path, self._dump_json(compacted))
        else:
            # We need to polish (compact + validate) but using our writer.
            # 1. Generate data
            compacted = polish.generate_polished_scene_data(path, self._coming(path))

            # 2. Write (via seam)
            self._write_file(path, self._dump_json(compacted))

            # 3. Validate (if not dry run, or if we can validate in-memory?)
            # Validation usually reads from disk. If we are in dry-run, the file on disk is OLD.
            # So validation might fail or be incorrect.
            # However, PlanExecutor usually runs actions sequentially.
            # If dry_run=True, we haven't written the file.
            # If we want to validate the RESULT, we need to validate the in-memory object or the temp file.
            # UnifiedValidator reads from disk.

            # For now, let's skip validation in dry-run, or accept that it validates the old file (which is wrong).
            # But wait, if we are not in dry run, we wrote the file (via _write_file -> path.write_text).
            # So we can validate.

            if not self.dry_run and self._ahead is None:  # (a look-ahead has no file to validate; the sandbox did)
                validator = UnifiedValidator(Path("."))
                if not validator.validate_scene(path):
                    raise Exception("Polish validation failed")

    def _validate(self, args: Dict[str, Any]):
        if self._ahead is not None:
            return  # (writes nothing, and there is no file to validate yet)
        check_refs = args.get("check_refs", False)
        validator = UnifiedValidator(Path("."), strict_compact=False, check_refs=check_refs)
        if not validator.validate_scene(Path(args["scene_path"])):
            raise Exception("Validation failed")

    def _auto_wire_transitions(self, args: Dict[str, Any]):
        from engine.tooling.auto_wire import AutoWireController
        world_path = args["world_path"]
        self._track_file(Path(world_path))

        # Pass our writer to the controller
        controller = AutoWireController(world_path, writer=self._write_file, only=args.get("scene_ids"),
                                        ahead=self._coming if self._ahead is not None else None)
        controller.load()

        # Run dry-run first to see what needs changing
        controller.process(dry_run=True)

        # Track only scene files that will be modified
        for sid in controller.modified_scenes:
            if sid in controller.scene_paths:
                self._track_file(controller.scene_paths[sid])

        # Reload to reset state (process modifies in-memory scenes)
        controller.load()
        changes = controller.process(dry_run=False)
        for change in changes:
            print(f"[PlanExecutor] {change}")

    def _add_puzzle_switch_door(self, args: Dict[str, Any]):
        path = Path(args["scene_path"])
        self._track_file(path)

        data = self._read(path)

        entities = data.setdefault("entities", [])

        # Generate unique IDs if not provided
        import uuid
        base_id = args.get("id_prefix", f"puzzle_{uuid.uuid4().hex[:8]}")
        event_id = args.get("event_id", f"{base_id}_unlock")

        # Switch
        switch_args = args.get("switch", {})
        entities.append({
            "name": f"{base_id}_switch",
            "x": switch_args.get("x", 0),
            "y": switch_args.get("y", 0),
            "sprite": switch_args.get("sprite", "assets/switch_off.png"),
            "tag": "interactable",
            "behaviours": ["SwitchInteract"],
            "behaviour_config": {
                "SwitchInteract": {
                    "event_id": event_id,
                    "one_shot": switch_args.get("one_shot", False),
                    "active_sprite": switch_args.get("active_sprite", "")
                }
            }
        })

        # Door
        door_args = args.get("door", {})
        entities.append({
            "name": f"{base_id}_door",
            "x": door_args.get("x", 0),
            "y": door_args.get("y", 0),
            "sprite": door_args.get("sprite", "assets/door_locked.png"),
            "tag": "solid",
            "behaviours": ["DoorLock"],
            "behaviour_config": {
                "DoorLock": {
                    "unlock_event": event_id,
                    "starts_locked": True,
                    "open_sprite": door_args.get("open_sprite", "")
                }
            }
        })

        # Reward (Optional)
        reward_args = args.get("reward")
        if reward_args:
            entities.append({
                "name": f"{base_id}_reward",
                "x": reward_args.get("x", 0),
                "y": reward_args.get("y", 0),
                "sprite": reward_args.get("sprite", "assets/chest.png"),
                "tag": "interactable",
                "behaviours": ["RewardChest"],
                "behaviour_config": {
                    "RewardChest": {
                        "unlock_event": event_id,
                        "item_id": reward_args.get("item_id", ""),
                        "gold": reward_args.get("gold", 0)
                    }
                }
            })

        self._write_file(path, self._dump_json(data))

    def _add_transition(self, args: Dict[str, Any]):
        path = Path(args["scene_path"])
        self._track_file(path)

        data = self._read(path)

        entities = data.setdefault("entities", [])

        entities.append({
            "name": args.get("name", "Transition"),
            "x": args.get("x", 0),
            "y": args.get("y", 0),
            "sprite": args.get("sprite", "assets/placeholder.png"),
            "tag": "trigger",
            "behaviours": ["SceneTransition"],
            "behaviour_config": {
                "SceneTransition": {
                    "target_scene": args["target_scene"],
                    "spawn_id": args.get("spawn_id", "default"),
                    "allow_interact": args.get("allow_interact", True)
                }
            }
        })

        self._write_file(path, self._dump_json(data))

    def _add_npc_dialogue(self, args: Dict[str, Any]):
        path = Path(args["scene_path"])
        self._track_file(path)

        data = self._read(path)

        npc_name = args["npc_name"]
        lines = args["lines"]
        dialogue_id = args.get("dialogue_id")
        speaker_alias = args.get("speaker_alias")

        from engine.project_ops_base import OpError, find_by_ref  # noqa: PLC0415

        found = False
        entities = [e for e in data.get("entities", []) if isinstance(e, dict)]
        try:  # (the one lookup every tool uses: an id or a unique name; two of one name are refused, not the first taken)
            matches = [find_by_ref(entities, npc_name)] if any(npc_name in (e.get("id"), e.get("name")) for e in entities) else []
        except OpError as exc:
            raise ValueError(f"add_npc_dialogue on '{npc_name}': {exc}") from exc
        for entity in matches:
            if entity.get("name") == npc_name or entity.get("id") == npc_name:
                found = True
                # Ensure Dialogue behaviour is present
                behaviours = entity.setdefault("behaviours", [])
                if "Dialogue" not in behaviours:
                    behaviours.append("Dialogue")

                # Update dialogue block
                inner = (entity.get("behaviour_config") or {}).get("Dialogue") if isinstance(entity.get("behaviour_config"), dict) else None
                if isinstance(inner, dict) and isinstance(inner.get("dialogue"), dict):
                    dialogue = inner["dialogue"]  # (the game reads this one first: the lines go where it looks)
                else:
                    dialogue = entity.setdefault("dialogue", {})
                dialogue["lines"] = lines

                if speaker_alias:
                    dialogue["speaker"] = speaker_alias
                elif "speaker" not in dialogue:
                    dialogue["speaker"] = npc_name

                if dialogue_id:
                    dialogue["id"] = dialogue_id

                break

        if not found:
            print(f"[PlanExecutor] Warning: NPC '{npc_name}' not found in '{path}'. Dialogue not added.")
            return

        self._write_file(path, self._dump_json(data))

    def _collect_action_targets(self, plan: Plan) -> set[str]:
        """Collect all file paths targeted by plan actions."""
        targets = set()
        for action in plan.actions:
            args = action.args

            # Common path keys
            for key in ["path", "scene_path", "world_path"]:
                if key in args and isinstance(args[key], str):
                    target = args[key].replace("\\", "/")
                    targets.add(target.rstrip("/") + "/manifest.json" if action.type == "init_pack" else target)

            # Specific keys
            if action.type == "add_transition" and "target_scene" in args:
                # Note: add_transition modifies scene_path, but target_scene is just a reference.
                # However, if we were to modify target_scene (e.g. auto-wire), it would be a target.
                # In standard add_transition, we only modify scene_path.
                pass

            if action.type == "wire_world":
                # wire_world modifies world_path (handled above) AND scene_path (handled above)
                pass

        return targets
