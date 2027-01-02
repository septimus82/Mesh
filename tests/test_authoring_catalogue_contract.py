"""TD3-T2c / A-07: every way a project is edited is classified: through ``authoring.apply``, or a named legacy path
with its reason. The list of edit paths is built from the code (AST), so a new ``Project`` mutator, ``AIOps`` method,
scene writer or editor model that is in no row of ``CLASSIFIED`` fails here until someone decides which it is.
A row whose function is gone fails too, so the table cannot go stale.

What is scanned: ``Project``, ``AIOps``, the plan executor, ``entity_persist``, the Creator Mode door ops, the
``mesh scene`` handlers, and every function that calls a file writer in ``engine/editor``, ``engine/editor_runtime``,
``engine/console_runtime`` and ``engine/tooling`` (plus, in ``tooling_runtime``, the project templates, the scaffold
and the HD-2D starter village, those that mention a scene or a world). A writer somewhere else in ``engine/`` is not
found by this scan.

Owner D4 added three operations only (``add_hd2d_room``, ``share_player``, ``set_start_room``). The owner's approval of
the Studio forms (2026-12-28) adds the items file's: ``add_item``, ``set_item``, ``remove_item``, and the quests
file's: ``add_quest``, ``set_quest``, ``remove_quest``, ``link_answer``, and the templates': ``make_template``,
``update_template``, ``rename_template``, ``remove_template`` (the forms' further operations follow in their own pull
requests, each with its row here).
Studio keeps ``Project.edit_scene`` (owner Q2, T3d); tests/test_studio_edits_contract.py checks that every op
it runs is an authoring op."""

from __future__ import annotations

import ast
import functools
import unicodedata
from pathlib import Path

import pytest

from engine import authoring

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
APPLY = "authoring.apply"
READS = "read-only or session plumbing (changes no project file)"
STUDIO = ("legacy: Studio's person-driven edits run catalogue ops directly through Project.edit_scene (same op "
          "functions, validation and undo; no ChangeError, pins or batch); every op it runs is an authoring op "
          "(test_studio_edits_contract)")
IMPORT = "legacy: imports a file into the project, by a person in Studio (authoring changes can't add files)"
AIOPS = "legacy: AIOps (apply_ops / MCP) edits one file by path, also in folders that are no Studio project"
SCENE_CLI = "legacy: `mesh scene ...` command edits one scene file by path (not a Studio project's rooms)"
EDITOR = "legacy: the legacy editor's own model file (not a room), written by its own save"
LEGACY_SAVE = "legacy: the legacy editor (D6, kept off the normal path): its own scene save, outside authoring.apply"
CONSOLE_SAVE = "legacy: console `scene save` writer, owner-gated per Phase 1 (project_ownership.writing)"
CONSOLE_DUMP = "legacy: console dump of the live scene/state to a file the person names (diagnostic, not gated)"
REPAIR = "legacy: repair/migration tooling command, rewrites project files by path with its own gates (named)"
GATED_REPAIR = "legacy: repair tooling command, owner-gated per Phase 1 (project_ownership.acquire), rewrites scenes"
SCAFFOLD = "legacy: scaffolding command, creates new project files by path (not a Studio project's rooms)"
CREATE = "legacy: creates a new project (templates/scaffold), before any editor can hold it"
REPORT = "legacy: report/artifact/doc/export output, writes no project document"

# Public ``Project`` methods (engine/studio_project.py).
_PROJECT = {
    **dict.fromkeys(["add_room", "add_map", "link_rooms", "rename_room", "set_start_room", "share_player", "add_hd2d_room", "add_item",
                     "set_item", "remove_item", "add_quest", "set_quest", "remove_quest", "link_answer", "set_step_done", "add_errand",
                     "make_template", "update_template", "rename_template", "remove_template"], APPLY),
    "edit_scene": STUDIO,
    **dict.fromkeys(["import_tileset", "import_sprite", "import_sound", "import_model", "reimport_model",
                     "set_model_properties", "ensure_hd2d_kit"], IMPORT),
    **dict.fromkeys(["undo", "redo", "save", "transaction", "load_documents", "discard_unsaved_files"],
                    "session plumbing: the history, saving and transaction of the edits above"),
    **dict.fromkeys(["open", "rooms", "path", "label", "scenes_dir", "start_key", "scene", "is_dirty", "can_undo",
                     "can_redo", "player_template", "documents", "is_shared_player", "shared_players", "player_prefab",
                     "own_players", "player_differences", "all_documents", "clone", "map_path", "project_tilesets",
                     "room_tilesets", "sounds", "music_files", "model_assets", "plan_reimport", "images",
                     "hd2d_kit_gaps", "data_document", "item_uses", "item_warnings", "unreadable_rooms", "pack_quests",
                     "quest_warnings", "quest_uses", "listened_answers", "conversation_answers", "can_be_defeated", "errand_of",
                     "answers_sharing", "take_notices", "pack_template_entries", "pack_templates", "template_plan", "template_uses",
                     "rename_users", "shown_as", "still_found_as", "game_names", "found_by"], READS),
}
_AIOPS = {
    **dict.fromkeys(["create_scene", "add_entity_from_prefab", "delete_entity", "set_behaviour_params", "edit_dialogue",
                     "edit_quest", "add_or_update_quest_definition", "delete_quest_definition", "add_world_scene",
                     "link_world_scenes", "paint_tiles", "add_light", "update_light", "delete_light",
                     "add_or_update_cutscene", "delete_cutscene", "insert_cutscene_step", "update_cutscene_step",
                     "delete_cutscene_step", "apply_job"], AIOPS),
    "set_world_start": AIOPS + ("; named legacy path: the AIOps world writer with start_spawn; its start room is "
                                "checked with set_start_room's rule (owner T3d Q1)"),
    "run_validation": READS,
}
_PLAN = {
    **dict.fromkeys(["PlanExecutor.execute", "PlanExecutor.undo_last", "BackupManager.start_backup",
                     "BackupManager.backup_file", "BackupManager.finish_backup", "BackupManager.restore_last_backup"],
                    "legacy: plan execution writes the files its plan names, with backups and its own undo"),
    **dict.fromkeys(["PlanExecutor.records_allowed", "BackupManager.fingerprint", "BackupManager.changed_files"], READS),
}
_SCENE_CLI = [
    "backgrounds._handle_scene_backgrounds_add_layer", "backgrounds._handle_scene_backgrounds_remove_layer",
    "entities._handle_scene_add_placeholder", "entities._handle_scene_add_entity",
    "entities._handle_scene_add_triggerzone_objective", "entities._handle_scene_add_dialogue_choice_flag",
    "macro._handle_scene_macro_apply", "ops._emit_inventory", "ops._handle_tidy_scene", "ops._handle_scene_create",
    "prefab_overrides._handle_scene_prefab_reset", "stamp._handle_scene_stamp",
    "tilemap._handle_scene_tilemap_add_layer", "tilemap._handle_scene_tilemap_remove_layer",
    "tilemap._handle_scene_tilemap_init", "tilemap._handle_scene_tilemap_resize",
    "tilemap._handle_scene_tilemap_flood_fill", "tilemap._handle_scene_tilemap_fill_rect",
    "tilemap._handle_scene_tilemap_paint", "tilemap._handle_scene_tilemap_brush",
]
_EDITOR = ["dialogue_editor_model.py::save_dialogues", "editor_build_controller.py::EditorBuildController._finish",
           "editor_prefab_controller.py::EditorPrefabController.write_prefab_entries",
           "editor_session_state.py::save_editor_session_state", "editor_ui_state.py::save_editor_ui_state",
           "item_editor_model.py::save_items", "quest_editor_model.py::save_quests",
           "editor_actions_parts/debug_actions.py::_action_debug_export_bundle"]

def _rows(path: str, names: list[str], why: str) -> dict[str, str]:
    return {f"{path}::{n}": why for n in names}


_T = "engine/tooling/"
_TOOLING = {
    **_rows(_T + "assets_fix.py", ["fix_missing_assets_from_audit", "_rewrite_missing_refs"], REPAIR),
    **_rows(_T + "assets_fix.py", ["_write_report"], REPORT),
    **_rows(_T + "health_defaults.py", ["fix"], GATED_REPAIR),
    **_rows(_T + "migrate_command.py", ["handle_migrate"], REPAIR),
    **_rows(_T + "polish.py", ["polish_scene"], REPAIR),
    **_rows(_T + "schema_fix_ids.py", ["main"], REPAIR),
    **_rows(_T + "plan_fix_command.py", ["run_plan_fix_command"], REPAIR),
    **_rows(_T + "scaffold.py", ["create_scene", "create_quest", "create_npc", "extract_prefab", "place_prefab"], SCAFFOLD),
    **_rows(_T + "golden_slice_scaffold.py", ["_write_json_file", "_upsert_config_preset", "_upsert_quests",
                                              "_upsert_events", "_upsert_variant_contract_case"], SCAFFOLD),
    **_rows(_T + "pack_commands.py", ["init_content_pack_command"], SCAFFOLD),
    **_rows(_T + "build_demo_command.py", ["handle_build_demo"], SCAFFOLD),
    **_rows(_T + "wizard_command.py", ["_write_plan"], SCAFFOLD),
    **_rows(_T + "asset_manifest.py", ["_cmd_build", "_cmd_audit"], REPORT),
    **_rows(_T + "assets_audit.py", ["run_asset_audit"], REPORT),
    **_rows(_T + "cli_snapshot_command.py", ["cli_snapshot_command"], REPORT),
    **_rows(_T + "content_commands.py", ["changelog_command", "audit_content_command", "content_contract_command"],
            REPORT),
    **_rows(_T + "dist_command.py", ["_build_dist"], REPORT),
    **_rows(_T + "docs_command.py", ["docs_command"], REPORT),
    **_rows(_T + "explain.py", ["ExplainRunner.store_last_failure"], REPORT),
    **_rows(_T + "export_bundle.py", ["_write_journal", "_make_wrapper", "_write_manifest", "seal_bundle"], REPORT),
    **_rows(_T + "generate_docs.py", ["_write_behaviours_doc", "_write_input_doc", "_write_console_doc",
                                      "_write_scenes_doc"], REPORT),
    **_rows(_T + "perf_command.py", ["handle_perf_run", "handle_perf_compare"], REPORT),
    **_rows(_T + "plan_history.py", ["record_history"], REPORT),
    **_rows(_T + "plan_schema_command.py", ["plan_schema_command"], REPORT),
    **_rows(_T + "plan_tester.py", ["run_test_ai"], REPORT),
    **_rows(_T + "project_index.py", ["main"], REPORT),
    **_rows(_T + "release_command.py", ["release_check_command"], REPORT),
    **_rows(_T + "triage_command.py", ["run_triage_command"], REPORT),
}
_OTHER_WRITERS = {
    "engine/editor_runtime/ops.py::save_current_scene": LEGACY_SAVE,
    "engine/console_runtime/handlers_scene.py::handle_save_scene": CONSOLE_SAVE,
    "engine/console_runtime/handlers_scene.py::handle_dump_scene": CONSOLE_DUMP,
    "engine/console_runtime/handlers_scene.py::handle_dump_state": CONSOLE_DUMP,
    "engine/tooling_runtime/doctor_assets_registry.py::run_scene_entity_checks": REPAIR,
    **_rows("engine/project_templates.py", ["_share_player", "_apply_blank", "_apply_starter", "_apply_adventure",
                                            "_apply_lighting_playground"], CREATE),
    "engine/project_scaffold.py::create_project": CREATE,
    **_rows("engine/hd2d/starter_village.py", ["_map", "build"], CREATE),
}

CLASSIFIED: dict[str, str] = {
    **_TOOLING,
    **_OTHER_WRITERS,
    **{f"engine/studio_project.py::Project.{k}": v for k, v in _PROJECT.items()},
    **{f"engine/ai_ops.py::AIOps.{k}": v for k, v in _AIOPS.items()},
    **{f"engine/tooling/plan_executor.py::{k}": v for k, v in _PLAN.items()},
    "engine/tooling_runtime/entity_persist.py::persist_scene_payload":
        "legacy: the live editor/runtime persists a scene it edited (ownership-guarded since T1c)",
    "engine/tooling_runtime/entity_persist.py::validate_scene_payload": READS,
    "engine/editor/creator_mode/creator_door_live_ops.py::build_creator_door_live_ops":
        "legacy: Creator Mode door edits are live-scene operations, persisted through entity_persist",
    **{f"mesh_cli/scene/{k.split('.')[0]}.py::{k.split('.', 1)[1]}": SCENE_CLI for k in _SCENE_CLI},
    **{f"engine/editor/{k}": EDITOR for k in _EDITOR},
}

WRITERS = {"write_json_atomic", "_write_json", "write_text", "write_bytes", "dump", "save_documents", "save_document",
           "atomic_write_json", "write_json", "_write_json_atomic"}


def _functions(path: Path, public: bool, writers: bool, cls: str | None = None, scene_only: bool = False) -> set[str]:
    """Qualified names (``Class.method`` or ``function``) of the functions in ``path`` that are public (``public``) or
    that call a file-writing function (``writers``); with ``cls``: only that class's methods; with ``scene_only``:
    only writers whose code mentions a scene or a world."""
    found: set[str] = set()

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                walk(child, f"{prefix}{child.name}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = prefix + child.name
                if cls is not None and not qualified.startswith(cls + "."):
                    continue
                calls = {c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
                         for c in ast.walk(child) if isinstance(c, ast.Call)} if writers else set()
                writes = bool(calls & WRITERS)
                if writes and scene_only:  # (only a writer's code is written out to look for the words)
                    writes = any(w in ast.unparse(child).lower() for w in ("scene", "world"))
                if (public and not child.name.startswith("_")) or writes:
                    found.add(qualified)

    source = path.read_text(encoding="utf-8-sig")
    if public or any(name in unicodedata.normalize("NFKC", source) for name in WRITERS):  # (else nothing in it is found)
        walk(ast.parse(source), "")
    return found


@functools.cache  # (two tests read it: one scan, ~1 s, not two; frozen so neither can change the other's)
def _discovered() -> frozenset[str]:
    found: set[str] = set()
    for rel, cls in [("engine/studio_project.py", "Project"), ("engine/ai_ops.py", "AIOps"),
                     ("engine/tooling/plan_executor.py", "PlanExecutor"),
                     ("engine/tooling/plan_executor.py", "BackupManager")]:
        found |= {f"{rel}::{n}" for n in _functions(ROOT / rel, True, False, cls)}
    for rel in ("engine/tooling_runtime/entity_persist.py", "engine/editor/creator_mode/creator_door_live_ops.py"):
        found |= {f"{rel}::{n}" for n in _functions(ROOT / rel, True, True)}
    for path in sorted((ROOT / "mesh_cli/scene").glob("*.py")):
        found |= {f"mesh_cli/scene/{path.name}::{n}" for n in _functions(path, False, True)}
    for path in sorted((ROOT / "engine/editor").rglob("*.py")):
        found |= {f"{path.relative_to(ROOT).as_posix()}::{n}" for n in _functions(path, False, True)}
    for folder in ("engine/editor_runtime", "engine/console_runtime", "engine/tooling"):  # every file writer there
        for path in sorted((ROOT / folder).rglob("*.py")):
            found |= {f"{path.relative_to(ROOT).as_posix()}::{n}" for n in _functions(path, False, True)}
    for rel in ("engine/tooling_runtime", "engine/project_templates.py", "engine/project_scaffold.py",
                "engine/hd2d/starter_village.py"):  # the rest of engine/: writers that handle a scene or a world
        files = [ROOT / rel] if rel.endswith(".py") else sorted((ROOT / rel).rglob("*.py"))
        for path in files:
            found |= {f"{path.relative_to(ROOT).as_posix()}::{n}" for n in _functions(path, False, True, None, True)}
    return frozenset(found)


def test_every_edit_path_is_classified() -> None:
    unclassified = sorted(_discovered() - set(CLASSIFIED))
    assert not unclassified, ("These edit paths are in no row of CLASSIFIED: register the operation in authoring "
                              f"(owner D4: no further ones but the Studio forms', 2026-12-28) or name the legacy path and why: {unclassified}")


def test_no_row_names_a_function_that_is_gone() -> None:
    stale = sorted(set(CLASSIFIED) - _discovered())
    assert not stale, f"These rows name functions that no longer exist or no longer write: {stale}"


def test_a_path_said_to_go_through_authoring_is_an_authoring_operation() -> None:
    claimed = {k.rsplit(".", 1)[1] for k, v in CLASSIFIED.items() if v == APPLY}
    assert claimed == set(authoring._PROJECT_OPS), "authoring.apply's project operations differ from the table"


def test_a_legacy_row_always_says_why() -> None:
    assert all(v == APPLY or v.startswith(("legacy: ", "session plumbing: ", READS)) and len(v) > 12
               for v in CLASSIFIED.values())
