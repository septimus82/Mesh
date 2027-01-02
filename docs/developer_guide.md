# Mesh Engine - Developer Guide

## Project Structure

The project is organized as follows:

-   `main.py`: The entry point of the application.
-   `config.json`: Global engine configuration.
-   `engine/`: Core engine code.
    -   `behaviours/`: Game logic components (AI, Player, Interactables).
    -   `game.py`: Main game loop and window management.
    -   `scene_controller.py`: Manages entities and scene loading.
        -   Entity access is mediated by `SceneEntityStoreController` (`scene_controller.entities`).
        -   Preferred access: `scene_controller.iter_entities()` / `scene_controller.entities.iter_entities()`.
        -   `scene_controller.entities` remains iterable for legacy callers.
    -   `editor_runtime/input.py`: Editor input entrypoint.
        -   `editor_runtime/editor_input_router.py`: Scoped route table + dispatch.
        -   `editor_runtime/editor_input_legacy_handlers.py`: Legacy key handling (moved out of input.py).
        -   `editor_runtime/editor_input_menu_handlers.py`: Menu/context menu mouse/key helpers.
        -   `editor_runtime/editor_input_transform_handlers.py`: Rotate/scale drag helpers.
        -   `editor_runtime/editor_input_drag_handlers.py`: Mouse drag/release handling.
        -   `editor_runtime/editor_input_click_handlers.py`: Mouse click handling (moved out of input.py).
        -   `editor_runtime/editor_input_text_handlers.py`: Text input routing (moved out of input.py).
        -   `editor_runtime/editor_input_key_handlers.py`: Pre-router key handling (moved out of input.py).
        -   `editor_runtime/editor_input_shortcut_handlers.py`: Shortcut resolution helpers (moved out of input.py).
        -   `editor_runtime/editor_input_dispatch.py`: Keyboard dispatch orchestrator (moved out of input.py).
        -   `editor_runtime/input.py`: Facade only (policy test enforces no inline logic).
    -   `editor/editor_undo_controller.py`: Undo/redo command execution + history snapshot facade.
        -   `editor/editor_undo_model.py`: Pure undo history model (cursor + slicing).
    -   `editor/editor_dock_controller.py`: Dock tabs/collapse/resize state + snapshot.
    -   `ui_overlays/undo_history_overlay.py`: Renders history list from the undo controller snapshot.
    -   `ui.py`: UI elements and overlays.
-   `scenes/`: JSON files defining game levels and menus.
-   `assets/`: Game assets (images, sounds, music, data).
-   `engine/tooling/`: Core tooling logic (CLI, pipelines, generation).
-   `engine/tooling_runtime/`: Runtime-safe tooling components.
-   `docs/`: Documentation.

## Setup

1.  **Install Python 3.11+**
2.  **Install Dependencies**:
    ```bash
    # Editable install
    python -m pip install -e .

    # Editable install with dev tooling (tests/lint/etc.)
    python -m pip install -e ".[dev]"
    ```
    (Prefer `pyproject.toml`-based installs; avoid legacy requirements-file workflows.)

## CLI Tools

The engine includes a command-line interface `mesh_cli.py` for common development tasks.

For CI/dev validation, prefer the first-class `verify-all` pipeline:

```bash
python -m mesh_cli verify-all --artifacts artifacts
```

### Arcade 3

Mesh needs Arcade 3. How it moved there (historical): `docs/arcade3_migration.md`.

### pytest-fast durations guard

The `verify-all` pipeline runs `pytest-fast` with `--write-durations`, which records pytest's `--durations 25`
report (the 25 slowest setup/call/teardown entries, not every test) in `.mesh/metrics/pytest_durations_fast.json`.
The `pytest-fast-duration-guard` step reports their sum (`slowest_entries_seconds`), the slowest 10
(`slowest10_seconds`) and, separately, the step's wall-clock time (`wall_seconds`) under `pytest_fast` in
`verify_all_summary.json`.

It judges them only against a baseline someone recorded on purpose, and fails only if either sum regresses by
**both** +20s and +15% against it. A run never writes its own baseline, so a fresh checkout (and every CI job) has
none and the step is report-only there (#422 F13). To record one on this machine:

```bash
MESH_RECORD_PYTEST_FAST_BASELINE=1 python -m mesh_cli verify-all --artifacts artifacts
```

The baseline (`.mesh/metrics/pytest_fast_duration_baseline.json`) keeps when, at which commit and on which platform
and Python it was recorded, and the earlier baselines in `history`; a baseline from another platform, Python or entry
count is not compared. The old `pytest_fast_total_seconds.txt`/`pytest_fast_top10_seconds.txt` files (written by
every passing run before) are left alone and no longer used.
Note: the guard is based on the default serial `pytest-fast` run; avoid `--xdist` when recording a baseline.

### Step-time budgets in CI

`tooling/metrics/verify_step_budget.json` sets each slow step's fixed threshold; rule f (`mesh_cli/verify.py`) fails a
step over it only when the speed advisory also calls it slow. `pytest-fast` and `exception-policy-scan` are
**report-only** (`report_only_ceiling_ratios`): over their threshold they are reported in the log and in
`verify_step_budget_check.json`, not as a GitHub annotation, and they fail only over threshold x ceiling ratio. A
budgeted step that did not run fails an enforced run, and verify-all ends with `result: OK`, `FAILED (functional: ...)`
or `FAILED (timing only: ...)`. Evidence and the way back to enforcement: `docs/reviews/h4_ci_timing_reliability.md`.

### Local test tiers (Tier 0/1/2)

Use the lightweight tier runner for fast local feedback:

```bash
python -m tooling.test_tiers tier0
python -m tooling.test_tiers tier1
python -m tooling.test_tiers tier2
```

Tier summary (`python -m tooling.test_tiers <tier>`; the same lanes CI runs, #422 H6):
- **tier0**: compileall + `pytest -m fast`
- **tier1**: `pytest -m "fast or integration"` + `verify-all`
- **tier2**: full `pytest -q`
- **extended**: `-m "(slow or e2e) and not gl"`: the tests the default run deselects (the installed-product tests excepted:
  CI's required `installed (<os>)` jobs run them)
- **gpu**: `-m gl` with `MESH_GL_SMOKE=1`: every test that needs a GL context. `tests/conftest.py` gives the `gl` marker to
  each test whose skipif names `MESH_GL_SMOKE`, whatever its file is called. With `MESH_REQUIRE_GL=1` (set by this lane)
  a GL test skipped by that gate fails instead of passing quietly.
- **acceptance**: the creator-workflow GL tests (`ACCEPTANCE` in `tooling/test_tiers.py`), a subset of gpu

Each lane writes `artifacts/pytest_<tier>.xml` and `pytest_<tier>_summary.json` and fails when it selects or runs no test,
or fewer than its `min_selected`. `.github/workflows/extended.yml` runs the extended and gpu lanes on Linux and Windows,
and the default suite on Windows with Python 3.13 (CI runs it on 3.11: [docs/ci.md](ci.md), Tested Versions),
after every integration merge, weekly, on demand and on PRs that change the selection policy; its GL is
Mesa's software renderer, not a physical GPU, so its times depend on the runner: the gpu lane's summary records the
runner's calibration before and after its tests (CPU, vCPUs, a fixed CPU loop and llvmpipe frame:
`tooling/runner_calibration.py`), where it ran (runner OS and image, GL vendor/renderer/version, Mesa and LLVM
versions, the Mesa settings in `test_tiers.MESA_ENV` that are set) and the values tests record with `record_testsuite_property("measure.<name>", ...)`
(the terrain stroke's frame times), on passing runs too. Reporting only; the terrain stroke's own test enforces its
runner-calibrated gate (`tooling/terrain_advisory.py`, `docs/reviews/ci422a3_terrain_gate.md`) on GitHub-hosted
4-vCPU Mesa runners; on other CI hardware it fails as unsupported, and on a developer's machine its verdict is
NOT VALIDATED (measured and recorded, functional checks still asserted). Each OS's gpu lane runs as shard jobs of
whole modules: Windows' four by the gpu plan in `tooling/ci_shards.py` (`python -m tooling.test_tiers --shard K/4 gpu`),
Linux's two by its own, measured on Linux (`--shard K/2 --shard-plan gpu-linux gpu`). Each fan-in, `gpu (<os>, py3.11)`, is
green only when all of its shards succeeded and together ran the whole `gl` selection once, on that commit, with at
least the lane's `min_selected`. `tests/test_test_lanes_contract.py` fails when a test runs in no lane
(`tests/baselines/never_runs.txt` lists the deliberate exceptions).

Fast vs integration tests (headless contract):
- **fast**: Must be headless-safe and GL-free. No direct `arcade` imports, no `arcade.gl`, no SpriteList/GL context usage.
- **integration**: May use Arcade/GL/runtime. Mark with `@pytest.mark.integration` (and `@pytest.mark.slow` if heavy).
- Any test without an explicit marker defaults to **integration**.

CI runs (`.github/workflows/ci.yml`, required on every PR): the default suite (`pytest (<os>)`), verify-all with the
fast tier, the release bundle (`verify (<os>)`), the installed product (`installed (<os>)`), the Arcade 3 canary and web
smoke. `extended.yml` (not required on PRs) runs the extended and gpu lanes. The `fast-headless` run with
`MESH_TEST_BLOCK_ARCADE=1` is local only; no workflow runs it.

> **Windows Note**: If you encounter console buffer crashes or encoding errors when running the full suite (Tier 2) on Windows, use the dedicated hardened runner which redirects output to a file:
> ```bash
> python -m tooling.pytest_full
> ```

Optional xdist (if installed):

```bash
python -m tooling.test_tiers tier1 --xdist
python -m tooling.test_tiers tier2 --xdist --jobs 4
```

> See also: [CI Verify Bundle Pipeline](ci_verify_bundle.md) for GitHub Actions / GitLab CI integration.

## Clean Export

Create a clean source ZIP containing only git-tracked files needed to run/build.
Excludes `.venv/`, `__pycache__/`, `dist/`, `build/`, `.mypy_cache/`, `*.pyc`, `*.pyd`, etc.

```bash
# Default: creates mesh_clean_YYYYMMDD_HHMMSS.zip in current directory
python -m tooling.export_clean

# Custom output path
python -m tooling.export_clean --out release.zip

# Dry-run: list files without creating ZIP
python -m tooling.export_clean --dry-run
```

The packaging hygiene gate (`test_packaging_hygiene_gate.py`) runs as part of `pytest -m fast`
and will fail if forbidden directories (`.venv/`, `dist/`, etc.) exist in the workspace.

## Perf-run (CI)

The `perf-run` CLI produces a lightweight performance snapshot suitable for CI artifacts.

- JSON includes `schema_version` plus `meta.thresholds` and `meta.evaluation`.
- Optional coarse thresholds can fail the command if p95/max times exceed a limit.

Run locally:

```bash
python -m mesh_cli perf-run --replay replays/00_smoke_dump_state.json --frames 300 --warmup 30 --out artifacts/perf.json
```

## Prefab provenance (source + override chain)

### Console (in-game)

Print the winning source for the hovered/inspected prefab:

```text
prefab_source
```

JSON output (machine-readable):

```text
prefab_source --json
prefab_source p_tree --json
prefab_source_chain p_tree --json
```

Example JSON payloads:

```json
{"cmd":"prefab_source","prefab_id":"p_tree","source":"packs/beta/data/prefabs.json","ok":true}
{"cmd":"prefab_source_chain","prefab_id":"p_tree","chain":["assets/prefabs.json","packs/alpha/data/prefabs.json","packs/beta/data/prefabs.json"],"ok":true}
```

### CLI

Explain a prefab, including source and override chain:

```text
python -m mesh_cli prefab explain p_tree
```

JSON mode:

```text
python -m mesh_cli prefab explain p_tree --json
```

### Migrations
Upgrade content files (scenes, saves, etc.) to the latest schema version.
```bash
# Check for needed migrations (writes nothing)
python mesh_cli.py migrate scenes/my_scene.json

# Apply migrations
python mesh_cli.py migrate scenes/my_scene.json --write
```

### Build Demo
Create a polished demo build in `dist/demo_content`. This command runs quality checks, polishes assets (e.g., removing unused properties), and packages the game.
```bash
python mesh_cli.py build-demo
```

### Scene Editing
Modify scenes directly from the CLI using the Plan system (supports undo/history).

```bash
# Add a transition trigger
python mesh_cli.py edit-scene scenes/town.json --add-transition scenes/dungeon.json --at 100,200 --spawn-id entry

# (--budget, --elite-cap, --allow-elites and --boss-reserve are not supported: edit-scene refuses them, changing nothing)

# Place an NPC
python mesh_cli.py place-npc merchant --into scenes/town.json --x 300 --y 400

# Add a puzzle
python mesh_cli.py add-puzzle --scene-path scenes/dungeon.json --prefix dungeon_puzzle --switch-x 100 --switch-y 100 --door-x 200 --door-y 200 --reward-x 300 --reward-y 200 --item potion
```

### Replay scripts
`replay-script` runs a JSON script without a window and writes the final state; `dump-state` writes the start room's (it
opens a game window for a moment).
```bash
python -m mesh_cli replay-script replays/00_smoke_dump_state.json --out final_state.json
python -m mesh_cli dump-state --out state_dump.json
```

A script can check its own final state with `expect_state`, a partial match against the last `dump_state`:

```json
{
    "steps": [
        {"emit": "entered_zone", "zone_id": "ZoneOK"},
        {"dump_state": true}
    ],
    "expect_state": {
        "last_zone_id": "ZoneOK",
        "gold": 0
    }
}
```

`expect_state` supports `str`, `int`, `bool` and `list[str]` values; a list must match exactly, order included. A long
one can live in its own file: `"expect_state_file": "expected_state.json"`, relative to the script.

## Configuration

### Running commands from another folder
A command works on the project it is run in. To work on another one, set `MESH_REPO_ROOT` to its folder. What wins, first
to last: a command's own option for it, where it has one; `MESH_REPO_ROOT`; the current folder or the nearest one above it
that is a project or a Mesh checkout. More in [the project context](architecture/subsystems.md).

### Environment switches
Set one before Mesh starts. `1` switches on what has no path or text, unless the row says more. A `MESH_*` variable
that isn't in these two tables is explained on another page or elsewhere in this guide. Only the legacy editor reads
`MESH_CHAT_PROVIDER`, `MESH_CHAT_MODEL`, `MESH_CHAT_BASE_URL`, `MESH_CHAT_API_KEY`, `MESH_EDITOR_SESSION_STATE_PATH`,
`MESH_EDITOR_UI_STATE_PATH`, `MESH_EDITOR_THUMBS_MAX`, `MESH_EDITOR_THUMBS_PER_FRAME` and `MESH_SAFE_MODE`.

| Switch | What it does | Who sets it | Without it |
| --- | --- | --- | --- |
| `MESH_USER_DIR` | Mesh's folder for this user: recent projects, logs | You, tests | `Mesh` in `%APPDATA%` (Windows) or `$XDG_CONFIG_HOME`, else `.mesh` in your home folder |
| `MESH_PROJECTS_DIR` | The folder new games go in, unless you pick another | You, tests | `Mesh Projects` in your Documents, or in your home folder if there is none |
| `MESH_PROJECTS_PATH` | The file with the recent projects | You, tests | `projects.json` in Mesh's folder for this user |
| `MESH_SETTINGS_PATH` | An older file with keys a player once changed: they still count when the game starts, until the player puts the game's own back (a row in the pause menu's Settings, shown only then). Its volumes are ignored: those are the pause menu's settings, another file: `MESH_RUNTIME_SETTINGS_PATH` | You, tests | `artifacts/settings.json` in the current folder, if there is one |
| `MESH_SAVEGAME_PATH` | The one file of the old save format, from before slots | You, tests | `saves/save_1.json` in the project |
| `MESH_SAVE_PATH` | Its older name, read only when `MESH_SAVEGAME_PATH` isn't set | Nobody any more | As above |
| `MESH_COMMAND_PALETTE_STATE_PATH` | The file in which the debug command palette remembers what you used | You, tests | `.mesh/command_palette_state.json` in the project |
| `MESH_CAPTURE_OUT_DIR` | The folder for saved captures (stamps and brushes) of the debug capture mode | You, tests | `packs/core_regions` in the project |
| `MESH_CRASH_LOG` | The log file Mesh Studio names in its message if it crashes | The launcher, for the Studio it starts | No message box; the error goes to the console |
| `MESH_LAUNCHER_LAYOUT`, `MESH_STUDIO_LAYOUT` | The launcher, or Mesh Studio, writes what is on its screen, and where, to this file | The checks that click through them | Nothing is written |
| `MESH_STUDIO_WINDOWED` | Mesh Studio opens in the project's window size | You | It fills the screen |
| `MESH_ARTIFACTS_DIR` | The folder with the step times, for the command that updates the step-time budget (`verify-all` prints it) | You | The folder of the run that printed the command |
| `MESH_GIT_SHA` | The commit that performance and replay reports name | You, where there is no git folder | `GIT_SHA`, then what git says |
| `MESH_RUMBLE` | Gamepad rumble on (`1`, `true`, `yes`, `on`) or off (anything else), whatever the player chose | You, tests | The player's setting |
| `MESH_STUDIO_TRACE` | Studio prints a line for each change you make. Any value | You | Off |
| `MESH_PREFAB_WARN_OVERRIDES` | A warning for each prefab that a content pack replaces | You, tests | Off |
| `MESH_POLY_DEBUG` | Meant for a log line about each object whose collision polygon isn't centred on it. Nothing comes today: the polygon doesn't reach arcade 3's sprites | You | The same |
| `MESH_SHADOWS_MODE` | The lamps' shadows in 2D rooms, `none`, `hard` or `direct`, in place of the project's. A room's own setting still wins | You | The project's `lighting_shadows_mode` |
| `MESH_SHADOWCAST_MASK` | Meant to cut each fixed lamp's light at the walls, an older way to get shadows in 2D rooms. With arcade 3 only the message "Shadow mask enabled" comes, and the light stays as it is | You, the lighting presets, tests | No message |
| `MESH_LIGHTING_PROFILE` | How long the 2D lighting takes on the processor and the graphics card, averaged over the last frames, in the file `MESH_STUDIO_LAYOUT` names. Measuring costs a little itself | You, the lighting checks | Not measured |
| `MESH_LIGHTING_DEBUG_GEOMETRY` | In debug mode, the outlines of one lamp's shadows in 2D rooms. In the console: `lighting_debug` | You, the lighting presets | Off |
| `MESH_SHADOWCAST_DEBUG` | The rays from each fixed lamp to the walls they meet, drawn in 2D rooms | You, the lighting presets, tests | Off. The project's `lighting_debug_shadows` only adds the rays to the lighting's data; it draws nothing |
| `MESH_SHADOWS_TRACE` | Meant to say in the lighting statistics why a shadow mask couldn't be drawn. No game draws such a mask any more, so it changes nothing. In the console: `mesh_shadows_trace=1` | You | The same |
| `MESH_RESIZE_DIAG` | Log lines with the sizes of the window, the picture and the interface while you resize the window, to find a wrong one. Also `true`, `yes`, `on` | You, tests | Off |
| `MESH_RESIZE_DPI_VIS` | A red border round the window's logical size, to see a wrong scale. Also `true`, `yes`, `on` | You, tests | Off |
| `MESH_COMPANION_DIAG` | In the creature battles: a log line with the companion's trust and habits at the start and the end. Also `true`, `yes`, `on` | You, tests | Off |
| `MESH_ACTIVE_PRESET`, `MESH_PRESET_DESCRIPTION`, `MESH_PRESET_NOTES` | The running preset's name and what it is about, for the message on screen | Mesh, when it starts a preset or a sample variant | No message, or one without that part |
| `MESH_NET_QUEUE` | For `python -m mesh_net.server` with `--coop`, `--expedition` or `--project`: how a player's inputs wait, `drain`, `deep` or `small` (`--help` explains them). `--queue` wins | You | `drain` |
| `MESH_NET_INPUT_DEPTH`, `MESH_NET_INPUT_HOLD`, `MESH_NET_INPUT_DRAIN` | One number of that preset changed. `--input-depth`, `--input-hold` and `--input-drain` win | You | The preset's |
| `MESH_NET_REWIND` | The same server judges an attack where the attacker saw its target (`1`) or where it is now (`0`). `--rewind` wins | You | `1` |
| `MESH_AUTHORING_TRACE_ARTIFACT` | `verify-all` also writes `authoring_trace.json`. Any value | You | Not written |
| `MESH_SKIP_PYTEST_FAST` | `verify-all` stops at the fast tests and fails, on purpose: leaving them out isn't allowed | Tests | The fast tests run |
| `MESH_VERIFY_BUDGET_ENFORCE` | A step of `verify-all` over its time limit fails the run | CI, tests | It is only reported |
| `MESH_VERIFY_STEP_BUDGET_NO_HISTORY` | `verify-all` judges its step times by this run alone, not with the last five | Tests | Earlier runs count |
| `MESH_VERIFY_IN_TEST_SUITE` | A `verify-all` that a test starts doesn't run the fast tests inside itself | `tests/conftest.py` only | They run |

Read only by the tests and by scripts in `tooling/`, one by a script in `docs/`:

| Switch | What it does | Who sets it |
| --- | --- | --- |
| `MESH_TEST_SHOW_WINDOWS`, `MESH_TEST_REAL_AUDIO` | Tests show their windows, or use the sound card | You, to look into a test |
| `MESH_REVIEW_MEDIA` | `0`: a study script doesn't write its animated clips. `1`, or not set: it does | `tests/conftest.py` sets `0` |
| `MESH_GUI_AT` | `x,y`: where the scripts that click through real windows put them | You |
| `MESH_GUI_POLITE` | When someone moves the mouse, those scripts wait until it has been still for this many seconds, and don't stop | You |
| `MESH_AUDIO_ASSETS` | The folder with the downloaded sounds for `audio_smoke.py` and `make_ambience_library.py` | You |
| `MESH_STUDY_REPO` | The Mesh checkout `dof_study.py` measures, for a comparison with an older one | You |
| `MESH_NET_LOCAL_INTERPOLATION` | `docs/networking/frame_probe.py` measures with the older, smoothed movement of your own character ([what for](networking/n5_1_responsiveness.md)) | You |
| `MESH_PYTEST_FAST_REPO_ROOT`, `MESH_PYTEST_FULL_REPO_ROOT` | The checkout `pytest_fast.py` or `pytest_full.py` tests. `--repo-root` wins | You, tests |
| `MESH_EDIT_RUNS`, `MESH_EDIT_FIRST` | How many random edits of the legacy editor its test tries, and from which number on | You |
| `MESH_RECORD_UI_THEME_DEFAULTS`, `MESH_RECORD_ONLY_NEW` | `test_ui_theme_defaults_unchanged.py` records its reference again; with the second one too, only what is missing | You |
| `MESH_UPDATE_FAST_MARKING_BASELINE`, `MESH_WRITE_WINDOW_MANIFEST` | `test_fast_marking_policy_contract.py`, or `test_fake_only_window_attributes.py`, writes its list again | You |
| `MESH_GL_SOFTWARE` | The graphics card is a software one: tests that need a real one are skipped | `tooling/test_tiers.py` |
| `MESH_TEST_KEEP_DIR` | Where tests put the reports to keep; at the end they are copied into `artifacts/` | `tooling/test_tiers.py` |
| `MESH_TEST_OWNER_WAIT`, `MESH_TEST_START_GATE` | How long a second Studio in a test waits for the project, and the file several wait for to start together | Tests |
| `MESH_TEST_TOOL_STDOUT`, `MESH_TEST_TOOL_STDERR`, `MESH_TEST_TOOL_EXIT` | What the stand-in for ruff or mypy prints and returns in `test_gate_tool_availability.py` | That test |

### Editor shortcuts
A `keymap.json` in the project's root changes the legacy editor's shortcuts: `action_id` to `shortcut`, `""` to unbind
one. Start from `docs/keymap.example.json`. The key-binding panel's "Apply & Save" writes the same file as a list of rows;
the editor reads both. Unknown ids and conflicts are logged once. So is a file the editor can't read, which it never
writes over.

### Content Roots
The engine supports loading assets from multiple directories (e.g., for mods or DLC).
Configure `content_roots` in `config.json`:
```json
{
  "content_roots": [
    "mods/my_expansion",
    "assets"
  ]
}
```
The engine will search for files in the order specified. If a file exists in the first root, it will be used; otherwise, it falls back to subsequent roots.

## Running the Game

Run the game from the project root:
```bash
python main.py
```

## Building the Game

To export the project in the current folder as a standalone game:
```bash
python mesh_cli.py export build
```
The output is in `dist/bundle/`, played with `python main.py`. It needs Python and Mesh's dependencies; Mesh builds no
`.exe`. See [packaging.md](packaging.md).

## Web build (Pygbag)

Best-effort WebAssembly build using Pygbag with a deterministic `pygbag.toml`.

Install requirements:
```bash
python -m pip install pygbag
```

Build command (uses `pygbag.toml` automatically):
```bash
python -m pygbag web_main.py
```
Or via tooling helper:
```bash
python -m tooling.build_web web_main.py
```

Output location:
- Configured in `pygbag.toml` (default `build/web/`).

Asset include/exclude:
- `pygbag.toml` includes `packs/**`, `assets/**`, `config.json`, `scenes/**`, `worlds/**`.
- Excludes dev-only paths like `.git/**`, `artifacts/**`, `tests/**`, `__pycache__/**`.

Run locally:
```bash
python -m http.server -d build/web 8000
```

Known limitations:
- Browsers require user interaction before audio playback.
- Filesystem access is sandboxed; keep asset references relative and bundled.
- Performance can vary by browser and device.

## Adding Content

### Creating Scenes
Scenes are defined in JSON files in the `scenes/` directory.
You can use the `Mesh Scene Spec` (`docs/mesh_scene_spec.md`) for reference.

### Adding Behaviours
1.  Create a new Python file in `engine/behaviours/`.
2.  Define a class inheriting from `Behaviour`.
3.  Decorate it with `@register_behaviour("MyBehaviour")`.
4.  Implement `on_update`, `on_event`, etc.
5.  Optional: `explain()` returns what it is doing now as a dict (`{"doing": "sniffs: 2 s left", ...}`, only reading) for the MCP tool
    `debug_inspect`; without it the tool shows the behaviour's plain fields. An `explain()` must end: one that never returns stops
    Mesh Studio. Fields are shown as they are, so keep no passwords or tokens in them.

### Changing Many at Once
In Mesh Studio, make one wolf out of a **Person** (picture, health, what it drops), then **Made from Person** > **Make a template of its
own from this one...**, `Wolf`. **Wolf** is now among the **Objects** to place. To make all wolves stronger later: change one, **Made from Wolf** >
**Use this one's settings for every Wolf...**, look at who changes and who keeps their own, **Change them**.

### Adding Items
In Mesh Studio (`mesh edit`), make an item where you need it: every setting that names an item has a button that opens the
item picker, and **+ New item** there asks for its name and what it is for. For example, "bring me five pelts for a sword":
select the person, **Dialogue**, click the line, **+ Choice**, then **Takes** > **+ Item**, type `Wolf Pelt`, **+ Make "Wolf
Pelt"**, **Make it**, and type 5 beside it; **Gives** > **+ Item** > the sword. **Test conversation** tries it with pretend
items. For a pickup, give an object a picture and the behaviour **Can be picked up**, then **Choose an item...**.
A shop is an object with a picture and **Shopkeeper**: **+ Item**, then its price, and how many are left (empty: it never runs
out). For what an enemy leaves behind, give it **Drops items when defeated**: **+ Item** or **+ Gold**, the chance in percent, and
from how many to how many.

To change an item later (its picture, how strong it is, how many can be carried), put one in a room or delete it: the
**Objects** tools, **Items...**.

By hand, edit `assets/data/items.json`. One that heals when used from the bag, for a player with `Health`:

```json
{"id": "big_potion", "name": "Big Potion", "description": "Restores 15 health.", "icon": null, "stackable": true,
 "max_stack": 5, "tags": ["consumable"], "effects": {"heal": 15}}
```

### Adding Quests
In Mesh Studio, start from the answer that takes the job: select the person, **Dialogue**, click the line, the choice ("I'll
help"), then **Quest** > **None** > **+ New quest**: a title, and what there is to do first. Then the **Objects** tools,
**Quests...**, the quest: click a step to say what finishes it (**An answer**, **A defeat**, **A flag is set**), **+ Step** for the
next one, and what the player gets at the end. To have the person say something else once the quest runs: **+ Opening**,
**Pick** > "Wolf Pelts is started". An item as pay goes on the answer that finishes the quest (its **Gives**).

For "bring me five pelts for a sword" there is a shortcut: **Quests...**, **Bring me something...**: say who asks, for what, and what
they give; then rewrite the lines it made (**Go to this answer**).

By hand, edit `assets/data/quests.json` ([quests.md](quests.md)).

### Quests (runtime)

- Quests are tracked in `GameStateController.quests` and persisted with saves.
- Quest model: `id`, `title`, `description`, `state` (`inactive`/`active`/`completed`/`failed`), optional `tags`, `requirements` (flags and counters that must be met to auto-complete).
- Behaviour: **QuestGiver** starts a quest when a configured event fires.
  - `quest_id`: quest to start
  - `listen_event`: event name (default `quest_start`)
  - `auto_activate`: if true, start immediately on event
- Quest Log UI: press the `show_quests` action (default `Q`) to toggle the Quest Log overlay showing active/completed quests.
- Console: `quest` lists/starts/completes quests (`quest active`, `quest start <id>`, `quest complete <id>`).
- Time-of-Day Gating: **TimeOfDayGate** enables/disables entities based on hours.
  - `start_hour` / `end_hour` define the active window (wraps across midnight if start > end).
  - `invert`: when true, active outside the window (e.g., night-only).
  - `affect_visibility`: toggles entity visibility.
  - `open_event` / `close_event`: optional events emitted when state changes.
  - Reads time from DayNight cycle or `game_state.variables["time_of_day_hours"]`.
- NPC Schedules: **NpcSchedule** switches an NPC's location or patrol route by time-of-day.
  - `schedules`: list of blocks with `start_hour`, `end_hour`, `mode` (`stand` or `patrol`).
  - `stand`: optional `x`, `y`, `facing` to move/face the NPC.
  - `patrol`: optional `patrol_id` and/or `patrol_points` pushed into the Patrol behaviour.
  - `enter_event`: optional Mesh event emitted when entering a block.
  - Reads time from DayNight or `game_state.variables["time_of_day_hours"]`; wraps across midnight.
- Shops & Vendors: **Vendor** opens a Shop panel and sells items.
  - Config: `currency_counter` (default `gold`), `stock` [{item_id, price, quantity}], `shop_id`, `open_on`, `listen_event` (default `open_shop`), `buy_sound`/`fail_sound`, `buy_rate`/`sell_rate`, `sell_enabled`, `sell_whitelist`/`sell_blacklist`, `restock` (default off: an item with a limited `quantity` that was bought stays sold out after leaving the room, in a save, until a new game; tick it for a shop that refills each visit and load; a quest item should be unlimited or on a restocking shop).
  - Opening (`open_on`, default `interact`): the player presses E on the shopkeeper. If the same object also talks (**Dialogue**), E starts the conversation and the shop opens when the conversation completes; an "Only once" conversation that was already had opens the shop straight away. `open_on: "event"` turns E off for the shop: only `listen_event` opens it, which is how a conversation choice opens a shop (a choice with `"event": {"type": "open_shop", "payload": {"shop_id": "..."}}`; see Ridge Outpost's merchant). `listen_event` also opens an `interact` shop; sent during that object's conversation, it waits for the conversation's end. An event whose payload names a `shop_id` opens only the shop with that id.
  - Shop UI supports BUY/SELL modes (toggle with Left/Right/Tab), shows prices (rates applied) and player gold; navigation uses arrows/Enter/Esc; player input is blocked while open.
  - Currency uses GameState counters; items go to `game_state.values.inventory`.
  - Selling an equipped item: equipment never outlives ownership. Selling the last owned copy unequips it and its stat bonus goes at once; while another copy is owned, the equipped one stays equipped (each filled slot needs its own copy, counted in the order of config `equipment_slots`). The same holds for any other removal (console, using an item), and a save whose equipped item is no longer owned loads unequipped (the file itself isn't rewritten). A refused sale (not owned, not stocked, blacklisted, selling off) changes no item, gold or equipment.
  - Example NightMerchant:
    ```json
    {
      "name": "NightMerchant",
      "behaviours": ["TimeOfDayGate", "Vendor"],
      "behaviour_config": {
        "TimeOfDayGate": { "start_hour": 20, "end_hour": 4, "affect_visibility": true },
        "Vendor": {
          "stock": [
            { "item_id": "potion_small", "price": 50, "quantity": 5 },
            { "item_id": "potion_large", "price": 150, "quantity": -1 }
          ]
        }
      }
    }
    ```

## World Data

- Optional `worlds/main_world.json` describes scene metadata and links:
  ```json
  {
    "id": "main",
    "start_scene": "village",
    "start_spawn": "default",
    "scenes": {
      "village": { "path": "scenes/village.json", "label": "Quiet Village" },
      "forest": { "path": "scenes/forest.json", "label": "Haunted Forest" }
    },
    "links": [
      { "from": "village", "to": "forest", "via": "DoorToForest" }
    ]
  }
  ```
- WorldController loads this at startup if `world_file` is set in config (default `worlds/main_world.json`). If missing, startup falls back to the existing `start_scene`/`main_menu_scene` behaviour.
- GameState stores `world_id` and `world_scene_key` when a world is active.
- Console: `world`, `world scenes`, `world neighbors <scene_key>` for quick inspection.

## Scene spawns and transitions

- Scenes may optionally declare named spawns:
  ```json
  "spawns": {
    "default": { "x": 100, "y": 120, "facing": "down" },
    "from_forest": { "x": 300, "y": 80, "facing": "left" }
  }
  ```
  If a spawn is requested and not found, the engine falls back to the `default` entry. Scenes without `spawns` continue to work as before.
- To start a scene at a specific spawn, set `settings.initial_spawn` in the scene JSON or set the `next_spawn_point` via game state/console before loading.
- Behaviour: **SceneExit**
  - Listens for an event (`listen_event`, default `use_exit`) and queues a scene change.
  - `target_scene`: path to the target scene JSON.
  - `target_spawn`: optional spawn id within the target scene.
  - Combine with TriggerZone/Interact to create doors/warps.

## Debugging

-   Press `F3` in-game to see the debug HUD, and `Shift+F3` for debug mode (the editor debug overlay and authoring
    tools; developer launches only).
-   Use the console (`` ` ``) to execute commands or check logs.
-   Check `mesh_dump.json` for a dump of the current scene state (if generated).

## Editor Mode

The engine includes a lightweight in-game editor for tweaking scenes.

**Note:** this is the legacy editor. A window has it only when it is started with `MESH_LEGACY_EDITOR=1`, or by `mesh edit` on a project without a world (a project with one opens Mesh Studio; the launch says in one line why it didn't, and how to add a world). A game and `mesh play` have none: there `window.editor_controller` is `None`, `F4` does nothing, and the editor's `workspace.json` is not read.

### Controls

| Key | Action |
| :--- | :--- |
| **F4** | Toggle Editor Mode ON/OFF |
| **Left Click** | Select entity (or Place Entity if Palette is open) |
| **Arrow Keys** | Move selected entity (grid snap) |
| **R** | Cycle tool mode (Move -> Path -> Zone) |
| **TAB** | Toggle Property Inspector |
| **P** | Toggle Prefab Palette |
| **1-9** | Select Palette Item |
| **DELETE** | Delete selected entity |
| **CTRL+D** | Duplicate selected entity |
| **SHIFT+Arrow Keys** | With Zone tool active: resize the zone/hitbox |
| **CTRL+R** | With Zone tool active: cycle between zone behaviours |
| **T** | With Zone tool active: toggle between TriggerZone and Hitbox on the selected entity |
| **F6** | Save current scene changes to JSON |

### Editor internals (controllers)

The editor runtime is split into focused controllers to keep `editor_controller.py` lean:

- `EditorPanelsController` owns modal/panel visibility and UI layer registration.
- `EditorProvidersController` builds provider payloads deterministically.
- `EditorDockController` owns dock tabs, widths, collapse/maximize, and focus sync.
- `EditorHoverStateController` owns hover state for highlights/tooltips (menu/title, context, splitter, entity).
- `EditorWorkspaceController` owns workspace/settings load/save + autosave orchestration.
- Consumers should read dock state via the dock snapshot (`get_snapshot()` / `editor_dock_query.get_dock_snapshot`).
- `editor_dock_focus_model` maps dock snapshot + session flags to a focus target.
- `editor_focus_model` derives focus using session + dock snapshots and panel visibility queries (no ad-hoc state dicts).
- Input routing (`editor_input_router`/`editor_input_shortcut_handlers`) derives focus from session+dock snapshots via `derive_focus_target_for_controller(...)`.
- Command palette focus uses `derive_focus_target_for_controller(...)` + dock snapshots (no `collect_editor_state`).
- Command palette command list lives in `editor_commands_registry` (thin facade in `editor_commands.py`).
- Command palette key handling is implemented in `editor_command_palette_controller` (router delegates).
- `collect_editor_state` is legacy and only used inside `editor_focus_model`; new code should not call it.
- Command palette query/index state lives in `EditorSearchController` (`editor.search`).
- Panel search focus + per-panel search text (Outliner/Assets/History/Problems/Project) live in `EditorSearchController`.
- `ProjectExplorerController` handles Project Explorer tree/selection.
- `EditorProjectExplorerActionsController` orchestrates Project Explorer input + activation.
- `EditorSceneBrowseController` orchestrates Scene Switcher/Scene Browser interactions.
- `EditorSceneOpenController` encapsulates scene open/switch orchestration and unsaved-change guard flow.
- `EditorDialogueController` orchestrates Dialogue panel editing/rendering and quest context drawing.
- `EditorDebugOverlayController` encapsulates the editor overlay debug text rendering.
- `EditorOverlayController` orchestrates the editor overlay draw stack.
- `EditorToolController` encapsulates tool mode cycling.
- `EditorAnimationController` orchestrates Animator panel editing/rendering (including active-guarded draw).
- `EditorTileController` orchestrates Tile panel editing/rendering (including active-guarded draw).
- `EditorLightsController` orchestrates Lights/Occluder tools and runtime sync.
- `EditorShapeController` encapsulates path/zone/shape editing logic (input handlers call it directly).
- `EditorPaletteController` encapsulates prefab palette filtering/selection/thumbs, palette overlay drawing, and palette preview rendering.
- `EditorPrefabController` encapsulates prefab overrides + prefab shape promotion/apply.
- `EditorInspectorController` encapsulates inspector component input handling, inspector list/editing flow, focus toggling, selection overlay lines, and behaviour parameter editing (update/remove params, apply config maps, prefab base entity resolution).
- `EditorClipboardController` encapsulates clipboard state and copy/paste operations for entities (including HD2D overrides clipboard).
- `EditorHd2dController` encapsulates HD2D preset preview, commit, auto-apply, and upgrade operations for scene settings.
- `EditorDuplicateController` encapsulates alt-drag duplicate operations: begin, update, end, cancel, reset, and apply command.
- `EditorMarqueeController` encapsulates marquee box selection operations: begin, update, end, cancel, and reset.
- `EditorPlayController` encapsulates play session operations: start, stop, camera handling, and player spawning.
- `EditorKeymapController` encapsulates keymap override loading, parsing, and application.
- `EditorDrawController` encapsulates world-space drawing: selection highlight, tool visuals (patrol paths, zones), shape editing, lights overlay, and asset placement ghost.
- `EditorCursorController` encapsulates cursor state, hints, and gizmo overlay feedback (mouse position tracking, cursor affordance computation, transform gizmo state).
- `EditorProblemsActionsController` encapsulates problems panel actions: jump to problem (load scene, select entity), copy location to clipboard, reveal in project explorer, toast notifications.
- `EditorFindActionsController` encapsulates find/activate actions: activate commands, scenes, entities, assets, and problems from find-everything or command palette.
- `EditorEntityOpsController` encapsulates entity CRUD operations: find by name/id, create, delete, and apply rotate/scale transform commands.
- `EditorCommandDispatchController` encapsulates undo/redo command dispatch: applies and reverts commands by type for all 25+ command types (MoveEntity, AddEntity, EditLight, etc.).
- `EditorAlignController` encapsulates multi-select align and distribute operations: align left/right/top/bottom/center, distribute horizontal/vertical with full undo/redo support.
- `EditorEntityPanelsController` encapsulates outliner/inspector entity panels logic (including toggle open/close).
- `EditorHierarchyController` encapsulates hierarchy panel open/close, list/rename, input handling, and panel drawing.
- `EditorAssetBrowserController` encapsulates asset browser filtering/selection/placement flow.
- `EditorSearchController` encapsulates command palette + find-everything + panel-search orchestration.
- `engine/command_palette_controller.py` holds the debug command palette's prompt, selection and history.
- `ProblemsController` encapsulates Problems panel state, scans, input routing, and preview/solve logic.

### Narrative Editing (Dialogue & Quests)

- Press `D` when a `Dialogue`-enabled entity is selected to open the dialogue panel.
- `UP/DOWN` moves between nodes; `SHIFT+UP/DOWN` moves between choices within a node.
- `TAB`/`LEFT`/`RIGHT` change the active field; `ENTER` edits the field; `ESC` cancels or closes.
- Edits push `EditDialogue` commands onto the undo/redo stack (Ctrl+Z / Ctrl+Y) and write back to `behaviour_config.Dialogue.dialogue`, so `F6` persists them to the scene JSON.
- The quest overlay lists quests from `assets/data/quests.json` and highlights quest IDs referenced by behaviours on the selected entity (e.g., `QuestProgressOnEvent` or set/require flags). Missing dialogue node references are shown as warnings.

### Editing Animations in the In-Engine Editor

- Select an entity that has the `Animator` behaviour and press `A` to open the animation panel.
- `UP/DOWN` changes the selected clip. `TAB`/`LEFT`/`RIGHT` switches fields (mode, fps, frames).
- `ENTER` edits the current field; for frames, type comma-separated values then press `ENTER` to save. `ESC` cancels/ closes the panel.
- Changes are recorded as `EditAnimation` commands (undo/redo with Ctrl+Z / Ctrl+Y) and update `behaviour_config.Animator.animations` immediately; press `F6` to write them back to the scene JSON.

### Tile/Terrain Painting

- Press `G` in Editor Mode to open the Tile panel (requires a scene tilemap).
- `UP/DOWN` pick a tile from the palette; `[` / `]` cycle target tile layers.
- Left Click paints the selected tile at the cursor grid cell; Right Click erases; Ctrl+Z / Ctrl+Y undo/redo.
- Changes are stored in tilemap overrides and saved with `F6` so the scene JSON preserves painted tiles.

### Lighting (v1)

- Scenes can define a top-level `lights` array: each entry `{ "x": 100, "y": 120, "radius": 160, "color": "#ffaa66", "mode": "soft" }`.
- A `LightSource` behaviour can be attached to entities; config fields: `radius`, `color`, `mode`, `offset_x`, `offset_y`, `enabled`.
- Lighting uses Arcade's LightLayer; ambient and enable/disable flags live in `config.json` (`lighting_enabled`, `lighting_ambient_color`).
- Lighting helpers live in `engine/lighting/types.py` (types), `engine/lighting/cookies.py` (light cookies), `engine/lighting/shafts.py` (light shafts), `engine/lighting/shadow_pipeline.py` (shadow rendering), `engine/lighting/shadow_selection.py` (shadow-light selection), `engine/lighting/occluder_utils.py` (occluder parsing), `engine/lighting/occluder_layer_builder.py` (occluder layer rebuild), `engine/lighting/static_light_builder.py` (static/dynamic light rebuild), `engine/lighting/lighting_stats.py` (lighting stats aggregation), `engine/lighting/polygon_raycaster.py` (shadow polygon ray-casting), `engine/lighting/shadowcast_snapshot.py` (shadowcast debug snapshot), and `engine/lighting/lighting_snapshot.py` (lighting state snapshot), all re-exported/used by `engine/lighting/__init__.py`.
- Editor Lights Tool (`L`): toggle lights mode, click empty space to add a light, click/drag to move, `Del` to remove, `Up/Down` (Shift for bigger steps) to change radius, `M` toggles mode, `C` cycles preset colors. Undo/redo works like other tools; save with `F6`.
- Day/Night: global cycle (config flags `day_night_enabled`, `day_night_cycle_length_seconds`, `day_night_start_hour`) interpolates ambient lighting over 24h. Legacy config keys `day_length_seconds` and `day_start_hour` still load as aliases. Scenes can override with `settings.time_of_day_hour`, `settings.day_night_enabled`, and `settings.day_night_cycle_length_seconds`. Dev console: `time_of_day`, `set_time_of_day <hour>`, `daynight on|off` (alias `day_night` on/off). Time-of-day persists in game state as `time_of_day_hours` and comes back on a load. `day_night_world_clock: true` makes it one clock for the whole game: a room's `time_of_day_hour` only seeds a new game, and the clock keeps running in rooms with `day_night_enabled` off (they just aren't tinted). Games hold it with `window.day_night.held = True` (runtime only; a load or a new game releases it).
- Behaviour: `ToggleSceneLights` listens for an event (`listen_event`) and toggles/forces on/off lights matching a `group` or `indices` in `scene.lights`. Mode options: `toggle`, `on`, `off`. Useful with `TriggerZone` to drive torches or alarms. With a `ToggleSwitch` take care: the lever keeps its position when the player leaves the room, but these lights start again as the room has them, so they fall out of step. What works, in 2D and in HD-2D (a test builds it with Studio's own steps and plays it): 1) the lever gets a "Set a flag" (`SetGameStateOnEvent`): event `switch_toggled`, `payload_field` `state`, `payload_value` `True`, and "Sets flags" wants `{"lever_on": true}`; 2) any other object that is always in the room (not the gate or the lamp) gets the second "Set a flag" (an object holds one of each, so not the lever again): the same event and field, `payload_value` `False`, and "Clears flags" takes `lever_on` (capital letters: "true" never matches); 3) the lamp has Show when on that flag: a `LightSource` in a 2D room, but in an HD-2D room (where `LightSource` gives no light) a `Campfire` with `flame` and `smoke` off; 4) a gate that opens when the lever is on has the flag in Show when's "Gone once set" list (`forbid_flags`). This is for one lever in a room: a second one would set and clear the same flag.

### Volumetric Fog Overlay (v1)

- Render-only fog layer that tints world space after lighting; HUD/UI are unaffected. Defaults are off, so visuals are unchanged unless explicitly enabled.
- Engine config keys (global defaults): `fog_enabled`, `fog_rgba`, `fog_density`, `fog_noise_speed`, `fog_noise_amount`.
- Scene overrides live in `settings.*` with the same keys.
- Fog `fog_rgba` resolution: scene `settings.fog_rgba` wins; else engine `fog_rgba` (if non-default); otherwise fog inherits ambient tint RGB automatically.

Moonlight fog (scene settings):
```json
{
  "settings": {
    "fog_enabled": true,
    "fog_rgba": [120, 160, 255, 200],
    "fog_density": 0.35,
    "fog_noise_speed": 0.12,
    "fog_noise_amount": 0.20
  }
}
```

Toxic horror fog (scene settings):
```json
{
  "settings": {
    "fog_enabled": true,
    "fog_rgba": [120, 255, 160, 220],
    "fog_density": 0.5,
    "fog_noise_speed": 0.2,
    "fog_noise_amount": 0.35
  }
}
```

### Animator behaviour (auto state + overrides)

- Optional auto state switching (off by default):
  - `enable_auto_state`: switch between `idle_clip` and `walk_clip` based on `speed_threshold`.
  - `idle_clip` (default `idle`), `walk_clip` (default `walk`), `speed_threshold` (default `1.0`).
  - `override_duration` (default `0.2`) default timer for temporary overrides.
  - `directional_mode`: set to `4-way` to use directional clips (`idle_*`/`walk_*` for up/down/left/right). `facing_default` sets the initial facing. PlayerController/EnemyAI update facing automatically so the Animator picks the right clip when directional_mode is enabled.
  - `8-way` adds the diagonals (`idle_up_right`, `walk_down_left`, ...): the facing is the nearest 45 degree sector of the movement, falling back to the 4-way clip when a diagonal clip is missing. Behaviours report their 4-way facing with `report_facing` (a diagonal containing it is kept); `set_facing` is an exact command and takes diagonals. A diagonal walked at least 0.1 s and dropped to one of its own cardinals in the last 0.12 s before a stop is kept (keyboard diagonals end with one key released early).
  - In `4-way` and `8-way`, a turn while moving or standing (`walk_up` -> `walk_up_right`, `idle_left` -> `idle_down_left`) keeps the clip's phase: the frame and its timer carry over (scaled if the frame counts differ), so the stride doesn't restart. Changing kind (walk to idle), an override, or a non-looping clip starts from the first frame as before.
    - A facing given with `set_facing` (a cutscene, a script) stands while the character stands: PlayerController's unchanged per-frame report doesn't undo it. Walking, or a changed report, turns the character again. A report that doesn't come every frame is always news: EnemyAI reports per swing while attacking, so its swings always turn it; while chasing or fleeing it reports every frame, like PlayerController (a scripted facing on a chasing enemy that is blocked and not moving stands). (With PlayerController's `speed` at or below the Animator's `speed_threshold`, walking doesn't count as walking for the Animator: only a changed report turns it.)
    - **Limitation:** 8-way is how the character looks, not where gameplay aims. Interaction (`engine/interaction.py` `_facing_vector`) and the melee swing (`Combat`) read `facing` from the entity's data first, and PlayerController keeps that as its 4-way facing: after walking up-right it is `right` (a diagonal goes to its horizontal, as in 4-way). So a character showing `idle_up_right` swings right and prefers the object straight right of it when several are in reach. An enemy diagonally up-right is hit only when it is close (measured with Combat's default `range` and `hitbox_size` of 32: hit at 44 px from the player's centre but not at 52 px, while straight right was hit up to 60 px). An object straight up wasn't hit at any distance measured (targets 32 px wide or less; the hitbox test is geometric, so a wider target can still be reached). The aim is exactly the same as in 4-way. A `set_facing` likewise changes only how the character looks: a cutscene that turns a standing player north (`up`) leaves PlayerController's facing at `down`, so interaction and the swing still aim down until the player walks.
- Other behaviours can force a temporary clip: `animator.request_state_override("attack", "attack", 0.3)`; after the timer expires, idle/walk resumes based on movement.

### EnemyAI behaviour (state machine)

- States: idle/patrol -> chase -> attack, with optional flee and dead handling.
- Key params: `detection_radius`, `lose_radius`, `attack_radius`, `attack_cooldown`, `repath_interval`, `use_patrol`, `flee_below_health`, `target_tag`, `attack_event`.
- When a target tagged `target_tag` enters `detection_radius`, the enemy chases; within `attack_radius` it attacks (emits `attack_event` and/or calls Combat/Shooter behaviours). If health falls below `flee_below_health` (fraction of max), it flees until clear.

### Workflow
1.  Start with `MESH_LEGACY_EDITOR=1` (or `mesh edit` on a project without a world).
2.  Enter Editor Mode (`F4`). Game logic will pause.
3.  **Selection**: Click an entity to select it. Move with Arrow Keys.
4.  **Inspector**: Press `TAB` to view/edit properties. Use Arrows to navigate/edit.
5.  **Palette**: Press `P` to open the palette. Select an item (1-9) and Left Click in the world to place it.
6.  **Edit**: Use `DELETE` to remove entities or `CTRL+D` to duplicate them.
7.  Press `F6` to save changes back to the scene file.
8.  Exit Editor Mode (`F4`) to resume gameplay.

### Zone Tool

-   Press `R` until the overlay shows `Tool: ZONE`.
-   Hold `SHIFT` while pressing the Arrow Keys to adjust the zone radius or hitbox size.
-   Press `T` to switch between the TriggerZone and Hitbox components when both are attached to the selected entity. `CTRL+R` still cycles through additional zone behaviours if there are more than two.

### Scene Hierarchy & Search
The editor includes a hierarchy panel to list and filter entities.

| Key | Action |
| :--- | :--- |
| **H** | Toggle Hierarchy Panel |
| **UP/DOWN** | Navigate list |
| **ENTER** | Select highlighted entity |
| **/** or **CTRL+F** | Focus Filter Input |
| **SHIFT+R** | Rename highlighted entity |

**Filtering:**
- Type to filter by entity name.
- Use `@BehaviourName` (e.g., `@Patrol`) to filter by behaviour.
- Unnamed sprites fall back to `Entity#<n>` labels so you can still find and filter them.
- Filters also match prefab display names, entity tags (from `mesh_entity_data["tags"]` or `mesh_tag`), and sprite class names. When nothing matches, the selection index is cleared so typing or deleting never causes errors.
- SHIFT+R enters rename mode for the highlighted entry; type the new name, press **ENTER** to commit, or **ESC** to cancel. Names are written back to `mesh_entity_data["name"]` and reflected immediately in the Inspector.
- Entity tags (from `mesh_entity_data["tags"]` or `mesh_tag`) appear inline, making it easier to identify doors, puzzles, hazards, etc.

### Prefab Palette Data

The Prefab Palette (toggled with **P**) reads from `assets/prefabs.json`. Each entry looks like:

```json
{
    "id": "crate",
    "display_name": "Crate",
    "entity": {
        "name": "Crate",
        "sprite": "assets/sprites/crate.png",
        "layer": "entities",
        "solid": true,
        "behaviours": ["Hitbox"]
    }
}
```

Fields:
- `id`: unique identifier for internal lookups.
- `display_name`: text shown in the palette overlay.
- `entity`: the same structure used in scene JSON (`name`, `sprite`, `layer`, `behaviours`, `tag`, etc.). `behaviours` should be an array; leave it empty if none are required.

To add a prefab, append a new object with those fields to `assets/prefabs.json`. The editor automatically reloads the file on the next run--no Python changes needed.

## Diagnostics / SelfTest

- Run quick engine smoke checks (behaviours, scenes, worlds) without the full pytest suite:
  - CLI: `python mesh_cli.py selftest`
  - In-game console: `selftest`
- Output shows how many checks passed and lists any failing behaviours/scenes with their error messages.
- Use this when editing behaviours/scenes to catch obvious breakage before shipping or running the full test suite.
- For the full diagnostics pipeline (verify-all artifacts, debug-report/health-report CLIs, editor debug overlay), see [docs/debug_diagnostics.md](debug_diagnostics.md).

## XP & Player Stats

- Config (defaults in `config.json` / `EngineConfig`):
  - `xp_base`, `xp_per_level`
  - `player_base_max_hp`, `player_base_attack`, `player_base_defense`, `player_base_speed`
  - Per-level growth: `player_hp_per_level`, `player_attack_per_level`, `player_defense_per_level`, `player_speed_per_level`
- Game state:
  - Stored in `GameStateController` (`level`, `xp`), persisted with saves.
  - Derived stats computed from config.
- Behaviour:
  - `GrantExperience`: attach to enemies to award XP on their death event (`died`). Config: `xp`, `event` (default `died`), `target_tag`.
- Console:
  - `xp [get|add <n>|set <n>|level <n>]`
  - `stats` to print derived stats.

## Zero-Hand-Edit Demo Flow

Three rooms with people, quests and a puzzle, made with commands alone. Run the commands in a project's folder:

1.  **Make the rooms:** a hub, an interior and a dungeon, with a merchant, a guard, an elder and two quests. It checks the
    project at the end.
    ```bash
    mesh wizard new-region --name-prefix demo_region --template hub-interior-dungeon --run
    ```

2.  **Join them:** the doors the template puts in lead to rooms that don't exist, so add your own.
    ```bash
    mesh edit-scene scenes/demo_region_hub.json --add-transition scenes/demo_region_interior.json --at 100,200
    mesh edit-scene scenes/demo_region_interior.json --add-transition scenes/demo_region_dungeon.json --at 100,200
    ```

3.  **Add more:**
    ```bash
    mesh new-quest demo_quest
    mesh place-npc vendor --into scenes/demo_region_hub.json --x 300 --y 400
    mesh add-puzzle --scene-path scenes/demo_region_dungeon.json --prefix demo_puzzle --switch-x 100 --switch-y 100 --door-x 200 --door-y 200 --reward-x 300 --reward-y 200 --item potion
    ```

4.  **Check:**
    ```bash
    mesh validate-all --strict
    ```
