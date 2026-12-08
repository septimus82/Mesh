"""Hotkey layers must not collide (TD0 B-02).

A key press meets three layers, in this order (engine/game_parts/input_router.py -> input_dispatch.on_key_press):
1. the ``key == <key>.X`` / ``key in (...)`` branches of engine/game_runtime/input_dispatch.py ``on_key_press`` and of
   the module's functions it calls (transitively); those before the ``window.input_controller.on_key_press`` call can
   swallow a layer-2 route or a layer-3 binding, those after it fire as well as layer 2;
2. the RouteSpec/KeyCombo routes of engine/input_runtime/capture_key_router_model.py;
3. InputManager action bindings (engine/input.py defaults, config.json ``input_bindings``, which new projects copy),
   which only see a key layers 1 and 2 did not consume (capture_runtime.handle_key_press).

Kinds of collision: "l1" a layer-1 branch and a layer-2 route on the same key and modifiers; "l3" a layer-3 binding on
a key a global ``_when_always`` route with no modifiers takes (whether its handler can still decline is not read);
"l3-l1" a layer-3 binding on a key a layer-1 branch before the router accepts unmodified; "dead" a router handler
action id with no route.

Handler ids are the literals the capture_key_router_handlers_* modules compare ``action_id`` with (``==``, ``in``,
``match``/``case``) and the keys of dicts they look ``action_id`` up in. Not covered: substring or prefix dispatch
(``"nudge_left" in action_id``, ``action_id.startswith(...)``), and whether capture_key_router._dispatch_action sends an
id to the module holding its handler. TD2 note: it sends every ``capture.editor.*`` id to dispatch_editor_action (undo
and redo only), so the global handler for capture.editor.toggle (capture_key_router_handlers_global.py) never runs.

Today's collisions are baselined in _ALLOWED with the number of layer-1 branches involved, a reason and the TD0 ID;
TD2 fixes them. The list may only shrink: a new collision or an extra layer-1 branch fails, and so does an entry that
no longer collides or now has fewer branches.
"""
from __future__ import annotations

import ast
import json
from collections.abc import Container
from dataclasses import dataclass
from pathlib import Path

import pytest

import engine.optional_arcade as optional_arcade
from engine.input_runtime.bindings import key_code_to_name, key_name_to_code
from engine.input_runtime.capture_key_router_model import RouteSpec, build_route_table
from engine.input_runtime.capture_runtime_focus_model import SCOPE_GLOBAL

pytestmark = [pytest.mark.fast]

_ROOT = Path(__file__).resolve().parents[1]
_DISPATCH = "engine/game_runtime/input_dispatch.py"
_MODEL = "engine/input_runtime/capture_key_router_model.py"
_DEFAULTS = "engine/input.py"
_CONFIG = "config.json"
_HANDLERS = sorted(p.relative_to(_ROOT).as_posix()
                   for p in (_ROOT / "engine/input_runtime").glob("capture_key_router_handlers_*.py"))

_Ident = tuple[str, str, str]  # (kind, key combo, the other binding)


def _rows(kind: str, reason: str, *pairs: tuple[str, str], branches: int = 1) -> dict[_Ident, tuple[int, str]]:
    return {(kind, combo, binding): (branches, reason) for combo, binding in pairs}


_UI = "the keybinds UI shows the binding; TD2 drops or retargets it"
_TOUR = ("B-02 (found in TD1-S4): while the first-launch tour runs, layer 1 takes Enter and Esc with any modifier "
         "before the focused modal, palette or panel sees them")
_ESC = ("B-02 (found in TD1-S4): layer 1's four Esc branches (stop play session, skip tour, editor swallow, "
        "pause menu) run before the router")
# ident -> (layer-1 branches involved, 1 for "l3" and "dead"; reason with the TD0 ID); may only shrink.
_ALLOWED: dict[_Ident, tuple[int, str]] = {
    **_rows("l1", "B-02: layer 1 F12 (debug battle) returns for any modifier, so the route never fires",
            ("F12", "capture.debug.toggle_selection_lock")),
    **_rows("l1", "B-02: in a debug dev launch layer 1 F7 (trainer battle) has no modifier guard and wins",
            ("Ctrl+F7", "capture.action.quickload_last_save")),
    **_rows("l1", "B-02: in a debug dev launch layer 1 F10 (debug breeding) wins", ("F10",
            "capture.overlay.scene_inspector.toggle")),
    **_rows("l1", "B-02: F3 toggles window.show_debug (or palette mode in the editor) in layer 2, then layer 1 "
            "toggles engine_config.debug_mode: two different flags",
            ("F3", "capture.debug.toggle"), ("F3", "capture.palette.toggle")),
    **_rows("l1", "B-02 (found in TD1-S4): in a debug dev launch F9 runs the layer-2 route and then layer 1's "
            "batching toggle", ("F9", "capture.savegame.quickload_or_copy_coords"),
            ("Shift+F9", "capture.debug.copy_hover_coords"), ("Ctrl+F9", "capture.debug.copy_hover_coords")),
    **_rows("l1", "B-02 (found in TD1-S4): layer 1 plain F4 always toggles the editor, so these F4 routes never fire",
            ("F4", "capture.capture_mode.toggle_persist_armed"), ("F4", "capture.entity_paint.toggle_persist_armed")),
    **_rows("l1", "B-02 (found in TD1-S4): layer 1 plain F4 always toggles the editor first; the route is dead twice, "
            "as capture_key_router sends capture.editor.* to dispatch_editor_action, which has no toggle",
            ("F4", "capture.editor.toggle")),
    **_rows("l1", "B-02 (found in TD1-S4): layer 1 toggles the console on Grave/Insert first; the route duplicates it",
            ("GRAVE", "capture.console.toggle"), ("INSERT", "capture.console.toggle")),
    **_rows("l1", "B-02 (found in TD1-S4): in the editor layer 1 F1 opens Find Everything for any modifier",
            ("F1", "capture.console.toggle"), ("F1", "capture.command_palette.help_toggle"),
            ("Ctrl+F1", "capture.command_palette.toggle")),
    **_rows("l1", "B-02 (found in TD1-S4): in the editor layer 1 F6 (play from here) returns for any modifier",
            ("F6", "capture.savegame.load_or_play"), ("Shift+F6", "capture.profiler.toggle"),
            ("Ctrl+F6", "capture.action.quick_load")),
    **_rows("l1", _TOUR, *(("RETURN", f"capture.{a}") for a in (
        "capture_mode.capture", "command_palette.activate", "confirm_modal.confirm", "context_menu.activate",
        "entity_paint.persist", "inline_rename.confirm", "keybinds.record_or_apply", "palette_mode.apply",
        "problems.jump", "project_explorer.open")),
            *(("Ctrl+RETURN", f"capture.{a}") for a in (
                "capture_mode.validate", "command_palette.activate_repeat", "entity_paint.validate",
                "palette_mode.apply_last")),
            ("Shift+RETURN", "capture.capture_mode.validate"), ("Shift+RETURN", "capture.entity_paint.validate")),
    **_rows("l1", f"{_ESC}, so these Esc routes are reached only when none of them returns",
            *(("ESCAPE", f"capture.{a}") for a in (
                "capture_mode.close", "command_palette.cancel_or_close", "confirm_modal.cancel", "console.close",
                "context_menu.close", "inline_rename.cancel", "keybinds.close_or_cancel", "settings.toggle")),
            branches=4),
    **_rows("l3", f"B-02: F5/F9 save and load quick.json, but their layer-2 handlers always return True: {_UI}",
            ("F5", "quick_save"), ("F9", "quick_load")),
    **_rows("l3", f"B-02: layer 2's scene-inspector route takes F10 whenever that overlay exists: {_UI}",
            ("F10", "quickload_last_save")),
    **_rows("l3", f"B-02 (found in TD1-S4): layer 2's settings route takes Esc when there is a settings overlay "
            f"(layer 1's pause menu takes it first anyway, see l3-l1): {_UI}", ("ESCAPE", "pause_menu")),
    **_rows("l3", "B-02 (found in TD1-S4): matched on the global F4 route, but its handler never runs (see the l1 F4 "
            "row); layer 1 is what starves the binding, see l3-l1", ("F4", "toggle_editor")),
    **_rows("l3", f"B-02 (found in TD1-S4): layer 2's load-or-play handler always returns True, so config.json's F6 "
            f"shadow-mask toggle never runs: {_UI}", ("F6", "toggle_shadowmask")),
    **_rows("l3-l1", f"B-02 (found in TD1-S4): layer 1 plain F4 always returns first: {_UI}", ("F4", "toggle_editor")),
    **_rows("l3-l1", f"{_ESC}; the pause-menu branch returns whenever the pause menu exists: {_UI}",
            ("ESCAPE", "pause_menu"), branches=4),
    **_rows("l3-l1", f"B-02: in a debug dev launch layer 1 F10 (debug breeding) returns first: {_UI}",
            ("F10", "quickload_last_save")),
    **_rows("l3-l1", f"B-02 (found in TD1-S4): in the editor layer 1 F6 (play from here) returns first: {_UI}",
            ("F6", "toggle_shadowmask")),
    **_rows("dead", "B-02: handler with no route, dead code",
            ("-", "capture.debug.monster_battle.start"), ("-", "capture.debug.ai_toggle_or_stop")),
}
# Global `_when_always` routes whose handler declines the key on purpose, so layer 3 still gets it.
_PASS_THROUGH = {
    "capture.interact.primary": "returns False in gameplay so PlayerController sees the interact action "
                                "(capture_key_router_handlers_global.py _handle_interact_action)",
}


@dataclass(frozen=True)
class _Branch:
    key: int
    guard: str  # "any", "plain", "shift" or "ctrl": the modifiers the branch accepts
    site: tuple[str, int, int]  # (function, line, column) of the key test
    returns: bool  # a top-level `if` of on_key_press that tests only the key and ends in `return`
    after_router: bool

    def accepts(self, mods: int) -> bool:
        key = optional_arcade.arcade.key
        return {"any": True, "plain": mods == 0, "shift": mods == key.MOD_SHIFT,
                "ctrl": bool(mods & key.MOD_CTRL)}[self.guard]

    def describe(self) -> str:
        how = ("fires after it as well" if self.after_router
               else "returns unconditionally first" if self.returns else "can return first")
        where = "" if self.site[0] == "on_key_press" else f" (in {self.site[0]})"
        return f"layer 1 {_DISPATCH}:{self.site[1]}{where} {how}"


def _parse(rel: str) -> ast.Module:
    return ast.parse((_ROOT / rel).read_text(encoding="utf-8"))


def _is_key_module(node: ast.expr, aliases: Container[str]) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "key") or (isinstance(node, ast.Name)
                                                                       and node.id in aliases)


def _key_name(node: ast.expr, aliases: Container[str] = ()) -> str | None:
    """`arcade.key.F12`, `arcade_key.F12` (a local alias of the key module) or `getattr(arcade_key, "F12", None)`."""
    if isinstance(node, ast.Attribute) and _is_key_module(node.value, aliases):
        return node.attr
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
            and len(node.args) >= 2 and _is_key_module(node.args[0], aliases)
            and isinstance(node.args[1], ast.Constant)):
        return str(node.args[1].value)
    return None


def _is_ctrl_test(node: ast.expr) -> bool:
    """`modifiers & ...MOD_CTRL` or `...LCTRL in keys_down`."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
        return any(isinstance(side, ast.Attribute) and side.attr == "MOD_CTRL" for side in (node.left, node.right))
    return (isinstance(node, ast.Compare) and isinstance(node.left, ast.Attribute)
            and node.left.attr in {"LCTRL", "RCTRL"} and isinstance(node.ops[0], ast.In))


def _branches_in(func: ast.FunctionDef, after_router: bool | None, router_line: int) -> list[_Branch]:
    """Key tests in ``func``. ``after_router`` None means on_key_press itself: compare with the router call's line."""
    parents = {child: parent for parent in ast.walk(func) for child in ast.iter_child_nodes(parent)}
    aliases = {t.id for n in ast.walk(func) if isinstance(n, ast.Assign) and _is_key_module_value(n.value)
               for t in n.targets if isinstance(t, ast.Name)}
    helpers = {"_is_plain_function_key": "plain", "_is_shift_function_key": "shift"}
    branches: list[_Branch] = []
    for node in ast.walk(func):
        names: list[str | None] = []
        guard = "any"
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "key"
                and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.In))):
            right = node.comparators[0]
            names = [_key_name(item, aliases) for item in (right.elts if isinstance(right, ast.Tuple) else [right])]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers:
            guard = helpers[node.func.id]
            names = [_key_name(node.args[2], aliases)]
        if not any(names):
            continue
        test: ast.AST = node
        and_only, ctrl = True, False
        while isinstance(parents.get(test), ast.BoolOp):
            test = parents[test]
            assert isinstance(test, ast.BoolOp)
            if isinstance(test.op, ast.Or):
                and_only = False
            elif any(_is_ctrl_test(value) for value in test.values):
                ctrl = True
        if ctrl and and_only:  # an unrecognised guard counts as "any", which over-reports
            guard = "ctrl"
        if_node = parents.get(test)
        returns = (func.name == "on_key_press" and isinstance(if_node, ast.If) and parents.get(if_node) is func
                   and if_node.test is node and isinstance(if_node.body[-1], ast.Return))
        after = node.lineno > router_line if after_router is None else after_router
        for name in filter(None, names):
            code = key_name_to_code(name)
            assert code is not None, f"{_DISPATCH}:{node.lineno}: unknown key {name}"
            branches.append(_Branch(code, guard, (func.name, node.lineno, node.col_offset), returns, after))
    return branches


def _is_key_module_value(node: ast.expr) -> bool:
    """`x.key` or `getattr(x, "key", ...)`."""
    if isinstance(node, ast.Attribute):
        return node.attr == "key"
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
            and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and node.args[1].value == "key")


def _layer1() -> list[_Branch]:
    """on_key_press and, transitively, the input_dispatch.py functions it calls."""
    funcs = {n.name: n for n in _parse(_DISPATCH).body if isinstance(n, ast.FunctionDef)}
    entry = funcs["on_key_press"]
    router_line = next(n.lineno for n in ast.walk(entry) if isinstance(n, ast.Call)
                       and isinstance(n.func, ast.Attribute) and n.func.attr == "on_key_press"
                       and isinstance(n.func.value, ast.Attribute) and n.func.value.attr == "input_controller")
    branches: list[_Branch] = []
    todo: list[tuple[ast.FunctionDef, bool | None]] = [(entry, None)]
    seen = {"on_key_press"}
    while todo:
        func, after = todo.pop()
        branches += _branches_in(func, after, router_line)
        for call in ast.walk(func):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in funcs \
                    and call.func.id not in seen:
                seen.add(call.func.id)
                todo.append((funcs[call.func.id], call.lineno > router_line if after is None else after))
    return branches


def _string_lines(rel: str, prefix: str) -> dict[str, list[int]]:
    """Every string literal (or f-string's literal start) starting with ``prefix`` -> its sorted lines."""
    lines: dict[str, list[int]] = {}
    for node in ast.walk(_parse(rel)):
        text = node.value if isinstance(node, ast.Constant) else None
        if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
            text = node.values[0].value
        if isinstance(text, str) and text.startswith(prefix):
            lines.setdefault(text, []).append(node.lineno)
    return {text: sorted(found) for text, found in lines.items()}


_ROUTE_LINES = _string_lines(_MODEL, "capture.")


def _route_ref(route: RouteSpec) -> str:
    lines = _ROUTE_LINES.get(route.action_id) or next(
        (v for k, v in _ROUTE_LINES.items() if route.action_id.startswith(k)), [])
    return f"{_MODEL}:{','.join(map(str, lines))}"


def _combo(key: int, mods: int) -> str:
    k = optional_arcade.arcade.key
    parts = [name for bit, name in ((k.MOD_CTRL, "Ctrl"), (k.MOD_ALT, "Alt"), (k.MOD_SHIFT, "Shift")) if mods & bit]
    return "+".join([*parts, key_code_to_name(key)])


def _always(route: RouteSpec) -> bool:
    return route.when is None or route.when.__name__ == "_when_always"


def _layer3() -> dict[tuple[str, int], list[str]]:
    """(action, key code) -> file:line for engine/input.py's default binds and config.json's input_bindings."""
    bindings: dict[tuple[str, int], list[str]] = {}
    for node in ast.walk(_parse(_DEFAULTS)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "bind"
                and len(node.args) == 2 and isinstance(node.args[0], ast.Constant)):
            name = _key_name(node.args[1])
            code = key_name_to_code(name) if name else None
            if name:
                assert code is not None, f"{_DEFAULTS}:{node.lineno}: unknown key {name}"
                bindings.setdefault((str(node.args[0].value), code), []).append(f"{_DEFAULTS}:{node.lineno}")
    text = (_ROOT / _CONFIG).read_text(encoding="utf-8")
    config_lines = text.splitlines()
    for action, keys in (json.loads(text).get("input_bindings") or {}).items():
        line = next(i for i, row in enumerate(config_lines, 1) if f'"{action}"' in row)
        for name in keys:
            code = key_name_to_code(name)
            assert code is not None, f"{_CONFIG}:{line}: unknown key {name}"
            bindings.setdefault((action, code), []).append(f"{_CONFIG}:{line}")
    return bindings


def _handler_ids() -> dict[str, str]:
    """Action ids the router handlers dispatch on (see the module docstring) -> file:line."""
    found: dict[str, str] = {}
    for rel in _HANDLERS:
        tree = _parse(rel)
        tables = {n.func.value.id for n in ast.walk(tree)  # X.get(action_id, ...)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                  and isinstance(n.func.value, ast.Name) and n.args and isinstance(n.args[0], ast.Name)
                  and n.args[0].id == "action_id"}
        tables |= {n.value.id for n in ast.walk(tree)  # X[action_id]
                   if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                   and isinstance(n.slice, ast.Name) and n.slice.id == "action_id"}
        for node in ast.walk(tree):
            consts: list[ast.expr] = []
            if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "action_id"
                    and isinstance(node.ops[0], (ast.Eq, ast.In, ast.NotIn))):
                right = node.comparators[0]
                consts = list(right.elts) if isinstance(right, (ast.Tuple, ast.List, ast.Set)) else [right]
            elif isinstance(node, ast.Match) and isinstance(node.subject, ast.Name) and node.subject.id == "action_id":
                consts = [p.value for case in node.cases for p in ast.walk(case.pattern)
                          if isinstance(p, ast.MatchValue)]
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Dict):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and t.id in tables for t in targets):
                    consts = [k for k in node.value.keys if k is not None]
            for const in consts:
                if isinstance(const, ast.Constant) and str(const.value).startswith("capture."):
                    found.setdefault(str(const.value), f"{rel}:{const.lineno}")
    return found


def _collisions() -> dict[_Ident, tuple[int, str]]:
    """ident -> (layer-1 branches involved, message)."""
    routes = build_route_table()
    layer1 = _layer1()
    found: dict[_Ident, tuple[int, str]] = {}

    def add(ident: _Ident, head: str, branches: list[_Branch]) -> None:
        unique = {b.site: b for b in branches}
        found[ident] = (len(unique), head + "; ".join(unique[s].describe() for s in sorted(unique)))

    for route in routes:
        hits = [b for b in layer1 if b.key == route.combo.key and b.accepts(route.combo.mods)]
        if hits:
            combo = _combo(route.combo.key, route.combo.mods)
            add(("l1", combo, route.action_id),
                f"{combo}: layer 2 route {route.action_id} ({_route_ref(route)}, scope {route.scope}) collides with ",
                hits)
    consumed = {r.combo.key: r for r in routes if r.scope == SCOPE_GLOBAL and r.combo.mods == 0 and _always(r)
                and r.action_id not in _PASS_THROUGH}
    for (action, code), wheres in _layer3().items():
        name, where = key_code_to_name(code), ", ".join(sorted(wheres))
        if code in consumed:
            route = consumed[code]
            found[("l3", name, action)] = (1, f"{name}: layer 3 binding {action} ({where}) is taken by layer 2 route "
                                              f"{route.action_id} ({_route_ref(route)}), a global _when_always route")
        hits = [b for b in layer1 if b.key == code and not b.after_router and b.accepts(0)]
        if hits:
            add(("l3-l1", name, action), f"{name}: layer 3 binding {action} ({where}) is starved by ", hits)
    routed = {r.action_id for r in routes}
    for action_id, where in _handler_ids().items():
        if action_id not in routed:
            found[("dead", "-", action_id)] = (1, f"router handler {action_id} ({where}) has no route in {_MODEL}")
    return found


def test_no_new_hotkey_collisions_between_layers() -> None:
    new = [message + (f" [layer-1 branches: {count}, allowed {_ALLOWED.get(ident, (0,))[0]}]"
                      if ident[0] in ("l1", "l3-l1") else "")
           for ident, (count, message) in sorted(_collisions().items()) if count > _ALLOWED.get(ident, (0,))[0]]
    assert not new, ("Hotkey collisions (TD0 B-02); give the new binding another key or a modifier guard:\n  "
                     + "\n  ".join(new))


def test_hotkey_collision_allowlist_only_shrinks() -> None:
    found = _collisions()
    stale = [f"{ident}: allowed count {allowed}, found {found.get(ident, (0,))[0]}"
             for ident, (allowed, _reason) in sorted(_ALLOWED.items()) if found.get(ident, (0,))[0] < allowed]
    assert not stale, (
        "These allow-listed collisions no longer exist or involve fewer layer-1 branches; remove the entry or lower "
        "its count in _ALLOWED. If a branch only moved, it may have left the scanned code (input_dispatch.py "
        "on_key_press and the module functions it calls):\n  " + "\n  ".join(stale))
