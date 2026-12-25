# Replay Suite

`mesh_cli replays run` makes episode replays a first-class deterministic regression gate with golden digests.

## Command

```powershell
python -m mesh_cli replays run --suite replays/suite.json --out-dir artifacts/replay_suite --seed 123 --budgets-only-on linux
```

Options:

- `--budgets-only-on all|linux|windows|none`: enforce case budgets only on selected platform kind (default `all`). CI passes `linux`, where
  the limits were set; with `all`, a Windows PC may break the campaigns' p95 or slowest-step limit with nothing wrong;
  the run then says so and names this option.
- `--json`: print `suite_report.json` payload to stdout.
- `--quiet`: suppress normal text output.

`replays run --update-golden` is intentionally blocked; use `replays update-golden --reason "..."` so golden changes are explicit and reviewable.

## Safe Golden Update Command

Use `mesh_cli replays update-golden` when a behavior change is intentional and reviewed:

```powershell
python -m mesh_cli replays update-golden --suite replays/suite.json --out-dir artifacts/replay_suite --seed 123 --reason "Intentional replay behavior change"
```

Options:

- `--case <id>`: update one suite case only.
- `--reason "<text>"`: required when golden files would change.
- `--allow-no-reason`: bypass reason requirement for exceptional cases.
- `--max-changed <N>`: fail before writing if more than `N` cases would change.
- `--dry-run`: compute and report changes without modifying golden files.
- `--json`: print `update_golden_report.json` payload to stdout.
- `--quiet`: suppress normal text output.

Safety behavior:

- `--out-dir` must already exist.
- Unknown suite modes are rejected unless `--allow-unknown-mode` is provided.
- If changes are detected and `--reason` is missing, command fails unless `--allow-no-reason` is set.
- Per-case deterministic diffs are written to `<out-dir>/<id>/golden_diff.txt`.

## Suite Format

`replays/suite.json` is a JSON array:

```json
[
  {
    "id": "ep01",
    "scene": "scenes/episode_01_intro.json",
    "script": "replays/ep01.json",
    "golden": "replays/golden/ep01_golden.json",
    "budgets": {
      "max_total_ms": 1500,
      "max_tick_cpu_ms_p95": 200,
      "max_tick_cpu_ms_max": 250
    }
  }
]
```

Each limit's name says what it measures: `max_total_ms` is on the clock, `max_tick_cpu_ms_p95` and `max_tick_cpu_ms_max` are
processor time (see "Ticks are judged in processor time" below). `max_tick_ms_p95` and `max_tick_ms_max`, the same two on the
clock, still work in a suite file, but no case in `replays/suite.json` sets them. Every limit is optional.

Each case runs `mesh_cli episode replay-check` in-process and writes artifacts to:

- `<out-dir>/<id>/replay_report.json`
- `<out-dir>/<id>/events.ndjson`
- `<out-dir>/<id>/digests.json`
- `<out-dir>/<id>/final_state_bundle.json`
- `<out-dir>/<id>/performance.json`

Campaign-mode cases currently ignore replay seed by design and report `seed_ignored: true` in case artifacts/suite reports.

`performance.json` includes the measured timings (they vary from run to run and are never part of a golden):

- `total_ms`
- `tick_ms_list` (rounded to 3 decimals)
- `tick_ms_p50`
- `tick_ms_p95`, `tick_ms_max` (on the clock)
- `tick_cpu_ms_p95`, `tick_cpu_ms_max` (processor time) and `busiest_ticks`, the 3 ticks that used most
- `saves`: how long each save held the game (report only)
- budget evaluation (`ok/skipped/violations`, and `slow_on_clock`, report only)

## Golden Contract

Each golden file stores:

- `expected_event_digest`
- `expected_world_digest`
- `expected_final_state_digest`
- counts and first/last previews for readability

Default behavior compares run output to golden and fails on mismatch.  
Mismatch details are written to `<out-dir>/suite_report.json` and `<out-dir>/suite_report.txt`.

### Digest Projection Stability

Replay artifacts intentionally remain rich for debugging (`replay_report.json`, timings, provenance-like metadata).
Golden digests are computed from projected payloads so report-only metadata does not churn goldens.

Excluded report-only keys include:

- `seed_ignored`
- `timing` and any key prefixed with `timing*`
- `host`
- `env` / `environment`
- `provenance`
- `platform`
- `python_version`
- `generated_at`
- `tool_version`

These are excluded because they describe runtime/report context, not gameplay state transitions.
Gameplay-relevant changes (event types/payloads, digest sequence, final state content) still change digests.

### Quest scoping (golden schema 2)

Digested quest state holds only the quests a replay is about: those it declares (campaign `quests` list, the episode's own
quest) plus any quest that is not pristine in that snapshot. Untouched, undeclared catalogue quests are excluded, so adding
unrelated quests to `assets/data/quests.json` does not invalidate goldens (`mesh_cli.replay_digest_projection.scope_quest_state`).

### Digest Projection Policy

Digest projection is policy-gated by a stable config constant:

- `mesh_cli.replays.DIGEST_PROJECTION_POLICY`

If you intentionally change projection behavior:

1. Edit `DIGEST_PROJECTION_POLICY` (keys/prefixes) intentionally.
2. Update the ratchet expectation in `tests/test_replay_digest_projection_policy.py`.
3. Re-run replay suite tests to confirm gameplay-vs-report separation still holds.

This keeps digest-relevant fields reviewable and prevents silent drift where reporting metadata starts influencing goldens.

## Updating Goldens

Recommended workflow:

```powershell
python -m mesh_cli replays run --suite replays/suite.json --out-dir artifacts/replay_suite --seed 123 --budgets-only-on linux
python -m mesh_cli replays update-golden --suite replays/suite.json --out-dir artifacts/replay_suite --seed 123 --case ep02 --dry-run
python -m mesh_cli replays update-golden --suite replays/suite.json --out-dir artifacts/replay_suite --seed 123 --case ep02 --reason "Adjusted ep02 scripted interactions"
```

Then review:

- `<out-dir>/update_golden_report.json`
- `<out-dir>/update_golden_report.txt`
- `<out-dir>/<id>/golden_diff.txt` for changed cases

Finally re-run `replays run` to confirm the ratchet passes before committing.

## Ticks are judged in processor time (TD4 Q10)

The tick limits kept failing on CI on a tick that waited (286 ms on the clock, 17 ms of CPU). In every breach that could be
looked up it was ep05's scripted save, often slow in all three executions of the run. A save flushes to disk on the game's
own thread; that the wait on CI is that flush is inferred, and `saves` (below) now measures it. So
`max_tick_cpu_ms_max` judges the largest CPU time over all ticks of the canonical run, and `max_tick_cpu_ms_p95` the p95 CPU
time over the pooled ticks (next section). Only the total stays on the clock:

- **Counted:** user and system time of every thread of the replay's process (`time.process_time()`): game code, native code,
  garbage collection, and a worker thread the tick waits for. Threads that run side by side add up, so it can exceed the
  clock.
- **Not counted:** waiting (a sleep, the disk, a lock, another process) and child processes.
- **No longer caught:** waits that stay under `max_total_ms`, however many ticks they hit. ep05 may wait about 2.8 s of its
  3 s over its 18 ticks and pass. A slow save is such a wait, so it is recorded on its own:
- **Saves (report only, no limit).** `saves` lists every save of every execution: its `execution`, `tick` and `slot`, how long
  it held the game (`ms`), its `cpu_ms`, the difference (`wait_ms`), and the time and number of its disk flushes
  (`flush_ms`, `flushes`). A `wait_ms` close to `flush_ms` waited for the disk. The job summary shows each case's longest wait.
- On Windows the CPU clock moves in steps of about 15.6 ms, so a figure there can be that much off.
- The tick with the most CPU time need not be the slowest on the clock. `tick_ms_p95` and `tick_ms_max` stay in every report,
  and a tick that is over the lower CPU limit (the p95's: 200 ms for an episode, 100 ms for a campaign) on the clock is listed, from each
  execution's 3 slowest, under `slow_on_clock` with both figures. It is report only.

## Pooled tick timing (T-07)

Episode cases are short (8 to 18 ticks), and nearest-rank p95 of fewer than 20 samples is just the slowest tick, so one
slow tick used to fail the p95 limit. The budget values are unchanged; the measurement is not:

- `replay-check` already runs the episode twice (`run_1`, `run_2`). When a suite case has fewer than
  `MIN_TICK_SAMPLES` (40) tick samples in those, it runs further fresh, timing-only executions in the same process
  until it has 40, at most `MAX_TIMING_EXECUTIONS` (10) executions in all. 40 samples is the smallest pool whose p95 (the
  38th smallest) ignores the two slowest ticks: one or two slow ticks pass, a slowdown in more than 5% of ticks still
  fails.
- `tick_ms_p95` and `tick_cpu_ms_p95` are computed over the pooled samples. **What
  that p95 is:** ep05 pools 3 executions of 18 ticks, and the p95 of 54 samples is the third slowest. Every execution has the
  same slow ticks (a room load, a save), so it is in effect the best of the three executions' slowest ticks, not a typical
  tick. A tick that is slow in every execution fails it.
- `total_ms`, `tick_ms_max` and `tick_cpu_ms_max` stay the canonical `run_1` values, so `max_total_ms` is still one replay's total.
- Digests, events, final state and goldens come from `run_1` only. Every repeat builds a fresh context and must
  reproduce `run_1`'s digests, events and final state exactly, otherwise the case fails (nondeterminism).
- No warm-up is excluded: the runner has no such notion, setup happens before the first tick, and pooling dilutes any
  one-off cost.
- `performance.json` / `timings.json` carry a `pooled` object: `min_samples`, `min_samples_met`, `executions`,
  `repeats` (beyond `run_1` and `run_2`), `samples_per_execution`, `total_ms_per_execution`, `pooled_count`,
  `tick_ms_p50`, `tick_ms_p95`, `tick_ms_max`, `tick_cpu_ms_p95`.
  `tick_ms_count` / `tick_ms_list` remain the canonical execution's.
- Campaign cases are timed too, over their two runs: a campaign's tick is one room load or one scripted step, with the frames
  it runs. Their limits are judged as the episodes' are: p95 100 ms and slowest step 250 ms in CPU time, the whole replay
  3,000 ms on the clock. They were set from 49 passing CI runs on Linux (worst seen: 50 ms, 144 ms and 1,655 ms): their
  `replay-timing-replays-*` artifacts (`docs/ci.md`), from run 51276425731 (2026-12-23) to 51470835822 (2026-12-24). The older
  limits never judged anything, because campaigns recorded 0 ms. Most steps take about 1 ms, so the p95 is in effect a room
  load or a save, not a typical step.
- The timed executions (`run_1`, `run_2`, every repeat, both campaign runs) run with the host process's existing heap collected and then
  frozen (`gc.collect()` + `gc.freeze()`, `gc.unfreeze()` afterwards, even on an exception), so a full collection of an
  unrelated heap (the pytest process's, #612) can't land inside a timed tick. Collections of what the replay itself
  allocates still happen inside its ticks and are still timed. A host that already froze objects of its own is left
  alone (no collect, no freeze), because `gc.unfreeze()` would release those too. This is the replay harness only; the
  engine's gc policy is unchanged.

## CI Budget Notes

The CI replay jobs enforce the budgets, the episodes' and the campaigns', on Linux only:

```powershell
python -m mesh_cli replays run --suite replays/suite.json --out-dir artifacts/replay_suite --seed 123 --budgets-only-on linux --quiet
```

This avoids most Windows timing noise. ep05's limits are also enforced on Windows, by `tests/test_replay_tick_sample_pooling.py`.

The suite runs on every pull request and push as the required `replays (ubuntu-latest, py3.11)` job (R-2), and again in the release `ship` job.

CI policy: CI only runs `mesh_cli replays run` and never updates goldens automatically.
