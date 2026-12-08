"""Hotkey layers must not collide (TD0 B-02).

A key press meets three layers, in this order (engine/game_parts/input_router.py -> input_dispatch.on_key_press):
1. the ``key == arcade.key.X`` branches of engine/game_runtime/input_dispatch.py ``on_key_press``; most run before
   layer 2 and can swallow its routes, the ones after the ``input_controller.on_key_press`` call run as well as it;
2. the RouteSpec/KeyCombo routes of engine/input_runtime/capture_key_router_model.py;
3. InputManager action bindings (engine/input.py defaults, config.json ``input_bindings``, which new projects copy),
   which only see a key layer 2 did not consume (capture_runtime.handle_key_press).

Collisions found today are baselined in _ALLOWED with a reason and the TD0 ID; TD2 fixes them. The list may only
shrink: a new collision fails, and so does an entry that no longer collides.
"""
from __future__ import annotations

import ast
import json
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

def _rows(kind: str, reason: str, *pairs: tuple[str, str]) -> dict[tuple[str, str, str], str]:
    return {(kind, combo, binding): reason for combo, binding in pairs}


_L3 = "never runs, though the keybinds UI shows it; TD2 drops or retargets the binding"
_TOUR = ("B-02 (found in TD1-S4): while the first-launch tour runs, layer 1 takes Enter and Esc with any modifier "
         "before the focused modal, palette or panel sees them")
_ESC = ("B-02 (found in TD1-S4): layer 1's Esc branches (stop play session, skip tour, editor swallow, pause menu) "
        "run before the router, so these Esc routes are reached only when none of them returns")
# (kind, key combo, the other binding) -> reason with the TD0 ID; may only shrink. Kinds: "l1" (a layer-1 branch and a
# layer-2 route on the same key and modifiers), "l3" (a layer-3 binding on a key layer 2 always consumes), "dead" (a
# router handler with no route).
_ALLOWED: dict[tuple[str, str, str], str] = {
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
            ("F4", "capture.editor.toggle"), ("F4", "capture.capture_mode.toggle_persist_armed"),
            ("F4", "capture.entity_paint.toggle_persist_armed")),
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
    **_rows("l1", _ESC, *(("ESCAPE", f"capture.{a}") for a in (
        "capture_mode.close", "command_palette.cancel_or_close", "confirm_modal.cancel", "console.close",
        "context_menu.close", "inline_rename.cancel", "keybinds.close_or_cancel", "settings.toggle"))),
    **_rows("l3", f"B-02: quick.json save/load {_L3}", ("F5", "quick_save"), ("F9", "quick_load"),
            ("F10", "quickload_last_save")),
    **_rows("l3", f"B-02 (found in TD1-S4): same effect as the key's real handler, but the binding {_L3}",
            ("ESCAPE", "pause_menu"), ("F4", "toggle_editor")),
    **_rows("l3", f"B-02 (found in TD1-S4): config.json's F6 shadow-mask toggle {_L3}", ("F6", "toggle_shadowmask")),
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
    line: int
    returns: bool  # a top-level `if` that tests only the key and ends in `return`
    after_router: bool

    def accepts(self, mods: int) -> bool:
        key = optional_arcade.arcade.key
        return {"any": True, "plain": mods == 0, "shift": mods == key.MOD_SHIFT,
                "ctrl": bool(mods & key.MOD_CTRL)}[self.guard]


def _parse(rel: str) -> ast.Module:
    return ast.parse((_ROOT / rel).read_text(encoding="utf-8"))


def _key_attr(node: ast.expr) -> str | None:
    """`...key.F12` -> "F12"."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) and node.value.attr == "key":
        return node.attr
    return None


def _layer1() -> list[_Branch]:
    func = next(n for n in _parse(_DISPATCH).body if isinstance(n, ast.FunctionDef) and n.name == "on_key_press")
    parents = {child: parent for parent in ast.walk(func) for child in ast.iter_child_nodes(parent)}
    router_line = next(n.lineno for n in ast.walk(func) if isinstance(n, ast.Call)
                       and isinstance(n.func, ast.Attribute) and n.func.attr == "on_key_press")
    helpers = {"_is_plain_function_key": "plain", "_is_shift_function_key": "shift"}
    branches: list[_Branch] = []
    for node in ast.walk(func):
        names: list[str] = []
        guard = "any"
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "key":
            right = node.comparators[0]
            items = right.elts if isinstance(right, ast.Tuple) else [right]
            names = [name for name in map(_key_attr, items) if name]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers:
            guard = helpers[node.func.id]
            arg = node.args[2]  # getattr(arcade_key, "F4", None)
            assert isinstance(arg, ast.Call) and isinstance(arg.args[1], ast.Constant), f"{_DISPATCH}:{node.lineno}"
            names = [str(arg.args[1].value)]
        if not names:
            continue
        test: ast.AST = node
        while isinstance(parents.get(test), ast.BoolOp):
            test = parents[test]
            # ponytail: only Ctrl guards are recognised; an unrecognised guard counts as "any" and over-reports
            attrs = {n.attr for n in ast.walk(test) if isinstance(n, ast.Attribute)}
            if attrs & {"MOD_CTRL", "LCTRL", "RCTRL"}:
                guard = "ctrl"
        if_node = parents.get(test)
        returns = (isinstance(if_node, ast.If) and parents.get(if_node) is func and if_node.test is node
                   and isinstance(if_node.body[-1], ast.Return))
        for name in names:
            code = key_name_to_code(name)
            assert code is not None, f"{_DISPATCH}:{node.lineno}: unknown key {name}"
            branches.append(_Branch(code, guard, node.lineno, returns, node.lineno > router_line))
    return branches


def _string_lines(rel: str, prefix: str) -> dict[str, list[int]]:
    """Every string literal (or f-string's literal start) starting with ``prefix`` -> its lines."""
    lines: dict[str, list[int]] = {}
    for node in ast.walk(_parse(rel)):
        text = node.value if isinstance(node, ast.Constant) else None
        if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
            text = node.values[0].value
        if isinstance(text, str) and text.startswith(prefix):
            lines.setdefault(text, []).append(node.lineno)
    return lines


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


def _layer3() -> list[tuple[str, int, str]]:
    """(action, key code, file:line) for engine/input.py's default binds and config.json's input_bindings."""
    bindings: list[tuple[str, int, str]] = []
    for node in ast.walk(_parse(_DEFAULTS)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "bind"
                and len(node.args) == 2 and isinstance(node.args[0], ast.Constant) and _key_attr(node.args[1])):
            code = key_name_to_code(_key_attr(node.args[1]) or "")
            assert code is not None, f"{_DEFAULTS}:{node.lineno}: unknown key"
            bindings.append((node.args[0].value, code, f"{_DEFAULTS}:{node.lineno}"))
    text = (_ROOT / _CONFIG).read_text(encoding="utf-8")
    config_lines = text.splitlines()
    for action, keys in (json.loads(text).get("input_bindings") or {}).items():
        line = next(i for i, row in enumerate(config_lines, 1) if f'"{action}"' in row)
        for name in keys:
            code = key_name_to_code(name)
            assert code is not None, f"{_CONFIG}:{line}: unknown key {name}"
            bindings.append((action, code, f"{_CONFIG}:{line}"))
    return bindings


def _handler_ids() -> dict[str, str]:
    """Action ids the router handlers compare `action_id` with (== / in) or key a dict by -> file:line."""
    found: dict[str, str] = {}
    for rel in _HANDLERS:
        for node in ast.walk(_parse(rel)):
            consts: list[ast.expr] = []
            if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "action_id" \
                    and isinstance(node.ops[0], (ast.Eq, ast.In, ast.NotIn)):
                right = node.comparators[0]
                consts = list(right.elts) if isinstance(right, (ast.Tuple, ast.List, ast.Set)) else [right]
            elif isinstance(node, ast.Dict):
                consts = [k for k in node.keys if k is not None]
            for const in consts:
                if isinstance(const, ast.Constant) and str(const.value).startswith("capture."):
                    found.setdefault(const.value, f"{rel}:{const.lineno}")
    return found


def _collisions() -> dict[tuple[str, str, str], str]:
    routes = build_route_table()
    shadows: dict[tuple[str, str, str], tuple[RouteSpec, list[_Branch]]] = {}
    for branch in _layer1():
        for route in routes:
            if route.combo.key == branch.key and branch.accepts(route.combo.mods):
                ident = ("l1", _combo(route.combo.key, route.combo.mods), route.action_id)
                shadows.setdefault(ident, (route, []))[1].append(branch)
    found: dict[tuple[str, str, str], str] = {}
    for ident, (route, branches) in shadows.items():
        l2 = f"layer 2 route {route.action_id} ({_route_ref(route)}, scope {route.scope})"
        parts = {(b.line, "fires after it as well" if b.after_router
                  else "returns unconditionally first" if b.returns else "can return first") for b in branches}
        found[ident] = f"{ident[1]}: {l2} collides with " + "; ".join(
            f"layer 1 {_DISPATCH}:{line} {how}" for line, how in sorted(parts))
    consumed = {r.combo.key: r for r in routes if r.scope == SCOPE_GLOBAL and r.combo.mods == 0 and _always(r)
                and r.action_id not in _PASS_THROUGH}
    l3: dict[tuple[str, str, str], list[str]] = {}
    for action, code, where in _layer3():
        if code in consumed:
            l3.setdefault(("l3", key_code_to_name(code), action), []).append(where)
    for ident, wheres in l3.items():
        route = consumed[key_name_to_code(ident[1]) or 0]
        found[ident] = (f"{ident[1]}: layer 3 binding {ident[2]} ({', '.join(wheres)}) never fires; layer 2 route "
                        f"{route.action_id} ({_route_ref(route)}) always consumes the key")
    routed = {r.action_id for r in routes}
    for action_id, where in _handler_ids().items():
        if action_id not in routed:
            found[("dead", "-", action_id)] = f"router handler {action_id} ({where}) has no route in {_MODEL}"
    return found


def test_no_new_hotkey_collisions_between_layers() -> None:
    new = [message for ident, message in sorted(_collisions().items()) if ident not in _ALLOWED]
    assert not new, ("Hotkey collisions (TD0 B-02); give the new binding another key or a modifier guard:\n  "
                     + "\n  ".join(new))


def test_hotkey_collision_allowlist_only_shrinks() -> None:
    stale = sorted(set(_ALLOWED) - set(_collisions()))
    assert not stale, ("These allow-listed collisions no longer exist; remove them from _ALLOWED:\n  "
                       + "\n  ".join(map(str, stale)))
