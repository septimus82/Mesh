"""AI proposals for Mesh Studio: changes from outside (an AI over MCP, a script) that a person reviews.

An outside tool sends a batch of ``engine.authoring`` changes over the loopback live-session
bridge (``engine.live_session_bridge``, the same transport the legacy editor uses).
Studio never applies them on its own:

- **Staging** checks the batch on a copy of the project, as of the revision the tool read
  (``base_revision_id``), and lists what it would change. A batch that can't apply is refused
  straight back to the tool with the reason. So is a base Studio can't compare with (F6, #422):
  a revision it no longer keeps (it keeps the last ``SNAPSHOTS_KEPT`` it was read at), one that
  isn't a revision, or (#462 R1) one read in another session: the revision number counts from 0
  again each time the project is opened, so a reading's identity is the number together with
  that opening's (``revision_id``: ``Project.session`` and ``revision``), and a bare number is
  refused (``revision_id_required``) because it can't be told apart. Comparing with today's
  project instead would hide the person's changes since, and the proposal could overwrite them
  without a conflict. Without a base the batch is checked against the project as it is now (its
  ``base_revision_id`` is then None: no base was verified). Its changes are kept
  as they were resolved there (#462 S1): each in the room it was previewed in and an object it
  named as the id that name had, so accepting it later writes where the preview did, not in the
  room open by then nor on another object that took the name.
- **Accept** (a person, in Studio) applies the batch to the open documents as one undo step.
  If the person changed the project since the tool read it, both sets of changes are compared
  property by property: separate edits (a painted floor, a new NPC) both survive; the same
  property changed both ways is a conflict, reported, and nothing is applied. Then (#462 S1) the
  batch is replayed on a copy of the project as it is now, and every value it would actually write
  is checked against what the person changed: an operation also writes values it was given that
  equal what the tool read (``move_entity(x=0, y=100)`` from (0, 0) writes x as well as y), which
  the first comparison can't see. Any of those over the person's change is a conflict too (with
  what the tool read there, what is there now and what it would write), and nothing is applied.
- **Reject** leaves the project as it was.

Memory (F10, #422): a waiting proposal keeps two whole-project copies, what the tool read (``base``) and the result
of its changes (``after``), for comparing with the person's edits when it is accepted. Once decided (accepted,
rejected or failed: ``Proposal.settle``) it needs neither, nor its changes: they are let go, and what the person and
the tool see stays (its id, status, summary, message, conflicts, the ids it created). A proposal in conflict is still
waiting and keeps them. At most ``PENDING_MAX`` wait at once (more are refused, ``too_many_pending``), and Studio
remembers the last ``HISTORY_KEPT`` decided ones (older ones are forgotten by it and by the bridge alike).

The same tools may also look at a play-test while it runs (D1, ``engine.runtime_debug``): a snapshot of the running
game, read on Studio's main thread, changing nothing. Starting and stopping a play-test for them is off until the
person allows it in Studio's AI panel, for this session only (``playtest_control``); it never saves or changes the
project, and Studio refuses while the person is in the middle of something. Playing the game for them (D2,
``engine.runtime_play``: moving the player, talking, choosing in conversations) is a separate permission
(``gameplay_control``), off until the person allows that too; the allowance to start play-tests doesn't include it.
"""

from __future__ import annotations

import copy
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from engine import authoring

Doc = dict[str, Any]
SNAPSHOTS_KEPT = 30
PENDING_MAX = 20  # proposals waiting for the person (pending or in conflict); more are refused until some are decided
LOOK_EVERY = 0.25  # s between two pictures of the running game
LOOK_REST = 10.0  # times what a look at a room took: how long the next waits, so that it's a tenth of the person's time at most
LOOKED = " An AI looked at "  # the note, after an error the person may not have read yet
LOOK_SHOWN = 120  # frames the play bar says an AI looked
HISTORY_KEPT = 100  # decided proposals remembered (for proposal_status and Studio's AI panel), each without documents
DECIDED = ("accepted", "rejected", "failed")
REVISION_ID = re.compile(r"[0-9a-f]{16}:(0|[1-9][0-9]{0,11})")  # (#462 R1) "<Project.session>:<revision>"


@dataclass
class Proposal:
    changes: list[Doc]
    title: str
    source: str
    base_revision: int
    base: Doc
    after: Doc
    summary: list[str]
    proposal_id: str = ""
    status: str = "pending"  # pending | accepted | rejected | conflict | failed
    message: str = ""
    conflicts: list[Doc] = field(default_factory=list)
    created: dict[int, str] = field(default_factory=dict)
    staged_at: float = field(default_factory=time.time)
    base_revision_id: str | None = None  # (#462 R1) the base the tool gave, verified; None: proposed with no base

    def settle(self, status: str, message: str) -> None:
        """Decided (``DECIDED``): its documents and changes are let go: replaced, never emptied in place, so nothing
        else holding the same objects (a revision snapshot, F6; the caller's changes) loses them."""
        self.status, self.message = status, message
        self.changes, self.base, self.after = [], {}, {}

    def view(self) -> Doc:
        return {"proposal_id": self.proposal_id, "title": self.title, "source": self.source, "status": self.status,
                "message": self.message, "summary": list(self.summary), "conflicts": list(self.conflicts),
                "base_revision": self.base_revision, "base_revision_id": self.base_revision_id,
                "created": {str(k): v for k, v in self.created.items()}}


class StudioAIHost:
    """The bridge's host for Mesh Studio (it duck-types the legacy editor's live-ops methods)."""

    host_kind = "mesh_studio"

    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.window = studio.window  # the bridge reads window.scene_controller for the current room
        self.proposals: list[Proposal] = []
        self._snapshots: dict[int, Doc] = {}
        self.bridge: Any = None
        self.playtest_control = False  # the person lets an AI start and stop play-tests (AI panel): this session only
        self.gameplay_control = False  # ... and, separately, play them: move, talk, choose (D2)
        self._debug_reads = 0
        self.looks = 0  # pictures of the running game an AI was given (the AI panel says so)
        self.look_shown = 0  # frames the play bar still says "An AI looked"
        self._look_again = 0.0  # (time.monotonic()) no look before then
        self.frames = 0  # Studio's, one an update
        from engine.runtime_play import PlayDriver  # noqa: PLC0415

        self.play = PlayDriver(studio)

    @property
    def project(self) -> Any:
        return self.studio.project

    # ------------------------------------------------------------------ bridge lifecycle
    def start(self) -> None:
        from engine.live_session_bridge import EditorLiveSessionBridge  # noqa: PLC0415

        # (#462 R2: Mesh Studio's own hold on the project, taken before it read it; without one the bridge takes it)
        self.bridge = EditorLiveSessionBridge(self, self.project.root, ownership=getattr(self.studio, "ownership", None))
        try:
            self.bridge.start()
        except BaseException:
            self.bridge = None
            raise

    def stop(self) -> None:
        self.play.cancel("Mesh Studio is closing")
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None

    def drain(self) -> None:
        self.frames += 1
        if self.bridge is not None:
            self.bridge.drain_pending()

    # ------------------------------------------------------------------ what the tool reads
    def read_live_scene(self, *, compact: bool = False) -> Doc:  # noqa: ARG002 - the bridge's read endpoint
        """The whole open project (unsaved edits included) and its revision, to base changes on; ``last_save``: how the
        person's last save went (``engine.project_save`` report, None before one), e.g. a save that needs recovery;
        ``last_reload``: how the last hot reload of the room went (``engine.scene_runtime.reload_check`` result, None
        before one), e.g. a scene refused and the running one kept."""
        docs = copy.deepcopy(self.project.all_documents())
        self._remember(self.project.revision, docs)
        rooms = {key: {"label": label, "path": path, "room": docs["rooms"][key]} for key, label, path in self.project.rooms()}
        scene_controller = getattr(self.window, "scene_controller", None)
        result = {"ok": True, "mode": "live_studio", "revision": self.project.revision, "revision_id": self.revision_id(),
                  "current_room": self.project.current,
                  "unsaved": self.project.is_dirty, "last_save": self.project.last_save_report,
                  "last_reload": getattr(scene_controller, "last_reload_result", None), "world": docs["world"],
                  "rooms": rooms, "player": docs["player"], "data": docs["data"], "items": authoring.items(self.project),
                  "quests": authoring.quests(self.project), "templates": authoring.templates(self.project),
                  "models": authoring.models(self.project)}
        if (why := authoring.items_error(self.project)) is not None:  # (no items listed because the file can't be read: said)
            result["items_error"] = why
        if (why := authoring.quests_error(self.project)) is not None:  # (likewise the quests)
            result["quests_error"] = why
        if (why := authoring.templates_error(self.project)) is not None:  # (and the templates)
            result["templates_error"] = why
        return result

    def revision_id(self) -> str:
        """The identity of the project as it is now (#462 R1): its revision in this opening of it. Another session (a
        restart, a crash) or another project never has the same one, though its revision number may be the same."""
        return f"{self.project.session}:{self.project.revision}"

    def _remember(self, revision: int, docs: Doc) -> None:
        self._snapshots[revision] = docs
        for old in sorted(self._snapshots)[:-SNAPSHOTS_KEPT]:
            del self._snapshots[old]

    # ------------------------------------------------------------------ staging
    def stage_proposal_payload(self, payload: Doc) -> Proposal | Doc:
        changes = payload.get("changes", payload.get("ops"))
        if not isinstance(changes, list):
            return {"ok": False, "mode": "live_studio", "reason": "invalid_change", "index": 0, "op": "",
                    "message": "A proposal needs its changes as a list."}
        title = str(payload.get("title") or "Changes from an AI").strip()[:80]
        source = str(payload.get("source") or "an AI").strip()[:60]
        waiting = len(self.pending())
        if waiting >= PENDING_MAX:  # (each one waiting keeps two copies of the project: F10)
            return {"ok": False, "mode": "live_studio", "reason": "too_many_pending", "pending": waiting,
                    "limit": PENDING_MAX, "message": (
                        f"{waiting} proposals are already waiting for the person in Mesh Studio (at most {PENDING_MAX} "
                        "can), so this one wasn't staged. Wait for them to be accepted or rejected (proposal_status "
                        "says), or withdraw ones that are no longer wanted, then propose again.")}
        found = self._base(payload.get("base_revision"), payload.get("base_revision_id"))
        if isinstance(found, dict):  # (refused: nothing staged, nothing in the person's inbox)
            return found
        base_revision, base, base_revision_id = found
        pinned: list[Doc] = []  # (#462 S1: as resolved here, so accepting it writes where this preview does)
        warned: list[str] = []
        try:
            before, after = authoring.dry_run(self.project, changes, base=base, pins=pinned, warnings=warned)
        except authoring.ChangeError as err:
            return {"ok": False, "mode": "live_studio", "reason": "invalid_change", "index": err.index, "op": err.op,
                    "message": str(err)}
        proposal = Proposal(changes=pinned, title=title, source=source, base_revision=base_revision,
                            base=before, after=after,
                            summary=[*authoring.summarize(before, after, self.project.root), *(f"Warning: {w}" for w in warned)]
                            or ["(no visible change)"],
                            base_revision_id=base_revision_id)
        self.proposals.append(proposal)
        self.studio.on_ai_proposal(proposal)
        return proposal

    def _base(self, revision: Any, revision_id: Any) -> tuple[int, Doc, str | None] | Doc:
        """``(revision, documents, revision_id)`` a proposal based on ``revision_id`` is checked against, or the
        refusal (F6, #462 R1): none given is the project as it is now (``revision_id`` None: no base verified); the
        current one is that too; an older one of this session is what the tool read then, if Studio still keeps it.
        Never another revision in its place, nor a revision of another session or project, nor a bare number (it
        can't say which session it was read in). The refusals never give the current ``revision_id``: a tool gets it
        by reading the project, with what the person has changed since."""
        current = self.project.revision
        if revision is None and revision_id is None:
            return current, copy.deepcopy(self.project.all_documents()), None
        if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int)
                                     or not 0 <= revision <= current):
            return {"ok": False, "mode": "live_studio", "reason": "invalid_base_revision", "base_revision": revision,
                    "revision": current, "message": (
                        f"base_revision must be a revision read_project gave (a whole number from 0 to {current}), "
                        f"not {revision!r}, so nothing was staged. Read the project again and propose against its "
                        "revision_id, or leave the base out to propose against the project as it is now.")}
        if revision_id is None:
            return {"ok": False, "mode": "live_studio", "reason": "revision_id_required", "base_revision": revision,
                    "revision": current, "message": (
                        f"A bare base_revision ({revision}) can't say which Mesh Studio session it was read in: the "
                        "project counts revisions from 0 again each time Studio opens it, so a revision read before "
                        "Studio was closed and opened again would pass for one of today's. Nothing was staged. Read "
                        "the project again (read_project) and pass its revision_id as base_revision_id; or leave both "
                        "out to propose against the project as it is now.")}
        if not isinstance(revision_id, str) or not REVISION_ID.fullmatch(revision_id):
            return {"ok": False, "mode": "live_studio", "reason": "invalid_base_revision",
                    "base_revision_id": revision_id, "revision": current, "message": (
                        f"base_revision_id must be a revision_id read_project gave, exactly as given, not "
                        f"{revision_id!r}, so nothing was staged. Read the project again and propose against its "
                        "revision_id.")}
        session, number = revision_id.split(":")[0], int(revision_id.split(":")[1])
        if session != self.project.session:
            return {"ok": False, "mode": "live_studio", "reason": "revision_from_another_session",
                    "base_revision_id": revision_id, "revision": current, "message": (
                        "These changes are based on a reading of another Mesh Studio session (Studio has been closed "
                        "and opened again since, or ended) or of another project, so what the person has changed since "
                        "can't be told: nothing was staged. Read the project again and propose against its "
                        "revision_id.")}
        if (revision is not None and revision != number) or number > current:
            return {"ok": False, "mode": "live_studio", "reason": "invalid_base_revision", "base_revision": revision,
                    "base_revision_id": revision_id, "revision": current, "message": (
                        f"base_revision_id {revision_id!r} names a revision this Mesh Studio session hasn't had"
                        if number > current else
                        f"base_revision {revision} and base_revision_id {revision_id!r} name different revisions") + (
                        ", so nothing was staged. Pass the revision_id read_project gave as base_revision_id (it needs "
                        "no base_revision with it).")}
        if number == current:
            return current, copy.deepcopy(self.project.all_documents()), revision_id
        if number in self._snapshots:
            return number, self._snapshots[number], revision_id
        revision = number
        return {"ok": False, "mode": "live_studio", "reason": "base_revision_unavailable", "base_revision": revision,
                "base_revision_id": revision_id, "revision": current, "message": (
                    f"Mesh Studio no longer keeps revision {revision}, which these changes are based on (it keeps the "
                    f"last {SNAPSHOTS_KEPT} it was read at), so nothing was staged: checked against the project as it is "
                    "now, they could overwrite what the person changed since without a conflict. Read the project "
                    f"again (it is at revision {current}) and propose against its revision_id.")}

    def stage_proposal(self, ops: list[Doc]) -> Proposal | Doc:
        """The legacy editor's signature: stage a bare list of changes."""
        return self.stage_proposal_payload({"changes": ops})

    # ------------------------------------------------------------------ decisions
    def accept_proposal(self, proposal: Proposal) -> Doc:  # noqa: ARG002 - the bridge's accept endpoint
        """Outside tools can't accept: the person in Studio decides."""
        return {"ok": False, "mode": "live_studio", "reason": "needs_person",
                "message": "Mesh Studio applies outside changes only when the person accepts them there."}

    def reject_proposal(self, proposal: Proposal) -> Doc:
        """Withdraw a proposal (the tool that made it may do this too)."""
        if proposal.status in ("pending", "conflict"):
            proposal.settle("rejected", "Rejected: nothing changed.")
            self._forget_old()
            self.studio.on_ai_decided(proposal)
        return {"ok": True, "mode": "live_studio", "status": proposal.status}

    def proposal_status(self, proposal_id: str) -> Doc:
        found = next((p for p in self.proposals if p.proposal_id == proposal_id), None)
        if found is None:
            return {"ok": False, "mode": "live_studio", "reason": "proposal_not_found", "message": (
                f"Mesh Studio has no proposal {proposal_id!r} (it remembers the last {HISTORY_KEPT} decided ones).")}
        return {"ok": True, "mode": "live_studio", "proposal": found.view(), "revision": self.project.revision}

    def accept(self, proposal: Proposal) -> Doc:
        """The person accepted: apply on top of whatever they have done since, unless it clashes."""
        if proposal.status not in ("pending", "conflict"):
            return {"ok": False, "reason": proposal.status}
        if self.project.revision != proposal.base_revision:
            ours = authoring.changes_between(proposal.base, self.project.all_documents())
            theirs = authoring.changes_between(proposal.base, proposal.after)
            clashes = authoring.conflicts(ours, theirs)
            if not clashes:  # (#462 S1: what replaying it now would write, not only what its preview showed)
                try:
                    now, replayed = authoring.dry_run(self.project, proposal.changes)
                except authoring.ChangeError as err:
                    proposal.settle("failed", f"Not applied: {err}")
                    self._forget_old()
                    return {"ok": False, "reason": "invalid_change", "index": err.index, "op": err.op,
                            "message": str(err)}
                clashes = authoring.overwrites(ours, authoring.changes_between(now, replayed), proposal.base)
            if clashes:
                proposal.status, proposal.conflicts = "conflict", clashes
                proposal.message = (f"Not applied: {len(clashes)} place(s) were changed both here and by the proposal. "
                                    "Nothing was lost; reject it and ask for a new one.")
                return {"ok": False, "reason": "conflict", "conflicts": clashes}
        try:
            result = authoring.apply(self.project, proposal.changes)
        except authoring.ChangeError as err:
            proposal.settle("failed", f"Not applied: {err}")
            self._forget_old()
            return {"ok": False, "reason": "invalid_change", "message": str(err)}
        proposal.created = dict(result["created"])
        proposal.settle("accepted", f"Accepted: {len(proposal.summary)} change(s). Undo takes them back.")
        self._forget_old()
        return {"ok": True, "created": proposal.created, "revision": self.project.revision}

    def _forget_old(self) -> None:
        """Only the last ``HISTORY_KEPT`` decided proposals are remembered, here and by the bridge."""
        decided = [p for p in self.proposals if p.status in DECIDED]
        for old in decided[:-HISTORY_KEPT]:
            self.proposals.remove(old)
            if self.bridge is not None:
                self.bridge.forget_proposal(old.proposal_id)

    def pending(self) -> list[Proposal]:
        return [p for p in self.proposals if p.status in ("pending", "conflict")]

    # ------------------------------------------------------------------ runtime debugging (D1)
    def debug_snapshot(self, events: int) -> Doc:
        """What the running play-test is doing (``engine.runtime_debug.snapshot``); ``sequence`` counts the reads."""
        from engine import runtime_debug  # noqa: PLC0415

        self._debug_reads += 1
        return runtime_debug.snapshot(self.studio, sequence=self._debug_reads, events=events)

    def debug_interaction(self, entity_id: str) -> Doc:
        """Why the player can or can't use ``entity_id`` now (``engine.runtime_diagnose``): read only, like a snapshot."""
        from engine import runtime_diagnose  # noqa: PLC0415

        return runtime_diagnose.diagnose(self.studio, entity_id)

    def debug_inspect(self, entity_id: str) -> Doc:
        """What ``entity_id`` is doing now, and why (``engine.runtime_inspect``): read only, like a snapshot."""
        from engine import runtime_diagnose, runtime_inspect  # noqa: PLC0415

        return runtime_diagnose.diagnose(self.studio, entity_id, runtime_inspect.inspect)

    def may_look(self) -> Doc | None:
        """Whether an AI may have a picture of this game, running or edited: None, it may. The one place that says so; a
        refusal (``{"ok": False, "reason", "message"}``) goes back to the AI as it is."""
        if self.pictures_allowed():
            return None
        return {"ok": False, "reason": "pictures_off", "message": (
            "The person doesn't let AI helpers see pictures of this game (Mesh Studio's AI panel; only they can change it). "
            "The words still work: ask again with picture=False.")}

    def pictures_allowed(self) -> bool:
        """The project's ``ai_pictures`` (config.json; on unless it says otherwise): as it was when Studio opened it or the
        person last clicked it (``Studio.toggle_ai_pictures``). The file changed since can only take it away: a No met there
        stays until the person clicks."""
        if self.studio._project_config().get("ai_pictures", True) is not True:
            self.window.engine_config.ai_pictures = False
        return self.window.engine_config.ai_pictures is True

    def debug_look(self, picture: bool) -> Doc:
        """The running play-test as the player sees it, and in words (``engine.runtime_look``). It changes nothing."""
        from engine import runtime_look  # noqa: PLC0415

        if self.studio.mode != "play":
            return {"ok": False, "mode": "live_studio", "reason": "not_playing", "message": (
                "Mesh Studio is editing, not play-testing: no game is running to look at. debug_start_playtest starts one (if "
                "the person allowed it), or ask the person to press Play (F4).")}
        refused = self.may_look() if picture else None
        if refused is not None:
            return {"mode": "live_studio", **refused}
        if (too_soon := self._too_soon()) and picture:
            return too_soon
        answer = runtime_look.look(self.window, picture=picture)
        if picture:
            self._look_again = time.monotonic() + LOOK_EVERY
        if "frame" in answer:
            self.looks, self.look_shown = self.looks + 1, LOOK_SHOWN
        from engine.runtime_debug import _scene  # noqa: PLC0415

        return {"mode": "live_studio", "scene": _scene(self.window, self.project), "frame_number": self.frames, **answer}

    def _too_soon(self) -> Doc | None:
        wait = self._look_again - time.monotonic()
        if wait <= 0:
            return None
        wait = math.ceil(wait * 10) / 10
        return {"ok": False, "mode": "live_studio", "reason": "too_soon", "wait_s": wait, "message": (
            f"Look again in {wait} s: each look halts Mesh Studio for the person, longer in a large room.")}

    def look_at_room(self, room: str, at: str, picture: bool) -> Doc:
        """A room as it is being edited, through the game's camera (``engine.studio_look``). It changes nothing."""
        if self.studio.mode == "play":
            return {"ok": False, "mode": "live_studio", "reason": "playing", "message": (
                "A play-test is running: debug_look shows it. look_at_room works while Mesh Studio is editing.")}
        refused = (self.may_look() if picture else None) or self._too_soon()
        if refused is not None:
            return {"mode": "live_studio", **refused}
        busy = self.studio._busy_for_ai()
        if busy:
            return {"ok": False, "mode": "live_studio", "reason": "studio_busy", "message": (
                busy + " Showing a room now would be in their way; try again once the person has finished.")}
        began = time.monotonic()
        try:
            answer = self.studio.look_at_room(room, at, picture=picture)
        finally:  # (one that failed halted Studio too)
            now = time.monotonic()
            self._look_again = now + max(LOOK_EVERY, LOOK_REST * (now - began))
        if "frame" in answer:
            self.looks += 1
            self.studio.say_an_ai_looked(answer["room"]["label"])
        return {"mode": "live_studio", "revision": self.project.revision, "unsaved_changes": bool(self.project.is_dirty), **answer}

    @staticmethod
    def pack_look(answer: Doc, asked: dict[str, str]) -> Doc:
        """``debug_look``'s answer as it is sent, its picture made: on the bridge's thread, so the game doesn't wait for it."""
        from engine import runtime_look  # noqa: PLC0415

        return runtime_look.pack(answer, **runtime_look.parse(asked))

    def debug_start_playtest(self) -> Doc:
        return self.studio.ai_start_playtest() if self.playtest_control else self._control_off("start")

    def debug_stop_playtest(self) -> Doc:
        return self.studio.ai_stop_playtest() if self.playtest_control else self._control_off("stop")

    def debug_act(self, request: Doc) -> Doc:
        """Start one bounded game action (``runtime_play``), if the person allowed AI play."""
        if not self.gameplay_control:
            return {"ok": False, "mode": "live_studio", "reason": "gameplay_control_off", "message": (
                "Mesh Studio hasn't allowed an AI to play (move, talk, choose), so nothing was pressed. The person can "
                "allow it in Studio (top bar: AI, then \"Let an AI play\"), for this session. Starting play-tests "
                "is a separate permission and doesn't include this.")}
        return self.play.start(request)

    def debug_act_status(self, action_id: str) -> Doc:
        return self.play.status(action_id)

    def debug_act_cancel(self, action_id: str) -> Doc:
        """Cancel an action (always allowed: it only lets go of the keys)."""
        if self.play.running is not None and self.play.running["id"] == action_id:
            self.play.cancel("the AI cancelled it")
        return self.play.status(action_id)

    @staticmethod
    def _control_off(what: str) -> Doc:
        return {"ok": False, "mode": "live_studio", "reason": "playtest_control_off", "message": (
            f"Mesh Studio hasn't allowed an AI to {what} play-tests, so nothing was done. The person can allow it in "
            "Studio (top bar: AI, then \"Let an AI start and stop play-tests\"), for this session; or ask them to "
            "press Play (F4) or Stop. debug_runtime_snapshot needs no permission.")}
