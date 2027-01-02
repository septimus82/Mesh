"""F13-C (#422): CI's full suite as deterministic shards, and the proof that together they ran it once.

Each OS's default suite (``not slow and not e2e``) runs as several jobs, ``pytest (<os>, py3.11, shard K/N)`` (Linux's N
is 3, plan ``default``; Windows' is 4, plan ``default-windows``: ``PLAN_SHARDS``), each running whole test modules (so a
module's fixtures and test order stay together; ``tooling/ci_shards_plugin.py`` keeps them):

- the plan's pinned modules, the heaviest by measured duration, go to the shard that balances them;
- every other module, present or new, goes to ``sha256(path) % shards + 1``: fixed, whatever else changes.

Each shard collects the whole suite, then keeps its own modules, and writes a record (``ci_shards_plugin``). Each OS's
``tests`` fan-in runs ``python3 tooling/ci_shards.py check`` on its records, with its plan and count, which fails unless
every check in ``check`` holds: all shards finished and passed, on the same commit, the same collection and the same
scheme; each ran exactly its modules' tests, no test twice, none missing, every selected test with an outcome, and the
suite holds at least ``DEFAULT_MIN_SELECTED`` tests (``check --shards 1`` still checks a whole run as one shard,
``--mesh-shard 1/1``).

The gpu lane (``extended.yml``) is split the same way on Windows, by its own plan (``--plan gpu``: its own pins, so the
default suite's balance and the gpu lane's never move each other), into four shards (``PLAN_SHARDS``):
``gpu (windows-latest, py3.11, shard 1/4)`` to ``4/4``, each collecting the whole ``gl`` selection, and a
fan-in named ``gpu (windows-latest, py3.11)`` that runs ``check --plan gpu --shards 4 --min-selected N``: the same
checks, plus the lane's ``min_selected`` applied to the whole selection.
Linux's gpu lane (#422 CI-422B) is split the same way by a plan of its own, ``gpu-linux`` (``--shard-plan gpu-linux``):
Linux's module costs aren't Windows' (the slowest Linux modules include one Windows' plan leaves to the hash), so each
OS's pins come from its own lane's timings and neither moves the other. Its fan-in is ``gpu (ubuntu-latest, py3.11)``.

Standard library only: the fan-in runs it with the runner's own ``python3``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

SHARDS = 2  # (the split when none is given; each plan's own count is in PLAN_SHARDS)
# The default suite's floor (#648): CI's checks of it on both OSes (``check --min-selected``: each OS's fan-in over its
# shards) fail when it collects fewer tests, so a conftest, marker or collection
# change that drops most of the suite turns CI red instead of green. Set about 3.7% under what the default lane collects
# (15,582 at db57ed9b + #862), so the suite can grow to 15,789 before it must rise; tests/test_test_lanes_contract.py
# keeps it within 5% of what the suite collects. A legitimate
# test removal lowers it on purpose, in the same PR; growth past 5% raises it there too.
# 14,800 -> 15,000 with R-P0's render_bench tests: the default lane collects 15,582 here (db57ed9b + #862), and 14,800
# had fallen just over 5% under it.
# 15,000 -> 15,300 with the minimap's tests (#875), then -> 15,500 with the equipment-slots tests (#876): the combined
# tree collects about 16,050, and the figures above describe the older floor.
# 15,600 -> 16,000 with TD2-S5b's tests (#908): the default lane collects 16,430 (16,406 before them).
# 16,000 -> 16,700 with the Windows ceiling's real-run tests (#950): the default lane collects 16,874 (CI at e5758268).
# 16,700 -> 17,400 with TD4's tests (#1011): the default lane collects 17,581, and 16,700 was under 95% of it.
# 17,400 -> 18,000 after the debt packages (#1052 to #1063): the default lane collects 18,150.
# 18,000 -> 18,500 after the bug packages (#1070 to #1077): the default lane collects 18,987.
# 18,500 -> 19,000 with the old rooms' and lights' tests (#1089).
# 19,000 -> 19,400 with the shops' and switches' tests (#1088): the default lane collects 19,483.
# 19,400 -> 20,000 with the quest forms' tests, on the quest operations' (#1106): the default lane collects 20,424.
# 20,000 -> 20,500 with the moving structures' tests (#1133): the default lane collects 20,972, and 21,067 with #1130 and #1132.
DEFAULT_MIN_SELECTED = 20_500
SCHEME = "f13c-3"  # (bump when the assignment rule changes: records of another scheme are refused; 3: the 2026-12 re-pin)
RECORD_SCHEMA = 1
OK_OUTCOMES = ("passed", "skipped", "xfailed", "xpassed")  # (what lets an unsharded run pass too)
# Linux's default suite (ci.yml's ``pytest (ubuntu-latest, py3.11, shard K/3)``): three shards, its 30 heaviest modules
# pinned to balance the three given where the hash puts the rest. Measured on CI's Linux shards, the mean of 8 green push
# runs 51674272172-51788461216 (setup + call + teardown), less what two replay modules save by not repeating work: 1,491 s
# in all, 2,212 modules; the hash alone gave the rest 279/261/217 s, with the pins 500/490/501 s (each run's three within
# 86 s of each other). As two shards by older pins they had drifted to 687/891 s, and 2/2 decided how long most runs took.
# Re-measure and re-pin (bumping SCHEME) when the shards drift far apart.
PINNED: dict[str, int] = {
    "tests/test_replay_cpu_budget.py": 3,  # 85.7 s
    "tests/test_replay_tick_sample_pooling.py": 2,  # 65.5 s
    "tests/test_cli_write_guard.py": 1,  # 51.2 s
    "tests/test_mcp_project_ownership.py": 3,  # 39.0 s
    "tests/test_replay_digest_scoping.py": 2,  # 37.6 s
    "tests/test_mesh_net_burst.py": 1,  # 34.8 s
    "tests/test_stale_plan_undo.py": 3,  # 34.2 s
    "tests/test_studio_project_ownership.py": 2,  # 32.1 s
    "tests/test_live_bridge_request_states.py": 1,  # 24.9 s
    "tests/test_studio_object_identity.py": 3,  # 23.5 s
    "tests/test_ai_write_paths.py": 1,  # 23.5 s
    "tests/test_water_passable.py": 2,  # 20.5 s
    "tests/test_studio_undo_history_sharing.py": 3,  # 18.9 s
    "tests/test_logging_policy_contract.py": 1,  # 18.4 s
    "tests/test_cli_new_force_safety.py": 2,  # 18.3 s
    "tests/test_mesh_net_prediction.py": 3,  # 17.7 s
    "tests/test_ownership_matrix.py": 1,  # 17.4 s
    "tests/test_authoring_session_discovery.py": 2,  # 16.8 s
    "tests/test_legacy_file_ops_real_window.py": 3,  # 14.4 s
    "tests/test_cli_replays_run_command.py": 1,  # 13.7 s
    "tests/test_cli_followups_s12b.py": 3,  # 13.6 s
    "tests/test_window_access_ratchet.py": 2,  # 13.2 s
    "tests/test_studio_ai_base_revision.py": 1,  # 13.2 s
    "tests/test_version_single_source_policy.py": 3,  # 13.1 s
    "tests/test_episode_06_ep06_integration.py": 2,  # 13.0 s
    "tests/test_user_dir_guard.py": 1,  # 12.4 s
    "tests/test_world_project_packs_only.py": 3,  # 12.1 s
    "tests/test_hd2d_shared_models.py": 2,  # 12.1 s
    "tests/test_export_bundle_replacement.py": 1,  # 11.6 s
    "tests/test_environment_clock_scan.py": 3,  # 11.5 s
}

# Windows' default suite (ci.yml's ``pytest (windows-latest, py3.11, shard K/4)`` and extended.yml's Python 3.13 run of it,
# ``--mesh-shard-plan default-windows``): four shards, measured and pinned like Linux's on the same 8 runs: 2,082 s in
# all; the hash alone gave the rest 242/309/264/306 s, with the pins 522/519/522/518 s (each run's four within 70 s of
# each other). Three shards ran 747/591/792 s. Re-measure and re-pin (bumping SCHEME) when the shards drift far apart.
DEFAULT_WINDOWS_PINNED: dict[str, int] = {
    "tests/test_baseline_growth.py": 1,  # 89.7 s
    "tests/test_replay_cpu_budget.py": 3,  # 63.5 s
    "tests/test_cli_write_guard.py": 4,  # 59.4 s
    "tests/test_stale_plan_undo.py": 2,  # 49.0 s
    "tests/test_authoring_session_discovery.py": 3,  # 47.9 s
    "tests/test_studio_project_ownership.py": 1,  # 47.1 s
    "tests/test_mcp_project_ownership.py": 2,  # 42.3 s
    "tests/test_replay_digest_scoping.py": 4,  # 41.9 s
    "tests/test_replay_tick_sample_pooling.py": 3,  # 41.5 s
    "tests/test_export_follows_config.py": 1,  # 39.1 s
    "tests/test_mesh_net_burst.py": 2,  # 35.9 s
    "tests/test_mesh_net_prediction.py": 4,  # 27.7 s
    "tests/test_live_bridge_request_states.py": 3,  # 27.2 s
    "tests/test_studio_object_identity.py": 1,  # 26.8 s
    "tests/test_wizard_run_applies_its_plan.py": 4,  # 26.3 s
    "tests/test_ai_write_paths.py": 2,  # 26.0 s
    "tests/test_exported_game_locales.py": 3,  # 25.7 s
    "tests/test_cli_new_force_safety.py": 1,  # 23.6 s
    "tests/test_water_passable.py": 4,  # 22.3 s
    "tests/test_export_bundle_replacement.py": 2,  # 21.6 s
    "tests/test_ownership_matrix.py": 1,  # 20.1 s
    "tests/test_export_bundle.py": 3,  # 19.5 s
    "tests/test_cli_followups_s12b.py": 2,  # 19.3 s
    "tests/test_legacy_file_ops_real_window.py": 4,  # 18.0 s
    "tests/test_cli_replays_run_command.py": 1,  # 17.9 s
    "tests/test_mesh_net_owed.py": 3,  # 17.3 s
    "tests/test_picker_behaviour_contract.py": 4,  # 16.6 s
    "tests/test_studio_ai_base_revision.py": 2,  # 16.2 s
    "tests/test_window_access_ratchet.py": 1,  # 16.2 s
    "tests/test_logging_policy_contract.py": 3,  # 16.2 s
}


# The gpu lane's (``python -m tooling.test_tiers --shard K/4 gpu``): four shards, the 30 heaviest modules that name their GL
# opt-in pinned to balance the four given where the hash puts the rest. Measured on CI's Windows gpu lane (Mesa llvmpipe), the mean of 8 green
# Extended push runs 51674272037-51788461226 (setup + call + teardown): 3,847 s in all, 141 modules; the hash alone gave
# the rest 230/340/226/330 s, with the pins 951/975/954/966 s (each run's four within 128 s of each other). Runners differ by up to 0.74-1.19x per job, so three
# shards of 1,282 s took 23-31 minutes, Extended's slowest jobs. The 5.7 (ii) HD-2D e2e leg is pinned to the lightest shard.
# Re-measure and re-pin (bumping SCHEME) when the shards drift far apart.
GPU_PINNED: dict[str, int] = {
    "tests/test_terrain_gpu.py": 3,  # 292.0 s
    "tests/test_hd2d_lighting_controls_gpu.py": 1,  # 200.9 s
    "tests/test_water_gpu.py": 2,  # 178.6 s
    "tests/test_mesh_net_hd2d_gpu.py": 4,  # 174.0 s
    "tests/test_fire_gpu.py": 1,  # 155.7 s
    "tests/test_studio_panel_scroll_gpu.py": 4,  # 153.7 s
    "tests/test_dialogue_reopen_gpu.py": 3,  # 152.5 s
    "tests/test_weather_authoring_gpu.py": 2,  # 134.4 s
    "tests/test_hd2d_m1b_scene_gpu.py": 1,  # 108.5 s
    "tests/test_scatter_gpu.py": 2,  # 100.5 s
    "tests/test_hd2d_bloom_gpu.py": 4,  # 87.9 s
    "tests/test_mesh_net_gpu.py": 3,  # 82.1 s
    "tests/test_hd2d_asset_pipeline_gpu.py": 1,  # 80.2 s
    "tests/test_river_falls_gpu.py": 4,  # 77.0 s
    "tests/test_hd2d_starter_gpu.py": 4,  # 70.8 s
    "tests/test_hd2d_haze_gpu.py": 3,  # 64.0 s
    "tests/test_hd2d_post_gpu.py": 2,  # 61.2 s
    "tests/test_weather_collisions_gpu.py": 1,  # 53.7 s
    "tests/test_hd2d_studio_gpu.py": 2,  # 53.5 s
    "tests/test_studio_3d_selection_gpu.py": 3,  # 49.1 s
    "tests/test_studio_workflow_polish_gpu.py": 1,  # 47.9 s
    "tests/test_river_tool_gpu.py": 3,  # 44.4 s
    "tests/test_river_gpu.py": 2,  # 42.2 s
    "tests/test_studio_workspace_gpu.py": 1,  # 41.0 s
    "tests/test_indoor_weather_gpu.py": 4,  # 40.3 s
    "tests/test_room_file_ownership_gpu.py": 3,  # 37.0 s
    "tests/test_water_passable_gpu.py": 2,  # 34.3 s
    "tests/test_surface_fx_gpu.py": 1,  # 33.6 s
    "tests/test_dof_studio_gpu.py": 4,  # 32.4 s
    "tests/test_start_room_music_gpu.py": 2,  # 31.2 s
    "tests/test_e2e_creator_workflow.py": 3,  # 6.9 s
}
# Linux's gpu lane (``--shard 1/2 --shard-plan gpu-linux gpu``, #422 CI-422B): its 12 heaviest modules, pinned to balance
# the two given where the hash puts the rest. Measured on CI's Linux gpu lane (Xvfb + Mesa llvmpipe), the mean of 7
# green Extended runs at 1d11670-af380e7 on 5 CPU models (EPYC 9V45/9V74/7763, Xeon 8370C/6973P-C; setup + call +
# teardown): 1,129-1,863 s in all, 66 modules; the hash alone gave the rest 191/290 s, with the pins 767/767 s (each run
# within 3% of even). Re-measure and re-pin (bumping SCHEME) when the shards drift far apart. (S1 5.9 left these pins:
# Linux's gpu shards, at 913/816 s on the same 6 runs, are far off Extended's critical path; it only pinned the 5.7 (ii)
# HD-2D e2e leg to the lighter shard.)
GPU_LINUX_PINNED: dict[str, int] = {
    "tests/test_dialogue_reopen_gpu.py": 1,  # 176.4 s
    "tests/test_hd2d_lighting_controls_gpu.py": 1,  # 169.4 s
    "tests/test_terrain_gpu.py": 1,  # 163.4 s
    "tests/test_fire_gpu.py": 2,  # 81.5 s
    "tests/test_studio_workflow_polish_gpu.py": 2,  # 73.7 s
    "tests/test_weather_authoring_gpu.py": 2,  # 72.3 s
    "tests/test_water_gpu.py": 1,  # 67.7 s
    "tests/test_hd2d_asset_pipeline_gpu.py": 2,  # 59.6 s
    "tests/test_scatter_gpu.py": 2,  # 56.6 s
    "tests/test_hd2d_starter_gpu.py": 2,  # 49.9 s
    "tests/test_hd2d_post_gpu.py": 2,  # 48.5 s
    "tests/test_hd2d_studio_gpu.py": 2,  # 35.4 s
    "tests/test_e2e_creator_workflow.py": 2,  # 3.4 s (5.7 ii, the lighter shard)
}
# Each split's pins, by plan name: ``default`` is the default suite's on Linux and ``default-windows`` on Windows
# (ci.yml), ``gpu`` Windows' gpu lane's and ``gpu-linux`` Linux's (extended.yml).
PLANS: dict[str, dict[str, int]] = {"default": PINNED, "default-windows": DEFAULT_WINDOWS_PINNED, "gpu": GPU_PINNED,
                                    "gpu-linux": GPU_LINUX_PINNED}
# How many shards each plan's pins are for (its workflow's matrix and fan-in ``--shards``): a plan's pins apply only at
# its own count; split any other way, every module goes by the hash.
PLAN_SHARDS: dict[str, int] = {"default": 3, "default-windows": 4, "gpu": 4, "gpu-linux": SHARDS}


def module_of(nodeid: str) -> str:
    """The test module a test (or collected node) belongs to, as a repository-relative path."""
    return nodeid.split("::", 1)[0].replace("\\", "/")


def shard_of(module: str, shards: int = SHARDS, plan: str = "default") -> int:
    """The shard (1-based) that runs ``module``: its pinned shard in ``plan``, else one fixed by its path's SHA-256."""
    if shards == 1:
        return 1
    pinned = PLANS[plan]
    if shards == PLAN_SHARDS[plan] and module in pinned:
        return pinned[module]
    return int(hashlib.sha256(module.encode("utf-8")).hexdigest(), 16) % shards + 1


def scheme_digest(shards: int, plan: str = "default") -> str:
    """What decides the assignment, as one digest: two records agree on it, or they weren't split the same way. (The
    plans' pins differ, so their digests do; the default plan's is what it was before plans.)"""
    scheme = {"scheme": SCHEME, "shards": shards,
              "pinned": dict(sorted(PLANS[plan].items())) if shards == PLAN_SHARDS[plan] else {}}
    return hashlib.sha256(json.dumps(scheme, sort_keys=True).encode("utf-8")).hexdigest()


def ids_digest(ids: list[str]) -> str:
    """One digest for a set of test ids, whatever their order."""
    return hashlib.sha256("\n".join(sorted(ids)).encode("utf-8")).hexdigest()


def normalize(nodeid: str, root: str) -> str:
    """A test id with its checkout's absolute path (some parametrize over files) written as ``<repo>``, in any of the
    forms an id holds it: with either separator, or with backslashes escaped (pytest's ids double them)."""
    back = root.replace("/", "\\")
    for form in (back.replace("\\", "\\\\"), back, root.replace("\\", "/")):
        if form:
            nodeid = nodeid.replace(form, "<repo>")
    return nodeid


def _ids(record: dict[str, Any], key: str) -> list[str]:
    value = record.get(key)
    return [str(v) for v in value] if isinstance(value, list) else []


def _outcomes(record: dict[str, Any]) -> dict[str, str]:
    value = record.get("outcomes")
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def check(records: list[dict[str, Any]], *, shards: int = SHARDS, commit: str | None = None,
          junit: dict[int, dict[str, int] | None] | None = None, plan: str = "default",
          min_selected: int = 0) -> tuple[list[str], dict[str, Any]]:
    """``(problems, summary)`` for the records of one run's shards: no problems only when, together, they ran the
    whole collected suite exactly once, every test with an outcome a whole run would pass with, on one commit and
    ``plan``'s scheme, and the suite holds at least ``min_selected`` tests (a lane's floor, for the whole of it). With
    ``junit`` (each shard's JUnit counts, ``junit_counts``), each shard's report must agree with its record. Skipped
    tests pass, as in an unsharded run, and the summary lists each."""
    if plan not in PLANS:
        return [f"no shard plan named {plan!r}"], {}
    problems: list[str] = []
    by_shard: dict[int, dict[str, Any]] = {}
    for record in records:
        shard = record.get("shard")
        if not isinstance(shard, int) or not 1 <= shard <= shards:
            problems.append(f"a record names no shard of {shards}: {shard!r}")
        elif shard in by_shard:
            problems.append(f"two records for shard {shard}/{shards}")
        else:
            by_shard[shard] = record
    missing = [k for k in range(1, shards + 1) if k not in by_shard]
    if missing:
        problems.append(f"no record from shard(s) {', '.join(f'{k}/{shards}' for k in missing)}: missing, cancelled "
                        "or stopped before it finished")
    if problems:
        return problems, {}
    expected_scheme = scheme_digest(shards, plan)
    first = by_shard[1]
    collected = _ids(first, "collected")
    for k, record in sorted(by_shard.items()):
        label = f"shard {k}/{shards}"
        if record.get("schema") != RECORD_SCHEMA or record.get("complete") is not True:
            problems.append(f"{label}: its record is incomplete or of another format")
            continue
        if record.get("shards") != shards:
            problems.append(f"{label}: split into {record.get('shards')} shards, not {shards}")
        if record.get("exitstatus") != 0:
            problems.append(f"{label}: pytest exited {record.get('exitstatus')}")
        if commit and record.get("commit") != commit:
            problems.append(f"{label}: ran commit {record.get('commit')}, this run is {commit}")
        if record.get("commit") != first.get("commit"):
            problems.append(f"{label}: ran commit {record.get('commit')}, shard 1/{shards} {first.get('commit')}")
        if record.get("scheme_digest") != expected_scheme:
            problems.append(f"{label}: assigned modules by another scheme")
        own = _ids(record, "collected")
        if record.get("collected_digest") != ids_digest(own):
            problems.append(f"{label}: its collection list doesn't match its own digest")
        if ids_digest(own) != ids_digest(collected) or record.get("collection_skips") != first.get("collection_skips"):
            problems.append(f"{label}: collected a different suite from shard 1/{shards}")
        selected = _ids(record, "selected")
        if len(set(selected)) != len(selected):
            problems.append(f"{label}: selected a test twice")
        expected = sorted(nodeid for nodeid in collected if shard_of(module_of(nodeid), shards, plan) == k)
        if sorted(selected) != expected:
            problems.append(f"{label}: ran {len(selected)} tests, its modules hold {len(expected)}")
        outcomes = _outcomes(record)
        without = sorted(set(selected) - set(outcomes))
        if without:
            problems.append(f"{label}: {len(without)} selected test(s) have no outcome, e.g. {without[0]}")
        extra = sorted(set(outcomes) - set(selected))
        if extra:
            problems.append(f"{label}: outcomes for {len(extra)} test(s) it didn't select, e.g. {extra[0]}")
        failed = sorted(nodeid for nodeid, outcome in outcomes.items() if outcome not in OK_OUTCOMES)
        if failed:
            problems.append(f"{label}: {len(failed)} test(s) didn't pass, e.g. {failed[0]} ({outcomes[failed[0]]})")
        if junit is not None:
            counts = junit.get(k)
            skips = len(_ids(record, "collection_skips"))
            raw = record.get("subtests")
            sub: dict[str, int] = {str(k): int(n) for k, n in raw.items()} if isinstance(raw, dict) else {}
            expected_counts = {"tests": len(outcomes) + skips + sum(sub.values()), "failures": 0, "errors": 0,
                               "skipped": sum(1 for o in outcomes.values() if o in ("skipped", "xfailed"))
                               + skips + sub.get("skipped", 0)}
            if counts is None:
                problems.append(f"{label}: no JUnit report")
            elif counts != expected_counts:
                problems.append(f"{label}: its JUnit report says {counts}, its record {expected_counts}")
    selected_all = [nodeid for record in by_shard.values() for nodeid in _ids(record, "selected")]
    twice = sorted(nodeid for nodeid, n in Counter(selected_all).items() if n > 1)
    if twice:
        problems.append(f"{len(twice)} test(s) ran in more than one shard, e.g. {twice[0]}")
    absent = sorted(set(collected) - set(selected_all))
    if absent:
        problems.append(f"{len(absent)} collected test(s) ran in no shard, e.g. {absent[0]}")
    if len(collected) < min_selected:
        problems.append(f"the shards' suite holds {len(collected)} tests, fewer than the {min_selected} it should")
    outcomes_all: dict[str, str] = {}
    for record in by_shard.values():
        outcomes_all.update(_outcomes(record))
    summary = {
        "plan": plan, "commit": first.get("commit"), "collected": len(collected), "selected": len(selected_all),
        "passed": sum(1 for o in outcomes_all.values() if o == "passed"),
        "skipped": sum(1 for o in outcomes_all.values() if o == "skipped"),
        "collection_skips": len(_ids(first, "collection_skips")),  # (each shard collects them: counted once)
        "skipped_tests": sorted(n for n, o in outcomes_all.items() if o in ("skipped", "xfailed")),
        "shards": {f"{k}/{shards}": {"tests": len(_ids(r, "selected")),
                                      "seconds": round(sum((r.get("durations") or {}).values()), 1)}
                   for k, r in sorted(by_shard.items())},
    }
    return problems, summary


def junit_counts(path: Path) -> dict[str, int] | None:
    """A JUnit report's test, failure, error and skip counts (summed over its suites); None when it can't be read."""
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError):
        return None
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        return None
    return {key: sum(int(suite.get(key) or 0) for suite in suites) for key in ("tests", "failures", "errors", "skipped")}


def load_records(folder: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Every ``shard-*.json`` record under ``folder``; unreadable ones are problems, not skipped."""
    records: list[dict[str, Any]] = []
    problems: list[str] = []
    for path in sorted(folder.rglob("shard-*.json")) if folder.is_dir() else []:
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"{path.name} can't be read ({exc})")
            continue
        if isinstance(loaded, dict):
            records.append(loaded)
        else:
            problems.append(f"{path.name} isn't a shard record")
    return records, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that a run's shards together ran the whole suite once.")
    sub = parser.add_subparsers(dest="command", required=True)
    run_check = sub.add_parser("check", help="Check the shard records in a folder (the Windows fan-in).")
    run_check.add_argument("folder", type=Path)
    run_check.add_argument("--shards", type=int, default=SHARDS)
    run_check.add_argument("--commit", default=None, help="The commit this run tested (GITHUB_SHA).")
    run_check.add_argument("--plan", default="default", choices=sorted(PLANS),
                           help="Whose split: default, default-windows, gpu or gpu-linux.")
    run_check.add_argument("--min-selected", type=int, default=0, help="The lane's floor, for the whole suite.")
    args = parser.parse_args(argv)
    records, problems = load_records(args.folder)
    reports = {path.stem.removeprefix("junit-"): path for path in args.folder.rglob("junit-*.xml")}
    junit = {r["shard"]: junit_counts(reports[str(r["shard"])]) if str(r.get("shard")) in reports else None
             for r in records if isinstance(r.get("shard"), int)}
    found, summary = check(records, shards=args.shards, commit=args.commit, junit=junit, plan=args.plan,
                           min_selected=args.min_selected)
    problems += found
    for line in problems:
        print(f"FAILED  {line}")
    if summary:
        print(json.dumps(summary, indent=1, sort_keys=True))
    print("[Mesh][Shards] " + ("OK: the shards ran the whole suite, each test once" if not problems else
                               f"REFUSED: {len(problems)} problem(s)"))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
