"""docs/architecture/subsystems.md (the subsystem index, TD3-T0c) stays true to tooling/subsystems.json and the code.

- Every subsystem in the JSON has a `## Title (`name`)` section, and every `##` section names one (except NOT_SUBSYSTEMS).
- Each section's "Start here" line names owner modules and entry points that exist and belong to that subsystem.
- Every dotted `engine.` / `mesh_cli.` / `mesh_net.` name anywhere in the index exists.
- Every "`module`: `subsystem`" claim in the Mapping notes matches the JSON.
- No top-level package or module sits outside the map: the repo root's packages are the mapped ones or named below.
Module lists live only in the JSON (tests/test_layer_boundaries.py checks every module is in exactly one subsystem).
Static: modules are parsed, never imported."""

from __future__ import annotations

import ast
import functools
import re
from fnmatch import fnmatchcase

import pytest

from tests import test_layer_boundaries
from tests.test_layer_boundaries import PACKAGES, REPO, _subsystem_of, _subsystems

pytestmark = [pytest.mark.fast]

INDEX = REPO / "docs" / "architecture" / "subsystems.md"
NOT_SUBSYSTEMS = ("Mapping notes",)
# Repo-root Python outside the map: (name -> why). A new top-level package or module must be mapped or listed here.
OUTSIDE_THE_MAP = {
    "tests": "the test suite",
    "tooling": "developer scripts, not shipped (pyproject packages: engine, mesh_cli, mesh_net)",
    "tools": "developer scripts, not shipped",
    "conftest.py": "the test suite's root fixtures",
    "main.py": "the repository's own game launcher (runtime: engine.game)",
    "web_main.py": "the web build's launcher (runtime: engine.game)",
    "mesh_cli.py": "the `mesh` command's script shim (cli_verify: mesh_cli.main)",
}
HEADING = re.compile(r"^## (.+?)\s*$", re.M)
SECTION_NAME = re.compile(r"\(`([a-z_0-9]+)`\)$")
# "`a`, `b`: `subsystem`" in the Mapping notes (names may be fnmatch patterns).
CLAIM = re.compile(r"((?:`(?:engine|mesh_cli|mesh_net)[\w.*]*`(?:,\s+)?)+):\s+`([a-z_0-9]+)`")
_modules = functools.cache(test_layer_boundaries._modules)  # the tree is walked once, not per name
DOTTED = re.compile(r"`((?:engine|mesh_cli|mesh_net)(?:\.[A-Za-z_][A-Za-z_0-9]*)*)`")


def _sections(text: str) -> dict[str, str]:
    """`##` heading -> its body, up to the next `##`."""
    marks = list(HEADING.finditer(text))
    return {m.group(1): text[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
            for i, m in enumerate(marks)}


def _start_here(body: str) -> list[str]:
    """The dotted names on a section's "Start here" bullet (with its continuation lines)."""
    found = re.search(r"^- \*\*Start here:\*\*(.*?)(?=^- |\Z)", body, re.M | re.S)
    return DOTTED.findall(found.group(1)) if found else []


@functools.cache
def _tree(module: str) -> ast.Module:
    return ast.parse(_modules()[module].read_text(encoding="utf-8-sig"))


def _defined(body: list[ast.stmt], name: str) -> ast.stmt | None:
    """The statement in `body` (or in its top-level if/try blocks) that binds `name`: a def, class, assignment or import."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return node
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(n, ast.Name) and n.id == name for t in targets for n in ast.walk(t)):
                return node
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
                (a.asname or a.name.split(".")[0]) == name for a in node.names):
            return node
        if isinstance(node, (ast.If, ast.Try)):
            for block in (node.body, node.orelse, getattr(node, "finalbody", []),
                          *(h.body for h in getattr(node, "handlers", []))):
                if (hit := _defined(block, name)) is not None:
                    return hit
    return None


def _resolve(dotted: str) -> tuple[str | None, str]:
    """(the module a dotted name lives in, or None; why it doesn't resolve, or "")."""
    modules = _modules()
    parts = dotted.split(".")
    for cut in range(len(parts), 0, -1):
        module = ".".join(parts[:cut])
        if module in modules:
            break
    else:
        return None, "no such module"
    body: list[ast.stmt] = _tree(module).body
    for attr in parts[cut:]:
        node = _defined(body, attr)
        if node is None:
            return None, f"{module} defines no {attr!r} at that level"
        body = node.body if isinstance(node, ast.ClassDef) else []
    return module, ""


def test_every_subsystem_has_one_section_and_every_section_names_one() -> None:
    names = {s["name"] for s in _subsystems()}
    sections = _sections(INDEX.read_text(encoding="utf-8"))
    named = {}
    unnamed = []
    for heading in sections:
        if heading in NOT_SUBSYSTEMS:
            continue
        match = SECTION_NAME.search(heading)
        if match is None or match.group(1) not in names:
            unnamed.append(heading)
        else:
            named.setdefault(match.group(1), []).append(heading)
    assert not unnamed, (f"Sections of {INDEX.name} that name no subsystem of tooling/subsystems.json (end the heading "
                         f"with (`name`)):\n  " + "\n  ".join(unnamed))
    missing = sorted(names - named.keys())
    assert not missing, f"Subsystems with no section in {INDEX.name}:\n  " + "\n  ".join(missing)
    twice = {n: h for n, h in named.items() if len(h) > 1}
    assert not twice, f"Subsystems with more than one section: {twice}"


def test_start_here_names_exist_and_belong_to_their_subsystem() -> None:
    owner = _subsystem_of()
    problems = []
    for heading, body in _sections(INDEX.read_text(encoding="utf-8")).items():
        match = SECTION_NAME.search(heading)
        if match is None:
            continue
        names = _start_here(body)
        if not names:
            problems.append(f"  {heading}: no **Start here:** line naming an owner module")
        for dotted in names:
            module, why = _resolve(dotted)
            if module is None:
                problems.append(f"  {heading}: `{dotted}` doesn't exist ({why})")
            elif owner[module] != match.group(1):
                problems.append(f"  {heading}: `{dotted}` is in {module}, which tooling/subsystems.json maps to "
                                f"{owner[module]}")
    assert not problems, ("The index's owner modules and entry points must exist and belong to their section's subsystem "
                          "(rename or move them in docs/architecture/subsystems.md with the code):\n" + "\n".join(problems))


def test_every_named_module_and_symbol_exists() -> None:
    stale = sorted({f"  `{d}`: {why}" for d in DOTTED.findall(INDEX.read_text(encoding="utf-8"))
                    for _, why in [_resolve(d)] if why})
    assert not stale, f"Names in {INDEX.name} that no longer exist:\n" + "\n".join(stale)


def test_no_top_level_package_or_module_outside_the_map() -> None:
    found = {p.name for p in REPO.iterdir() if (p.is_dir() and (p / "__init__.py").is_file()) or p.suffix == ".py"}
    unknown = sorted(found - set(PACKAGES) - OUTSIDE_THE_MAP.keys())
    gone = sorted(OUTSIDE_THE_MAP.keys() - found)
    assert not unknown, ("New top-level Python the subsystem map doesn't cover: add the package to PACKAGES in "
                         "tests/test_layer_boundaries.py and map its modules in tooling/subsystems.json, or name it in "
                         "OUTSIDE_THE_MAP with a reason:\n  " + "\n  ".join(unknown))
    assert not gone, f"OUTSIDE_THE_MAP names files that no longer exist (remove them): {gone}"


def test_mapping_notes_match_the_json() -> None:
    owner = _subsystem_of()
    notes = _sections(INDEX.read_text(encoding="utf-8"))["Mapping notes"]
    claims = [(name, sub) for names, sub in CLAIM.findall(notes) for name in re.findall(r"`([\w.*]+)`", names)]
    assert len(claims) >= 20, f"Mapping notes: expected the '`module`: `subsystem`' claims, parsed only {claims}"
    wrong = []
    for name, sub in claims:
        hits = {m: owner[m] for m in owner if fnmatchcase(m, name)}
        if not hits:
            wrong.append(f"  `{name}`: no such module")
        wrong += [f"  `{m}`: the note says {sub}, tooling/subsystems.json says {actual}"
                  for m, actual in sorted(hits.items()) if actual != sub]
    assert not wrong, "Mapping notes that disagree with tooling/subsystems.json (fix the note or the map):\n" + "\n".join(
        wrong)
