from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import pickle
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Any

_log = logging.getLogger(__name__)


def _coerce_path(path: str | Path) -> Path:
    if isinstance(path, Path):
        return path
    if isinstance(path, str):
        return Path(path)
    raise TypeError(
        f"json_io._coerce_path: expected str or Path, got {type(path).__name__}"
    )


def _strip_bom(text: str, *, source: str = "") -> str:
    """Strip a leading UTF-8 BOM (U+FEFF) if present.

    Returns the cleaned text.  Emits a deterministic warning when a BOM is
    stripped so the root cause is visible in logs without breaking callers.
    """
    if text.startswith("\ufeff"):
        label = source or "<string>"
        _log.warning("Stripped UTF-8 BOM from JSON source: %s", label)
        return text[1:]
    return text


def copy_json(doc: Any) -> Any:
    """A deep copy of a project document (JSON data): a pickle round trip, several times faster than deepcopy for a
    room holding thousands of tiles or scattered things; deepcopy if something in it won't pickle."""
    try:
        return pickle.loads(pickle.dumps(doc, protocol=pickle.HIGHEST_PROTOCOL))
    except (pickle.PicklingError, TypeError, AttributeError):
        return copy.deepcopy(doc)


def dumps_stable(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
    )


def _fsync_parent_directory(path: Path) -> None:
    """Best-effort fsync of the parent directory after os.replace()."""
    dir_path = path.parent
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= int(getattr(os, "O_DIRECTORY"))
    try:
        dir_fd = os.open(str(dir_path), flags)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def write_text_atomic(
    path: str | Path,
    text: str,
    *,
    encoding: str = "utf-8",
    durable: bool = False,
) -> None:
    target = _coerce_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive, unique temp beside the target: never an existing file or a link (mode "x" is O_EXCL), never shared
    # between two writers. Created with the process umask, like a plain write; an existing target keeps its own mode.
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    created = False
    try:
        with tmp_path.open("x", encoding=encoding, newline="\n") as handle:
            created = True
            handle.write(text)
            if durable:
                handle.flush()
                os.fsync(handle.fileno())
        if os.name != "nt":
            with contextlib.suppress(OSError):
                shutil.copymode(target, tmp_path)  # (no target yet: keeps the umask mode)
        os.replace(tmp_path, target)
        if durable:
            _fsync_parent_directory(target)
    finally:
        if created:  # (only a temp this call created)
            with contextlib.suppress(FileNotFoundError):
                tmp_path.unlink()


def write_json_atomic(
    path: str | Path,
    payload: Any,
    *,
    trailing_newline: bool = True,
    durable: bool = False,
) -> None:
    text = dumps_stable(payload)
    if trailing_newline and not text.endswith("\n"):
        text += "\n"
    write_text_atomic(path, text, encoding="utf-8", durable=durable)


def publish_new(src: str | Path, dst: str | Path) -> None:
    """Move the file ``src`` to ``dst`` only if nothing is at ``dst`` (a file, a folder, a link, even a broken one):
    atomic, never replacing; FileExistsError, nothing changed, if something is. Windows: a rename (MoveFileEx without
    MOVEFILE_REPLACE_EXISTING). Elsewhere: a hard link, then ``src`` removed. A file system that can do neither raises
    OSError and publishes nothing (no fallback that could replace)."""
    if os.name == "nt":
        os.rename(src, dst)
        return
    os.link(src, dst, follow_symlinks=False)
    with contextlib.suppress(OSError):  # (published; a leftover ``src`` is the caller's own temporary file)
        os.unlink(src)


def write_json_new(path: str | Path, payload: Any) -> bytes:
    """``write_json_atomic`` for a file that must not exist yet: written whole to a temporary file of its own beside it,
    then published with ``publish_new`` (FileExistsError, nothing changed, if anything is at ``path`` by then).
    Returns the bytes written."""
    data = json_bytes(payload)
    write_bytes_new(path, data)
    return data


def json_bytes(payload: Any) -> bytes:
    """The bytes ``write_json_new`` writes for ``payload``."""
    text = dumps_stable(payload)
    return (text if text.endswith("\n") else text + "\n").encode("utf-8")


def write_bytes_new(path: str | Path, data: bytes) -> None:
    """``data`` published at ``path`` only if nothing is there (``publish_new``): FileExistsError, nothing changed,
    if anything is."""
    target = _coerce_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".new")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        publish_new(tmp, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def read_json(path: str | Path) -> Any:
    target = _coerce_path(path)
    text = target.read_text(encoding="utf-8")
    text = _strip_bom(text, source=str(target))
    return json.loads(text)


_LEFT = "so it was left as it is"


def read_object(path: str | Path, list_key: str | None = None, *, repeated_ok: bool = False) -> dict[str, Any]:
    """The JSON object in ``path``, for a caller that will write it back: ``read_document``, and any other top-level type
    is a ValueError too. ``list_key``: what is under it, if anything, must be a list."""
    payload = read_document(path, repeated_ok=repeated_ok)
    if not isinstance(payload, dict):
        raise ValueError(f"{path} isn't a JSON object ({{...}}), {_LEFT}")
    if list_key is not None and not isinstance(payload.get(list_key, []), list):
        raise ValueError(f"{path}: its \"{list_key}\" isn't a list, {_LEFT}")
    return payload


def read_document(path: str | Path, *, repeated_ok: bool = False) -> Any:
    """What ``path`` holds, for a caller that will write it back: a file that isn't JSON (a syntax error, an empty file, not
    UTF-8) is a ValueError that names it and the line, never an empty document, which would be written over it. A BOM is
    read past, as ``read_json`` does. An object that names a key twice is refused too, since only the last would be
    written back (``repeated_ok``: a caller that only reads). No file: FileNotFoundError."""
    left = _LEFT
    if Path(path).is_dir():
        raise ValueError(f"{path} is a folder, not a file, {left}")

    def once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        found = dict(pairs)
        if len(found) != len(pairs) and not repeated_ok:
            keys = [key for key, _ in pairs]
            twice = next(key for key in keys if keys.count(key) > 1)
            raise ValueError(f"{path} has \"{twice}\" twice in one object, and only the last would be kept, {left}")
        return found

    try:
        text = _strip_bom(Path(path).read_text(encoding="utf-8"), source=str(path))
        return json.loads(text, object_pairs_hook=once)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} isn't valid JSON, {left}: line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path} isn't UTF-8 text, {left}: byte {exc.start + 1}: {exc.reason}") from exc


def loads_safe(text: str, *, source: str = "") -> Any:
    """Parse a JSON string, stripping a leading BOM if present."""
    return json.loads(_strip_bom(text, source=source))
