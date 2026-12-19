from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path
from typing import Any
from urllib import error, parse, request

from engine import project_ownership
from engine.live_session_bridge import (
    LOOPBACK_HOST,
    REQUEST_ID,
    SESSION_SCHEMA_VERSION,
    read_live_session_file,
    session_file_path,
)
from engine.repo_root import find_repo_root, nearest_project_root


def _failure(reason: str, message: str | None = None, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "mode": "live_editor", "reason": reason}
    if message:
        payload["message"] = message
    payload.update(extra)
    return payload


def _workspace_root(root: str | Path) -> str:
    return str(Path(root).resolve())


def _resolve_discovery_root(root: str | Path) -> Path:
    """Where ``root``'s session record may be, beside ``root`` itself. A ``root`` that is given, ``"."`` too (the
    current folder, which the tools read and write files in and lock), is looked for at its own project
    (``nearest_project_root``: a packs/-only folder the project above doesn't list is a project of its own), and
    ``MESH_REPO_ROOT`` never overrides it (#917, owner decision D1: an explicit selection beats the environment; T2a-1:
    ``"."`` is explicit). Only an empty ``root`` is "not given": the selection (``MESH_REPO_ROOT``), else the project the
    current folder is in, as ``find_repo_root`` finds it.

    Sharing a lock never redirects content: an editor on a packs/-only Q1 inside P writes its record at Q1, which the raw
    root already finds; one on P is not Q1's session, so a request for Q1 is not proposed into it (``session_state`` asks
    ``owned()`` about the lock's folder, ``owner_of``, so such a request is refused as owned, not guessed at).
    """
    raw = Path(root).resolve()
    if str(root) != "":
        return (nearest_project_root(raw) or raw).resolve()
    discovered = find_repo_root(raw)
    return (discovered or raw).resolve()


def root_split(root: str | Path) -> str | None:
    """Why an empty ``root`` ("not given") can't be used, else None. Not given, the session lookup follows
    ``MESH_REPO_ROOT`` while the files and the lock follow the current folder; when those name different projects the
    change could be sent to one project's editor and written into the other's files. Refused, naming both (TD3 D1: refuse
    an ambiguous write rather than guess); when they agree, or ``root`` is given (``"."`` too), there is nothing to
    refuse."""
    if str(root) != "":
        return None
    raw = Path(root).resolve()
    files = (nearest_project_root(raw) or raw).resolve()
    selected = (find_repo_root(raw) or raw).resolve()
    if os.path.normcase(str(selected)) == os.path.normcase(str(files)):
        return None
    lock = project_ownership.ownership_root(raw)  # (a packs-only folder inside a project: its files are its own, its lock the project's)
    held = f", and its lock is {lock}" if os.path.normcase(str(lock.resolve())) != os.path.normcase(str(files)) else ""
    return (f"No project was named, and the two places that would answer disagree: MESH_REPO_ROOT selects {selected}, "
            f"but this folder's project is {files}{held}. Nothing was changed. Name the project: its folder, or "
            f'"." for this folder.')


def _session_root_from_payload(payload: dict[str, Any], fallback_root: Path) -> Path:
    raw_root = str(payload.get("workspace_root") or "").strip()
    if raw_root:
        return Path(raw_root).resolve()
    return fallback_root.resolve()


def _probe_candidate_roots(raw_root: Path, server_root: Path) -> list[Path]:
    candidates: dict[str, Path] = {}

    def add(path: Path) -> None:
        resolved = path.resolve()
        candidates[str(resolved).lower()] = resolved

    add(raw_root)
    add(server_root)
    add(raw_root.parent)
    try:
        siblings = sorted(raw_root.parent.iterdir() if raw_root.parent.is_dir() else (), key=lambda p: p.name)[:50]
    except OSError:
        siblings = []
    for child in siblings:
        try:
            if child.is_dir():
                add(child)
        except OSError:
            continue
    return list(candidates.values())


def _session_root_mismatch_failure(found_root: Path, server_root: Path) -> dict[str, Any]:
    found_text = str(found_root.resolve())
    server_text = str(server_root.resolve())
    return _failure(
        "session_root_mismatch",
        (
            f"Found a live editor session rooted at {found_text} but this MCP server is rooted at {server_text}. "
            "Launch the editor and the MCP server from the SAME project root (cd into it before launching)."
        ),
        found_root=found_text,
        server_root=server_text,
    )


def _probe_for_other_session(raw_root: Path, server_root: Path) -> dict[str, Any] | None:
    for candidate in _probe_candidate_roots(raw_root, server_root):
        payload = read_live_session_file(candidate)
        if not isinstance(payload, dict):
            continue
        found_root = _session_root_from_payload(payload, candidate)
        if _workspace_root(found_root) != _workspace_root(server_root):
            return _session_root_mismatch_failure(found_root, server_root)
    return None


def _request_json(
    info: dict[str, Any],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 2.0,
    request_id: str = "",
) -> dict[str, Any]:
    host = str(info.get("host") or "")
    port = int(info.get("port") or 0)
    token = str(info.get("token") or "")
    url = f"http://{host}:{port}{path}"
    body = json.dumps(payload or {}).encode("utf-8") if method != "GET" else None
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Mesh-Wait": f"{timeout * 0.75:.3f}",  # (the editor answers, even "cancelled", before this stops listening)
    }
    if request_id:
        headers["X-Mesh-Request-Id"] = request_id
    req = request.Request(url, data=body, method=method, headers=headers)
    with request.urlopen(req, timeout=timeout) as response:  # noqa: S310 - validated loopback host only.
        loaded = json.loads(response.read().decode("utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def new_request_id(method: str, given: str = "") -> str:
    """The id of a POST (it may change something: #462 S3): ``given`` (the caller's, for retrying safely) or a new one;
    "" for a GET (it only reads)."""
    return (given or uuid.uuid4().hex) if method == "POST" else ""


def bad_request_id(given: str) -> dict[str, Any] | None:
    """The refusal for a caller's request id the editor wouldn't take, before anything is sent; None if it's fine."""
    if not given or REQUEST_ID.fullmatch(given):
        return None
    return _failure("invalid_request_id", "request_id must be 1-64 letters, digits, '-' or '_'; nothing was sent.")


def step_request_id(request_id: str, step: str) -> str:
    """The id of one step of a call made of several requests: the same each time the call is retried with its id."""
    return hashlib.sha256(f"{request_id}:{step}".encode()).hexdigest()[:32] if request_id else ""


def unknown_outcome(exc: BaseException, request_id: str) -> dict[str, Any] | None:
    """The answer when a POST got no reply (``exc``): the editor may have run it, so it can't be called failed. None
    when it surely didn't run: a GET, an error status from the editor, or a connection refused before sending."""
    refused = isinstance(getattr(exc, "reason", None), ConnectionRefusedError) or isinstance(exc, ConnectionRefusedError)
    if not request_id or refused or isinstance(exc, error.HTTPError):
        return None
    return _failure("outcome_unknown", (
        f"The editor didn't answer ({exc}), so it isn't known whether it did this. Ask request_status with this "
        "request_id what became of it before trying again."), request_id=request_id)


def _verify_session(
    root: str | Path, *, timeout: float = 2.0
) -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, Any] | None, str]:
    """``(info, health, failure, why)``: the session for ``root`` checked against its discovery record and its own
    ``/health`` answer; ``why`` says, for a person, what didn't check out."""
    split = root_split(root)
    if split is not None:
        return None, {}, _failure("root_mismatch", split), split
    raw_root = Path(root).resolve()
    server_root = _resolve_discovery_root(root)
    record_root = raw_root
    info = read_live_session_file(raw_root)
    if not isinstance(info, dict) and raw_root != server_root:
        record_root, info = server_root, read_live_session_file(server_root)
    if not isinstance(info, dict):
        failure: dict[str, Any] = _failure("no_live_session")
        if raw_root == server_root:
            failure = _probe_for_other_session(raw_root, server_root) or failure
        return None, {}, failure, "there is no readable session record"
    declared_workspace = _workspace_root(str(info.get("workspace_root") or raw_root))
    if info.get("schema_version") != SESSION_SCHEMA_VERSION:
        return None, {}, _failure("invalid_live_session", "Unsupported live session schema"), "its record has an unknown format"
    if _workspace_root(str(info.get("workspace_root") or "")) != declared_workspace:
        return None, {}, _failure("workspace_mismatch"), "its record names no project folder"
    if os.path.normcase(declared_workspace) != os.path.normcase(_workspace_root(record_root)):
        # (F1: a record copied with the project, or left by another folder's editor, isn't this project's session)
        return None, {}, _failure("workspace_mismatch"), f"its record is for another project folder ({declared_workspace})"
    if str(info.get("host") or "") != LOOPBACK_HOST:
        return None, {}, _failure("invalid_live_session", "Live session host must be 127.0.0.1"), "its record isn't local"
    if not info.get("session_id") or not info.get("token") or not info.get("port"):
        return None, {}, _failure("invalid_live_session", "Live session discovery is incomplete"), "its record is incomplete"
    try:
        health = _request_json(info, "GET", "/health", timeout=timeout)
    except (OSError, TimeoutError, ValueError, error.URLError) as exc:
        return None, {}, _failure("no_live_session"), f"it didn't answer ({exc})"
    if health.get("ok") is not True:
        return None, {}, _failure("no_live_session"), "its answer didn't confirm the session"
    if health.get("session_id") != info.get("session_id"):
        return None, {}, _failure("session_mismatch"), "a different session answered"
    if _workspace_root(str(health.get("workspace_root") or "")) != declared_workspace:
        return None, {}, _failure("workspace_mismatch"), "it has another project folder open"
    return info, health, None, ""


def _load_verified_session(root: str | Path, *, timeout: float = 2.0) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    info, _health, failure, _why = _verify_session(root, timeout=timeout)
    return info, failure


def session_state(root: str | Path = ".", *, timeout: float = 2.0) -> dict[str, Any]:
    """Whether an editor has the project at ``root`` open, for writing its files from outside (F1, #422).

    ``state`` is ``"live"`` once an editor's session for it is verified (``info``, and ``host``: ``mesh_studio`` or
    another editor); ``"none"`` only when there is no session record for it at all (an editor that closes removes
    its record) **and nothing owns the project** (#462 R2, ``engine.project_ownership``); otherwise
    ``"uncertain"``, with ``problem`` (the reason, ``why``, the record's path, and ``owned``: whether an editor or a
    tool holds the project now, None if that can't be told). A record that can't be read or verified (malformed, no
    answer, a timeout, another session or project folder) isn't proof the editor is closed.

    What ownership adds. A record that can't be verified keeps its reason, with ``owned`` False when nothing owns
    the project: the editor that left the record crashed or was killed, and the record stays until an editor opens
    the project or it is removed on purpose (``authoring_session.recover``). Two reasons are new:
    ``owned_without_session`` (no record, and the project is owned: an editor still starting, one whose live session
    is turned off, or a tool writing the files at this moment) and ``ownership_unknown`` (it can't be told).
    """
    split = root_split(root)
    if split is not None:
        return {"state": "uncertain", "problem": {"reason": "root_mismatch", "why": split, "discovery": "", "owned": None}}
    raw_root = Path(root).resolve()
    records = [session_file_path(p) for p in dict.fromkeys((raw_root, _resolve_discovery_root(root)))]
    try:
        present = [path for path in records if path.exists()]
    except OSError as exc:
        return {"state": "uncertain", "problem": {"reason": "unreadable_live_session", "why": f"it can't be checked ({exc})",
                                                  "discovery": str(records[0])}}
    roots = [path.parent.parent for path in records]
    owner_root = project_ownership.owner_of(raw_root)  # (the lock's folder: who holds it may be an editor on a parent project)
    if owner_root is not None and owner_root not in roots:
        roots.append(owner_root)
    if not present:
        try:
            owner = _owner(roots)
        except project_ownership.OwnershipUnavailable as exc:
            return {"state": "uncertain", "problem": {"reason": "ownership_unknown", "owned": None, "discovery": "",
                                                      "why": f"whether anything has it open can't be told ({exc})"}}
        if owner is None:
            return {"state": "none"}
        writing = owner.get("kind") == project_ownership.AUTHORING
        return {"state": "uncertain", "problem": {
            "reason": "owned_without_session", "owned": True, "owner": owner.get("kind") or "", "discovery": "",
            "why": ("an outside tool is writing its files at this moment" if writing else
                    "an editor has it open with no live session to send changes to (it is still starting, or its "
                    "live session is turned off)")}}
    info, health, failure, why = _verify_session(root, timeout=timeout)
    if info is not None:
        return {"state": "live", "info": info, "host": str(health.get("host") or "legacy_editor")}
    reason = str((failure or {}).get("reason") or "")
    if read_live_session_file(present[0].parent.parent) is None:
        reason, why = "unreadable_live_session", "its session record can't be read"
    elif reason == "no_live_session":
        reason = "unverified_live_session"
    try:
        owned: bool | None = _owner(roots) is not None
    except project_ownership.OwnershipUnavailable:
        owned = None
    # (``owned`` False: nothing owns the project, so no editor is behind this record any more: it was left behind)
    return {"state": "uncertain", "problem": {"reason": reason, "why": why, "discovery": str(present[0]), "owned": owned}}


def _owner(roots: list[Path]) -> dict[str, Any] | None:
    """Who owns the project now (its note; {} if unreadable), looking where its session record may be; None: nobody."""
    for root in roots:
        owner = project_ownership.owned(root)
        if owner is not None:
            return owner
    return None


def remove_abandoned_session(root: str | Path = ".") -> list[str]:
    """Remove the session record of the project at ``root``, for when the editor that wrote it is gone (#462 R2).
    The caller must own that project (``project_ownership.acquire(root, ...)``): that is the proof that no editor
    does. Only ``root``'s own record: never the discovery root's (``MESH_REPO_ROOT`` or a folder above), which can be
    another project, one this caller doesn't own and whose Studio may be running."""
    path = session_file_path(Path(root).resolve())
    try:
        path.unlink()
    except FileNotFoundError:
        return []
    return [str(path)]


def resolved_discovery_root(root: str | Path = ".") -> str:
    return str(_resolve_discovery_root(root))


def _post(info: dict[str, Any], path: str, payload: dict[str, Any], *, timeout: float,
          request_id: str = "") -> dict[str, Any]:
    bad = bad_request_id(request_id)
    if bad is not None:
        return bad
    request_id = new_request_id("POST", request_id)
    try:
        result = _request_json(info, "POST", path, payload, timeout=timeout, request_id=request_id)
    except (OSError, TimeoutError, ValueError, error.URLError) as exc:
        return unknown_outcome(exc, request_id) or _failure("forward_failed", str(exc))
    result.setdefault("mode", "live_editor")
    return result


def live_stage_proposal(ops: list[dict[str, Any]], *, root: str = ".", timeout: float = 2.0,
                        request_id: str = "") -> dict[str, Any]:
    info, failure = _load_verified_session(root, timeout=timeout)
    if failure is not None or info is None:
        return failure or _failure("no_live_session")
    return _post(info, "/live/stage_proposal", {"ops": list(ops)}, timeout=timeout, request_id=request_id)


def live_accept_proposal(proposal_id: str, *, root: str = ".", timeout: float = 2.0,
                         request_id: str = "") -> dict[str, Any]:
    info, failure = _load_verified_session(root, timeout=timeout)
    if failure is not None or info is None:
        return failure or _failure("no_live_session")
    return _post(info, "/live/accept_proposal", {"proposal_id": proposal_id}, timeout=timeout,
                 request_id=request_id)


def live_reject_proposal(proposal_id: str, *, root: str = ".", timeout: float = 2.0,
                         request_id: str = "") -> dict[str, Any]:
    info, failure = _load_verified_session(root, timeout=timeout)
    if failure is not None or info is None:
        return failure or _failure("no_live_session")
    return _post(info, "/live/reject_proposal", {"proposal_id": proposal_id}, timeout=timeout,
                 request_id=request_id)


def live_read_scene(*, compact: bool = False, root: str = ".", timeout: float = 2.0) -> dict[str, Any]:
    info, failure = _load_verified_session(root, timeout=timeout)
    if failure is not None or info is None:
        return failure or _failure("no_live_session")
    query = parse.urlencode({"compact": "true" if compact else "false"})
    try:
        result = _request_json(info, "GET", f"/live/read_scene?{query}", timeout=timeout)
    except (OSError, TimeoutError, ValueError, error.URLError) as exc:
        return _failure("forward_failed", str(exc))
    result.setdefault("mode", "live_editor")
    return result


def live_stage_and_accept_add_entity(op: dict[str, Any], *, root: str = ".", timeout: float = 2.0,
                                     request_id: str = "") -> dict[str, Any]:
    """Stage ``op`` and accept it: two requests, each by an id derived from this call's ``request_id`` (given, or made
    here). The answer's ``request_id`` is the call's: retrying the call with it repeats each step, so the entity is
    never added twice; ``step_request_id`` is the step that answered, for ``request_status`` (#462 S3)."""
    bad = bad_request_id(request_id)
    if bad is not None:
        return bad
    call_id = request_id or uuid.uuid4().hex

    def answer(result: dict[str, Any]) -> dict[str, Any]:
        result = dict(result)
        if not result.get("request_id"):  # (nothing was sent: no call to retry or ask about)
            return result
        result["step_request_id"], result["request_id"] = result["request_id"], call_id
        if result.get("reason") == "outcome_unknown":
            result["message"] = (f"{result.get('message', '')} Retry this call with request_id {call_id!r}: it repeats "
                                 "each step and never adds the entity twice. request_status takes step_request_id.")
        return result

    stage = live_stage_proposal([op], root=root, timeout=timeout, request_id=step_request_id(call_id, "stage"))
    if stage.get("ok") is not True:
        return answer(stage)
    proposal = stage.get("proposal")
    dry_run = proposal.get("dry_run") if isinstance(proposal, dict) else None
    proposal_id = str(stage.get("proposal_id") or "")
    if not isinstance(dry_run, dict) or dry_run.get("ok") is not True:
        # It can't apply: say so (staging itself "succeeded"), and don't leave it in the editor's inbox.
        if proposal_id:
            live_reject_proposal(proposal_id, root=root, timeout=timeout,
                                 request_id=step_request_id(call_id, "reject"))
        return answer({**stage, "ok": False, "reason": "dry_run_failed",
                       "message": str((dry_run or {}).get("message") or "The change can't be applied to the live scene.")})
    if not proposal_id:
        return answer(_failure("invalid_live_session", "Bridge did not return a proposal id"))
    accepted = live_accept_proposal(proposal_id, root=root, timeout=timeout,
                                    request_id=step_request_id(call_id, "accept"))
    accepted.setdefault("proposal_id", proposal_id)  # if the editor wants a person to accept, it's waiting there
    if accepted.get("request_state") == "cancelled":  # (never accepted: don't leave it staged for someone to accept)
        withdrawn = live_reject_proposal(proposal_id, root=root, timeout=timeout,
                                         request_id=step_request_id(call_id, "withdraw"))
        accepted = {**accepted, "withdrawn": withdrawn.get("ok") is True}
        if not accepted["withdrawn"]:  # (the editor is still busy: say what is left behind)
            accepted["message"] = (f"{accepted.get('message', '')} Proposal {proposal_id} is still staged in the editor: "
                                   "withdraw it with live_reject_proposal before adding the entity again.")
    return answer(accepted)
