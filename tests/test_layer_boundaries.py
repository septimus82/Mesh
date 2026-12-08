"""Layer boundaries and import cycles (TD0 A-21): a ratchet whose allowlists may only shrink.

Groups are module-name patterns (fnmatch), scanned statically in engine/, mesh_cli/ and mesh_net/ (no engine imports).
Every rule enforces module-level imports; function-level (lazy) imports only where TD0 found the boundary clean.
Imports under `if TYPE_CHECKING:` never run, so they don't count.
Enforced elsewhere, not repeated here: non-tooling engine -> mesh_cli/engine.tooling (test_import_boundaries.py),
the runtime dirs -> editor at every level (test_runtime_editor_import_boundary.py), mesh_net's import-time closure
(test_mesh_net_scene.py).
`python tests/test_layer_boundaries.py` lists the lazy edges the module-level-only rules report but don't enforce.
"""

from __future__ import annotations

import ast
import collections
import functools
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
PACKAGES = ("engine", "mesh_cli", "mesh_net")

STUDIO = ("engine.studio*",)
LEGACY_EDITOR = ("engine.editor*", "engine.ui_overlays", "engine.ui_overlays.*", "engine.command_palette*")
MCP = ("engine.mcp_server", "engine.mcp_server.*")
ENGINE_TOOLING = ("engine.tooling", "engine.tooling.*")
CLI = ("mesh_cli", "mesh_cli.*")
NET = ("mesh_net", "mesh_net.*")
# Runtime/core = everything in engine/ except the authoring layers above it.
NOT_CORE = STUDIO + LEGACY_EDITOR + MCP + ENGINE_TOOLING + ("engine.tooling_runtime*", "engine.validators*")


@dataclass(frozen=True)
class Rule:
    name: str
    what: str
    source: tuple[str, ...]
    forbidden: tuple[str, ...]
    lazy: bool  # also enforce function-level imports (TD0: the boundary is clean today)
    exclude: tuple[str, ...] = ()


RULES = (
    Rule("core-no-studio", "runtime/core must not import Studio", ("engine", "engine.*"), STUDIO, True, NOT_CORE),
    Rule("core-no-editor", "runtime/core must not import the legacy editor", ("engine", "engine.*"), LEGACY_EDITOR,
         False, NOT_CORE),
    Rule("mcp-no-editor", "MCP must not import the legacy editor", MCP, LEGACY_EDITOR, False),
    Rule("tooling-no-cli", "engine.tooling must not import mesh_cli", ENGINE_TOOLING, CLI, False),
    Rule("net-headless", "mesh_net must not import Studio, the editor, MCP, the CLI or engine.tooling", NET,
         STUDIO + LEGACY_EDITOR + MCP + CLI + ENGINE_TOOLING, True),
)

# Today's violations: (rule, importer, imported) -> reason. Fix one, then delete its line here (a stale line fails).
_UI_DISPATCHER = "A-11: the GameWindow's UI dispatcher builds the legacy editor overlays"
_UI = "A-11: engine.ui re-exports the legacy overlays"
ALLOWED_EDGES: dict[tuple[str, str, str], str] = {
    ("core-no-studio", "engine.authoring", "engine.studio_project"): "A-21: the UI-free Project model (misnamed)",
    ("core-no-studio", "engine.authoring_session", "engine.studio_project"): "A-21: the UI-free Project model",
    ("core-no-studio", "engine.launcher", "engine.studio_ui"): "A-21: the launcher uses Studio's widget kit",
    ("core-no-studio", "engine.game_launch", "engine.studio"): "A-21: the launcher opens Studio (lazy)",
    ("core-no-editor", "engine.ai_ops", "engine.editor_palette"): "A-11: AIOps reads the legacy palette",
    ("core-no-editor", "engine.authoring_session", "engine.editor.project_ownership"): "A-08: ownership lock lives in editor",
    ("core-no-editor", "engine.game", "engine.editor_controller"): "A-11: the GameWindow builds EditorModeController",
    ("core-no-editor", "engine.input_runtime.capture_focus_query", "engine.editor.editor_panels_query"):
        "A-11: focus check asks the editor panels",
    ("core-no-editor", "engine.input_runtime.capture_key_router_handlers_ui", "engine.command_palette_controller"):
        "A-11: the key router opens the command palette",
    ("core-no-editor", "engine.monster.battle_mode", "engine.ui_overlays.common"): "A-11: battle UI draws with overlay helpers",
    ("core-no-editor", "engine.ui.menu_toolkit", "engine.ui_overlays.common"): _UI,
    **{("core-no-editor", "engine.ui", f"engine.ui_overlays.{m}"): _UI for m in (
        "command_palette", "common", "debug", "dev_browser", "editors", "golden_slice", "hd2d_settings_panel_overlay",
        "hud", "inspector", "menus")},
    **{("core-no-editor", "engine.game_parts.ui_dispatcher", f"engine.ui_overlays.{m}"): _UI_DISPATCHER for m in (
        "ai_chat_overlay", "asset_browser_overlay", "component_inspector_overlay", "damage_numbers",
        "debug_panels_overlay", "dialogue_editor_overlay", "editor_shell_overlay", "editor_status_bar_overlay",
        "entity_panels_overlay", "find_everything_overlay", "fog_overlay", "game_theme", "hd2d_settings_panel_overlay",
        "hit_flash", "item_editor_overlay", "light_occluder_editor", "minimap", "prefab_editor_overlay",
        "problems_panel_overlay", "project_explorer_overlay", "proposal_inbox_overlay", "providers", "room_name_card",
        "scene_browser_overlay", "scene_switcher_overlay", "transition_fade", "undo_history_overlay")},
    ("mcp-no-editor", "engine.mcp_server.live_session_client", "engine.editor.live_session_bridge"):
        "A-08: the live-session bridge lives in the editor package",
    ("mcp-no-editor", "engine.mcp_server.live_session_client", "engine.editor.project_ownership"):
        "A-08: the ownership lock lives in the editor package",
    **{("tooling-no-cli", f"engine.tooling.{m}", "mesh_cli.version_info"): "A-09: version reader belongs in engine"
       for m in ("build_demo_command", "dist_command", "generate_docs", "project_index")},
}

# Today's module-level import cycles (strongly connected components): members -> reason.
ALLOWED_CYCLES: dict[frozenset[str], str] = {
    frozenset({"engine.tooling.build_demo_command", "engine.tooling.check", "engine.tooling.preset_commands"}):
        "A-10: build_demo_command -> check -> preset_commands -> build_demo_command; TD3 breaks one edge",
}

Edges = dict[tuple[str, str], str]  # (importer, imported) -> "file:line"
BLOCKS = (ast.stmt, ast.excepthandler, ast.match_case)


def _modules() -> dict[str, Path]:
    found = {}
    for pkg in PACKAGES:
        for path in (REPO / pkg).rglob("*.py"):
            parts = path.relative_to(REPO).with_suffix("").parts
            found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


@functools.cache
def _graph() -> tuple[Edges, Edges]:
    """(module-level edges, function-level edges not also imported at module level), between scanned modules."""
    modules = _modules()

    def known(name: str) -> str:
        while name and name not in modules:
            name = name.rpartition(".")[0]
        return name

    def targets(mod: str, is_pkg: bool, node: ast.Import | ast.ImportFrom) -> list[str]:
        if isinstance(node, ast.Import):
            return [known(a.name) for a in node.names]
        base = node.module or ""
        if node.level:
            parts = mod.split(".")[: len(mod.split(".")) - node.level + is_pkg]
            base = ".".join(parts + ([base] if base else []))
        return [known(f"{base}.{a.name}") if f"{base}.{a.name}" in modules else known(base) for a in node.names]

    top: Edges = {}
    lazy: Edges = {}
    for mod, path in modules.items():
        rel = path.relative_to(REPO).as_posix()
        is_pkg = path.name == "__init__.py"

        def visit(nodes: Iterable[ast.AST], in_function: bool) -> None:
            # Imports are statements, so only statement blocks are walked (expressions can't hold one).
            for node in nodes:
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    for target in targets(mod, is_pkg, node):
                        if target and target != mod:
                            (lazy if in_function else top).setdefault((mod, target), f"{rel}:{node.lineno}")
                elif isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
                    visit(node.orelse, in_function)
                elif isinstance(node, BLOCKS):
                    function = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    visit((c for c in ast.iter_child_nodes(node) if isinstance(c, BLOCKS)), function)

        visit(ast.parse(path.read_text(encoding="utf-8-sig"), filename=rel).body, False)
    return top, {edge: loc for edge, loc in lazy.items() if edge not in top}


def _matches(mod: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(mod, p) for p in patterns)


def _rule_edges(rule: Rule, edges: Edges) -> Edges:
    return {(a, b): loc for (a, b), loc in edges.items()
            if _matches(a, rule.source) and not _matches(a, rule.exclude) and _matches(b, rule.forbidden)}


def _sccs(edges: Edges) -> list[frozenset[str]]:
    """Strongly connected components with more than one module (Kosaraju, iterative)."""
    graph, reverse = collections.defaultdict(set), collections.defaultdict(set)
    for a, b in edges:
        graph[a].add(b)
        reverse[b].add(a)
    order: list[str] = []
    seen: set[str] = set()
    for start in list(graph):
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(graph[start]))]
        while stack:
            node, rest = stack[-1]
            nxt = next((n for n in rest if n not in seen), None)
            if nxt is None:
                stack.pop()
                order.append(node)
            else:
                seen.add(nxt)
                stack.append((nxt, iter(graph[nxt])))
    comps, seen = [], set()
    for start in reversed(order):
        if start in seen:
            continue
        seen.add(start)
        comp, todo = {start}, [start]
        while todo:
            for n in reverse[todo.pop()] - seen:
                seen.add(n)
                comp.add(n)
                todo.append(n)
        if len(comp) > 1:
            comps.append(frozenset(comp))
    return comps


def test_allowlist_names_only_real_rules() -> None:
    assert {r for r, _, _ in ALLOWED_EDGES} <= {rule.name for rule in RULES}


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.name)
def test_layer_boundary(rule: Rule) -> None:
    top, lazy = _graph()
    found = {**_rule_edges(rule, lazy), **_rule_edges(rule, top)} if rule.lazy else _rule_edges(rule, top)
    allowed = {(a, b) for r, a, b in ALLOWED_EDGES if r == rule.name}
    new = [f"  {loc}: {a} imports {b}" for (a, b), loc in sorted(found.items(), key=lambda e: e[1])
           if (a, b) not in allowed]
    stale = [f"  {a} -> {b}: remove it from the allowlist" for a, b in sorted(allowed - found.keys())]
    problems = []
    if new:
        level = "imports" if rule.lazy else "module-level imports"
        problems.append(f"{rule.name}: {rule.what} (TD0 A-21). New {level} break it:\n" + "\n".join(new)
                        + "\nMove the import or the shared code; don't add it to ALLOWED_EDGES without a reviewed reason.")
    if stale:
        problems.append(f"{rule.name}: allowlisted imports that no longer exist "
                        "(ALLOWED_EDGES in tests/test_layer_boundaries.py):\n" + "\n".join(stale))
    assert not problems, "\n\n".join(problems)


def test_no_new_module_level_import_cycle() -> None:
    top, _ = _graph()
    sccs = _sccs(top)
    problems = []
    for comp in sccs:
        if comp not in ALLOWED_CYCLES:
            inside = [f"    {loc}: {a} imports {b}" for (a, b), loc in sorted(top.items(), key=lambda e: e[1])
                      if a in comp and b in comp]
            problems.append(f"New module-level import cycle ({len(comp)} modules, TD0 A-21); "
                            "make one of these imports function-level or move the shared code:\n" + "\n".join(inside))
    for comp, reason in ALLOWED_CYCLES.items():
        if comp not in sccs:
            problems.append(f"Allowlisted cycle {sorted(comp)} ({reason}) no longer exists as listed: "
                            "remove it from the allowlist (ALLOWED_CYCLES in tests/test_layer_boundaries.py).")
    assert not problems, "\n\n".join(problems)


if __name__ == "__main__":
    _top, _lazy = _graph()
    for _rule in RULES:
        if not _rule.lazy:
            _edges = _rule_edges(_rule, _lazy)
            print(f"{_rule.name}: {len(_edges)} function-level edges (reported, not enforced)")
            for (_a, _b), _loc in sorted(_edges.items(), key=lambda e: e[1]):
                print(f"  {_loc}: {_a} imports {_b}")
