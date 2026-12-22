"""Layer boundaries and import cycles (TD0 A-21): a ratchet whose allowlists may only shrink.

Groups are module-name patterns (fnmatch), scanned statically in engine/, mesh_cli/ and mesh_net/ (no engine imports).
Every rule enforces module-level imports; function-level (lazy) imports too where `Rule.lazy` says so (every rule since
TD4: tooling-no-cli was the last). An edge counts as an `import`/`from` statement or an `import_module`/`__import__` call
found in the AST with a literal name (a relative one resolved against a literal package, `__name__` or `__package__`);
a computed name (`import_module(name)`) hides its edge, so new ones fail (ALLOWED_COMPUTED_IMPORTS). Imports under
`if TYPE_CHECKING:` never run, so they don't count; EXCLUDED_EDGES are left out, each with its reason.
Known gap (kept so the numbers match TD0's): `import a.b.c` is one edge to a.b.c, not also to the packages a and a.b
whose `__init__` it runs, so a cycle that only closes through a package `__init__` is not seen. Reach (below) does
count those packages: it is what importing the entry loads. So does a second cycle ratchet (TD3-T3f, _with_packages).
TD3-T0b ratchets on the same graph, counting lazy imports (baseline tooling/dependency_baseline.json, may only fall):
the import cycles (strongly connected components) and the largest one's size, and the forbidden modules (legacy editor,
launcher, Studio UI; for MCP also the legacy overlays and the command palette) the MCP server and the CLI load
(FORBIDDEN_REACH); their total reach is reported, not ratcheted. TD4-P0b ratchets what `import engine.game` loads at
run time, in a child process (GAME_IMPORT_GROUPS: the legacy editor and the monster game, by name; may only fall).
TD4-L-a holds the authoring modules (AUTHORING_MODULES) to no legacy-editor module, measured the same way. TD4-L-b3 holds the
MCP server's static reach to none at all (test_the_mcp_server_reaches_no_legacy_editor: no allowlist, no baseline).
A-21's boundaries: runtime/core -> legacy editor and -> mesh_cli (core-no-editor, core-no-cli: the runtime modules,
game.py, game_parts, game_runtime, hd2d and scene_*, are core), mesh_cli and MCP -> legacy editor (cli-no-editor,
mcp-no-editor), each at both levels. tooling/subsystems.json maps every module to exactly one
subsystem (TD3-T0c; checked here, docs/architecture/subsystems.md builds on it).
Enforced elsewhere, not repeated here: non-tooling engine -> engine.tooling (test_import_boundaries.py, which also
forbids -> mesh_cli statements; core-no-cli adds import_module) and mesh_net's import-time closure
(test_mesh_net_scene.py). core-no-editor overlaps test_runtime_editor_import_boundary.py (the runtime dirs -> editor,
every level); it also covers game.py, game_parts, hd2d, the scene modules and command_palette*.
`python tests/test_layer_boundaries.py` prints the measured numbers; `--update-baseline` rewrites the baseline
after a cut, and refuses one that grows.
"""

from __future__ import annotations

import ast
import collections
import functools
import json
import os
import subprocess
import sys
import types
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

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
         True, NOT_CORE),
    Rule("core-no-cli", "runtime/core must not import mesh_cli", ("engine", "engine.*"), CLI, True, NOT_CORE),
    Rule("mcp-no-editor", "MCP must not import the legacy editor", MCP, LEGACY_EDITOR, True),
    Rule("cli-no-editor", "mesh_cli must not import the legacy editor", CLI, LEGACY_EDITOR, True),
    Rule("tooling-no-cli", "engine.tooling must not import mesh_cli", ENGINE_TOOLING, CLI, True),
    Rule("net-headless", "mesh_net must not import Studio, the editor, MCP, the CLI or engine.tooling", NET,
         STUDIO + LEGACY_EDITOR + MCP + CLI + ENGINE_TOOLING, True),
    Rule("core-no-net", "runtime/core must not import mesh_net", ("engine", "engine.*"), NET, True, NOT_CORE),
    Rule("core-no-mcp", "runtime/core must not import MCP", ("engine", "engine.*"), MCP, True, NOT_CORE),
    # TD4-G1/G2 (D5): the monster game hooks in through engine.monster.extension, not from these modules; the GameWindow's
    # one lazy install call is the only edge (ALLOWED_LAZY_EDGES).
    Rule("core-hosts-no-monster", "the game window, its key dispatch and console, game state and the project scaffold "
         "must not import the monster game",
         ("engine.game", "engine.game_runtime.input_dispatch", "engine.console_controller",
          "engine.game_state_controller", "engine.project_scaffold"), ("engine.monster*",), True),
)

# Today's violations: (rule, importer, imported) -> reason. Fix one, then delete its line here (a stale line fails).
# ALLOWED_EDGES are module-level imports; ALLOWED_LAZY_EDGES (rules that enforce both levels) may only be lazy.
_UI_DISPATCHER = "A-11: the GameWindow's UI dispatcher builds the legacy editor overlays"
# TD4-L-b1 (master ruling, plan L22): these stay. engine.ui is where the game gets its own HUD, menus and dev overlays; they
# live in engine.ui_overlays, which the pattern counts whole. _UI_EDITOR's two modules are the legacy editor's alone.
_UI_GAME = "TD4 L22: not legacy-editor debt: the game's own UI, which lives in engine.ui_overlays"
_UI_MIXED = "TD4 L22: mixed: the game's own debug overlays, and two of the legacy editor's (its entity palette and HD-2D preview)"
_UI_EDITOR = "A-11: legacy editor only: the GameWindow's UI dispatcher takes the overlay from engine.ui; waits for TD4 L-c"
ALLOWED_EDGES: dict[tuple[str, str, str], str] = {
    ("core-no-studio", "engine.authoring", "engine.studio_project"): "A-21: the UI-free Project model (misnamed)",
    ("core-no-studio", "engine.authoring_session", "engine.studio_project"): "A-21: the UI-free Project model",
    ("core-no-studio", "engine.launcher", "engine.studio_ui"): "A-21: the launcher uses Studio's widget kit",
    ("core-no-mcp", "engine.authoring_session", "engine.mcp_server.live_session_client"):
        "A-08: authoring reaches live Studio through the MCP live-session client",
    ("core-no-editor", "engine.game", "engine.editor_controller"): "A-11: the GameWindow builds EditorModeController",
    **{("core-no-editor", "engine.ui", f"engine.ui_overlays.{m}"): _UI_GAME for m in (
        "dev_browser", "golden_slice", "hud", "inspector", "menus")},
    ("core-no-editor", "engine.ui", "engine.ui_overlays.debug"): _UI_MIXED,
    **{("core-no-editor", "engine.ui", f"engine.ui_overlays.{m}"): _UI_EDITOR for m in (
        "command_palette", "editors")},
    **{("core-no-editor", "engine.game_parts.ui_dispatcher", f"engine.ui_overlays.{m}"): _UI_DISPATCHER for m in (
        "ai_chat_overlay", "asset_browser_overlay", "component_inspector_overlay", "damage_numbers",
        "debug_panels_overlay", "dialogue_editor_overlay", "editor_shell_overlay", "editor_status_bar_overlay",
        "entity_panels_overlay", "find_everything_overlay", "fog_overlay", "game_theme", "hd2d_settings_panel_overlay",
        "hit_flash", "item_editor_overlay", "light_occluder_editor", "minimap", "prefab_editor_overlay",
        "problems_panel_overlay", "project_explorer_overlay", "proposal_inbox_overlay", "providers", "room_name_card",
        "scene_browser_overlay", "scene_switcher_overlay", "transition_fade", "undo_history_overlay")},
}
ALLOWED_LAZY_EDGES: dict[tuple[str, str, str], str] = {
    ("core-hosts-no-monster", "engine.game", "engine.monster.extension"):
        "D5 (TD4-G1/G2): GameWindow.__init__ installs the monster game, its one registration call",
    ("core-no-studio", "engine.game_launch", "engine.studio"): "A-21: the launcher opens Studio, only when asked",
    **{("core-no-editor", "engine.game_parts.ui_dispatcher", f"engine.{m}"): _UI_DISPATCHER for m in (
        "ui_overlays.context_menu_overlay", "ui_overlays.menu_bar_overlay", "ui_overlays.editor_feedback_overlay",
        "editor.editor_item_editor_controller", "editor.editor_prefab_editor_controller",
        "editor.editor_quest_editor_controller", "ui_overlays.quest_editor_overlay",
        "editor.editor_dialogue_editor_controller", "ui_overlays.perf", "ui_overlays.profiler_overlay",
        "editor.editor_cursor_hint_overlay", "editor.editor_gizmo_overlay", "editor.marquee_select_overlay",
        "editor.selection_outline_overlay", "editor_hover_highlight_overlay", "editor_tooltip_overlay")},
    ("core-no-editor", "engine.public_api.editor", "engine.editor_controller"):
        "A-21: the public editor API opens the legacy editor",
    ("core-no-editor", "engine.services.replay_service", "engine.editor.debug_bundle"):
        "A-11: replays read the editor's debug bundle",
    ("cli-no-editor", "mesh_cli.debug", "engine.editor.debug_bundle_diff_model"):
        "A-11: `mesh debug` diffs bundles with the editor's model",
    ("cli-no-editor", "mesh_cli.verify", "engine.ui_overlays.providers"):
        "A-11: verify lists the command palette's providers",
}

# `import_module(<not a string literal>)` / `__import__(...)` sites: (module, the name expression) -> reason. The graph
# can't see what they load. Don't add one to dodge a rule; a stale line fails.
ALLOWED_COMPUTED_IMPORTS: dict[tuple[str, str], str] = {
    ("engine.behaviours", "module_name"): "built-in behaviour modules load by name",
    ("engine.behaviours.registry", "module_name"): "a behaviour's module loads by name, on first use",
    ("engine.mcp_server.server", "_module"): "the optional mcp SDK, under one of its two import paths",
    ("mesh_cli", "f'{__name__}.{name}'"): "the old single-file CLI's names, resolved from mesh_cli.* on demand",
    ("mesh_cli", "f'{__name__}.{module_suffix}'"): "the old single-file CLI's names, resolved from mesh_cli.* on demand",
    ("mesh_cli.scene", "f'{__name__}.{module_suffix}'"): "mesh_cli.scene's old names, resolved on demand",
}

# What each entry loads (lazy imports included). Ratcheted: the FORBIDDEN modules among them, by name (the legacy
# editor, the launcher, Studio's UI; studio_project is the UI-free Project model). Reported only: the total. Extracting
# code into a new module legitimately adds a module the CLI loads, so coupling is measured by forbidden reach and by
# cycles, not by total size (coordinator ruling on #920). The MCP server has no reason to load any UI, so its set also
# holds the legacy overlays and the command palette; the CLI runs the game, so not its set. MCP's is empty since TD4-L-b3.
_EDITOR_LAUNCHER_STUDIO = ("engine.editor*", "engine.launcher", "engine.studio*")
FORBIDDEN_REACH: dict[str, tuple[str, ...]] = {
    "engine.mcp_server.server": _EDITOR_LAUNCHER_STUDIO + ("engine.ui_overlays*", "engine.command_palette*"),
    "mesh_cli.main": _EDITOR_LAUNCHER_STUDIO,
}
ENTRIES = tuple(FORBIDDEN_REACH)
NOT_FORBIDDEN_REACH = ("engine.studio_project",)

# TD4-P0b (A-11): what `import engine.game` really loads, so every game launch and export, counted in TD4 plan section
# 3's groups. Each group's modules, by name, may only fall (baseline "game_import"). The legacy editor here leaves out
# engine.ui_overlays, half of which is game UI (the plan counts it apart).
GAME_IMPORT_GROUPS: dict[str, tuple[str, ...]] = {
    "legacy_editor": ("engine.editor*", "engine.command_palette*", "engine.entity_paint_mode",
                      "engine.entity_select_mode", "engine.tile_paint_mode", "engine.palette_mode"),
    "monster": ("engine.monster*",),
}
# TD4-L-a: importing these loads none of GAME_IMPORT_GROUPS' legacy editor (no baseline: the count is 0).
AUTHORING_MODULES = ("engine.project_ops", "engine.authoring", "engine.authoring_session", "engine.studio_project")

# Lazy edges the graph leaves out on purpose, (importer, imported) -> reason; one that no longer exists fails.
# Counted, every module that loads the `engine` package would reach the GameWindow: the MCP server's reach would go
# from 480 to 1023 modules (forbidden set 163 -> 387), a number that says nothing about MCP's own coupling.
_GAME_FACING = "a game-facing package attribute (PEP 562 __getattr__); nothing in engine/, mesh_cli/ or mesh_net/ uses it"
EXCLUDED_EDGES: dict[tuple[str, str], str] = {
    ("engine", "engine.game"): f"engine.GameWindow: {_GAME_FACING}",
    ("engine", "engine.scene_loader"): f"engine.SceneLoader: {_GAME_FACING}",
}
BASELINE = REPO / "tooling" / "dependency_baseline.json"
SUBSYSTEMS = REPO / "tooling" / "subsystems.json"

# Today's module-level import cycles (strongly connected components): members -> reason. Empty since TD3-T3f
# (A-10: check imports preset linting from preset_policy, not preset_commands).
ALLOWED_CYCLES: dict[frozenset[str], str] = {}

Edges = dict[tuple[str, str], str]  # (importer, imported) -> "file:line"
BLOCKS = (ast.stmt, ast.excepthandler, ast.match_case)


def _modules() -> dict[str, Path]:
    found = {}
    for pkg in PACKAGES:
        for path in (REPO / pkg).rglob("*.py"):
            parts = path.relative_to(REPO).with_suffix("").parts
            found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


Symbols = dict[str, "Symbols"]  # a name a module (or class) binds -> its members if it is a class, else {}


def _symbols(body: list[ast.stmt]) -> Symbols:
    """The names `body` binds (in its top-level if/try blocks too): a def, class, assignment or import; first one wins."""
    found: Symbols = {}
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.setdefault(node.name, _symbols(node.body) if isinstance(node, ast.ClassDef) else {})
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for n in ast.walk(target):
                    if isinstance(n, ast.Name):
                        found.setdefault(n.id, {})
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                found.setdefault(a.asname or a.name.split(".")[0], {})
        elif isinstance(node, (ast.If, ast.Try)):
            for block in (node.body, node.orelse, getattr(node, "finalbody", []),
                          *(h.body for h in getattr(node, "handlers", []))):
                for name, members in _symbols(block).items():
                    found.setdefault(name, members)
    return found


def _symbols_of() -> dict[str, Symbols]:
    """module -> the names it binds at top level (a class -> its members)."""
    return _scan()[4]


@functools.cache
def _graph() -> tuple[Edges, Edges]:
    """(module-level edges, function-level edges not also imported at module level), between scanned modules;
    EXCLUDED_EDGES left out."""
    top, lazy, _, _, _ = _scan()
    return top, lazy


@functools.cache
def _scan() -> tuple[Edges, Edges, dict[tuple[str, str], str], Edges, dict[str, Symbols]]:
    """_graph's edges; the computed-name imports, (module, name expression) -> "file:line"; the EXCLUDED_EDGES found;
    each module's names (_symbols; the index test reads them, so every module is parsed once per session)."""
    modules = _modules()
    computed: dict[tuple[str, str], str] = {}
    symbols: dict[str, Symbols] = {}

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
        src = path.read_text(encoding="utf-8-sig")
        # An import call names import_module or __import__ (_is_import_call): only a file that spells one (NFKC, as the
        # parser reads identifiers) has its expressions walked for them (~70 of ~1,160 files; walking every expression
        # of every file cost ~1.5 s). Import statements are visited in every file.
        spelled = unicodedata.normalize("NFKC", src)
        has_import_calls = any(name in spelled for name in IMPORT_CALLS)

        def add(target: str, in_function: bool, line: int) -> None:
            if target and target != mod:
                (lazy if in_function else top).setdefault((mod, target), f"{rel}:{line}")

        def visit(nodes: Iterable[ast.AST], in_function: bool) -> None:
            # Import statements live in statement blocks; expressions are walked for import_module/__import__ calls.
            for node in nodes:
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    for target in targets(mod, is_pkg, node):
                        add(target, in_function, node.lineno)
                elif isinstance(node, ast.If) and _is_type_checking(node.test):
                    visit(node.orelse, in_function)
                elif isinstance(node, BLOCKS):
                    if not has_import_calls and not hasattr(node, "body") and not isinstance(node, ast.Match):
                        continue  # a simple statement holds no other statement: nothing in it to visit
                    function = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    children = list(ast.iter_child_nodes(node))
                    expressions = (e for e in children if not isinstance(e, BLOCKS)) if has_import_calls else ()
                    for call in (c for e in expressions for c in ast.walk(e)):
                        if not (isinstance(call, ast.Call) and _is_import_call(call)):
                            continue
                        if name := _import_call_target(call, mod, is_pkg):
                            add(known(name), function, call.lineno)
                        else:
                            expr = ast.unparse(call.args[0]) if call.args else "?"
                            computed.setdefault((mod, expr), f"{rel}:{call.lineno}")
                    visit((c for c in children if isinstance(c, BLOCKS)), function)

        tree = ast.parse(src, filename=rel)
        symbols[mod] = _symbols(tree.body)
        visit(tree.body, False)
    lazy = {edge: loc for edge, loc in lazy.items() if edge not in top}
    excluded = {edge: lazy.pop(edge) for edge in EXCLUDED_EDGES if edge in lazy}
    return top, lazy, computed, excluded, symbols


def test_the_scan_sees_other_spellings_and_match_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the scan skips for speed must not hide an import: a call spelled with letters the parser reads as import_module,
    and an import inside a ``match`` of a file with no import call."""
    (tmp_path / "engine").mkdir()
    for name, src in {"target": "", "spelled": "importlib.\uff49mport_module('engine.target')\n",
                      "matched": "match 1:\n    case 1:\n        import engine.target\n"}.items():
        (tmp_path / "engine" / f"{name}.py").write_text(src, encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "REPO", tmp_path)
    assert set(_scan.__wrapped__()[0]) == {("engine.spelled", "engine.target"), ("engine.matched", "engine.target")}


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


IMPORT_CALLS = ("import_module", "__import__")


def _is_import_call(node: ast.Call) -> bool:
    func = node.func
    return (isinstance(func, ast.Attribute) and func.attr in IMPORT_CALLS) or (
        isinstance(func, ast.Name) and func.id in IMPORT_CALLS)


def _import_call_target(node: ast.Call, mod: str, is_pkg: bool) -> str | None:
    """The absolute module an import call names: `import_module("x.y")` / `__import__("x.y")`, or a relative
    `import_module(".y", package)` with `package` a literal, `__name__` or `__package__`. None: a name the scan can't
    know (computed)."""
    first = node.args[0] if node.args else None
    if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
        return None
    name: str = first.value
    if not name.startswith("."):
        return name
    func = node.func
    if (func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")) != "import_module":
        return None  # (a relative __import__ takes its package from globals: not resolved)
    package = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "package"), None)
    if isinstance(package, ast.Constant) and isinstance(package.value, str):
        anchor = package.value
    elif isinstance(package, ast.Name) and package.id in ("__name__", "__package__"):
        anchor = mod if package.id == "__name__" or is_pkg else mod.rpartition(".")[0]
    else:
        return None
    level = len(name) - len(name.lstrip("."))
    parts = anchor.split(".")
    if level > len(parts):
        return None
    base = ".".join(parts[: len(parts) - level + 1])
    return f"{base}.{name[level:]}" if name[level:] else base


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


def test_allowlists_name_only_real_rules() -> None:
    assert {r for r, _, _ in ALLOWED_EDGES} <= {rule.name for rule in RULES}
    assert {r for r, _, _ in ALLOWED_LAZY_EDGES} <= {rule.name for rule in RULES if rule.lazy}


def _allowed(allowlist: dict[tuple[str, str, str], str], rule: Rule) -> set[tuple[str, str]]:
    return {(a, b) for r, a, b in allowlist if r == rule.name}


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule.name)
def test_layer_boundary(rule: Rule) -> None:
    top, lazy = _graph()
    # Each level is checked against its own allowlist: a lazy exception that moves to module level is a new edge.
    levels = [("module-level", _rule_edges(rule, top), _allowed(ALLOWED_EDGES, rule), "ALLOWED_EDGES")]
    if rule.lazy:
        levels.append(("function-level", _rule_edges(rule, lazy), _allowed(ALLOWED_LAZY_EDGES, rule), "ALLOWED_LAZY_EDGES"))
    problems = []
    for level, found, allowed, name in levels:
        new = [f"  {loc}: {a} imports {b}" for (a, b), loc in sorted(found.items(), key=lambda e: e[1])
               if (a, b) not in allowed]
        stale = [f"  {a} -> {b}: remove it from the allowlist" for a, b in sorted(allowed - found.keys())]
        if new:
            problems.append(f"{rule.name}: {rule.what} (TD0 A-21). New {level} imports break it:\n" + "\n".join(new)
                            + f"\nMove the import or the shared code; don't add it to {name} without a reviewed reason.")
        if stale:
            problems.append(f"{rule.name}: allowlisted {level} imports that no longer exist "
                            f"({name} in tests/test_layer_boundaries.py):\n" + "\n".join(stale))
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


def test_excluded_edges_still_exist() -> None:
    _, _, _, excluded, _ = _scan()
    stale = [f"  {a} -> {b}" for a, b in EXCLUDED_EDGES if (a, b) not in excluded]
    assert not stale, "EXCLUDED_EDGES that no longer exist as lazy imports (remove them):\n" + "\n".join(stale)


def test_no_new_computed_name_import() -> None:
    _, _, computed, _, _ = _scan()
    new = [f"  {loc}: {mod} imports the module named by `{expr}`" for (mod, expr), loc in sorted(computed.items())
           if (mod, expr) not in ALLOWED_COMPUTED_IMPORTS]
    stale = [f"  {mod}: `{expr}`" for mod, expr in sorted(ALLOWED_COMPUTED_IMPORTS.keys() - computed.keys())]
    assert not new, ("New import by computed name: the import graph can't see what it loads, so the layer and cycle "
                     "ratchets can't either. Import it by name (a string literal is fine):\n" + "\n".join(new))
    assert not stale, "Allowlisted computed-name imports that no longer exist (ALLOWED_COMPUTED_IMPORTS):\n" + "\n".join(
        stale)


# ---- TD3-T0b: cycles and forbidden reach, lazy imports included; tooling/dependency_baseline.json may only fall


def _forbidden(entry: str, modules: Iterable[str]) -> list[str]:
    return sorted(m for m in modules if _matches(m, FORBIDDEN_REACH[entry]) and not _matches(m, NOT_FORBIDDEN_REACH))


def _cycles(edges: Edges) -> list[list[str]]:
    return sorted((sorted(c) for c in _sccs(edges)), key=lambda c: (-len(c), c))


@functools.cache  # two ratchet tests read it (read-only)
def _measure() -> dict[str, Any]:
    top, lazy = _graph()
    cycles, with_packages = _cycles({**top, **lazy}), _cycles(_with_packages())
    return {"largest_lazy_import_cycle": len(cycles[0]), "lazy_import_cycles": cycles,
            "largest_import_cycle_with_packages": len(with_packages[0]), "import_cycles_with_packages": with_packages,
            "forbidden_reach": {entry: _forbidden(entry, _reach(entry)) for entry in ENTRIES}}


def _baseline() -> dict[str, Any]:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _packages(mod: str, modules: Mapping[str, Path]) -> list[str]:
    """The scanned packages whose ``__init__`` importing ``mod`` runs first: a and a.b for a.b.c."""
    parts = mod.split(".")
    return [p for p in (".".join(parts[:i]) for i in range(1, len(parts))) if p in modules]


@functools.cache
def _with_packages() -> Edges:
    """_graph's edges (both levels) plus the package edges they run (TD3-T3f; the docstring's known gap): an import of
    a.b.c runs a's and a.b's ``__init__`` too, so its importer depends on them. A package the importer is inside is
    already running, so it adds no edge."""
    top, lazy = _graph()
    edges, modules = {**top, **lazy}, _modules()
    out = dict(edges)
    for (a, b), loc in sorted(edges.items()):
        for p in _packages(b, modules):
            if p != a and not a.startswith(f"{p}."):
                out.setdefault((a, p), f"{loc} (package {p}, imported via {b})")
    return out


def _reach(entry: str, *, with_lazy: bool = True) -> dict[str, str]:
    """Every module importing ``entry`` loads, lazy imports (unless ``with_lazy`` is false) and the packages'
    ``__init__`` included: module -> the import that first brings it in (breadth-first, so the chain from the entry is
    shortest)."""
    modules = _modules()
    top, lazy = _graph()
    out = collections.defaultdict(list)
    for (a, b), loc in sorted({**top, **(lazy if with_lazy else {})}.items()):
        out[a].append((b, f"{loc}: {a} imports {b}"))

    via = {p: f"{entry} is inside package {p}" for p in _packages(entry, modules)}
    todo = collections.deque([entry, *via])
    while todo:
        for target, how in out[todo.popleft()]:
            for mod, why in [(target, how)] + [(p, f"{how} (package {p})") for p in _packages(target, modules)]:
                if mod not in via and mod != entry:
                    via[mod] = why
                    todo.append(mod)
    return via


def _cycle_problems(cycles: list[list[str]], base: list[list[str]], edges: Edges) -> list[str]:
    """A new cycle, or one that grew or merged, with the imports (``edges``, the graph ``cycles`` came from) that made
    it."""
    home = {m: i for i, comp in enumerate(base) for m in comp}
    growth = []
    for comp in map(set, cycles):
        if any(comp <= set(b) for b in base):
            continue
        new = [f"    {loc}: {a} imports {b}" for (a, b), loc in sorted(edges.items(), key=lambda e: e[1])
               if a in comp and b in comp and (a not in home or home[a] != home.get(b))]
        growth.append(f"  a cycle of {len(comp)} modules (lazy imports included) the baseline doesn't have; the imports "
                      "in it that join modules not already in one baseline cycle:\n" + "\n".join(new))
    return growth


def _reach_problems(entry: str, reached: dict[str, str], base: list[str]) -> list[str]:
    new = [f"    {m}: {reached[m]}" for m in _forbidden(entry, reached) if m not in base]
    return [f"  {entry} now loads forbidden modules the baseline doesn't list ({', '.join(FORBIDDEN_REACH[entry])}), "
            "with the import that brings each in:\n" + "\n".join(new)] if new else []


def test_lazy_import_cycles_only_shrink() -> None:
    now, base = _measure(), _baseline()
    top, lazy = _graph()
    growth = _cycle_problems(now["lazy_import_cycles"], base["lazy_import_cycles"], {**top, **lazy})
    assert not growth, ("Import cycles may only shrink (TD3-T0b; largest baseline cycle "
                        f"{base['largest_lazy_import_cycle']}). Remove an import that closes it: move the shared code, "
                        "or import a narrower module:\n" + "\n".join(growth))
    changed = (now["largest_lazy_import_cycle"] != base["largest_lazy_import_cycle"]
               or now["lazy_import_cycles"] != base["lazy_import_cycles"])
    assert not changed, (f"The import cycles shrank (largest now {now['largest_lazy_import_cycle']}, baseline "
                         f"{base['largest_lazy_import_cycle']}): record it with `python tests/test_layer_boundaries.py "
                         "--update-baseline`.")


def test_import_cycles_with_packages_only_shrink() -> None:
    """The same ratchet on the graph with package ``__init__`` edges (TD3-T3f): a cycle that closes only through a
    package's ``__init__`` can't grow unseen. The failure names the package edge (``(package p, imported via m)``)."""
    now, base = _measure(), _baseline()
    growth = _cycle_problems(now["import_cycles_with_packages"], base["import_cycles_with_packages"], _with_packages())
    assert not growth, ("Import cycles counted with the package __init__ edges an import runs may only shrink (TD3-T3f; "
                        f"largest baseline cycle {base['largest_import_cycle_with_packages']}). Remove an import that "
                        "closes it, or import a module whose packages don't import back:\n" + "\n".join(growth))
    changed = (now["largest_import_cycle_with_packages"] != base["largest_import_cycle_with_packages"]
               or now["import_cycles_with_packages"] != base["import_cycles_with_packages"])
    assert not changed, ("The import cycles with package edges shrank (largest now "
                         f"{now['largest_import_cycle_with_packages']}, baseline "
                         f"{base['largest_import_cycle_with_packages']}): record it with "
                         "`python tests/test_layer_boundaries.py --update-baseline`.")


@pytest.mark.parametrize("entry", ENTRIES)
def test_entry_forbidden_reach_only_shrinks(entry: str) -> None:
    reached = _reach(entry)
    print(f"{entry} loads {len(reached)} modules (reported, not ratcheted)")
    base = _baseline()["forbidden_reach"][entry]
    growth = _reach_problems(entry, reached, base)
    assert not growth, ("What an entry loads of its FORBIDDEN_REACH may only shrink (TD3-T0b):\n" + "\n".join(growth)
                        + "\nImport the narrower module, or move the import to where it is used by this entry only.")
    gone = [m for m in base if m not in reached]
    assert not gone, (f"{entry} no longer loads {gone}: lower the baseline with "
                      "`python tests/test_layer_boundaries.py --update-baseline`.")


@functools.cache
def _game_import(imported: str = "engine.game") -> dict[str, list[str]]:
    """GAME_IMPORT_GROUPS: each group's modules a fresh interpreter holds after `import engine.game` (TD4-P0b), or after
    importing ``imported`` (one module, or several with commas). Run, not read from the graph: module-level code decides
    what loads (the static reach differs). The child must import this checkout's engine, not an installed or editable
    copy elsewhere, and is checked to."""
    probe = f"import json, sys; import {imported}; print(json.dumps([engine.__file__, sorted(sys.modules)]))"
    done = subprocess.run([sys.executable, "-c", probe], cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)},
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, f"`import {imported}` failed in a child process:\n{done.stderr[-4000:]}"
    engine_file, loaded = json.loads(done.stdout.splitlines()[-1])
    assert Path(engine_file).resolve().is_relative_to(REPO), f"the child imported {engine_file}, not {REPO}'s engine"
    return {group: [m for m in loaded if _matches(m, patterns)] for group, patterns in GAME_IMPORT_GROUPS.items()}


def _game_import_problems(now: dict[str, list[str]], base: dict[str, list[str]]) -> list[str]:
    static = _reach("engine.game")
    return [f"  {group} ({len(now[group])} modules, baseline {len(base[group])}), new: "
            + ", ".join(f"{m} [{static.get(m, 'not in the static graph: a computed or runtime import')}]" for m in new)
            for group in GAME_IMPORT_GROUPS if (new := [m for m in now[group] if m not in base[group]])]


def test_game_import_legacy_editor_and_monster_only_shrink() -> None:
    """`import engine.game` may load no legacy-editor or monster module the baseline doesn't list (TD4-P0b)."""
    now, base = _game_import(), _baseline()["game_import"]
    growth = _game_import_problems(now, base)
    assert not growth, ("`import engine.game` (every game launch, exports included) loads more of the legacy editor or "
                        "the monster game than the baseline lists (TD4-P0b; may only fall). Each new module, with the "
                        "import that first brings it in on the static graph:\n" + "\n".join(growth)
                        + "\nImport it where the editor or the monster game is used, not at module level of what the "
                        "game loads.")
    gone = {group: lost for group in GAME_IMPORT_GROUPS if (lost := [m for m in base[group] if m not in now[group]])}
    assert not gone, (f"`import engine.game` no longer loads {gone}: lower the baseline with "
                      "`python tests/test_layer_boundaries.py --update-baseline`.")


def test_authoring_modules_load_no_legacy_editor() -> None:
    """Importing the authoring layer (Studio, MCP and the CLI do) loads no legacy-editor module (TD4-L-a). One child
    imports all of AUTHORING_MODULES: if that loads none, none of them does alone."""
    loaded = _game_import(", ".join(AUTHORING_MODULES))["legacy_editor"]
    static: dict[str, str] = {}
    for entry in AUTHORING_MODULES:
        static = {**_reach(entry, with_lazy=False), **static}
    assert not loaded, ("The authoring modules load the legacy editor again, each module with the import that brings it "
                        "in:\n" + "\n".join(f"  {m}: {static.get(m, 'a computed or runtime import')}" for m in loaded)
                        + "\nMove the shared code to the authoring layer (engine.project_ops_base) and import it from "
                        "there.")


def test_the_mcp_server_reaches_no_legacy_editor() -> None:
    """TD4 Q4(b): statically, nothing the MCP server reaches (lazy imports and package ``__init__`` included) is in its
    FORBIDDEN_REACH or is a module tooling/subsystems.json gives to legacy_editor (the paint, select and palette modes too).
    There is no allowlist and no baseline: this stays 0. The import graph can't follow a computed name, so the running
    server still loads the overlays by one known route: the behaviour loader (ALLOWED_COMPUTED_IMPORTS) imports
    breeding_shrine_zone, and that engine.monster, its battle_mode and engine.ui. Cutting it is TD4-L-b4."""
    entry, owner = "engine.mcp_server.server", _subsystem_of()
    assert "legacy_editor" in owner.values()  # (a renamed subsystem would leave nothing to find)
    reached = _reach(entry)
    legacy = {m for m in reached if owner.get(m) == "legacy_editor"} | set(_forbidden(entry, reached))
    assert not legacy, (f"{entry} reaches the legacy editor again, each module with the import that brings it in:\n"
                        + "\n".join(f"  {m}: {reached[m]}" for m in sorted(legacy))
                        + "\nCut that import: move the shared code below the editor, or import the narrower module.")


def _subsystems() -> list[dict[str, Any]]:
    return list(json.loads(SUBSYSTEMS.read_text(encoding="utf-8"))["subsystems"])


@functools.cache  # three tests read it; matching ~1,140 modules against every pattern once is enough
def _subsystems_of() -> Mapping[str, tuple[str, ...]]:
    """module -> every subsystem it belongs to: one of its `modules` patterns matches and none of its `except` ones.
    Cached and shared, so read-only."""
    listed = _subsystems()
    return types.MappingProxyType({mod: tuple(s["name"] for s in listed if _matches(mod, tuple(s["modules"]))
                                              and not _matches(mod, tuple(s.get("except", ())))) for mod in _modules()})


def _subsystem_of() -> dict[str, str | None]:
    """module -> its subsystem; None for a module in no subsystem or in more than one (test_every_module_has_a_subsystem
    fails on both)."""
    return {mod: names[0] if len(names) == 1 else None for mod, names in _subsystems_of().items()}


def test_every_module_has_a_subsystem() -> None:
    """Exactly one: no module unmapped, none in two subsystems (TD3-T0c)."""
    owners = _subsystems_of()
    listed = _subsystems()
    unmapped = sorted(mod for mod, names in owners.items() if not names)
    double = [f"  {mod}: {', '.join(names)}" for mod, names in sorted(owners.items()) if len(names) > 1]
    unused = [f"  {s['name']} {key}: {p}" for s in listed for key in ("modules", "except") for p in s.get(key, ())
              if not any(fnmatchcase(m, p) for m in owners)]
    assert not unmapped, ("Modules no subsystem lists (add each to tooling/subsystems.json, and to the owner's section of "
                          "docs/architecture/subsystems.md if it is an owner module):\n  " + "\n  ".join(unmapped))
    assert not double, ("Modules more than one subsystem claims: decide the owner by what the code does, narrow the other "
                        "with an `except` pattern, and note the choice in docs/architecture/subsystems.md:\n"
                        + "\n".join(double))
    assert not unused, "tooling/subsystems.json patterns that match no module (remove them):\n" + "\n".join(unused)
    assert len({s["name"] for s in listed}) == len(listed)


def _update_baseline() -> int:
    now, base = {**_measure(), "game_import": _game_import()}, _baseline()
    top, lazy = _graph()
    growth = _cycle_problems(now["lazy_import_cycles"], base["lazy_import_cycles"], {**top, **lazy})
    # (a baseline without the package-edge key gets it as measured: T3f added it under a baseline-growth marker)
    growth += _cycle_problems(now["import_cycles_with_packages"],
                              base.get("import_cycles_with_packages", now["import_cycles_with_packages"]), _with_packages())
    for entry in ENTRIES:
        growth += _reach_problems(entry, _reach(entry), base["forbidden_reach"][entry])
    growth += _game_import_problems(now["game_import"], base["game_import"])
    if growth:
        print("Not written: the baseline may only fall.\n" + "\n".join(growth))
        return 1
    BASELINE.write_text(json.dumps({"_doc": base["_doc"], **now}, indent=1) + "\n", encoding="utf-8")
    print(f"{BASELINE} written.")
    return 0


def _summary() -> None:
    now = _measure()
    print(f"largest lazy import cycle: {now['largest_lazy_import_cycle']} (ratcheted)")
    print(f"largest import cycle with package edges: {now['largest_import_cycle_with_packages']} (ratcheted)")
    for entry in ENTRIES:
        print(f"{entry}: loads {len(_reach(entry))} modules (reported); forbidden {len(now['forbidden_reach'][entry])}"
              " (ratcheted)")
    for group, modules in _game_import().items():
        print(f"import engine.game: loads {len(modules)} {group} modules (ratcheted)")


if __name__ == "__main__":
    if "--update-baseline" in sys.argv:
        raise SystemExit(_update_baseline())
    _summary()
