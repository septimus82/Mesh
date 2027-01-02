# Mesh MCP server

The Mesh MCP server exposes the engine to any [Model Context Protocol](https://modelcontextprotocol.io)
client (Claude Desktop, Claude Code, Cursor, …). Once connected, the AI can
inspect engine state, build content, and have its writes validated — the
foundation for "describe a scene and the AI builds it, you refine it in the
editor."

## Install

The `mcp` SDK is an *optional* dependency — the engine never requires it:

```bash
pip install -e .[mcp]
```

Mesh needs `mcp` 1.21.1 or newer; 2.x works too (it renamed `FastMCP` to `MCPServer`; the server takes either). Older
versions don't load beside a current `pydantic`. CI starts the server, lists its tools and calls one on the oldest
allowed version and on the newest.

If the server can't start, it says why on stderr (Claude Desktop keeps that in its log), and `mesh mcp install` and
`mesh mcp config` say the same: either the package is not installed, or it is installed but won't load, with the error
and the command that repairs it. That command names the Python that runs Mesh; paste it as it is. On Windows, if that
path needs quotes, there is one line for PowerShell and one for cmd.

A file `mcp.py`, or a package `mcp`, in the project's folder hides the real package from the server, which is started
there. The server names that file. `mesh mcp install` may not notice, because the `mesh` command doesn't look for modules
in the current folder.

## Quickstart

```bash
pip install -e .[mcp]
mesh mcp install
```

Fully restart Claude Desktop after the install command so it reloads the MCP
configuration.

`mesh mcp install` writes the Claude Desktop config for the current project. It
backs up any existing config to `claude_desktop_config.json.bak`, preserves other
servers, and overwrites only the `mcpServers.mesh` entry. If the `mcp` package is missing or broken, it still writes
the config, and says that the server can't start until you do what it says.

## Editing a project together with Mesh Studio

These tools use **the same operations Mesh Studio uses** (`engine/authoring.py` over
`engine/project_ops.py`), so a change made by an AI, by a person in the Studio, or with the
`mesh author` command is validated the same way and produces the same documents. They work the
same for any MCP client.

| Tool | Purpose |
| --- | --- |
| `authoring_operations` | Every operation (`place_prefab`, `rename_entity`, `set_dialogue_text`, `add_line`, `set_choice`, `set_show_when`, `paint_tiles`, `add_room`, `link_rooms`, …) with its settings and what it does. Generated from the engine, so it is never out of date. |
| `read_project(root)` | Every room with its objects and map. If Mesh Studio has the project open, this is what the person sees now (unsaved edits included), with a `revision_id` to base proposals on (and `revision`, its number in this Studio session). It also includes `last_save`, the person's last save (F3), and `last_reload`, the last hot reload of the room (F7: a refused scene and why, `null` before one; see [debug_diagnostics.md](debug_diagnostics.md#scene-hot-reload-f7)). |
| `propose_changes(changes, title, base_revision_id, root)` | Send a batch to the Mesh Studio that has the project open. The person reviews it (top bar **AI**) and accepts or rejects it. Invalid batches are refused at once, with the change and the reason. At most 20 proposals wait for the person at once; more are refused (`too_many_pending`) until some are decided (F10, [reviews/f10_proposal_memory.md](reviews/f10_proposal_memory.md)). |
| `proposal_status(proposal_id, root)` | `pending`, `accepted` (with the ids it created), `rejected` or `conflict`. |
| `withdraw_proposal(proposal_id, root)` | Take back a proposal that is still waiting. |
| `request_status(request_id, root)` | What became of a request that answered `outcome_unknown`: `queued`, `started`, `finished` (with its `result`) or `cancelled` (#462 S3, below). |
| `apply_changes(changes, root, dry_run)` | Change the project files (all or nothing), or preview with `dry_run`. **If Mesh Studio has the project open, the batch is proposed there instead:** files are never written behind the person's back. |

**When it can't be told whether Studio has the project open (F1):** the project has a session record (`.mesh/live_session.json`) that can't be read or verified. For example, Studio didn't answer, timed out, or answered for another session or folder. In that case these tools write and create nothing, and they don't offer the files as current. They answer `reason: "studio_session_uncertain"`, with `problem` (why), `discovery` (the record's path) and what to do:

- **Studio is open:** make sure it's responding, then try again.
- **Studio isn't running:** open the project in Mesh Studio once, which replaces its leftover record, or remove the record with `mesh author recover --project <the record's project folder>` (it removes only that project's record, and only while nothing has that project open). Then try again.

**One editor owns a project at a time (#462 R2).** Whoever writes a project owns it while it does: Mesh Studio from before it reads the project until it has closed, and a tool writing the files directly for that one write. Ownership is an operating-system lock on `.mesh/owner.lock`, held by the running process, so it works across processes and is gone the moment its process is, however it ended. What follows:

- **A second Mesh Studio on the same project is refused** with a message, before it opens a window. The first one's session record and unsaved work are untouched, and closing the second changes nothing: changes still go to the first for review.
- **A Studio that crashed** no longer owns the project, but its session record stays. The answer is still `studio_session_uncertain`, and says that no editor has the project open now. Nothing is written until an editor opens the project (that replaces the record) or `mesh author recover` removes it. `recover` owns the project while it does so: if an editor has the project open, it removes nothing.
- **A Studio that is running but can't be confirmed** (frozen, or its record damaged) still owns the project. The answer says so, and says not to delete its record.
- **A Studio with its live session turned off** (`MESH_STUDIO_NO_AI_BRIDGE`), or one still starting, owns the project with no record: `problem: "owned_without_session"`. Nothing is written or read as current.
- **A direct write owns the project** from before it reads the files until they are saved. A Studio opened meanwhile waits a moment for it and then opens on the files as written. If a Studio got there first, the write is refused (`studio_open`); if another tool is writing, `project_busy`.
- **The `mesh` commands that write a project's files** (`place-npc`, `scene ...`, `world add-scene` and the others in `mesh_cli/write_guard.py`) own the project of every file they write, found the way the command finds it: the path as given, or looked up in the content roots. That holds from any current folder: a command run inside one project that writes another owns the other, and is refused if it is open (#887). A plan command (`place-npc`, `add-puzzle`, `edit-scene`, `new-scene`) keeps its undo backup and history in the current folder's `.mesh`, so one run outside the project of the file it would change is refused, with nothing written (S12b).

**When another editor (not Mesh Studio) has the project open:** the file-writing tools (`apply_changes`, `apply_ops`, `create_scene`) and `read_project` refuse with `reason: "other_editor_open"`. That editor's unsaved edits aren't in the files, and it takes no proposals. To go on, close it, or open the project in Mesh Studio.

Only a project with no session record at all, and no owner, is changed directly, and `apply_changes` owns it while it writes. A proposal that fails is never written to the files instead.

**When Studio is busy (#462 S3):** each request waits for Studio's main thread, up to about 5 s. Every change has a `request_id` in its answer. Two answers mean the deadline passed, and they mean different things:

- **`reason: "timeout"`:** Studio hadn't started the change. It was cancelled: it never ran and never will, and nothing changed. It's safe to send again.
- **`reason: "outcome_unknown"`:** Studio started the change but hadn't finished it, or its answer was lost. It may still change the project. Ask `request_status` with the `request_id` before sending it again. Studio remembers ended requests for 10 minutes (at most 200).

**Retrying safely:** `propose_changes`, `apply_changes`, `withdraw_proposal`, `debug_start_playtest`, `debug_stop_playtest`, `debug_play_action` and the legacy `live_*` tools take an optional `request_id` (1-64 letters, digits, `-` or `_`). Sending the same one again is the same request, so it is done at most once, and the retry gets the first one's answer. Over HTTP the header is `X-Mesh-Request-Id`. A cancelled request stays cancelled, so retry it with a new id. The states and the rules for them are in `engine/live_session_bridge.py`.

On Windows, a refused connection can take about 2 s to report. A client that waits only 2 s (the legacy `live_*` tools) may then answer `outcome_unknown` when no editor is listening. That errs on the safe side: `request_status` answers `request_not_found`.

**When writing the files fails (F3):** the files a batch changes are saved together: every one or none. If writing one fails (a full disk, a locked file), the ones already written are put back. `apply_changes`, `apply_ops` and `mesh author apply` then answer `reason: "save_failed"`, and the batch is not kept anywhere: apply it again. Its `save` report gives:

- `stage` (`validate`, `serialize`, `stage`, `commit` or `rollback`) and `reason`;
- `documents`, each with its `path`, `kind`, whether it `existed` and its `result` (`saved`, `restored`, `not_written` or `needs_recovery`);
- `committed`, `restored` and `outside_change_backups`.

If a file couldn't be put back, `recovery_required` is true and `needs_recovery` lists each such file with:

- its `problem`: `put_back_failed`, or `changed_after_save` when another program changed it after Mesh wrote it, in which case it is left as that program wrote it;
- its previous version's path (`original`);
- what to do (`action`). The reason codes are listed in [docs/reviews/f3_recoverable_saves.md](reviews/f3_recoverable_saves.md). `read_project` on an open Studio includes `last_save`, the report of the person's last save, so an AI can see that a save failed.

A batch is a list of changes:

```json
[
  {"op": "place_prefab", "prefab": "person", "x": 448, "y": 224},
  {"op": "rename_entity", "entity_id": "@0", "name": "Sexton"},
  {"op": "set_dialogue_text", "entity_id": "Sexton", "text": "Who goes there?"},
  {"op": "set_show_when", "entity_id": "Sexton", "require": "lantern_lit", "forbid": ""}
]
```

- **`room`**: each change can name a room (room keys come from `read_project`); the default is the current room. A room key names one room for the whole Studio session. A room made again after an undo, with the same name, gets a new key (`cellar_2`), so a proposal for the old room never changes the new one (#462 S4). Read the project again for the new key.
- **`entity_id`**: takes an object's id or its unique name, the id first. Every tool that names an object (`inspect_entity`, `read_dialogue`, `delete_entity`, `set_behaviour_params`, `debug_interaction`, `debug_inspect`, these changes) resolves it the same way: an id is found before a name, so an object only *called* like another's id is reached by its own id; a name that two objects have is refused, naming both (use an id). Two objects with one *id* (an older room) are refused whichever way they are named (by the id or by either name), by every tool, including a live proposal in the old editor and Studio's Delete, Copy and drag: a change by that id would reach both, or the wrong one. The refusal names both and the one step that works: the change `{"op": "give_entity_new_id", "index": N}` (`apply_changes`; N is the object's place in the room's list of objects, shown in the message) gives that object an id of its own and changes nothing else; by hand, change that object's `"id"` in the room's file. The old editor changes an object by its name: when another object has that name too, the proposal is refused rather than reaching the first. Renaming an object to another's id is refused.
- **`@N`**: the id of the object made by change `N` of the same batch, counting from 0.
- **All or nothing:** a batch applies completely or not at all, and is one Undo step in the Studio.

**Revisions and conflicts.** Pass the `revision_id` you read as `base_revision_id`:
- If the person changed other things since you read, both sets of changes survive (they paint the floor while you add an NPC).
- If you both changed the same property, Studio reports a conflict, applies nothing, and the person's version stands. Read again and propose anew.
- **Studio keeps only the last 30 revisions it was read at.** If yours is no longer kept, the proposal is refused with `reason: "base_revision_unavailable"` and the current `revision` number. Nothing is staged, and it is never compared with a newer revision instead (F6), because that would hide the person's changes since. Read again and propose against the new revision.
- **A `base_revision_id` that isn't one read_project gave** (not a string as given, or naming a revision this session hasn't had) is refused with `reason: "invalid_base_revision"`.
- **A revision of another Studio session or project is refused** (`reason: "revision_from_another_session"`, #462 R1). Revision numbers start again at 0 each time Studio opens a project, so revision 0 read before Studio was closed and reopened (or crashed) is not today's revision 0. `revision_id` carries the session as well as the number, so it can't pass for another session's. Read again and propose against the new `revision_id`.
- **A bare `base_revision` number is refused** (`reason: "revision_id_required"`), current or not: it can't say which session it was read in. This is a change for clients written before #462 R1: read `revision_id` and send it as `base_revision_id` (the CLI: `mesh author propose --base-revision-id`). A `base_revision` sent with it must name the same revision.
- No refusal includes the current `revision_id`: you get it by reading the project, with what the person has changed since.
- **Without a base,** the batch is checked against the project as it is now. Its `proposal.base_revision_id` is then `null`: no base was verified.

**No MCP?** `mesh author ops | read | apply | propose | status` does the same from a command line, with JSON in and out.

**Older tools.** `apply_ops` still takes its operation types. On a Mesh Studio project, `add_entity_from_prefab`, `delete_entity`, `set_behaviour_params` and `paint_tiles` now go through this same validated path (and become a proposal while Studio is open). `set_behaviour_params` gives the object the behaviour if it lacks it and sets each setting, the same way alone, in a batch, as a proposal and on the files: an object value is MERGED into the setting's current object at every depth (`{"dialogue": {"speaker": "Captain"}}` changes the speaker and keeps the conversation), a list or plain value replaces the setting, and several of them on one new behaviour in one batch work (later ones see the earlier). Adding or setting a behaviour starts from what the object has in the game: an object placed from a prefab keeps the prefab's behaviours and settings (the shared player too, through `apply_changes`; the room-file path refuses it, since a room only says where the player starts). Every operation that changes an object (`add_line`, `set_conversation`, `set_show_when`, `set_trigger_zone`, `set_campfire` and the rest) starts from what the game gives it, prefab and own words included. A conversation kept on the object itself (`dialogue` on the object, what `mesh plan` writes) is the current value a partial change merges into, and the game, `read_dialogue` and `inspect_entity` show the same one afterwards. A null inside a patch is refused (give the whole setting again without the line, with `set_behaviour_param`). To replace a whole object setting, use the authoring operation `set_behaviour_param` (singular), which replaces. A batch of only Studio-able operations is all or nothing; a batch with one Studio can't take (a quest, a cutscene, the world) runs each operation on the files, and one that fails doesn't stop the others. `set_world_start` takes only a `start_scene` the world lists, as `set_start_room` does: any other name is refused with that op's message, and nothing is written (`""` still clears it). The `live_*` tools serve the legacy editor. Against Mesh Studio, `live_accept_proposal` is refused, because only the person accepts.

## Debugging a running play-test

Three tools let an AI see the game running in a Mesh Studio play-test, read from the running game itself rather
than the files. Details, the refusals and a whole recorded session are in
[runtime_debugger.md](runtime_debugger.md).

| Tool | Purpose |
| --- | --- |
| `debug_runtime_snapshot(events, root)` | The room running, the player's position, flags, counters, quests, this play-test's events in order, and errors the engine caught. While Studio is editing, `status: "not_playing"`. Changes nothing; needs no permission. |
| `debug_look(width, box, picture, root)` | A picture of the running game as the player sees it (an image the client shows its model), and the same moment in words: which objects are on it, with their boxes in the picture's own px (in a 2D room, one with a `collision_poly` has that shape's box; an HD-2D room's buildings aren't listed), the conversation, messages and panels on screen, a cutscene or a door's fade. `width`: 320 to 1280 px, 960 unless said (960 x 540 costs a Claude model about 700 tokens, 640 x 360 about 300). `box`: only that part, as sharp as the game drew it. Only the game itself: nothing of Studio or the desktop; no file is written and no picture is kept. It changes nothing in the game; Studio shows the person for two seconds that an AI looked. Allowed unless the person has turned pictures of this project off (below). |
| `look_at_room(room, at, width, box, picture, root)` | The same for a room as it is being **edited**, unsaved changes included: a picture through the game's camera, without HUD, panels and grid, its objects and (HD-2D) its structures with their boxes. `room`: its key or name, or none for the one open. `at`: `player_start`, an object, a structure, or `[x, y]` px. The same room gives the same picture, so before and after a change can be compared. What the game's flags hide at its start is hidden, its clock stands at 0 and its day at the start hour. `hd2d_error`: why an HD-2D room was drawn flat (a model that can't be read). Nothing is changed; Studio pauses for a moment (about 0.1 to 0.3 s in the starter rooms, `picture=False` nearly as long) and says that an AI looked. Refused while a play-test runs or the person is typing, dragging or moving the view, and until ten times the last look's pause has passed (`too_soon`, with `wait_s`). |
| `debug_start_playtest(root)` | Play, as Studio's Play (F4) does. It is refused (`playtest_control_off`) until the person allows AI play-test control in Studio's AI panel, for that session. It is also refused (`studio_busy`) while they are typing, dragging or answering a question. Never saves. |
| `debug_stop_playtest(root)` | Stop, back to editing the project as the person left it. Needs the same permission. Refused (`person_playing`) once the person plays in a play-test the AI started and may play. |
| `debug_interaction(entity_id, root)` | Why the player can or can't use one object now: `how` (interact or touch), `available` (usable now), `blocking` (the first condition that fails), every condition `observed` with its values, the flags involved and where the project sets them, a conversation's choices (`conditions_met` apart from `selectable_now`), a touch door's rules (`on_contact`: walking into it would use it), and what is `not_analysed`. Read-only; needs no permission. See [interaction_debugger.md](interaction_debugger.md). |
| `debug_inspect(entity_id, root)` | What one character (or the player) is doing now, and why: `waits` (the game paused or over, hidden, frozen), `player_m`, and its `behaviours`, each with `doing` in words and the numbers behind it: why an enemy stands still, a blow under way and its time left, the last blow and why it missed somebody or did nothing (`no_damage`), the last 5 blows its Health took (`came`, `after_defence`, `guard`, `took`, at `at_s` against `now_s`). A behaviour that tells nothing of its own shows its plain `fields`. At most 20 KB. Read-only; needs no permission. See [ai_playtesting.md](ai_playtesting.md). |
| `debug_play_action(action, direction, frames, choice, until, hold, look, root)` | Play the running play-test with the player's own controls, one bounded action at a time: `move` (a direction for 1 to 120 frames), `interact`, `advance` (a conversation's next line), `choose` (one of its choices), `attack`, or `wait` (1 to 600 frames without a key). `until` ends a move or a wait when someone is hit, a conversation opens or another room is there; `hold` keeps a play-test the AI started standing still until its next action; `look` adds the picture and words of `debug_look`. Returns where the player went, the conversation, and a snapshot. A separate permission, off until the person allows AI play in the AI panel. See [ai_playtesting.md](ai_playtesting.md). |

## Other MCP Clients

The server speaks MCP over **stdio**, so any MCP client can launch it directly.
For clients other than Claude Desktop, print the config snippet for this project:

```bash
mesh mcp config
```

That prints JSON in this shape:

```json
{
  "mcpServers": {
    "mesh": {
      "command": "C:/path/to/python",
      "args": ["-m", "engine.mcp_server.server"],
      "cwd": "C:/path/to/Mesh"
    }
  }
}
```

Run `mesh mcp config` from the project root so the generated `cwd` lets the
read/action tools resolve `scenes/`, `assets/prefabs.json`, etc. relative to the
right place.

## Tools

Read (the AI's eyes):

| Tool | Purpose |
| --- | --- |
| `list_scenes` | List scene files under `scenes/`. |
| `read_scene` | Parse a scene + entity-count summary. |
| `list_entities` | List a scene's entities as compact summaries (name, tag, pos, behaviours). |
| `inspect_entity` | Return one entity in full detail (summary + behaviour_config + raw entity). |
| `list_lights` | List a scene's lights with their `index` and key fields. |
| `list_quests` | List quest definitions (`id`, title, stage count) from `assets/data/quests.json`. |
| `inspect_quest` | Return one quest in full detail (stages + raw quest). |
| `read_dialogue` | Return an entity's dialogue block (keyed on the entity `id`, or its unique `name`). |
| `read_world` | Return the world graph: `start_scene`/`start_spawn`, scenes, links. |
| `read_tilemap` | Return a scene's tilemap: layers (name/z), per-layer tile arrays, collision layer. |
| `list_prefabs` | List prefabs (`id` + `display_name`) from `assets/prefabs.json`. |
| `list_behaviours` | List every registered behaviour. |

The inspect tools key on whatever identifier the matching action op uses, so the
AI can build, list what's there, inspect one in detail, then refine it precisely:
`list_entities`/`inspect_entity` on the entity `id` or its unique `name`, the id first (matching `delete_entity`,
`set_behaviour_params`); `list_quests`/`inspect_quest` on the quest `id` (matching
`edit_quest`, `update_quest_definition`, `delete_quest_definition`); and
`list_lights` on the light `index` (matching `update_light`, `delete_light`).
`read_dialogue` keys on the entity `id` or unique `name` (matching `edit_dialogue`), `read_world`
on the `world_path` (matching `add_world_scene`/`link_world_scenes`/
`set_world_start`), and `read_tilemap` on the `scene_path` (matching
`paint_tiles`). The **build → inspect → refine** loop is now closed
symmetrically for entities, quests, lights, dialogue, world, and tilemaps — every
write surface has a structured read counterpart.

Action (the AI's hands), wrapping `engine.ai_ops.AIOps`:

| Tool | Purpose |
| --- | --- |
| `create_scene` | Create a scene from a template. It never replaces anything: a name already taken (a file, folder or link), an unknown template or a failed write answers `ok: false` naming the path, with `data.reason` `already_exists`, `unknown_template` or `write_failed` (F14). |
| `add_entity_from_prefab` | Place a prefab instance into a scene. |
| `list_op_types` | List every batch operation with its required/optional fields. |
| `apply_ops` | Run a batch of operations (the full 23-op surface) in one call, then validate. |

`apply_ops` is the cost-and-capability lever: instead of one chatty tool call
per change, the model sends the whole batch (e.g. create a scene + place several
entities + set behaviours) in a single request. It returns a per-operation
result list (each echoing its `type` and `ok`/`message`) plus a `validation`
verdict, so the model gets immediate, structured feedback on whether the batch
left the content valid — and can self-correct in one more shot. Per-op failures
are isolated: one bad operation does not abort the rest. Call `list_op_types`
(or read the `mesh://overview` resource) to see the available operations and
their field shapes.

Safety:

| Tool | Purpose |
| --- | --- |
| `validate_scene` | Validate a room of the project at `root` (a path relative to `root`, or absolute), or with no `scene_path` every room of its world and its cutscenes (`data.checked` lists them; with no room to check, `ok` is false and the message says nothing was checked). The project is `root` whatever the working folder is. |
| `playability_check` | Advisory self-verify: does the scene *feel* playable? |

`playability_check(scene_path)` is the advisory self-verify tool the AI can call
after building, to confirm a scene is actually playable rather than just valid.
It resolves prefab references (so both AI-placed inline entities and
`prefab_id`-referenced ones are seen) and returns WARNINGS, never hard failures —
a valid-but-incomplete scene still saves. It checks for: a tagged `"player"`
with `CameraFollow` (camera follows), and at least one enemy (`EnemyAI` or
`ChaseTarget`) whose `target_tag` matches the player's tag (something can chase
the player); it also advises when the only chaser uses `ChaseTarget` in a
tilemap-less scene (no nav grid, so the chase is inert — prefer `EnemyAI`).
Returns `{ok, scene_path, warnings, summary{has_player, player_has_camera,
enemies_targeting_player}}` where `ok` is simply "no warnings" (not an error).

**Pictures are the person's choice, for each project.** Studio's AI panel has "AI helpers may see pictures of this game", on
unless someone turns it off; it is kept as `ai_pictures` in the project's `config.json`. Off, `debug_look` and `look_at_room`
answer `pictures_off` and still tell everything in words with `picture=False`. No tool or operation changes it, and while Studio
is open a changed file can only turn it off, never on: a No that Studio has met there stays until the person clicks. Turned on
again, the key is gone from the file; while it says No, a Mesh from before this setting doesn't open the project. (An AI that may write any file on the computer can edit `config.json`
like any other; that is its own client's permission.)

Runtime debugging: `debug_look`, `look_at_room` (a room being edited), `debug_runtime_snapshot`, `debug_interaction`, `debug_inspect`, `debug_start_playtest`, `debug_stop_playtest`
and `debug_play_action`; see
[Debugging a running play-test](#debugging-a-running-play-test).

## Resource

`mesh://overview` — a compact briefing (scenes, prefabs, behaviours, and the
operation surface) so a freshly-connected model is immediately fluent in both
what the engine contains and what it can do.

It also includes two keys that brief the model on *how* to assemble a playable
scene, not just what exists:

- `scene_templates` — the list of template names `create_scene` accepts,
  enumerated live from the scaffold registry (`engine/tooling/scaffold.py`) so it
  can't drift from what the tool supports.
- `playable_scene_recipe` — a short, ordered recipe (create a scene, add the
  `player` prefab which already carries `CameraFollow` + tag `"player"`, add at
  least one enemy such as `chaser_enemy`, then validate) using only existing
  tools and prefabs, so the model knows the playable pattern at connect time.

## Architecture

The tool **logic** lives in [`engine/mcp_server/tools.py`](../engine/mcp_server/tools.py)
as plain, dependency-free functions returning JSON-serialisable data — fully
unit-tested in [`tests/test_mcp_server_tools_contract.py`](../tests/test_mcp_server_tools_contract.py)
without a live client or the `mcp` SDK. The thin FastMCP wiring and stdio entry
point live in [`engine/mcp_server/server.py`](../engine/mcp_server/server.py),
which imports `mcp` behind a guard. The tools reuse the engine's existing AI
operations, loaders, and validators — the server is a *wire*, not a rewrite.
