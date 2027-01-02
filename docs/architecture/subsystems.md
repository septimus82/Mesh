# Where things are owned: the subsystem index

Use this to find the subsystem a change belongs to and where to start, without reading half the repository. What Mesh
can already do, and how to turn it on, is in [docs/capabilities.md](../capabilities.md); this file says where that code
lives and who owns each decision.

- **The module lists live only in [tooling/subsystems.json](../../tooling/subsystems.json):** every module in `engine/`,
  `mesh_cli/` and `mesh_net/` belongs to exactly one subsystem there. This file names owner modules and entry points,
  never every file. `tests/test_layer_boundaries.py` fails on a module in no subsystem or in two;
  `tests/test_subsystem_index.py` fails when a section and the JSON disagree, or a name below no longer exists.
- **Layers** (TD3-T0b, the target; `tests/test_layer_boundaries.py` enforces some of it today): a subsystem may import
  a lower layer, never a higher one or one in its own layer. `export_build` and `cli_verify` may import each other.
  "Upward today" lists the imports that break this (lazy ones included) and the slice that removes them.
- **Counts** in this file ("Upward today", sites, names, copies) are a snapshot measured at 3dda7524 with this map;
  nothing keeps them current. The rules and the names are checked, the numbers are not.

| Layer | Subsystems |
|---|---|
| 16 | `cli_verify`, `studio`, `legacy_editor` (the front-ends) |
| 15 | `mcp` |
| 14 | `net`, `export_build` |
| 13 | `public_api` |
| 12 | `authoring` |
| 11 | `runtime` |
| 10 | `console` |
| 9 | `ui` |
| 8 | `monster`, `input` |
| 7 | `behaviours_events` |
| 6 | `state_save` |
| 5 | `hd2d` |
| 4 | `audio`, `render2d`, `environment` |
| 3 | `entities` |
| 2 | `ownership`, `mods` |
| 1 | `project_content` |
| 0 | `infra` |

- **Everywhere:** the `GameWindow` is the service locator. At 3dda7524, about 1,900 `getattr(window, "<name>")` sites
  reach 283 attribute names, and 17 of those names are read but never defined (T2b). An attribute you add is invisible
  to imports and to mypy, so grep the string before you rename one.

## Project & content (`project_content`)

- **Owns:** which project is open and where its files are: the root rule, config, content roots, the content index,
  bundled engine files, recents, and the rule for Mesh's per-user folders (`engine.user_dir_guard`: `user_data_dir` and
  the overrides an automated run must set; `engine.projects.user_data_dir` is the same function, T3f). The config
  loader's no-console log (`engine.startup_errors`) takes its folder from there, so loading config never imports the
  project switch.
- **Start here:** `engine.project_context` (which project: the rule and the only writer of the selection), then
  `engine.paths`, `engine.repo_root` (bundled engine files; the old resolver names), `engine.config`. Called from
  outside: `engine.project_context.current` / `select` / `owner_of`, `engine.paths.resolve_path`,
  `engine.paths.get_content_roots`, `engine.paths.on_project_changed`, `engine.repo_root.get_repo_root` (alias),
  `engine.repo_root.project_of` (alias), `engine.config.load_config`.
- **Depends on:** `infra`. Upward today: state_save 3, runtime 1 (T2a); entities 2, authoring 1, hd2d 1 (T2c, T3f);
  environment 1 (T3b). T3f removed `engine.singletons`' reads and resets of four other modules' caches
  (behaviours_events 3, legacy_editor 1): it resets only what it owns, the RNG and the log-once memory.
- **Known split ownership:**
  - Which project: one rule, `engine.project_context` (T2a-1). Its precedence is in its docstring: an explicit folder,
    then the selection (`MESH_REPO_ROOT`, written by a launch or a main-menu switch), then the walk-up from the current
    folder, then the current folder; `base()` puts the pinned config's folder first. The old names are one-call aliases
    (`tests/test_project_context.py` fails on one that grows a rule): `engine.repo_root.get_repo_root` / `find_repo_root` /
    `project_of` / `nearest_project_root` / `is_project_root`, `engine.paths.project_root`,
    `engine.project_ownership.owner_of` / `ownership_root` / `project_root`, `engine.game_launch.resolve_project_root`
    (the folder a caller named). Not an alias, on purpose: MCP's `_root_path` (the folder a tool is given). Only
    `project_context.selection` reads `MESH_REPO_ROOT`. Four things stay apart: selection (`current`), content (`base`,
    then `engine.paths.get_content_roots`), save location (`base()`) and lock ownership (`owner_of`): a lock shared with
    another folder never moves a project's content or saves. What a command says when there is no project here is
    `project_context.no_project_here` (`mesh play`, `mesh doctor`) and `not_a_project` (`mesh edit`): the same rule.
  - Where the selection is written: only `project_context.select` (`source="launch"`: pins it; `"switch"`: the main menu;
    `"default"`: the web runtime), `selected` (a scoped override, `run_game(project_root=)`) and `deselect`; the folder only
    by `project_context.working_in`. `tests/test_project_context_contract.py` fails on a new raw write of
    `MESH_REPO_ROOT` or `_LAUNCHED_PROJECT_ROOT`, or a new `chdir`, and on a stale allowlist row (the headless server's
    disposable room and developer demo scripts are named there with their reasons). The config pin stays in
    `engine.paths` (with the content-root caches it resets), which passes its folder to `project_context.base(pinned)`. The editing project of `project_ops.in_project` is `project_context.editing`.
  - Atomic JSON writes: `engine.json_io`, its wrapper `engine.persistence_io`, and `engine.editor.persistence_utils`.
- **Do not:** switch projects by setting `MESH_REPO_ROOT` yourself. The switch is
  `engine.projects.switch_project` (`GameWindow.switch_project`; the main menu's `_apply_project_root` only calls it and shows
  the result; it sits in `engine.projects` because a module of its own joined the import cycle) plus
  `engine.game.GameWindow.on_project_switched`; state cached per project registers with
  `engine.paths.on_project_changed`.

## Project ownership & write guards (`ownership`)

- **Owns:** one writer per project across processes (an OS lock), and which files a CLI command writes.
- **Start here:** `engine.project_ownership`, `mesh_cli.write_guard`. Called from outside:
  `engine.project_ownership.acquire`, `engine.project_ownership.owner_of`, `engine.project_ownership.ownership_root`,
  `engine.project_ownership.Ownership.owns`, `mesh_cli.write_guard.own_for_write`.
- **Depends on:** `project_content`, `infra`. Upward today: cli_verify 2 (TD4: `write_guard` uses `engine.tooling`).
- **One owner function:** whose lock a path takes is `engine.project_ownership.owner_of` (the nearest `config.json`
  project, else the nearest `packs/` folder, else none; #917 D1). `ownership_root` is it, or the folder itself outside
  any project. Every acquirer (Studio, `mesh edit`, the live bridge, `engine.authoring_session`, `mesh saves import`,
  `mesh new --force`, MCP, `mesh ai`, console AI, the write guard, doctor) passes `ownership_root(...)`, and
  `Ownership.owns` asks `owner_of`: `tests/test_ownership_acquire_contract.py` and `tests/test_ownership_matrix.py`
  hold that. A lock never moves content or saves: `saves import --project Q` still writes Q's saves. Live-session lookups
  (`engine.mcp_server.live_session_client`) look for an explicit root's session record at its own project
  (`engine.repo_root.nearest_project_root`: an unlisted packs/-only Q1 in P is its own, so P's Studio is never Q1's
  session) and ask `owned()` about `owner_of(root)`, so Q1 with P open is refused as owned, not proposed into P.
  `MESH_REPO_ROOT` applies only when the root is empty: `"."` is the current folder, which a tool's files and lock follow
  (T2a-1 fixed this: with the MCP server's cwd A and `MESH_REPO_ROOT=B`, a default-root call used to look for B's session
  and could propose A's changes into B's Studio).
- **What is left outside #917's one-owner rule (owner decisions D-6 and D-8, T1c-2, are in the next list):**
  - `engine.project_ownership.project_root` (config.json only) is not an ownership answer: it stays for content
    checks (the base folder in `engine.console_runtime.handlers_ai`, the main-menu nesting check).
- **Decided (T1c-2, owner 2026-12-16):**
  - A packs/-only folder outside a project (a shared content root `S` that a project `P` lists) is its own project and
    owns itself: writers into it take `S`'s lock, and Mesh Studio on `P` never owns its files (its save is refused: "a
    separate content root outside the project held"). So Studio on `P` doesn't block a CLI write into `S`; it can't
    overwrite it either. No multi-root ownership.
  - A folder in no project (no `config.json`, no `packs/` here or above) has no owner and no lock, on MCP, `apply-plan` and
    console `ai_job` as on the write guard and `writing`: a writer started at `F` and one at `F/sub` no longer take two
    locks that each claim `F/sub/x`. Accepted: two writers in one bare folder are no longer serialised by an accidental
    lock. The files of a project nested in a bare folder stay refused, by each surface: MCP and `ai_job` by
    `AIOps(bare=True)`; `apply-plan` and `undo-last-plan` by `project_ownership.Unowned` (the holder `owns` only what is
    in the folder and in no project) and `PlanExecutor._check_records_here`. `ownership_root(loose) == loose` stays for
    callers that need a path. Still taking a lock in a bare folder, as given: `mesh saves import`, `author recover`, and
    MCP `apply_changes` / `authoring_session.apply` (it makes `.mesh/owner.lock` there and then writes nothing: the folder
    isn't a Studio project). Follow-up, not new: MCP `create_scene` raises `ValueError` for a nested project's file where
    `apply_ops` returns a failure. (T2a-2, owner decision 2026-12-16: a launch with no `config.json`
    never creates one; see the `bind` / `saveconfig` line below.)
  - The legacy editor's main-menu project switch is refused while the editor is active ("close the editor to open
    another project"; `MainMenuOverlay._apply_project_root`, and "Create New Project..." refuses before it creates anything),
    so no writer is re-targeted under the old project's hold. "Use current repo" is refused too, saying that project is the
    one the editor has open. The
    live bridge takes its own lock only when `get_repo_root()` differs from the held root at launch (a
    `MESH_REPO_ROOT` that names another project).
- **Locked by T1c-1 (#917 D1/D2):** every writer below takes the lock of `ownership_root` of what it writes, or is
  refused with `refused_write` ("nothing was changed"):
  - CLI, through `mesh_cli.write_guard` (`WRITE_COMMANDS` / `WRITE_SUBCOMMANDS` and `DESTINATIONS`): `dist` (it
    compacts scenes in place, as `build-demo`; like `build-demo` it owns the scenes of `worlds/main_world.json` in the
    current folder and `dist/`, so `dist --world W` with a world of another project under-locks that project), `index` (`mesh_index.json`, which `new-scene` also writes),
    `doctor-assets --fix` (the scenes it rewrites under the repo root) and `demo scaffold-objective` (three scenes).
  - The game's console and debug saves, through `engine.project_ownership.writing`: console `scene save`,
    `saveconfig`, `bind` / `unbind` (these write the config the game was loaded from, `cfg._config_path`, else the window's
    `config_path`, which defaults to `./config.json` of the current folder (`engine/game.py`); `saveconfig` uses the
    latter; the file is picked by `engine.config.existing_config_file`. **Only a config.json that already exists is
    written** (owner decision 2026-12-16, "Don't create it"): a bare or packs-only folder stays project-less after `bind`
    or `saveconfig` (no file, no lock), and the console says the change applies to this session only; the input
    controller's `persist_bindings` follows the same rule. The write is under the ownership lock of that file's
    folder), and the debug-mode room and capture persists
    (`engine.tooling_runtime.entity_persist`, `engine.tooling_runtime.capture_persist`). Inside a window that already
    holds its project (`window.project_ownership`) that hold is used and no second lock is taken; a file it doesn't own
    is refused. In `mesh play` the project's lock is taken for the one write.
  - `mesh new --force` keeps the lock through the delete and `create_project` (the `.mesh` folder with the lock file is
    kept, the folder itself is not removed, then the new project is made in it and the lock released), so no other
    writer owns the folder in between. The project enclosing it is held too (emptied, the folder has no `config.json`,
    so writers in it would lock the enclosing project): `new X --dest P --force` over `P/X` is refused while Studio has
    `P`. Plain `new` empties nothing and takes no such hold.
  - `plan test-ai` / `plan test --sandbox`: not locked, since they run in a temp folder, but an absolute action path into
    any project, a packs/-only one too, is now refused (`PlanExecutor._check_records_here` asks `owner_of`).
- **Outside the lock, by design (T1c-1):**
  - Engine artifacts, not creator-authored (git-ignored `.mesh/`, `dist/`): `.mesh/reports/doctor_last_failure.json`
    (`doctor`, `explain`, `triage`, `wizard --run`), `wizard`'s plan (`.mesh/plan_history/wizard_*.json`, or the `--plan`
    path the caller names; `wizard --run` / `--apply` reach `apply-plan`, which takes the lock itself), `export build`
    and `package-player` (a build folder, `dist/bundle` or `--out`), `.mesh/cache/image_sizes.json`.
  - Writes to a path the caller names, not a project file: `new-game --out` (a player-save payload), `replays
    update-golden` (replay baselines the harness owns; no Studio, MCP or authoring writer touches them).
  - Runtime saves and settings, which cannot modify a creator-authored file (`tests/test_runtime_state_stays_off_authored_files.py`):
    `save_manager` / `save_runtime` write only `<project>/saves/<slot>.json` (slot names keep letters, digits, `_`, `-`),
    `runtime_settings_storage` only `user_settings.json`, and `command_palette_state`, `ai_history` and
    `editor_palette_thumbs` only under `.mesh/`.
  - Developer scripts, run by hand against a folder the developer names, never started by the engine: the top-level
    `tooling/` writers `import_sprites.py`, `import_rmmz_passability.py`, `create_placeholder.py`, `generate_music.py`,
    `generate_sounds.py`, `generate_prefab_golden.py`, `update_golden_meta.py` and `capture_*_trace.py`,
    plus the demo and harness scripts (`hd2d_*`, `lakeside_village`, `watchfire_*`, `m*_study`)
    that build their own projects. Run them on a project no editor has open; they take no lock.
- **Do not:**
  - write creator files without the lock: a new writer of a project's files takes `project_ownership.writing` (no
    command line) or goes in `mesh_cli.write_guard` (a CLI command), as above;
  - import the lock through `engine.editor.project_ownership` in new code: it is a shim for the old path (kept through
    TD4); use `engine.project_ownership`, which loads no legacy-editor module.

## Authoring operations (`authoring`)

- **Owns:** named, validated edits to project documents, with undo, and applying them as one transaction for Studio,
  MCP and the CLI.
- **Start here:** `engine.authoring`, `engine.authoring_session`, `engine.studio_project`, `engine.project_data`,
  `engine.project_ops`, `engine.project_ops_base`, `engine.project_ops_data`, `engine.project_ops_quests`,
  `engine.project_ops_environment`, `engine.project_ops_hd2d`. Called from outside:
  `engine.authoring.apply`, `engine.authoring.operations`, `engine.authoring_session.open_project`,
  `engine.authoring_session.apply`, `engine.studio_project.Project`.
- **Where an op goes (T3c):** `engine.project_ops` is the permanent op namespace: `authoring` (by `getattr` over
  `EDIT_OPS`), Studio, tools and tests read `ops.<name>`. The op modules are `engine.project_ops` and every
  `engine.project_ops_*` module; each op module's names are re-exported from `engine.project_ops` as the same
  objects. `engine.project_ops_base` holds the op contract every op shares: `OpError`, `_checked` (what an edit may
  refuse), the `_UNSET` default, entity lookup, id allocation (`make_entity_id`) and its #462 R3 scoping, an object
  built from a prefab (`build_prefab_entity_definition`), `in_project`, and reading an entity's behaviour config and
  show-when rule. It imports no other op module. `engine.project_ops_environment`
  holds the room's 2D environment ops (weather, water, fire, sound, light and wind). It imports no op module but the
  base; otherwise only its features' own modules, lazily (`engine.water`, `engine.fire`, ...).
  `engine.project_ops_data` holds the items file's ops (`add_item`, `set_item`, `remove_item`: functions on the items
  document, run by `Project` through `Project.data`; it imports no op module but the base, and `engine.inventory`) and where rooms, templates and the shared player
  use items (`item_uses`, read by one table of behaviour settings, `ITEM_SETTINGS`; `item_warnings`). `engine.project_data` is how a data document is read and saved: only the changed
  entries, spliced into the file as text, so its layout stays (the same all-or-none save as rooms); it reads the quests
  file in both forms (a list, or an object holding the quests by id). `engine.project_ops_quests` holds the quests file's
  ops (`add_quest`, `set_quest`, `remove_quest`, `set_step_done`, `link_answer`'s part on the quests; it imports the base, the items'
  module (`_settings`: where behaviour settings are written) and the game's own quest reading) and where behaviours name a
  quest (`QUEST_SETTINGS`) or a step names an item (`quest_item_uses`).
  `engine.project_ops_hd2d` holds the room's `settings.hd2d` ops (structures, rivers and waterfalls, decoration
  motion, the look, camera, sun and shadows, terrain and scatter). It imports no op module but the base and
  `engine.project_ops_environment` (`water_of`, `rgb`); otherwise only `engine.player_identity`,
  `engine.project_context` and, lazily, the `engine.hd2d` modules, `engine.paths` and `engine.water`. Making and
  growing an HD-2D room stays in `engine.project_ops`. A new op is written in the op module that owns it,
  re-exported from `engine.project_ops` with a `name as name` line, classified in `authoring.EDIT_OPS` or
  `NOT_EDITS`, and given its line in docs/capabilities.md. No op module imports
  `engine.project_ops` (its import cycle). `tests/test_project_ops_modules.py` and
  `tests/test_authoring_read_only_ops.py` check this.
- **Depends on:** `runtime` and below. Upward today: cli_verify 13 (T2c: the plan executor runs `engine.tooling`
  commands; TD4; T3f), legacy_editor 10 (TD4: function-level, in `engine.scene_runtime.authoring`;
  importing `engine.project_ops`, `engine.authoring`, `engine.authoring_session` or `engine.studio_project` loads none,
  checked by tests/test_layer_boundaries.py),
  mcp 1 (`engine.authoring_session` -> `engine.mcp_server.live_session_client`, the route to a live Studio).
- **Known split ownership:**
  - Eight edit catalogues (A-07, T2c): Studio's `_edit` calls into `engine.project_ops`, `engine.ai_ops`, the plan
    executor (`engine.tooling.plan_executor`), the CLI scene writers, legacy editor commands, Creator Mode door ops, and
    the live-sprite edits in `engine.scene_runtime.authoring` (persisted by `engine.tooling_runtime.entity_persist`).
  - Room music is read twice: `engine.project_ops.room_music` and the runtime's
    `engine.scene_lifecycle_controller.apply_scene_music`. Scene validation happens in 4 places, undo in 4 models
    (each with its owner: "Undo: four models" below).
  - What goes through `authoring.apply` (the CLI `mesh author` and MCP `apply_changes` use only it): the room edits
    in `EDIT_OPS` and the project edits `add_room`, `add_map`, `link_rooms`, `add_hd2d_room` (only in a project that already has the HD-2D
    starter kit: a change never installs files), `set_start_room`, `share_player`.
    `tests/test_authoring_catalogue_contract.py` classifies every `Project` method, `AIOps` method, scene writer
    and legacy editor model as "via apply" or a named legacy path with its reason, and fails on an unclassified one.
    Legacy paths: Studio's `_edit` (-> `Project.edit_scene`, T3d), imports, `AIOps` (`apply_ops`, including
    `set_world_start`), the plan executor, `mesh scene ...`, `entity_persist` (live editor, Creator Mode doors) and
    the legacy editor's model saves. Owner D4: no further operations are added to the catalogue, but the Studio forms'
    (2026-12-28): the items file's `add_item`, `set_item`, `remove_item` (`engine.project_ops_data`; the file's text is
    written by `engine.project_data`, through `Project.data` and the same all-or-none save) and the quests file's
    `add_quest`, `set_quest`, `remove_quest`, `link_answer`, `set_step_done` (`engine.project_ops_quests`, likewise), and
    `add_errand` (`engine.project_errands`: a quest and a conversation out of the operations above, in one transaction; it finds errands too, and
    takes one's lines away with its quest).
    What such an operation says about what it did waits in `Project.notices`; `Project.take_notices` hands it over, once.
- **Do not:** believe the old claim that every surface edits through `engine.authoring` (its docstring now says what
  does and doesn't). A new
  room or project edit needs its line in docs/capabilities.md (`tests/test_capabilities_catalogue.py`).

### Undo: four models

Not merged. Each keeps its own history; none reads or converts another's. Ctrl+Z reaches the one whose editor is in
front: Studio's own key handler, else the capture router (`engine.input_runtime.capture_key_router_model`: the legacy
editor's route when it is active, the debug route when debug is on and the editor is not).

| Model | Owner (subsystem) | What one step is | Pushed by | Undone by | Boundary |
|---|---|---|---|---|---|
| Project snapshots | `engine.studio_project.Project` (`authoring`) | the whole world, rooms and player before an edit; `Project.transaction` groups edits into one step; 100 deep | every `Project` edit (`edit_scene`, `add_room`, ...); `engine.authoring.apply` (one batch, one step) | `engine.studio.Studio.undo` / `redo` | in memory, one open project. A proposal accepted in Studio is one Studio step. `engine.authoring_session.apply` without a Studio (MCP `apply_changes`, `mesh author`) saves and drops the history: a refused change rolls back, a saved one has no undo |
| Room frames | `engine.game_runtime.undo` (`runtime`), through `engine.services.persistence_service.PersistenceService` and `GameWindow.undo` / `redo` | the room's authored payload; 50 deep | `GameWindow.push_undo_frame`: the legacy command palette's actions, a capture-mode drag | the debug Ctrl+Z route | only while `window.show_debug`; only the room the frame was taken in (else `scene_mismatch`) |
| Legacy editor commands | `engine.editor.editor_undo_controller.EditorUndoController` (`legacy_editor`) | one command dict, reverted by the editor; 50 deep | `EditorModeController._push_command` | the legacy editor's Ctrl+Z route, its Edit menu, `engine.ui_overlays.undo_history_overlay` | the legacy editor's session |
| Plan backups | `engine.tooling.plan_executor.BackupManager` (`authoring`) | copies of the files a plan wrote, in `.mesh/plan_backups`: one entry per file, its state before the plan, whatever spelling an action used; and the folders it made, which the undo removes if they are empty | `mesh apply-plan`; `mesh place-npc`, `add-puzzle` and `edit-scene` (each runs a small plan) | `mesh undo-last-plan` (`engine.tooling.plan_executor.PlanExecutor.undo_last`) | on disk, across processes, under the project lock; only the newest backup |

## Mesh Studio (`studio`)

- **Owns:** the visual editor: a handler layer pushed onto the `GameWindow`, editing a `Project`, and its panels
  (HD-2D, inspector, river, sound, AI proposals). Units split out of `Studio` / `Hd2dView` (TD3-T3d) are owned by
  their editor and use only the members `tests/test_studio_units.py` pins, reached through their own `self` only;
  the editors in turn use only a unit's public members (the same test): the HD-2D model library
  (`engine.studio_models.ModelLibrary`, `Hd2dView.library`: the Models panel, import, reimport); the patrol-route
  editor (`engine.studio_routes.RouteEditor`, `Studio.routes`: a behaviour's route edited on the map); the ground brush
  (`engine.studio_brush.TerrainBrush`, `Hd2dView.brush`: sculpt, paint and scatter strokes, one undo step a stroke; a
  room with no collision world gets one from `engine.hd2d.world.new_world`, next to play's `build_world`);
  the lighting editor (`engine.studio_lighting.LightingEditor`, `Studio.lighting`: the Lighting panel, the selected
  light, placing, dragging and deleting lights, HD-2D shadow maps); the item forms (`engine.studio_items.ItemForms`,
  `Studio.item_forms`: the item picker with "+ New item", the Items panel that is the same list, and every row that names an item: answers, pickups, chests, the
  conversation tester; a new setting that names one gets a row there and in `project_ops_data.ITEM_SETTINGS`);
  the list both choose from (`engine.studio_lists.SearchList`, which the item forms and the quest forms are: search, lines, the way back; `QuestForms.pick_flag`
  opens one beside a box of flags); the quest forms (`engine.studio_quests.QuestForms`, `Studio.quest_forms`: the Quests panel, its lists of answers and people, "Bring me something", the
  "Quest" row of an answer, the flags quests set in words for "Pick");
  the templates (`engine.studio_templates.TemplateForms`, `Studio.template_forms`: what an object was made from, the list and a template's page, the table of
  "Use this one's settings for every ...").
- **Start here:** `engine.studio`, `engine.studio_hd2d`, `engine.studio_inspector`, `engine.studio_models`,
  `engine.studio_routes`, `engine.studio_brush`, `engine.studio_lighting`, `engine.studio_items`,
  `engine.studio_quests`, `engine.studio_templates`. Called from outside:
  `engine.studio.open_studio`, `engine.studio.Studio`.
- **Depends on:** everything below layer 16. Upward today: cli_verify 4 (TD4: `engine.route_check`,
  `engine.runtime_probe`, `engine.runtime_diagnose`, `engine.runtime_inspect`).
- **Known split ownership:** room edits run catalogue ops through `Project.edit_scene`, not `authoring.apply` (owner
  Q2; every op checked by `tests/test_studio_edits_contract.py`); and key handling of its own
  (`engine.studio.Studio.on_key_press`, outside the binding tables, see `input`).
- **Do not:**
  - read `window.paused` as "the player paused": Studio sets it while editing, and 12 files in 7 subsystems write it
    (T2b gives it one setter);
  - import Studio from the runtime (core-no-studio): the runtime checks `window.studio` by attribute only;
  - show a room any other way than Studio does: it puts the documents into `window.scene_loader.documents` and loads
    them through the runtime's `SceneController`.

## Legacy editor (`legacy_editor`)

- **Owns:** the old in-game editor (#347, off the normal path): the command palette, capture modes (tile paint, entity
  paint and select), Creator Mode, the editor's docked panels and overlays.
- **Start here:** `engine.editor_controller`, `engine.command_palette`. Called from outside:
  `engine.editor.extension` (the window's install), `engine.editor_controller.EditorModeController`.
- **How a window gets it (TD4-L-c):** `engine.game.GameWindow` imports `engine.editor.extension` in one place. Its
  `install_legacy_editor` makes `window.editor_controller`, and `install_editor_overlays` the editor's own overlays, in
  the draw order they always had. The frame (`engine.game_runtime.tick`) and the input router take
  `editor_controller` None for "no editor". Only a window where F4 may open it gets one
  (`engine.action_runtime.registry.legacy_editor_allowed`: an editor launch that doesn't open Mesh Studio, or
  `MESH_LEGACY_EDITOR=1` set before the start). A game, `mesh play` and an export have None, and `tests/test_running_game_loads_no_editor.py` holds what each has
  loaded after its first frames. Mesh Studio's window has None too: the launch decides before the window is made
  (`engine.game_launch`), and its edit mode and play-test load the same old-editor modules as `mesh play`.
- **Depends on:** everything below layer 16. Upward today: cli_verify 11 (TD4: mostly `engine.tooling_runtime`).
- **Known split ownership:** the ownership lock and the live-session bridge were moved out (T1a); their old paths here
  are shims. The runtime, input, authoring, the CLI, UI and the public API import it 43 times (TD4, A-11).
- **Window access (TD3-T2b-2):** every formerly loose `window` parameter here (the 37 already typed `GameWindow` stay) is an `engine.editor_window.EditorWindow`, a Protocol
  of the 90 `GameWindow` members these modules read or write (measured, not guessed; object members are typed `Any` for
  now). It is the editor's own view, not a shared interface: another subsystem gets its own, narrower one. It is
  imported for type checking only (`if TYPE_CHECKING:`), so it adds no runtime import edge. mypy can't check that
  `GameWindow` has the members (its arcade base is `Any`), so `tests/test_editor_window_protocol.py` does: against the
  real window's attribute manifest in every lane, and against a freshly built hidden window in the gpu lane. A string
  access to a declared member became a plain attribute read only where the window is a function's parameter, is never
  `None` there and the test windows carry the member. These stay `getattr(window, "x", default)`: state the editor
  creates on first use (`_last_cursor_kind`, `background_plane_editor_state`, the command palette's prompt history,
  `current_scene_key`, `artifacts_dir`, ...); declared members that the stub windows of the editor tests don't carry
  (`scene_controller`, `input_controller`, `text_cache`, `player_hud`, `strict_mode`, `tile_paint_state`, `capture_state`, `camera`,
  `lighting`, `editor_controller`, the `command_palette_*` and `entity_*` members, ...); a window that is a local
  (`getattr(editor, "window", None)`), an optional parameter, or reached through another object's `.window`. Functions
  that callers hand a maybe-`None` window (`get_editor_actions`, `run_editor_action`, the debug panels' state readers)
  take `EditorWindow | None`. `UIElement` subclasses that pass the window to `UIElement.__init__` take a `GameWindow`,
  as that does. Judge later slices by checked attribute accesses and by the string-access count, not by parameter
  count: of the 314 `EditorWindow` parameters only 21 have a statically checked `window.x` in the body, 68 reach the
  window only through `getattr`, and 225 pass it on (89 into `_get_editor`). `ui_overlays.providers` is mapped here but
  also holds the exported game's HUD providers (`interact_prompt_provider`, `objective_tracker_provider`).
- **Window access (TD3-T2b-4):** 96 of the 453 string accesses became plain reads (357 left), in nine modules
  (`ui_overlays.providers` 20, the lights, plane, HD-2D, workspace, play, project-explorer and command-dispatch controllers,
  `command_palette_controller`), where the member is on every window and every test window carries it; three older test files'
  stub windows gained `engine_config`, `scene_controller` or `input_controller` (`= None`: the value the absent member read as).
  What stays, by reason: first-use state and `hasattr`/`setattr` probes (54); `_mouse_x` / `_mouse_y`, which come from arcade's
  own `Window` and are missing on the arcade fallback (12); `strict_mode`, which `EditorModeController.__init__` reads while
  `GameWindow.__init__` has not yet assigned it (a window can be "from construction" and still unset at that read: the
  gpu-lane test cannot see this, a real window built in the default lane does); the 9 `show_debug` / `scene_controller` reads
  in `editor_debug_overlay_controller`, whose window may be `None`; 3 `command_palette_help_enabled` reads, because the TD2
  test `test_command_palette_macro_preview_player_anchor` uses a stub without it; about 135 where older tests' stub windows
  lack `editor_controller`, `player_hud`, `capture_state`, `tile_paint_state`, `entity_*_state`, the `command_palette_prompt_*`
  members or `lighting` (one-line stub edits in about 55 test files: not done here, no TD2 test blocks them); and the rest,
  eligible but outside this slice's file budget.
- **Window access (TD3-T2b-5):** 412 more string accesses became plain reads (1540 -> 1128), in the runtime (`game_runtime`,
  `scene_runtime`, `scene_lifecycle_controller`), input (`input_runtime` key/mouse routers, `capture_runtime`), UI (`ui_overlays`
  HUD, settings, pause menu, minimap, overlays) and editor (`ui_overlays.providers`, `command_palette_controller`, `ai_chat_overlay`,
  `entity_select_mode`, project-explorer controllers) modules, where the member is on a window from construction (the gpu-lane
  window test and a real/fallback `GameWindow` built outside pytest with a RAISE monitor: 0 converted-line AttributeErrors during
  `__init__` and three frames, for a default launch and for an editor launch with a remembered session; `lighting`, `day_night` and `player_hud` are declared `None` before the editor session load, which builds a room inside `__init__`) and every test window of the whole default lane, the slow tier and the gpu lane carries it. 21 older test files gained the stub
  members the reads needed (`x = None`, or the real default: `scene_dirty_counter = 0`, `game_over = False`,
  `scene_persist_armed = False`, `config_path = "config.json"`). Method: convert every candidate, run the whole default lane with a
  `sys.monitoring` RAISE hook (`AttributeError` at any changed line, caught or not), then complete an older stub when at most three
  non-TD2 test files reach the site, and otherwise restore the **whole function** (a masked read hides the next read in the same
  function: fixing one only exposed its neighbour). Left as `getattr`: reads in the functions the hook flagged (TD2/Phase-1 stubs,
  or more than three older stubs: the capture-focus snapshot, the paint/select key and mouse routers, `main_menu_overlay`'s
  editor reads, `pause_menu`'s audio reads, `runtime_settings.apply` which runs inside `GameWindow.__init__` before `lighting` is
  assigned), first-use state, probes, `_mouse_*`, `strict_mode`, and windows that may be `None`.
- **Do not:** add features here; the editor is Studio, and legacy features are Studio's migration backlog. Don't add an
  import of it from the runtime, MCP or the CLI: `tests/test_layer_boundaries.py` refuses new ones.

### Legacy areas: class and action (TD4, owner 2026-12-21)

Classes: 1 required, 2 compatibility adapter, 3 deprecated but in use, 4 redundant or unreachable, 5 uncertain. Only
class 4 is deleted in TD4, and only the deletion groups the owner approved (A-G), each group its own PR with caller
evidence; an item whose caller check finds a user leaves its group. Class 3 and 5 items are not deleted. Classified at
69960367; the action column is the owner's.

| Area | Subsystem | Class | Action |
|---|---|---|---|
| The legacy editor: `engine.editor_controller`, `engine.editor`, `engine.command_palette`, the editor half of `engine.ui_overlays` | `legacy_editor` | 3 | Keep as an explicit opt-in tool; cut it out of the game runtime and MCP paths; no retirement in TD4 (games no longer have it: TD4-L-c). Its features are the checklist below |
| `mesh edit` on a project without a world opens it (`engine.game_launch._run_owned_editor`) | `runtime` | 2 | Keep; the launch says in one line that the old editor opened, why, and how to get Studio (`engine.game_launch._why_not_studio`) |
| Automatic fallback to it when Studio fails | `runtime` | gone | None: `engine.game_launch._run_owned_editor` prints the error and exits 1 |
| Every `GameWindow` built an `EditorModeController` | `runtime` | gone | None: only an editor launch that doesn't open Mesh Studio, or `MESH_LEGACY_EDITOR=1`, does (owner, 2026-12-22; TD4-L-c). `import engine.game` loads none of it, and a running game only the debug paint, select and palette modes' state and overlays |
| The legacy editor's dead parts: two overlays that were never made (the per-object HD-2D panel, the depth debug), three overlay providers, 12 `engine.editor` functions, 7 `_when_*` predicates of `engine.input_runtime.capture_key_router_model` | `legacy_editor`, `ui`, `input` | gone | None: deleted (group A). The editor itself stays |
| TD3 shims: `engine.editor.project_ownership`, `engine.editor.live_session_bridge`, the camera names `engine.hd2d.renderer` re-exports, `mesh_cli.content_integrity`, `mesh_cli.version_info`, `engine.scene_controller`, `engine.scene_controller_impl` | several | 2 | Keep through TD4. Mesh's own code imports from the real modules (TD4-X-c), and each old path has a test that it gives the same objects (`tests/test_old_import_paths.py` names them). Some TD2 tests still use one. Removal is decided after TD4. `engine.editor.project_ownership` stays while the first game imports it |
| Older re-export shims, and TD4's: `engine.input_bindings`, `engine.input_runtime.capture`, `engine.ui_overlays.menus`, `engine.tooling.verify_demo`, `engine.editor_commands`, `engine.scene_runtime.authoring.entity_ops`, `engine.command_palette_registry_actions_impl`, `engine.editor_palette`, `engine.editor.clipboard_capabilities_model`, `mesh_cli/scene.py` (the package of that name hides it: never loaded) | several | 2 | Keep. Mesh's own code no longer imports through them (TD4-X-c), except `engine.ui` (`menus`: the layer test allows it that one module) and the command palette (it looks `_run_editor_action` up in `..._actions_impl` at each call) |
| Not shims, though once listed as such: `engine.constants` and `engine.editor.editor_palette_constants` own their values; `engine.tooling_runtime.authoring_snippets` and `.state_dump` are how runtime code reaches `engine.tooling`, which it may not import | several | 1 | Keep |
| Shims with no production importer: `engine/tooling/clipboard.py`, `engine/tooling/path_norm.py` | `cli_verify` | gone | None: deleted (group B); use `engine.tooling_runtime.clipboard` and `engine.path_norm`. `engine.scene_controller_impl` has none either, but is a TD3 shim, kept through TD4 (Q6) |
| The CLI parser and dispatcher `mesh_cli.legacy.dispatch`, `mesh_cli.legacy.registry` | `cli_verify` | 1 | Keep ("legacy" is only the name) |
| `mesh_cli.legacy_impl` | `cli_verify` | 3 | Its live helpers moved to their owners in TD4-L-d (the old names delegate). Left: the CLI's start-up (arcade stub, logging mode, `mesh_cli.inventory`'s early path), the wrappers the dispatcher calls, and `_handle_world_link_scenes`, which one test uses (the unused parsers, helpers and wrappers are deleted); it stays while anything imports it |
| `mesh_cli`'s module `__getattr__` (old single-file CLI names) | `cli_verify` | 2 | Keep |
| `engine.tooling` calling back into `mesh_cli` inside functions | `cli_verify` | gone | None: the CLI passes in what a handler needs (TD4-L-d); the `tooling-no-cli` rule covers imports inside functions, with no exception |
| `engine.public_api.editor.get_editor_controller_class` | `public_api` | 2 | Keep (semver promise) |
| Old save formats (`saves/save_1.json`, `quick.json`) read by `engine.savegame` and `engine.save_manager`; the `save_1.json` writer `engine.savegame.save_savegame`, which only tests call, to make older saves | `state_save` | 2; 2 | Keep the readers and the writer; how a save problem is described is shared, in `engine.save_runtime.save_diagnostics` (F5's fallback to the writer went in group D) |
| 2D shadows in `engine.lighting`: `MESH_SHADOWS_RENDERER=legacy` (the comparison overlay); `shadows_mode="direct"` | `render2d` | 3; 5 | Keep the two modes (the dead `_draw_hard_shadows` and five unused helpers went in group E) |
| Entity-level `sprite_sheet` / `animations` (`engine.animation.AnimationFactory`) beside the `Animator` behaviour | `entities` | 3 | Keep; no migration in TD4 (the first game's content uses the same keys) |
| Mods: `engine.plugin_system` | `mods` | 1 | Retain (owner D4); the bounded fixes |
| Monster code in the core runtime: the debug-battle keys' four branches in `engine.game_runtime.input_dispatch` (the rest moved out: `engine.game_state_controller` and `engine.project_scaffold` in TD4-G1; `engine.game`'s battle methods, starters and battle mode, and `engine.console_controller`'s help lines, in TD4-G2) | `input` | 3 | Keep (owner, 2026-12-22: "keep keys, park the move"; a TD2 key test's stand-in window relies on them) |
| `tooling/build_game.py` and `MeshGame.spec` (a PyInstaller build) | not shipped | gone | None: deleted (group F). `mesh export build` exports a game |
| Other unreferenced code | several | gone | None: deleted (group G), except `engine.log_utils.set_deterministic_logging`: unused, kept, because a test names its global |
| `engine.ui_overlays` holds game UI and editor UI | `ui`, `legacy_editor` | 1; 3 | No move (the first game imports game-UI modules by these paths); cut the import edges instead |

### Legacy-only features: is there a Studio equivalent?

The legacy editor stays until every row says yes (owner, 2026-12-21: retiring it waits for these features). Change a
row when Studio gains the feature. To use one: `MESH_LEGACY_EDITOR=1 mesh edit`. A plain `mesh edit` on a project with a world file opens Mesh Studio and builds
none of the legacy editor (the launch decides before the window is made: `engine.game_launch`); a project with no world
file still opens it, as does `MESH_LEGACY_EDITOR=1`.

| Feature area | In the legacy editor | Studio equivalent |
|---|---|---|
| HD-2D scene presets (Soft, Crisp, Noir, Dreamy), scene toggles and strengths, per-object overrides | `engine.editor.hd2d.hd2d_look_presets_model`, `engine.editor.editor_actions_parts.hd2d_actions` | No. Studio's HD-2D panel has its own picture, sun, shadow and camera settings, not these |
| Background planes (parallax) | `engine.editor.background_planes_edit_model`, `engine.editor.editor_actions_planes` | No |
| Project explorer and asset refactoring (rename or move a file and every reference to it, delete with reference updates) | `engine.editor.asset_ops.editor_file_ops_controller` | No |
| Forms for items, quests and prefabs (the right dock's Items, Prefabs and Quests tabs) | `engine.editor.dock_tab_registry`, `engine.ui_overlays.editors` | No. Edit `assets/data/items.json` and the quest and prefab files by hand, use `mesh new-quest` / `mesh new-prefab`, or an AI |
| Asset browser, prefab variant editor | `engine.editor.editor_asset_browser_controller`, `engine.editor_prefab_variant_ops` | No |
| Diagnostics: problems panel, Debug tab, Export Debug Bundle, quest and event views | `engine.ui_overlays.problems_panel_overlay`, `engine.editor.debug.debug_bundle` | No. Studio shows a behaviour's or a route's problems where it is edited (`engine.studio_inspector`, `engine.studio_routes`) |
| Arrange (align, distribute) | `engine.editor.editor_actions_parts.alignment_actions` | No |
| Occluder tool, lighting presets 1-4 | `engine.editor_light_occluder_ops`, `engine.ui_overlays.light_occluder_editor` | No. Studio's Lighting panel says when a room's shadows come from hand-drawn occluders; it can't draw them |
| Build for Windows | `engine.editor.editor_actions_registry` | No (the CLI has `mesh export build`) |
| Editor comfort: shortcut editor, Find Everything, the tour, dock layout, ghost originals | `engine.editor.editor_first_launch_tour_controller`, `engine.editor.editor_controller_find_browser_bridge` | No |
| Creator Mode (read-only overlay, door workflow) | `engine.editor.creator_mode` | No. Studio makes doors and passages its own way, without the overlay |

## Runtime GameWindow & room lifecycle (`runtime`)

- **Owns:** the arcade window and frame loop, constructing every manager, room entry (transactional), the scene
  controller, launch.
- **Start here:** `engine.game`, `engine.scene_lifecycle_controller`, `engine.game_launch`. Called from outside:
  `engine.game.GameWindow`, `engine.scene_lifecycle_controller.load_scene`, `engine.scene_loader.SceneLoader`,
  `engine.game_runtime.scene_flow.resolve_game_start_scene`, `engine.game_launch.launch_editor`.
- **Depends on:** `console` and below. Upward today: legacy_editor 7 (TD4), authoring 4 (T2c), studio 1, public_api 1
  (T2a), cli_verify 1 (T1c).
- **Known split ownership (ownership unclear: T2a, T3a):**
  - launch composition is decided in 7+ places, each building a window with its own mode and root pin (LaunchProfile,
    later);
  - **the start-room rule is one (TD3-T2a-3, owner decision 2026-12-17, "world first, everywhere"):**
    `engine.game_runtime.scene_flow.resolve_game_start_scene` (`choose_start_scene`): the world's start room when it
    names a real one, else `config.start_scene`. Routed through it: `game_launch`, `scene_flow.start_game`, both New Games
    (the main-menu overlay and `behaviours/main_menu.py`, which used to start `config.start_scene` whatever the world
    said), the project switch, `runtime_only/entry.py` (an explicit `scene_path` argument still wins: it is a request, not
    the rule), `web_main.py`, and the export check (`export_bundle` validates the room the game really starts in). Named
    exceptions: Studio's `start_key` ("world, else first room") is the authoring concept, not the game's start; and
    `mesh_net/demo.py` / `mesh_net/world.py` keep their own under the networking-independence rule. Also routed
    (TD3-T2a-4): a failed Continue's fallbacks (`savegame.py`, `save_manager.py`: the start room to fall back to), the
    controls hint (`ui_overlays/hud.py`) all through
    `scene_flow.window_start_scene(window)` (`resolve_game_start_scene` with the window's config and world), and the
    verify smoke (`verify_steps/pipeline.py`) through `runtime_only.entry._start_scene(config)` (the windowless form). Follow-up:
    scripts that still load `engine_config.start_scene` themselves and so ignore the world's start room:
    `tooling/audio_smoke.py:329`, `tooling/lakeside_village.py:819`, `tooling/capture_budget_trace.py:18`,
    `tooling/capture_gauntlet_trace.py:33` (and `capture_encounter_debug_trace.py`, which sets it), plus the CLI paths
    `mesh_cli/debug.py:122` and `mesh_cli/misc.py` (`_handle_dump_state`);
  - "launch mode / dev / editing" has 7 signals and no owner; the policy is in `engine.action_runtime.registry`;
  - one `window.load_scene` is 3 frames since T3a-PR1 (`state_facade.load_scene` -> `PersistenceService.load_scene` ->
    `scene_lifecycle_controller.load_scene`, which IS `SceneController.load_scene`; `scene_flow.load_scene` stays a public
    name with the same behaviour, no longer on this path); `GameWindow` / `SceneController` still get 109 + 13 parts bound
    on at import time. `engine.scene_controller` and `engine.scene_controller_impl` are plain re-export shims of
    `engine.scene_controller_core`: patch the core module, not the shims (`tests/test_scene_controller_shim_patch_guard.py`).
- **Conditions while playing (#951, #653):** `controller.live_conditions` (`engine.scene_runtime.live_conditions`) holds the
  room's objects with `require_flags` / `forbid_flags`; the tick asks it once a frame, after the room's update. The rule is
  the loader's (`engine.scene_entity_gating`). An object it takes out has really left the room: a new part that holds on
  to room objects needs no check of its own, but must let go in `on_destroy`. A behaviour that hides its object or changes
  its picture by a flag gives the object's own look back there too: the object comes back with new behaviours, which take
  what they find for its own. One that keeps it out of `solid_sprites` for now says so (`holds_wall`, "Show when" on an object a game made itself: the room's own are conditions, `engine.scene_entity_gating.gate_flags`). What it has used up in the visit ("once", `auto_start`) it names in `VISIT_FIELDS`.
- **Two copies of the room (TD4-PS):** `loaded_scene_data` is the scene the game builds and changes: every object
  filled in from its prefab, defaults added. `get_authored_scene_payload()` is the room as its file has it, plus the
  edits of the room tools, and is what a room save writes; after loading a save it is still the room, not the save.
  Never copy the first into the second: a filled-in object saved into a room no longer follows its prefab. To read a
  value of an object in the second, use `engine.prefabs.with_prefab` (its prefab's value, unless the room sets its own).
- **Window access (TD3-T2b):** `window.paused` is written in the engine only by `engine.window_pause.set_paused(window,
  paused, reason)` (and `GameWindow.__init__`'s default); the reason is only stored, as `window.pause_reason`: nothing
  logs it and nothing reads it yet, and a game that writes `window.paused` itself leaves it stale. Reads stay
  `window.paused`. `tests/test_window_access_ratchet.py` holds exact baselines for `window` parameters typed
  `Any`/`object`/unannotated and for `getattr/hasattr/setattr(window, "x")` sites (also spelled `builtins.getattr`) over
  the git-tracked files; both may only fall (a PR that lowers one lowers the constant). The one-writer check also sees
  tuple targets and an alias of the window (`w = window; w.paused = ...`). A window name that is read but never set in
  the engine is either set by a game or project's own Python (an extension point: keep the read, list it below) or
  dead (delete it). Extension points today: none confirmed; `particle_system`, `particle_seed`, `dialogue_box`, `ui`
  and `solid_sprites` are fallbacks after the real lookup (`tests/test_fake_only_window_attributes.py`).
- **Game flow (TD3-T2a-3):** `engine.game_runtime.scene_flow` (end of the module): `new_game` (reset the session, then
  ask for the start room, at the world's start spawn as `start_game` does), `continue_game`, `reset_session` (what runs on
  past its game is stopped there: one more entry in its list), `reset_refusing`, `request_start_scene`. Both menus, the
  pause menu's Load, the quick-load action, the project switch and Studio's Play and Stop call them. They sit in
  `scene_flow` and not in a module of their own because a new module joined the import cycle (it may only shrink).
  Still direct `SaveManager.load_game` calls, not game flow: the console's `load`, the quick-save keys and tooling.
  A menu New Game's fade-out holds the event queue until its room loads (S12-D2: `tick` and `transitions.drop_old_room_events`;
  a door or scene exit is the same game and delivers as ever).
- **Do not:** reach `SceneController`'s private members. Since T3a-PR2 the real names are public: `loaded_scene_data` (the
  runtime scene dict; was `_loaded_scene_data`, still a get/set alias), `apply_entity_mutation`, `create_sprite`; the entity
  data dict and behaviour config root come from `controller.entities.ensure_entity_data_dict(sprite)` and
  `engine.behaviours.utils.ensure_behaviour_config_root(data)` (the old private controller methods remain only for tests).
  `tests/test_scene_controller_private_reach_ratchet.py` lists the 7 source uses left (TD2 tests stub, spy on or inject faults at the private names)
  and may only shrink. Do not expect mypy to check every `scene_controller_parts` module (9 of the scene-controller files are
  still `# mypy: ignore-errors`; `tests/test_scene_controller_structure_ratchet.py` lets that count only fall).
- **Import surface (T3a-PR1/PR2):** `engine.scene_controller` and `engine.scene_controller_impl` re-export every public name
  of `scene_controller_core` and the four runtime helpers, but no longer 24 private names they carried by being the same
  module (`_authoring_runtime`, `_scene_load_apply_runtime`, `_save_load_proxy`, `_log_swallow`, the `_bind_*` set, the spawn
  runtimes, `_EXTRACTION_SEAMS`); the package `engine.scene_controller_parts` no longer star-imports core (~80 names,
  including `SceneController`; import its submodules, or the class from `engine.scene_controller_core`); `parts.loading` lost
  `load_scene` (`SceneController.load_scene` is `scene_lifecycle_controller.load_scene`) and `_scene_switch`. Nothing in the
  repo or the first game imported them.

## Game state, session reset & save/load (`state_save`)

- **Owns:** flags, counters, XP and equipment; save slots (one store since TD2-S6); the session boundary. Room memory
  is split with `runtime` (below). Quest progress belongs to `behaviours_events` (`engine.quests.QuestManager`).
- **Start here:** `engine.game_state_controller`, `engine.save_manager`, `engine.save_runtime.storage`,
  `engine.save_runtime.payloads` (a slot's payload is built by `build_slot_payload` and restored by
  `apply_loaded_payload`). Called from outside: `engine.game_state_controller.GameStateController`,
  `engine.game_state_controller.reset_session`, `engine.save_manager.SaveManager`.
- **Depends on:** `hd2d` and below. Upward today: runtime 5 (T2a).
- **The session's own state** that a save doesn't keep is `engine.session_state.SessionState` (`window.session_state`,
  TD4 X-d; it was 13 `_mesh_*` window attributes): an older save's load waiting for its room, the boss toasts, the
  shown-once hints, the interior hint, the events a reset queued. `reset_session` replaces the whole of it. Each part
  has one user; the old attribute names are gone (no compatibility layer, owner decision 2026-12-17).
- **Known split ownership:** flags have 4 access paths. "Persistence" also names the
  runtime's room writes (`engine.services.persistence_service`, runtime) and room memory.
  Room memory has two owners: `engine.scene_runtime.room_memory` and the room builder that applies it
  (`engine.scene_lifecycle_controller._build_room`) are `runtime`'s; `build_slot_payload` also writes it at save time;
  it is kept in the game state's variables.
- **Do not:** keep a session's state in a new `_mesh_*` window attribute: a new game won't clear it. Give it a field in
  `SessionState`. Don't read save internals (`mesh_cli.saves` does; TD4).

## Player identity & entities (`entities`)

- **Owns:** who the player is, sprites and their `mesh_*` data, prefabs, animation, physics, interaction, pathfinding.
- **Start here:** `engine.player_identity`, `engine.prefabs`, `engine.physics_runtime`. Called from outside:
  `engine.player_identity.is_player`, `engine.player_identity.primary_player`,
  `engine.player_identity.find_player_sprite`.
- **Depends on:** `ownership`, `mods` and below. Upward today: input 2 (T3f), environment 1, hd2d 1 (T3b), runtime 1
  (T2a).
- **Known split ownership:** entity-id builders x5, `_try_rumble` x3, target lookup x3 (B-09, TD4).
- **Do not:** test `tag == "player"`; ask `engine.player_identity`.
- **Two names:** `engine.entity_naming`: `game_name` is what the game finds an object by (`mesh_name`: quests, saves, markers, event
  payloads), `shown_name` what a player or creator reads (`name` first; a sprite's `mesh_shown_name`). Text a player reads uses `shown_of`; a list
  for a creator or an AI uses `project_ops.both_names` ("Beast (found as Wolf)").

## Behaviours & events (`behaviours_events`)

- **Owns:** the behaviour registry and instances, event delivery, quests, cutscenes, actions, encounters.
- **Start here:** `engine.behaviours`, `engine.event_emit`, `engine.events`. Called from outside:
  `engine.behaviours.registry.register_behaviour`, `engine.behaviours.load_builtin_behaviours`,
  `engine.event_emit.emit_gameplay_event`, `engine.events.MeshEventBus`.
- **Depends on:** `state_save` and below. Upward today: ui 6, runtime 4, input 1 (T2a), monster 6 (TD4).
- **Known split ownership:** two event channels: `window.event_bus` and the frame queue `window._mesh_event_queue`.
  `GameplayEventBus` and `QuestRunner` are gone (T3g-2C, #946): `mesh episode` and `mesh replays` play the shipped scenes in a
  hidden `GameWindow` (`tooling/replay_window.py`; its recorder is a `subscribe_all` tap on `window.event_bus` that stamps
  `sequence`), and the behaviours' dual-mode guards went with the class. Tests that read back what behaviours
  emitted use `tests/_event_log.EventLog`, a `MeshEventBus` that also keeps a log.
  The event record is `MeshEvent(type, payload)` on `MeshEventBus` (T3g-2): every event, built or by type string, passes
  `MeshEventBus.emit_event`, which applies `normalize_event_name` (stripped, never empty; nothing is snake_cased), and
  `emit_gameplay_event` puts a named `source_entity`/`source_behaviour` inside the payload with `setdefault`: a caller's own
  entry wins (pinned by `test_the_source_rides_in_the_payload_and_a_callers_own_entry_wins`). The two keys name the emitter
  unless the caller set them: Health's combat events say Health, and the attacker behaviour is `attacker_behaviour`.
  `ActionListRunner` with `include_trigger_payload` forwards the trigger event's data into the event it emits, but not the
  trigger's own `source_entity`/`source_behaviour`: the emitted event names the runner as its source (latent: no shipped
  content uses it; pinned by `test_include_trigger_payload_forwards_the_data_but_the_runner_stays_the_source`). Quest progress (`quest_runtime.progress`) finishes
  changing a quest's state, rewards included, before it emits that step's own events; a reward's own events (an XP
  reward's `level_up`) therefore come before them (pinned by `test_p31_an_xp_reward_levels_up_before_the_quest_announces_it_is_done`).
  A second New Game lives in `engine.behaviours.main_menu` (T2a).
  - Two `QuestManager` classes: `engine.quests.QuestManager` is canonical (the window's; `engine.game.GameWindow` puts
    it into `game_state_controller.quests`), `engine.quest_manager.QuestManager` is the controller's windowless
    fallback, to be retired. Change quests in `engine.quests`.
- **Window access (TD3-T2b-3, T2b-4):** every formerly loose `window` parameter of the behaviour, action, cutscene and event modules (all but
  `QuestManager`'s, which headless windows feed) is an `engine.behaviour_window.BehaviourWindow`, a Protocol of the 58 `GameWindow` members these modules read or
  write plainly (it is this subsystem's own view, not `EditorWindow` and not shared; object members are `Any`; imported for
  type checking only). `Behaviour.window` has that type too, so a behaviour's `self.window.x` is checked by mypy. mypy
  can't prove `GameWindow` has the members (its arcade base is `Any`), so `tests/test_behaviour_window_protocol.py`
  does: against the real window's attribute manifest in every lane and against a freshly built hidden window in the gpu
  lane. 197 string accesses became plain reads (155 in T2b-3, 42 in T2b-4), where the member is on every window from
  construction and every test window of the subsystem carries it. 82 stay `getattr(window, "x", default)`: 35 members a
  window doesn't have from construction (`hd2d_world`, `water_bodies`, `monster_catalog`, ...); 11 `hasattr` probes; 4
  writes of state the game adds; 3 monster-game hooks; 5 in the main menu (a `GameWindow`); 4 where the window may be
  `None` (the launch-mode predicates in `action_runtime.registry` take a two-member local Protocol `| None`;
  `QuestManager`, which headless windows (`ReplayWindow`, `HeadlessGame`, the self-test window) feed, stays loose, as
  does its `_resolve_flag_getter`, 2 more strings); 6 pinned by text in the TD2 test `test_player_identity_contract`; and
  12 where the older test's premise is a window *without the member* (a window without `queue_scene_change`
  reaches `scene_controller.queue_scene_change`; `offer_perk_choice` reaches `window.ui` and the particle emitter
  `window.particle_system`; the flag gate falls back to the game state; "no scene" drops coins at once; a test deletes
  `game_state`; a stub is the legacy layout of the activator): the test is about that absence, so the site stays. T2b-4 converted 42 of the 56 sites that older tests' stub windows had blocked: each of those stubs
  gained the member (`x = None`, `paused = False`: the value the missing member already read as, so nothing the test
  does changes; the one exception is `test_combat.py`, whose `MagicMock(spec=GameWindow)` window had no
  `game_state_controller`, so T2b-3's plain reads raised and were swallowed (`combat.py:103`, `health.py:81/141`);
  with `= None` they take the `None` path, which removes those masked errors). The number to watch is the string count, not the parameter count: 118
  parameters carry the Protocol (formerly loose, or typed `GameWindow`), but only in 40 of them the body has a
  checked `window.x`; 3 only use `getattr`, and 75 pass the window on. A plain read of an optional member fails mypy
  (`BehaviourWindow` has no such attribute); a member that is not on a window from construction fails the gpu-lane test.
  A member read while `GameWindow.__init__` is still running is not "from construction" (see "Legacy editor").
- **Do not:** pick a bus in a behaviour; call `engine.event_emit.emit_gameplay_event`. A new behaviour needs its line in
  docs/capabilities.md. One that puts something into the room outside its own object (a light, a fire, water, a sound, an
  open box) takes it back in `on_destroy`: an object can leave in the middle of play
  (`tests/test_leaving_objects_clean_up.py`).

## Input & hotkeys (`input`)

- **Owns:** keyboard and mouse routing from the window to actions, capture-mode routing, binding tables.
- **Start here:** `engine.game_runtime.input_dispatch`, `engine.input_controller`, `engine.input_runtime.bindings`,
  `engine.input_runtime.capture_key_router_model`, `engine.input_hints` (the label shown for an action:
  `get_action_hint`). Called from outside: `engine.input_controller.InputController`, `engine.input.InputManager`.
- **Depends on:** `behaviours_events` and below. Upward today: legacy_editor 15 (TD4: only the paint, select and palette
  mode modules), cli_verify 8 (TD4, T1c), runtime 1 (T2a).
- **How the legacy editor gets its input (TD4-L-b2):** the capture router imports no `engine.editor*` or
  `engine.command_palette*` module. It asks and calls the window's `editor_controller`: `panels` (is a modal open),
  `handle_input`, `on_text`, `handle_mouse_drag`, `handle_mouse_motion`; None is a window without the editor. The Ctrl+F1
  debug palette's keys and text go to the window's own `debug_command_palette` (TD4-L-c:
  `engine.command_palette_controller.CommandPaletteInput`), which works with or without the editor and is None outside a
  developer launch (`engine.action_runtime.registry.dev_tools_allowed`).
- **Known split ownership:** 5 binding tables plus direct `key ==` branches in `engine.game_runtime.input_dispatch`,
  and Studio's own keys (B-02, not merged). The capture dev-tools live inside the input package. Action labels have a
  second rule: `engine.interaction.get_interact_next_hint` (`entities`) formats a rebound key's name itself. The
  controller buttons are in two tables: `engine.input_hints._GAMEPAD_HINTS` (labels) and
  `engine.input_controller._GAMEPAD_BUTTON_ACTIONS` (routing).
- **Do not:** bind a key after checking one system only: the dispatcher's branches and the router's tables shadow each
  other (`tests/test_hotkey_layer_collisions_contract.py`). Nor write a key into a text, or test it in a panel, without
  `engine.input_hints.key_text` / `is_key_of`: the player may have changed it (Settings, Controls).

## HD-2D renderer (`hd2d`)

- **Owns:** the HD-2D GL renderer and its GL-free maths (camera, placement, cutaway, picking), terrain, scatter, rivers.
- **Start here:** `engine.hd2d.runtime`, `engine.hd2d.renderer`, `engine.hd2d.settings`. Called from outside:
  `engine.hd2d.runtime.configure_scene`, `engine.hd2d.renderer.Hd2dRenderer`, `engine.hd2d.settings.parse_hd2d` (strict) and `load_hd2d` (as a room is loaded: what is wrong set aside).
- **Depends on:** layer 4 and below. Upward today: authoring 2 (T2c), behaviours_events 1 (T3b).
- **One owner (T3b PR1):** `engine.hd2d.placement` places structures (matrix `placement`/`structure_placement`, point
  `place_point`, inverse `model_space`), stretches billboards (`billboard_stretch`, `billboard_cos`) and reads a
  character's elevation (`elevation_px`) for drawing, picking, collision and lamp fixtures. The old private names
  (`renderer._placement`, `picking.placement`, `world._place`, `lighting._model_space`) are aliases of it.
  Hot loops that write the same convention out keep their own copy: tests/test_hd2d_placement.py runs each at turns
  below 0 and past 360 (none a multiple of 90), on points off both model axes, and checks it places what
  `place_point` places (scatter_layer's sprite parts and vertex loop, compiled from their own source; scatter's
  footprint and drawn-shape tests and `engine.project_ops_hd2d`'s footprint centres and "way onto" spots, through
  `scatter_context`;
  world's turned wall). An AST check keeps any other clamped cosine (`max(<number>, cos(...))`) or
  `radians(<x>.rotation)` out of engine/; the one exception is engine/water.py turning a pond by its own
  `water.rotation` / `w.rotation`.
- **Camera (T3b PR2):** `engine.hd2d.camera` holds the camera's GL-free maths (`Camera`, its matrices, `window_fov`,
  `room_fit_fov`, the follow's `fit_view` / `keep_shown` / `body_corners`); Studio and `screen_pick` import it there.
  Its 17 names stay importable from `engine.hd2d.renderer` as the same objects through TD4
  (tests/test_hd2d_camera_module.py).
- **Moving a character:** a behaviour moves by `SceneController.move_entity_with_collision` in every room; in one with a
  World it goes by the floors (`engine.hd2d.world.walk`: `World.move`). Setting `center_x`/`center_y` leaves the elevation
  behind: `engine.hd2d.runtime.put_down_the_moved` (the tick, once a frame) finds whoever isn't where their own steps left
  them. A new behaviour that walks belongs in its `WALKERS`.
- **Lamps' shadow maps:** they are kept from frame to frame. Whatever changes what casts tells `Lighting.invalidate` the
  boxes (m) it was and is in, and only the lamp faces that can see one are drawn again. Without boxes all of them are,
  with every frame of a move that is most of the frame's time (`Hd2dRenderer.set_live` moves one structure).
- **Structures drawn on their own (`Hd2dRenderer.live`):** they stay baked in the static batches, their indices there
  0 (`_leave_out_live`), so nothing is baked when one starts or stops. Whatever draws the batches draws the live ones too.
- **Known split ownership:** Studio, mesh_net and tooling read its 6 `window.hd2d_*` status strings by name.
- **Authoring:** a room's `settings.hd2d` ops are in `engine.project_ops_hd2d` (`authoring`, T3c), each the document
  edit around this subsystem's parser. A new `settings.hd2d` key has its parser in `engine.hd2d.*` and its op there.
- **Do not:** add a `settings.hd2d` key without its line in docs/capabilities.md.

## 2D rendering, lighting & post (`render2d`)

- **Owns:** 2D lights and shadows, the render queue, tilemaps, the camera, particles, post-processing.
- **Start here:** `engine.lighting`, `engine.render_queue`, `engine.camera_controller`. Called from outside:
  `engine.lighting.LightManager`, `engine.camera_controller.CameraController`.
- **Depends on:** `entities` and below. Upward today: hd2d 3 (TD4; T3b follow-up 14), runtime 1 (T2a).
- **Known split ownership:** `LightManager`'s flicker reads the environment clock: its caller passes the time.

## Environment (`environment`)

- **Owns:** water, wind, fire, scene particles, surface marks, day/night: the 2D half.
- **Start here:** `engine.environment`, `engine.water`, `engine.scene_particles`, `engine.surface_fx`. Called from
  outside: `engine.water.add_step` / `register`, `engine.fire.register`, `engine.environment.advance` /
  `enter_room`.
- **Depends on:** `entities` and below. Upward today: hd2d 10, render2d 3, behaviours_events 1 (TD4: runtime
  rendering moves, incl. the water's 3D GPU drawing; T3b follow-up 14).
- **Ownership unclear: see slice T3b.** Features are split by renderer, not by feature: these modules, the HD-2D half
  in `hd2d` (`engine.hd2d.river`, `engine.hd2d.precipitation`, `engine.hd2d.motion`), and the authoring in
  `engine.project_ops_environment` (the room's 2D environment ops; `authoring`, T3c).
- **The room's own environment:** `window.environment.room` (`engine.environment.RoomEnvironment`): its water
  surfaces and ripples, its campfires, a 2D room's weather and water layers (and why they are off) and its footprints.
  Each effect module reads and writes only its own part (`engine.water` the water, `engine.fire` the campfires, ...).
  `enter_room` replaces it when a room is built, after the room load frees the last room's GPU layers
  (`engine.scene_lifecycle_controller`). An HD-2D room's water and weather layers stay its renderer's.
- **One presentation clock:** `engine.environment` (`window.environment`). Each loop advances it once a frame after its
  scene update: the game's tick (not while paused or over), Studio's edit view, the online client. `enter_room` restarts
  its `room_time` when a room is built. The water, weather and footprints read `room_time`; the decoration's motion,
  the 2D flicker and the wind heard read `time`. The day/night hour is gameplay and keeps its own clock.
- **Do not:** add a clock: read `engine.environment`. tests/test_environment_clock_scan.py fails on a `dt` (or
  fractional-constant) accumulation into lasting state in the environment, lighting, sound, HD-2D, Studio and
  net-client modules, whatever its name, unless its allow-list gives the reason it is not a clock.

## Audio (`audio`)

- **Owns:** `AudioManager` (buses, sounds, music transitions, loops) and positional sound emitters.
- **Start here:** `engine.audio`, `engine.sound_emitters`. Called from outside: `engine.audio.AudioManager`.
- **Depends on:** `entities` and below. Upward today: environment 3, hd2d 2 (T3b), ui 2 (T2a).
- **Known split ownership:** room music is decided by the runtime
  (`engine.scene_lifecycle_controller.apply_scene_music`) and read again by authoring (`engine.project_ops.room_music`).
  Studio turns `audio.scene_music` off while editing.

## UI, menus & HUD (`ui`)

- **Owns:** the game's UI: HUD, menus, pause, dialogue, title screen, theme, player settings, dev overlays (perf,
  profiler, inspector, dev browser, the debug overlays).
- **Start here:** `engine.ui_overlays.hud`, `engine.ui_overlays.pause_menu`, `engine.ui.menu_toolkit`,
  `engine.ui_element` (the `UIElement` base class and the rectangle helpers every overlay draws with, the legacy
  editor's and the monster game's included; `engine.ui_overlays.common` still names them). Called from
  outside: `engine.ui_overlays.main_menu_overlay.MainMenuOverlay`, `engine.ui.menu_toolkit.MenuStackOverlay`.
- **Depends on:** layer 8 and below. Upward today: legacy_editor 5 (TD4), runtime 6, studio 1 (T2a),
  cli_verify 2 (TD4).
- **Known split ownership:** the menus only show game flow: the project switch (`engine.projects.switch_project`), New
  Game, Continue and the session reset are `engine.game_runtime.scene_flow` / `engine.projects` (T2a-2, T2a-3).
  The toast rules the frame tick and the actions call draw nothing and live outside the overlays (TD4-L-b1): the quest
  and demo-objective toasts in `engine.quest_ui`, the quest log's auto-open and the F6 tip in
  `engine.action_runtime.registry`; `engine.ui_overlays.hud` still names them.
  `engine.ui_overlays` mixes game and legacy-editor overlays; the editor ones belong to
  `legacy_editor` (see the mapping notes), but the CI boundary rules still treat the whole package as the legacy editor.
  So `engine.ui`'s re-exports of eight overlay modules stay allowlisted: five are the game's own UI,
  `engine.ui_overlays.debug` is mixed, and `engine.ui_overlays.command_palette` and `engine.ui_overlays.editors` draw
  `mesh play`'s debug palette and paint, select and capture modes, which run with no editor open (TD4-L-b1, L-b3, L-c).
- **Do not:** miss the hidden imports: `engine/ui.py` sets `__path__` so `engine/ui/` is its subpackage, and
  `engine.ui_overlays.widgets` loads `engine/ui/widgets.py` by file path.

## Monster game (`monster`)

- **Owns:** the monster-battle game, content inside the engine. It is an engine tester; the content is throwaway.
- **Start here:** `engine.monster` (the domain model: importing it loads no screen), `engine.monster.battle_mode` (the
  battle screen). Battle wording:
  `engine.monster.battle_terms.BattleTerms`. How the game hooks into a `GameWindow`:
  `engine.monster.extension.install_monster_extension`, the one call `GameWindow.__init__` makes (owner D5, TD4 Q7a). It
  gives the window its battle mode (`monster_battle_mode`), the battle and party-view methods and the debug-battle
  starters (`start_debug_*`), registers the egg steps as a walk listener on `game_state_controller.walk_listeners` and
  the end of a running battle on `session_reset_listeners` (a new game session: no result, no event), and
  adds the debug keys' lines to the console's hotkey help (`ConsoleController.extension_hotkeys`). No plugin framework.
- **Depends on:** `behaviours_events` and below. Upward today: ui 3 (TD4).
- **Known split ownership:** the debug-battle keys (plain F12, plain F7, F8, Ctrl+M) are still dispatched in
  `engine.game_runtime.input_dispatch`, by window method name (owner, 2026-12-22: kept there; a TD2 test relies on it).
  `engine.game`, `engine.game_runtime.input_dispatch`, `engine.console_controller`, `engine.game_state_controller` and
  `engine.project_scaffold` import no `engine.monster` but the GameWindow's one lazy install call (rule
  `core-hosts-no-monster` in tests/test_layer_boundaries.py); `import engine.game` loads no monster module (TD4-P0b).
  The monster template's files are listed as data in the scaffold.

## Developer console (`console`)

- **Owns:** the in-game developer console and its commands.
- **Start here:** `engine.console_controller`, `engine.console_runtime.commands`. Called from outside:
  `engine.console_controller.ConsoleController`.
- **Depends on:** `ui` and below. Upward today: cli_verify 5 (TD4), authoring 1 (T2c).
- **Do not:** add a console command that writes creator files without the lock (T1c covers `scene save`, `saveconfig`,
  `bind`).

## Export & build (`export_build`)

- **Owns:** the export plan, staging journal and manifest; player packages; releases and shipping checks.
- **Start here:** `engine.tooling.export_bundle`, `mesh_cli.export`, `mesh_cli.player_package`. Called from outside:
  `engine.tooling.export_bundle.compute_export_plan`, `engine.tooling.export_bundle.build_bundle`.
- **Depends on:** `public_api` and below, and `cli_verify`.
- **Known split ownership:** the export checks the room the game really starts in, by the one start-room rule (the
  world's start room, else `config.json`'s `start_scene`: T2a-3; a dangling `start_scene` no longer fails an export whose
  world is fine). Exports ship the whole engine, the legacy editor's files included, though no exported game loads them (TD4-L-c). What `config.json` reaches is walked
  once, by `engine.tooling.export_bundle._GameContent.walk`, which plan, build and release share (through
  `compute_export_plan`). The game's own Python files are the ones `main.py` imports, found by
  `engine.tooling.export_imports.game_python` (read from the source, not run). Door targets have several readers: `engine.tooling.export_bundle._door_targets` is the only
  one that knows every door shape (SceneExit, prefab doors, `scene`/`target` keys, `params`, the entity's own fields);
  `engine.validators.transition_validator` (`cli_verify`) resolves through the current project's content roots and
  misses those shapes.
- **Do not:** reach the journal's private helpers (`mesh_cli.player_package` does, TD4).

## mesh CLI & verify (`cli_verify`)

- **Owns:** the `mesh` commands, the write guard's dispatch, `verify`, and their implementation layer `engine.tooling`.
- **Start here:** `mesh_cli.legacy.registry` (the command registry), `mesh_cli.legacy.dispatch`,
  `mesh_cli.verify_steps.pipeline`, `engine.tooling.world_scenes` (`world_project_roots`, `world_scene_resolver`,
  `world_scene_files`: for the commands that read or write a world's rooms). Called from outside: `mesh_cli.main.main`,
  `mesh_cli.legacy.registry.register_commands`, `mesh_cli.verify_steps.pipeline.run_verify_steps`.
- **Presets:** `engine.tooling.preset_policy` owns the preset rules and preset linting (`validate_presets`,
  `build_preset_lint_stage_result`; T3f A-10). `engine.tooling.preset_commands` runs presets and re-exports those names
  as the same objects; `check` imports the linter from `preset_policy`, so it no longer closes a module-level cycle.
- **verify-all's steps:** the step table `pipeline.STEPS` (their order and exit policy), one function per step, and one
  runner, `run_verify_steps`, that owns the skip-after-failure and exit-code rules (T3e). To add a step: add a row and
  its function.
- **Content-integrity audit:** `engine.content_integrity` (`run_content_audit`; T3f moved it out of `mesh_cli`, so the
  legacy adapter `engine.content_audit` no longer imports the CLI). `mesh_cli.content_integrity` re-exports its names
  as the same objects, but nothing in Mesh calls through it: the verify step calls `engine.content_integrity`, so patch
  it there.
- **After the steps** (`mesh_cli.verify._build_verify_all_payload`, T3e): one function per phase, called in a fixed
  order, because each later phase reads the earlier phases' artifacts:
  1. `_run_pipeline`;
  2. `_judge_step_budget` (durations, budget check, advisory, rule f, `not_measured`);
  3. `_apply_step_budget_failure` (enforcement, exit state, mypy and pytest-fast diagnostics);
  4. `_write_run_diagnostics` (`swallowed_exceptions.json` counts the swallows logged before it);
  5. `_judge_authoring_trace`;
  6. the first summary, then the reports `_write_verify_report`, `_write_release_notes`, `_write_verify_summary` and
     `_write_artifact_index`, then the final summary.

  The step-time budget machinery (#924/#950 ceilings) is `_evaluate_verify_step_budget_guard`, with these helpers:
  `_load_step_budget_baseline` (the platform-merged budgets), `_judge_budget_step` (one row: threshold, ceiling and
  gate), `_ceiling_rule`/`_judge_ceiling`, and `_budget_offender_text`. Tests replace the module globals by name
  (`run_verify_steps`, `_evaluate_verify_step_budget_guard`, `_write_verify_step_speed_advisory`,
  `_verify_step_budget_platform`), so call them through the module, never through a captured reference.
- **Depends on:** everything below layer 16, and `export_build`. Upward today: legacy_editor 5 (TD4).
- **`engine.tooling` never imports `mesh_cli`** (A-09; at any level since TD4-L-d). A handler that needs the CLI itself
  takes it as an argument: the parser (`cli_snapshot_command`, `handle_dist`, `docs_command`), the entry point
  (`preset_commands.run_preset_command`'s `run_cli`) or the apply-plan command (`plan_apply.apply_plan`'s `handler`, which
  `mesh pipeline`, `wizard` and `assist` pass on). A new such handler gets a case in `test_cli_passes_itself_to_tooling`.
- **Known split ownership:** a command given no folder takes its project from `MESH_REPO_ROOT`, else the project at or
  above the cwd (`engine.project_context.current`). The commands that write a world's rooms (`polish --compact-scenes`,
  `auto-wire-transitions --apply`, `world link-scenes`, `room scaffold`) take it from the world file instead
  (`engine.tooling.world_scenes`, through `engine.repo_root.project_of`), never the cwd or `MESH_REPO_ROOT`; the write
  guard calls the same module. Door targets have several readers: see `export_build`.
  - Ownership unclear: T1c / TD4. `engine.tooling_runtime.entity_persist` and `engine.tooling_runtime.capture_persist`
    are the runtime's room writers (the game, the console and capture modes save rooms through them), mapped here only
    because their package is; T1c guards them, TD4 decides their home.
- **Do not:** treat `engine.tooling_runtime` as a neutral layer. It is this subsystem's code that the runtime may import
  (`tests/test_import_boundaries.py`): several modules only forward to `engine.tooling`, so a new core import of it is
  still a core import of the CLI's tooling (TD4).

## Networking (`net`)

- **Owns:** the headless server authority: rooms, world, persistence, the client.
- **Start here:** `mesh_net.server`, `mesh_net.scene_room`. Called from outside: `mesh_net.scene_room.SceneRoom`.
- **Depends on:** `public_api` and below.
- **Known split ownership:** the room-load pipeline is re-assembled in `mesh_net.scene_room` (a loader change must be
  mirrored there); its own persistence and start room (`mesh_net/demo.py`, `mesh_net/world.py`: named exceptions to the
  engine's start-room rule, which they may not import without breaking the headless independence).
- **Do not:** import arcade, Studio, the editor, MCP, the CLI or `engine.tooling` (net-headless,
  `tests/test_mesh_net_scene.py`). No networking features in TD3.

## MCP server & live-session bridge (`mcp`)

- **Owns:** the MCP tools (read, `apply_changes` / `propose_changes`, legacy `apply_ops`, `live_*`, play-test), the
  live-session client, and the bridge that Studio and the legacy editor serve.
- **Start here:** `engine.mcp_server.tools`, `engine.mcp_server.live_session_client`,
  `engine.live_session_bridge`. Called from outside: `engine.mcp_server.server.main` (`mesh mcp`),
  `engine.mcp_server.live_session_client.session_state` (authoring's route to a live Studio),
  `engine.live_session_bridge.EditorLiveSessionBridge`.
- **Depends on:** everything below layer 15. Upward today: cli_verify 2 (TD4).
- **Known split ownership:** two root rules inside MCP: `_root_path` (no walk-up) and, for discovery and the
  lock, `ownership_root` (an explicit root; with none given, discovery uses `engine.repo_root.find_repo_root`). Two live protocols share one
  transport.
- **Do not:** let the server load UI. Statically (the import graph), nothing it reaches, lazy imports included, may be the
  legacy editor's (tests/test_layer_boundaries.py, no allowlist; TD4-L-b3); the rest of its forbidden reach is ratcheted
  (`tooling/dependency_baseline.json`). The graph can't see the behaviours, which `list_behaviours` and every scene
  check import by name, so tests/test_mcp_server_process.py checks what a running server has loaded: no legacy editor, no
  overlay, no `engine.ui` (TD4-L-b4). A behaviour that draws takes `UIElement` from `engine.ui_element`.
- **Stdout is the protocol.** `engine.mcp_server.server.main` keeps it for the SDK and sends everything else (a tool's
  `print`, native code, a child process) to stderr.
- **The optional `mcp` package:** `engine.mcp_server.server.load_sdk` alone decides whether it is missing, broken or fine,
  and words both messages; the server and `mesh mcp install` / `config` show its `SDK_PROBLEM`. Oldest allowed version:
  `SDK_REQUIREMENT`, the same as pyproject.toml's `mcp` extra and ci.yml's round trip (tests/test_mcp_sdk.py).

## Public API for games (`public_api`)

- **Owns:** the stable API a game's own Python uses.
- **Start here:** `engine.public_api`, `engine.public_api.runtime`. Called from outside:
  `engine.public_api.runtime.run_game`.
- **Depends on:** `authoring` and below. Upward today: legacy_editor 1 (TD4).
- **Known split ownership:** `run_game` is one of the 7+ launch paths (T2a).

## Infrastructure (`infra`)

- **Owns:** logging, swallowed-exception records, arcade shims, diagnostics, the engine version and its reader
  (`engine.version_info.get_tool_version`; `mesh_cli.version_info` re-exports it, the same objects, T3f A-09), and the
  one place that says which Mesh this is (`engine.version_info.about`: version, the engine's own commit, Python, arcade,
  pyglet, system). A game's start calls it, so it runs no git there (`check_changes=False`).
- **Start here:** `engine.logging_tools`, `engine.swallowed_exceptions`, `engine.optional_arcade`. Called from outside:
  `engine.logging_tools.get_logger`, `engine.swallowed_exceptions._log_swallow`.
- **Depends on:** nothing. Upward today: project_content 1 (`engine.log_utils` imports `engine.singletons` for the
  log-once memory; since T3f it closes no cycle, and whether `engine.singletons` is infra is an open mapping question),
  runtime 1 (T2a).
- **Do not:** add a silent broad `except`: the exception-policy and swallow scans count them.

## Mods & content packs (`mods`)

- **Owns:** loading a project's `mods/` Python (the only way its own code runs in Studio and `mesh play`).
- **Start here:** `engine.plugin_system`. Called from outside: `engine.plugin_system.PluginManager`.
- **Depends on:** `project_content`, `infra`; `behaviours_events` (the registry: unloading removes the behaviours a
  project's mods registered, TD4-M1).
- **Known split ownership:** the only caller is `GameWindow._load_mods`; content packs belong to `project_content`
  (`engine.content_packs`). docs/capabilities.md "Project mods" lists what mods can do and their limits.

## Mapping notes

The non-obvious placements in tooling/subsystems.json (TD3-T0c), one line each, written "`module`: `subsystem`"
(`tests/test_subsystem_index.py` checks every such claim against the JSON). "Two owners" names the current owner and
the slice that splits it.

- `engine.ui_overlays` is split by what each module draws. A module whose main job is the legacy editor's UI (it
  imports `engine.editor*`, the paint and palette modes or the command palette to draw editor
  chrome or panels, or only the editor imports it) is the editor's. A game module that borrows an editor helper
  stays `ui` and is listed here as split ownership. `engine.ui_overlays.providers`,
  `engine.ui_overlays.command_palette`, `engine.ui_overlays.editors`, `engine.ui_overlays.problems_panel_overlay`:
  `legacy_editor` (and the other docked panels). `engine.ui_overlays.hud`, `engine.ui_overlays.pause_menu`,
  `engine.ui_overlays.main_menu_overlay`, `engine.ui_overlays.common`, `engine.ui_overlays.theme`,
  `engine.ui_overlays.widgets`, `engine.ui_overlays.inspector`, `engine.ui_overlays.dev_browser`: `ui` (the game's UI,
  and what both use). The CI rules still forbid the whole package to core (stricter; TD4 A-11).
- `engine.ui_overlays.debug`: `ui`. Two owners: most of it is the running game's dev overlays (encounter, scene
  inspector, scene dirty, physics broadphase, hot reload, entity inspector, animation state, dev console), built by
  the runtime and UI; its `PaletteOverlay` and `HD2DPreviewIndicatorOverlay` are the legacy editor's and import it.
  TD4 (A-11, the ui_overlays split) moves those two out.
- `engine.ui_overlays.dialogue_box`: `ui`. It borrows text helpers from the editor's `ai_chat_overlay` (TD4, A-11).
- `engine.stamps`: `project_content`. `engine.brushes`: `render2d`, with `engine.tilemap_brush`, whose check it uses. Both
  find, load and check a pack's stamp or brush files with no window; `mesh stamp`, `mesh brush` and `mesh capture` use
  them as well as the legacy stamp palette (TD4-L-b3).
- `engine.scene_index`: `runtime`. Two owners: `SceneIndex` is how a running room finds its entities; the scene lists
  below it (`list_pack_scene_listings`, `build_scene_rows`, `iter_known_scene_paths`) only the legacy editor uses.
- `engine.tooling_runtime`, `engine.tooling_runtime.*`: `cli_verify`. Seven modules only forward to `engine.tooling`,
  `run` drives validate-all over `engine.validators`, the rest serve CLI commands and the in-game dev tools; its core
  callers are TD4's. Ownership unclear for its two room writers (see `cli_verify`: T1c / TD4).
- `engine.scene_runtime.authoring`, `engine.scene_runtime.authoring.*`, `engine.tooling.plan_*`: `authoring`. Two
  owners: the live-sprite edits are bound into the runtime's `SceneController` (T2c classifies them, T3a unbinds
  them); the plan family is the AI-plan catalogue the CLI calls (T2c).
- `engine.studio_project`: `authoring`. It is the UI-free `Project` model, misnamed.
- `engine.project_ownership`: `ownership`. `engine.live_session_bridge`: `mcp`. T1a moved both out of
  the editor package; `engine.editor.project_ownership` and `engine.editor.live_session_bridge` are one-line shims
  (the same module objects, kept through TD4), mapped to the same subsystems.
- `engine.game_parts.input_router`, `engine.game_runtime.input_dispatch`, `engine.services.input_service`: `input`
  (bound onto the window, but they route input). `engine.game_parts.audio_coordinator`: `audio`.
- `engine.services.persistence_service`: `runtime`, not state_save: it loads rooms, writes authored rooms and keeps
  undo frames; no game saves.
- `engine.tooling.build_demo_command`, `engine.tooling.dist_command`, `engine.tooling.export_bundle`, `mesh_cli.export`,
  `mesh_cli.release`, `mesh_cli.ship_check`, `mesh_cli.bundle_verify`, `mesh_cli.player_package`: `export_build`.
- `mesh_cli.build`: `cli_verify`. It registers 8 tooling commands: `build-demo` and `dist` come from export_build's
  modules, `release-check` from `engine.tooling.release_command` (`cli_verify`), the other five are CLI tooling.
- `mesh_cli.mcp_setup`: `mcp` (it writes MCP client config). `mesh_cli.write_guard`: `ownership`.
- `engine.content_lock`: `cli_verify`. It is the content lockfile and fingerprint the tooling builds, not a write lock.
- `engine.version`: `infra` (one constant).
- `engine.settings`: `ui` (the player's settings file, read by the settings overlay only).
- `engine.quest_manager`: `state_save`. It is the `GameStateController`'s windowless fallback `QuestManager`, slated for
  retirement; the game's quests are `engine.quests` (`behaviours_events`, see its split-ownership line).
- `engine.player_actions`: `behaviours_events` (only the player-controller behaviour uses it, and it emits events).
