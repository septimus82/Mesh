"""#651, owner decision D12: files Mesh's tools wrote before the fix keep their explicit Health ``hp: 1`` (and the
player's ``max_hp: 1``, Combat ``damage: 1``). ``mesh doctor`` warns; ``mesh doctor --fix-health-defaults`` drops them,
only when asked, with a backup. Never a silent rewrite. The signature: engine/tooling/health_defaults.py."""

from __future__ import annotations

import contextlib
import io
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration  # (a generated project in a temporary folder)

ROOM = "packs/core_regions/scenes/start.json"
OLD_COMBAT = {"damage": 1.0, "cooldown": 1.0, "range": 32.0, "hitbox_size": 32.0, "target_tag": "enemy",
              "attack_anim": "attack", "attack_sound": "assets/sounds/attack.wav"}  # what add_behaviour wrote


def _doctor(root: Path, monkeypatch: pytest.MonkeyPatch, *extra: str) -> tuple[int, str]:
    from mesh_cli.main import main as mesh

    monkeypatch.chdir(root)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = mesh(["doctor", *extra])
    return code, out.getvalue()


def _enemy(eid: str, health: dict) -> dict:
    return {"id": eid, "name": eid, "x": 300, "y": 200, "tag": "enemy", "behaviours": ["Health"],
            "behaviour_config": {"Health": health}}


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    """A new project with what the old tools wrote, and a creator's own configs that must never be flagged."""
    from engine import project_ops as ops
    from engine.project_scaffold import create_project

    root = tmp_path / "game"
    create_project(root, "game")
    doc = json.loads((root / ROOM).read_text(encoding="utf-8"))
    doc["entities"] += [
        _enemy("tool_wolf", {"max_hp": 50.0, "hp": 1.0, "invulnerable": False}),  # flagged: "Health 50", hp left at 1
        _enemy("tool_rat", {"max_hp": 1.0, "hp": 1.0, "invulnerable": False}),  # not: 1 of 1 plays the same
        _enemy("own_one", {"hp": 1}),  # not: a creator's own (the tool always wrote all three)
        _enemy("own_low", {"hp": 1, "max_hp": 50}),  # not: a creator's own start
        _enemy("own_partial", {"max_hp": 50}),  # not: starts full anyway
    ]
    (root / ROOM).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    prefabs = json.loads((root / "assets/prefabs.json").read_text(encoding="utf-8"))
    player = next(p["entity"] for p in prefabs if p.get("id") == ops.PLAYER_PREFAB)
    player["behaviours"] += ["Health", "Combat"]
    player["behaviour_config"].update({"Health": {"max_hp": 1.0, "hp": 1.0, "invulnerable": False},  # flagged
                                       "Combat": dict(OLD_COMBAT)})  # flagged
    (root / "assets/prefabs.json").write_text(json.dumps(prefabs, indent=2), encoding="utf-8")
    return root


def _files(root: Path) -> dict[str, bytes]:
    return {rel: (root / rel).read_bytes() for rel in (ROOM, "assets/prefabs.json")}


def test_doctor_warns_and_changes_nothing_until_asked(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _files(project)
    code, out = _doctor(project, monkeypatch)
    assert code == 0, out
    flagged = [line for line in out.splitlines() if "before #651" in line]
    assert len(flagged) == 3, out
    assert any("tool_wolf's Health starts at 1 of 50 HP" in line for line in flagged), out
    assert any("Player's Health has 1 of 1 HP" in line for line in flagged), out
    assert any("Player's Combat deals 1 damage" in line for line in flagged), out
    assert not any(name in out for name in ("tool_rat", "own_one", "own_low", "own_partial")), out
    assert "mesh doctor --fix-health-defaults" in out
    assert _files(project) == before, "doctor alone never rewrites"
    assert not (project / ".mesh" / "backups").exists()


def test_the_opt_in_fix_drops_only_the_tool_written_settings_with_a_backup(project: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import project_ops as ops

    before = _files(project)
    code, out = _doctor(project, monkeypatch, "--fix-health-defaults")
    assert code == 0 and "3 setting(s) fixed" in out, out
    room = {e["id"]: e for e in json.loads((project / ROOM).read_text(encoding="utf-8"))["entities"]}
    assert room["tool_wolf"]["behaviour_config"]["Health"] == {"max_hp": 50.0, "invulnerable": False}
    for eid, health in (("tool_rat", {"max_hp": 1.0, "hp": 1.0, "invulnerable": False}), ("own_one", {"hp": 1}),
                        ("own_low", {"hp": 1, "max_hp": 50}), ("own_partial", {"max_hp": 50})):
        assert room[eid]["behaviour_config"]["Health"] == health, eid
    prefabs = json.loads((project / "assets/prefabs.json").read_text(encoding="utf-8"))
    player = next(p["entity"] for p in prefabs if p.get("id") == ops.PLAYER_PREFAB)["behaviour_config"]
    assert player["Health"] == {"invulnerable": False}
    assert player["Combat"] == {k: v for k, v in OLD_COMBAT.items() if k != "damage"}
    backups = list((project / ".mesh" / "backups").glob("health-defaults-*"))
    assert len(backups) == 1 and {rel: (backups[0] / rel).read_bytes() for rel in before} == before

    code, out = _doctor(project, monkeypatch)
    assert "before #651" not in out, out


def test_the_fix_writes_nothing_while_studio_has_the_project(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.editor import project_ownership

    before = _files(project)
    with project_ownership.acquire(project, project_ownership.STUDIO):
        code, out = _doctor(project, monkeypatch, "--fix-health-defaults")
    assert code == 1 and "nothing was changed" in out, out
    assert _files(project) == before


# --------------------------------------------------- #910 (S13b): the world's own project, never the current folder's
def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _packs_only_copy(project: Path, dest: Path) -> Path:
    """``project``'s files without its config.json (a packs-only project), with a world listing the room."""
    import shutil

    shutil.copytree(project, dest, ignore=shutil.ignore_patterns(".mesh"))
    (dest / "config.json").unlink()
    (dest / "worlds").mkdir(exist_ok=True)
    (dest / "worlds" / "w.json").write_text(json.dumps({"scenes": {"start": {"path": ROOM}}}), encoding="utf-8")
    return dest


def _health(root: Path, eid: str) -> dict:
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    return next(e for e in room["entities"] if e["id"] == eid)["behaviour_config"]["Health"]


def test_the_fix_changes_the_worlds_own_packs_only_project_not_the_current_folders(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reproduction: run from P (config.json), --world in a packs-only Q. Q's room is fixed; P stays byte-identical
    (it used to be P's room that was rewritten, Q's untouched)."""
    q = _packs_only_copy(project, tmp_path / "q")
    p_before = _tree(project)
    code, out = _doctor(project, monkeypatch, "--fix-health-defaults", "--world", str(q / "worlds" / "w.json"))
    assert code == 0 and "3 setting(s) fixed" in out, out  # (Q's room and Q's prefabs)
    assert _health(q, "tool_wolf") == {"max_hp": 50.0, "invulnerable": False}
    assert len(list((q / ".mesh" / "backups").glob("health-defaults-*"))) == 1
    assert _tree(project) == p_before, "the current folder's project is never written"


def test_a_packs_only_project_inside_another_is_fixed_under_that_ones_lock(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A packs-only Q inside P is P's by ownership (config.json only): the fix takes P's lock (refused while Studio has
    P), and changes Q's room, never P's."""
    from engine.editor import project_ownership

    q = _packs_only_copy(project, project / "sub" / "q")
    world = str(q / "worlds" / "w.json")
    with project_ownership.acquire(project, project_ownership.STUDIO):
        before = _tree(project)
        code, out = _doctor(project, monkeypatch, "--fix-health-defaults", "--world", world)
        assert _tree(project) == before
    assert code == 1 and "nothing was changed" in out, out
    p_room = (project / ROOM).read_bytes()
    code, out = _doctor(project, monkeypatch, "--fix-health-defaults", "--world", world)
    assert code == 0 and "3 setting(s) fixed" in out, out
    assert _health(q, "tool_wolf") == {"max_hp": 50.0, "invulnerable": False}
    assert (project / ROOM).read_bytes() == p_room


def test_the_fix_refuses_a_world_in_no_project_and_writes_nothing(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.repo_root import is_project_root
    from engine.tooling import health_defaults

    loose = _packs_only_copy(project, tmp_path / "loose")
    (loose / "packs").rename(loose / "content")  # (no config.json, no packs/: in no project; the room stays)
    (loose / "worlds" / "w.json").write_text(json.dumps({"scenes": {"start": {"path": "content/" + ROOM[6:]}}}),
                                             encoding="utf-8")
    world = loose / "worlds" / "w.json"
    assert not any(is_project_root(d) for d in world.resolve().parents), "the test needs a world in no project"
    p_before, loose_before = _tree(project), _tree(loose)
    code, out = _doctor(project, monkeypatch, "--fix-health-defaults", "--world", str(world))
    assert code == 1 and "nothing was changed" in out and "isn't inside a Mesh project" in out, out
    with pytest.raises(ValueError, match="isn't inside a Mesh project"):
        health_defaults.fix(world)
    assert health_defaults.find(world) == []
    assert _tree(project) == p_before and _tree(loose) == loose_before


def test_a_room_of_a_project_nested_in_the_world_s_is_never_fixed(project: Path, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Q's world names a room of R, a config.json project inside Q: R has its own owner, so the fix leaves it."""
    import shutil

    q = _packs_only_copy(project, tmp_path / "q")
    shutil.copytree(project, q / "inner", ignore=shutil.ignore_patterns(".mesh"))
    (q / "worlds" / "w.json").write_text(json.dumps({"scenes": {"start": {"path": f"inner/{ROOM}"}}}), encoding="utf-8")
    r_before = _tree(q / "inner")
    code, out = _doctor(project, monkeypatch, "--fix-health-defaults", "--world", str(q / "worlds" / "w.json"))
    assert code == 0 and "inner/" not in out, out
    assert _tree(q / "inner") == r_before


def test_a_world_in_a_content_root_has_the_room_the_game_reads_fixed(project: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """#916 review P2: config.json lists ``content`` as its content root; the world there names the room the game
    reads, ``content/<ROOM>``, not the same path at the project's top (which the game never reads, left alone)."""
    import shutil

    shutil.copytree(project / "packs", project / "content" / "packs")
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    (project / "config.json").write_text(json.dumps({**config, "content_roots": ["content"]}), encoding="utf-8")
    world = project / "content" / "packs" / "core_regions" / "worlds" / "w.json"
    world.parent.mkdir(parents=True, exist_ok=True)
    world.write_text(json.dumps({"scenes": {"start": {"path": ROOM}}}), encoding="utf-8")
    top = (project / ROOM).read_bytes()
    code, out = _doctor(project, monkeypatch, "--fix-health-defaults", "--world", str(world))
    assert code == 0 and f"Fixed content/{ROOM}" in out, out
    assert _health(project / "content", "tool_wolf") == {"max_hp": 50.0, "invulnerable": False}
    assert (project / ROOM).read_bytes() == top


def test_a_room_whose_folder_became_a_project_during_the_fix_is_left_alone(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lock covers the project as it was when taken (``Ownership.owns``): a room whose folder became a project of
    its own meanwhile is that one's, with its own owner, and isn't written."""
    from engine.tooling import health_defaults

    q = _packs_only_copy(project, tmp_path / "q")
    pack = q / "packs" / "core_regions"
    scan = health_defaults._scan

    def and_meanwhile(root: Path, files: list[Path]) -> Iterator[Any]:  # (after the files are found, before each is written)
        for found in scan(root, files):
            (pack / "config.json").write_text("{}", encoding="utf-8")
            yield found

    monkeypatch.setattr(health_defaults, "_scan", and_meanwhile)
    room = (q / ROOM).read_bytes()
    fixed = health_defaults.fix(q / "worlds" / "w.json")
    assert (q / ROOM).read_bytes() == room and not any(f.file == ROOM for f in fixed), fixed
