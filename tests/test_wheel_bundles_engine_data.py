"""A pip-installed Mesh works out of the box: the wheel carries the engine's own bundled files (the allow-list in
pyproject.toml's [tool.setuptools.data-files], installed under <prefix>/share/mesh-engine), and only those; a new
project, the HD-2D RPG starter included, gets everything it uses from them, outside any checkout.

Replaces the original test (2026-01), which expected the engine's packs/ to load from the wheel without a project;
since 643970a (2026-06-30) a game's content resolves only inside its project (docs/packaging.md). The full
installed-engine acceptance (Mesh Studio, play, export) is tooling/hd2d_install_acceptance.py.

H5 (#422): the check itself is tooling/installed_product_check.py, and CI's ``installed (<os>, py3.11)`` jobs run
this file. CI's earlier installed-wheel canary ran ``python -m mesh_cli`` from the checkout, which imports the
checkout's engine instead of the wheel's; so this file also proves the check fails on broken wheels, including one
whose missing file the checkout still has, and on that leaky way of running it.

H7 (#422): no test ran a game exported from an installed Mesh (tests/test_export_bundle.py exports with the checkout's
engine and never plays the result). Here the installed Mesh makes, checks and exports a 2D and an HD-2D project, and
the export, copied elsewhere, is played by a Python holding only Mesh's declared dependencies, with the checkout off
limits; broken exports (a lost module, room, config or picture, content or an engine taken from the checkout) fail.
"""

from __future__ import annotations

import base64
import hashlib
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tooling import installed_product_check as ipc

REPO = Path(__file__).resolve().parent.parent
UNVERIFIED_SPRITES = {"assets/sprites/animated_player.png", "assets/sprites/shelltide.png",
                      "assets/sprites/sproutling.png"}  # provenance unverified: never bundled


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, Path, Path]]:
    """(wheel, venv, scratch): this checkout's wheel, installed with its declared dependencies into a fresh venv."""
    scratch = tmp_path_factory.mktemp("installed")
    wheel = ipc.build_wheel(scratch / "wheelhouse")
    venv = scratch / "venv"
    ipc.make_venv(venv)
    ipc.install(venv, wheel)
    _INSTALLED["wheel"] = wheel
    yield wheel, venv, scratch
    _INSTALLED.clear()


_INSTALLED: dict[str, Path] = {}  # the wheel the module's venv holds now


def _holding(venv: Path, wheel: Path) -> None:
    """Make ``venv`` hold ``wheel`` (a forced reinstall replaces every Mesh file; dependencies stay)."""
    if _INSTALLED.get("wheel") != wheel:
        ipc.install(venv, wheel, deps=False)
        _INSTALLED["wheel"] = wheel


def _defective(wheel: Path, dest: Path, *, drop: str = "", replace: tuple[str, bytes] | None = None) -> Path:
    """A copy of ``wheel`` without member ``drop`` or with ``replace``'s member rewritten, its RECORD kept valid."""
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / wheel.name
    with zipfile.ZipFile(wheel) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        names = src.namelist()
        assert drop in names or not drop, f"{drop} is not in the wheel"
        assert replace is None or replace[0] in names, "the member to replace is in the wheel"
        record = next(n for n in names if n.endswith(".dist-info/RECORD"))
        lines = []
        for line in src.read(record).decode("utf-8").splitlines():
            name = line.split(",", 1)[0]
            if name == drop:
                continue
            if replace and name == replace[0]:
                digest = base64.urlsafe_b64encode(hashlib.sha256(replace[1]).digest()).rstrip(b"=").decode()
                line = f"{name},sha256={digest},{len(replace[1])}"
            lines.append(line)
        for name in names:
            if name == drop:
                continue
            data = replace[1] if replace and name == replace[0] else src.read(name)
            dst.writestr(name, "\n".join(lines) + "\n" if name == record else data)
    return out


def test_the_wheel_bundles_exactly_the_allow_list(built: tuple[Path, Path, Path]) -> None:
    wheel = built[0]
    allowed = ipc.allow_list()
    assert allowed and not (set(allowed) & UNVERIFIED_SPRITES)
    assert all((REPO / f).is_file() for f in allowed), "every allow-listed file exists"
    with zipfile.ZipFile(wheel) as zf:
        names = [n.replace("\\", "/") for n in zf.namelist()]
    bundled = sorted(n.split("/data/share/mesh-engine/", 1)[1] for n in names if "/data/share/mesh-engine/" in n)
    assert bundled == allowed, "the wheel bundles exactly the allow-list"
    assert not any(n.startswith(("packs/", "tooling/", "tests/")) for n in names)
    assert {"mesh_net/server.py", "mesh_net/demo.py", "mesh_net/sample_room.json", "mesh_net/scene_room.py",
            "mesh_net/scene_client.py", "mesh_net/coop/scene.json", "mesh_net/coop/map.json",
            "mesh_net/coop/prefabs.json", "mesh_net/world.py", "mesh_net/world_client.py",
            "mesh_net/expedition/world.json", "mesh_net/expedition/hub.json", "mesh_net/expedition/ruins_1.json",
            "mesh_net/expedition/ruins_2.json", "mesh_net/expedition/ruins_2_map.json", "mesh_net/characters.py",
            "mesh_net/persistence.py", "mesh_net/expedition/items.json", "mesh_net/expedition/progression.json",
            "mesh_net/behaviours.json"} <= set(names)
    schemas = sorted(p.relative_to(REPO).as_posix() for p in (REPO / "engine" / "schemas").glob("*.json"))
    assert schemas and set(schemas) <= set(names), "the engine's own schemas travel with the package"


def test_the_installed_product_works_with_nothing_from_the_checkout(built: tuple[Path, Path, Path]) -> None:
    wheel, venv, scratch = built
    _holding(venv, wheel)
    report, found = ipc.check(venv, scratch / "good")
    assert found == []
    probe = report["probe"]
    assert Path(probe["engine"]).resolve().is_relative_to(venv.resolve()), "the installed engine, not a checkout"
    assert probe["modules_outside_prefix"] == [] and probe["checkout_on_path"] == [] and not probe["tooling_importable"]
    assert {"assets/sprites/starter_hero.png", "assets/tilesets/starter.png", "assets/sprites/door.png"} <= set(probe["blank_files"])
    assert probe["blank_input_bindings"], "the engine's default input bindings"
    assert Path(probe["species_from"]).resolve().is_relative_to((venv / "share" / "mesh-engine").resolve())
    assert probe["species_loads"]
    village = set(probe["hd2d_rpg_files"])
    assert {"assets/sprites/hd2d_hero.png", "assets/sounds/ui_open.wav", "assets/hd2d_starter/textures/grass.png"} <= village
    assert len(probe["hd2d_rpg_models"]) == 14 and not village & UNVERIFIED_SPRITES
    assert {"config.json", "main.py", "assets"} <= set(report["cli"]["new_files"])


_COOP = """
import asyncio, json, sys
from pathlib import Path
import mesh_net
from mesh_net.client import connect
from mesh_net.scene_room import COOP_SCENE, SceneRoom, check_state, coop_files, disposable_project, parse_input
from mesh_net.server import Server

async def main():
    with disposable_project(coop_files(), scaffold=False) as root:
        room = SceneRoom(root / COOP_SCENE, root)
    server = Server(room)
    port = await server.start()
    checks = {"check": lambda m: check_state(m, room.identity), "check_input": parse_input}
    try:
        async with connect(port, **checks) as a, connect(port, **checks) as b:
            for _ in range(60):
                await a.input(1, 0)
                state = await b.receive()
            print("MESH-COOP " + json.dumps({"players": state["players"], "scenery": len(room.scenery),
                  "package": mesh_net.__file__, "graphics": [m for m in ("arcade", "pyglet") if m in sys.modules]}))
    finally:
        await server.close()

asyncio.run(main())
"""


def test_the_installed_co_op_scene_server_runs_isolated(built: tuple[Path, Path, Path]) -> None:
    """N6: the installed wheel hosts its packaged co-op room (pictures from share/mesh-engine, never the checkout),
    without graphics, and two socket clients play it: one walks until the room's locked gate stops it."""
    import json
    import subprocess

    wheel, venv, scratch = built
    _holding(venv, wheel)
    work = scratch / "coop"
    work.mkdir()
    proc = subprocess.run([str(ipc.venv_python(venv)), "-I", "-c", _COOP], cwd=work, env=ipc.clean_env(scratch),
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    line = next((x for x in proc.stdout.splitlines() if x.startswith("MESH-COOP ")), None)
    assert line, (proc.stderr or proc.stdout)[-1500:]
    facts = json.loads(line[len("MESH-COOP "):])
    assert Path(facts["package"]).resolve().is_relative_to(venv.resolve()) and facts["graphics"] == []
    assert facts["scenery"] == 88 and [row[1:3] for row in facts["players"]] == [[390.5, 256.0], [128.0, 256.0]]


_WORLD = """
import asyncio, json, sys
import mesh_net
from mesh_net import protocol as wire
from mesh_net.scene_room import disposable_project
from mesh_net.server import WorldServer
from mesh_net.world import World, check_frame, check_welcome, expedition_files

async def peer(port, world):
    r, w = await asyncio.open_connection("127.0.0.1", port, limit=wire.MAX_BYTES)
    w.write(wire.encode({"v": wire.VERSION, "type": "join", "resume": None}))
    hello = await wire.read(r)
    check_welcome(hello, world.identity)
    return {"r": r, "w": w, "pid": hello["player"], "seq": 0, "key": None, "party": None}

async def pump(p, ids):
    msg = await wire.read(p["r"])
    check_frame(msg, ids)
    if msg["type"] == "enter":
        p.update(room=msg["room"], key=msg["key"], entity=msg["entity"])
    elif msg["type"] == "party":
        p["party"] = msg

async def main():
    with disposable_project(expedition_files(), scaffold=False) as root:
        world = World(root)
    ids = {k: d.proto.identity for k, d in world.defs.items()}
    server = WorldServer(world)
    port = await server.start()
    try:
        a, b = await peer(port, world), await peer(port, world)
        for p in (a, b):
            while p["party"] is None:
                await pump(p, ids)
        a["w"].write(wire.encode({"v": wire.VERSION, "type": "party", "op": "invite", "player": b["pid"]}))
        while not b["party"]["invites"]:
            await pump(b, ids)
        b["w"].write(wire.encode({"v": wire.VERSION, "type": "party", "op": "accept", "party": b["party"]["invites"][0][0]}))
        while len(a["party"]["members"]) < 2:
            await pump(a, ids)
        for _ in range(400):
            if a["key"] == b["key"] == "ancient_ruins_layer_1":
                break
            for p in (a, b):
                if p["key"] != "ancient_ruins_layer_1":
                    p["seq"] += 1
                    p["w"].write(wire.encode({"v": wire.VERSION, "type": "input", "tick": 0, "room": p["room"], "entity": p["entity"],
                                              "seq": p["seq"], "dx": 1, "dy": 0}))
                await pump(p, ids)
        print("MESH-WORLD " + json.dumps({"rooms": [a["room"], b["room"]], "instances": sorted(world.instances),
              "package": mesh_net.__file__, "graphics": [m for m in ("arcade", "pyglet") if m in sys.modules]}))
    finally:
        await server.close()

asyncio.run(main())
"""


def test_the_installed_world_server_runs_isolated(built: tuple[Path, Path, Path]) -> None:
    """N7: the installed wheel hosts its packaged hub and expedition rooms without graphics; two socket clients form
    a party and walk into their own instance of the first expedition room."""
    import json
    import subprocess

    wheel, venv, scratch = built
    _holding(venv, wheel)
    work = scratch / "world"
    work.mkdir()
    proc = subprocess.run([str(ipc.venv_python(venv)), "-I", "-c", _WORLD], cwd=work, env=ipc.clean_env(scratch),
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    line = next((x for x in proc.stdout.splitlines() if x.startswith("MESH-WORLD ")), None)
    assert line, (proc.stderr or proc.stdout)[-1500:]
    facts = json.loads(line[len("MESH-WORLD "):])
    assert Path(facts["package"]).resolve().is_relative_to(venv.resolve()) and facts["graphics"] == []
    assert facts["rooms"][0] == facts["rooms"][1] == "ancient_ruins_layer_1:2"
    assert facts["instances"] == ["ancient_ruins_layer_1:2", "start:1"]


_CHARACTERS = """
import asyncio, json, subprocess, sys
from pathlib import Path
import mesh_net
from mesh_net import protocol as wire
from mesh_net.characters import CharacterStore
from mesh_net.persistence import expedition_rules
from mesh_net.scene_room import disposable_project
from mesh_net.server import WorldServer
from mesh_net.world import World, check_frame, check_welcome, expedition_files

store_path, key_file = Path("characters.db").resolve(), Path("ada.json").resolve()
run = [sys.executable, "-I", "-m", "mesh_net.characters"]
made = [subprocess.run([*run, "new-store", str(store_path)], capture_output=True, text=True).returncode,
        subprocess.run([*run, "create", str(store_path), "Ada", "--key-file", str(key_file)],
                       capture_output=True, text=True).returncode]
credential = {k: v for k, v in json.loads(key_file.read_text(encoding="utf-8")).items() if k in ("id", "key")}

async def main():
    store = CharacterStore(store_path)
    with disposable_project(expedition_files(), scaffold=False) as root:
        world = World(root, store=store, rules=expedition_rules())
    ids = {k: d.proto.identity for k, d in world.defs.items()}
    server = WorldServer(world)
    port = await server.start()
    try:
        r, w = await asyncio.open_connection("127.0.0.1", port, limit=wire.MAX_BYTES)
        w.write(wire.encode({"v": wire.VERSION, "type": "join", "resume": None, "character": credential}))
        check_welcome(await wire.read(r), world.identity)
        sheet = None
        while sheet is None:
            msg = await wire.read(r)
            check_frame(msg, ids)
            sheet = msg if msg["type"] == "character" else None
        w.close()
        print("MESH-CHARACTERS " + json.dumps({"made": made, "name": sheet["name"], "id": sheet["id"] == credential["id"],
              "items": sorted(world.progress.store.stack_limits), "package": mesh_net.__file__,
              "graphics": [m for m in ("arcade", "pyglet") if m in sys.modules]}))
    finally:
        await server.close()
        store.close()

asyncio.run(main())
"""


def test_the_installed_world_keeps_characters(built: tuple[Path, Path, Path]) -> None:
    """N8: from the installed wheel alone, the admin command makes a store and a character, and the world server
    takes that character back over a socket, with the item database and rules shipped in the package."""
    import json
    import subprocess

    wheel, venv, scratch = built
    _holding(venv, wheel)
    work = scratch / "characters"
    work.mkdir()
    proc = subprocess.run([str(ipc.venv_python(venv)), "-I", "-c", _CHARACTERS], cwd=work, env=ipc.clean_env(scratch),
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    line = next((x for x in proc.stdout.splitlines() if x.startswith("MESH-CHARACTERS ")), None)
    assert line, (proc.stderr or proc.stdout)[-1500:]
    facts = json.loads(line[len("MESH-CHARACTERS "):])
    assert Path(facts["package"]).resolve().is_relative_to(venv.resolve()) and facts["graphics"] == []
    assert facts["made"] == [0, 0] and facts["name"] == "Ada" and facts["id"]
    assert facts["items"] == ["guardian_sigil", "relic_shard"]


_ASSET = "assets/sprites/starter_hero.png"


@pytest.mark.parametrize(
    ("defect", "expected"),
    [
        ("missing module", "No module named 'engine.project_scaffold'"),
        ("broken module", "deliberately broken"),
        ("missing asset the checkout still has", f"bundled file not installed: {_ASSET}"),
    ],
)
def test_a_broken_wheel_fails_the_check(built: tuple[Path, Path, Path], defect: str, expected: str) -> None:
    wheel, venv, scratch = built
    data_dir = next(n for n in zipfile.ZipFile(wheel).namelist() if n.endswith(f"/data/share/mesh-engine/{_ASSET}"))
    assert (REPO / _ASSET).is_file() and (REPO / "engine" / "project_scaffold.py").is_file(), "the checkout is intact"
    dest = scratch / "defects" / defect.replace(" ", "_")
    if defect == "missing module":
        broken = _defective(wheel, dest, drop="engine/project_scaffold.py")
    elif defect == "broken module":
        broken = _defective(wheel, dest, replace=("engine/hd2d/catalog.py", b"raise ImportError('deliberately broken (H5)')\n"))
    else:
        broken = _defective(wheel, dest, drop=data_dir)
    _holding(venv, broken)
    _report, found = ipc.check(venv, scratch / defect.replace(" ", "_"))
    assert any(expected in line for line in found), found


def test_the_check_sees_the_old_canary_s_leak(built: tuple[Path, Path, Path]) -> None:
    """The old canary's way of running the product (from the checkout, not isolated): a wheel without a module still
    "works", because the checkout supplies it. The check names every module that came from outside the installation."""
    wheel, venv, scratch = built
    broken = _defective(wheel, scratch / "defects" / "leak", drop="engine/project_scaffold.py")
    _holding(venv, broken)
    leaky = ipc.run_probe(venv, scratch / "leak" / "work", leaky=True)
    isolated = ipc.run_probe(venv, scratch / "leak_isolated" / "work")
    assert "error" not in leaky, "run from the checkout, the broken wheel seems to work"
    found = ipc.problems(leaky, None)
    assert "engine.project_scaffold was imported from outside the installed environment" in found
    assert any(line.startswith("a checkout path is importable") for line in found)
    assert "No module named 'engine.project_scaffold'" in isolated["error"], "isolated, the same wheel fails"


# --------------------------------------------------------------------------- #
# H7 (#422): a game exported with the installed Mesh runs as its player runs it, without Mesh or the checkout.
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def exported(built: tuple[Path, Path, Path]) -> dict[str, dict[str, Any]]:
    """Each template of ``ipc.EXPORTS`` made (``mesh new``), checked (``mesh doctor``) and exported (``mesh export
    build``) by the installed Mesh of this checkout's wheel, run isolated from a scratch folder."""
    wheel, venv, scratch = built
    _holding(venv, wheel)
    return {template: ipc.export_game(venv, scratch / "export" / template, template) for template in ipc.EXPORTS}


@pytest.fixture(scope="module")
def player(built: tuple[Path, Path, Path]) -> Path:
    """A player's environment: what the wheel declares it needs (Requires-Dist), not Mesh."""
    wheel, _venv, scratch = built
    ipc.make_player_env(scratch / "player_env", wheel)
    return scratch / "player_env"


def _copy(exported: dict[str, dict[str, Any]], template: str, dest: Path) -> Path:
    import shutil

    assert not dest.exists()
    shutil.copytree(exported[template]["bundle"], dest)
    return dest


@pytest.fixture(scope="module")
def player_home(built: tuple[Path, Path, Path]) -> Path:
    """One player's home for both exported games (H9: their saves sit side by side; neither may see the other's)."""
    return built[2] / "player home"


@pytest.mark.parametrize("template", sorted(ipc.EXPORTS))
def test_an_exported_game_runs_without_mesh_or_the_checkout(built: tuple[Path, Path, Path],
                                                            exported: dict[str, dict[str, Any]], player: Path,
                                                            player_home: Path, template: str) -> None:
    """Installed read-only (as in Program Files or /opt: truly, not only audited), the game plays, saves in its
    player's data folder, loads; started again from a moved installation, it continues from that save, and still
    loads a save an earlier export (before H9) kept in its installation - which no run changes."""
    import json
    import shutil

    scratch = built[2]
    export = exported[template]
    assert ipc.export_problems(export) == []
    for step in ("new", "doctor", "export"):  # the installed Mesh used the installation and the project, nothing else
        audit = export["steps"][step]["audit"]
        assert set(audit["read"]) <= {"environment", "python", "project", "system"} and audit["modules"].keys() == {"environment"}
    game = _copy(exported, template, scratch / "played" / template / "game")
    shipped = ipc.tree_digest(game)
    with ipc.read_only(game):
        run = ipc.play(player, game, scratch / "played" / template / "evidence", home=player_home)
    start, hd2d = ipc.EXPORTS[template]
    assert ipc.game_problems(game, run, start=start, hd2d=hd2d) == []
    assert ipc.bundle_problems(game) == [] and ipc.tree_digest(game) == shipped, "the game leaves its folder as exported"
    facts, audit = run["game"], run["audit"]
    assert Path(facts["engine"]).resolve().is_relative_to(game.resolve()) and not facts["mesh_installed"]
    assert audit["modules"].keys() == {"game"} and audit["denied"] == [] and audit["elsewhere"] == []
    assert audit["read"]["game"] > 0 and set(audit["read"]) <= {"game", "environment", "python", "user", "system",
                                                                  "player data"}
    walk = facts["walk"]
    assert walk[2] - walk[0] > 32 and walk[3] == walk[1], "walked right, a fixed distance at fixed steps"
    assert facts["hd2d"] is hd2d and facts["sprites"] > 1 and facts["colours"] >= 16
    toast = facts["toast"]  # (H8: the controls hint, one line in the game's 1280 x 720 window, inside its box)
    assert toast["text"].startswith("Q: Quest Log") and toast["lines"] == 1 and toast["box"][0] > 360

    # H9: the save is in the player's data folder, under this game's own id, and holds where the player stood.
    game_id = json.loads((game / "config.json").read_text(encoding="utf-8"))["game_id"]
    saves = (ipc.player_data(player_home) / "MeshMind Studios" / game_id / "saves").resolve()
    save = Path(facts["save_file"])
    assert Path(facts["save_dir"]) == saves and save.parent == saves and save.name == "h7_check.json"
    assert facts["slots_at_start"] == [], "a first player of this game sees no slots, whatever other games saved"
    assert facts["legacy_dir"] == str(game / "saves") and not (game / "saves").exists()
    saved = json.loads(save.read_text(encoding="utf-8"))
    assert saved["meta"]["scene_path"].endswith("start.json") and facts["after_load"] == walk[2:]
    # H9.1: the music turned down in the pause menu is kept beside the saves, for this game alone (the other game's
    # first player starts at the default whatever this one chose).
    settings = saves.parent / "user_settings.json"
    assert Path(facts["settings_path"]) == settings and facts["music_at_start"] == 1.0
    assert facts["music_after"] < 1.0 and json.loads(settings.read_text(encoding="utf-8"))["music_volume"] == facts["music_after"]
    # H9.2: the menu says so in words (it showed "UI_SETTINGS_SAVED"), and says when a change couldn't be kept; the
    # words come with the export, from the installed Mesh's own copy (the player's Python holds no Mesh).
    assert facts["settings_toasts"] == ["Settings saved"] and facts["unsaved_toasts"] == ["Settings not saved"]
    shipped_text = "share/mesh-engine/locales/en.json"
    assert shipped[shipped_text] == hashlib.sha256((REPO / "locales" / "en.json").read_bytes()).hexdigest()

    # Started again after the player moved the game (spaces and accents in the new path), holding a save an export
    # made before H9 kept in its installation: both load, the newer one first; neither folder changes.
    moved = scratch / "played" / template / "moved here" / "Spiel ü"
    moved.parent.mkdir(parents=True)
    shutil.move(str(game), str(moved))
    (moved / "saves").mkdir()
    shutil.copyfile(save, moved / "saves" / "legacy_h9.json")
    (moved / "user_settings.json").write_text(json.dumps({"version": 1, "music_volume": 0.3}), encoding="utf-8")
    before, kept = ipc.tree_digest(moved), save.read_bytes()
    with ipc.read_only(moved):
        again = ipc.play(player, moved, scratch / "played" / template / "evidence_again", mode="resume",
                         home=player_home)
    resumed = again["game"]
    assert again["code"] == 0 and resumed is not None, again["stderr"][-2000:]
    assert ipc.tree_digest(moved) == before and save.read_bytes() == kept, "nothing written, nothing overwritten"
    assert [line for line in ipc._audit_problems("the restarted game", again["audit"], "game")] == []
    assert Path(resumed["save_dir"]) == saves and resumed["slots_at_start"] == ["h7_check", "legacy_h9"]
    assert resumed["loaded_h7_check"] and resumed["at_h7_check"] == walk[2:], "continues where the player saved"
    assert resumed["loaded_legacy_h9"] and resumed["at_legacy_h9"] == walk[2:], "the older export's save loads"
    assert Path(resumed["settings_path"]) == settings, "the same settings file after the move"
    assert resumed["music_at_start"] == facts["music_after"], "kept: not the older export's (0.3) in the installation"
    print(f"{template}: rendered by {facts['renderer']}; walked {walk}; saved at {save}; "
          f"corners {facts['corners'][0]}; hint {toast['box']} box, pixels {toast['changed']}; "
          f"restarted from {moved.name!r}: slots {resumed['slots_at_start']}, at {resumed['at_h7_check']}; "
          f"music {facts['music_at_start']} -> {facts['music_after']} in {settings} ({facts['settings_toasts']}, "
          f"then {facts['unsaved_toasts']}), "
          f"restarted at {resumed['music_at_start']}")  # (-rA)


_REMOVED = "engine/scene_loader.py"  # (the game imports it as it starts)


@pytest.mark.parametrize(
    ("defect", "expected"),
    [
        ("missing runtime module", f"No module named '{_REMOVED[:-3].replace('/', '.')}'"),
        ("missing start room", "Scene file not found: packs/core_regions/scenes/start.json"),
        ("missing config", "Scene file not found: scenes/cellar.json"),  # (the engine's default start room)
        ("missing picture", "Failed to load sprite sheet 'assets/sprites/starter_hero.png': file not found"),
        ("content resolved in the checkout", "tried to use the checkout"),
        ("engine imported from the checkout", "tried to use the checkout"),
    ],
)
def test_a_broken_export_fails_clearly(built: tuple[Path, Path, Path], exported: dict[str, dict[str, Any]],
                                       player: Path, defect: str, expected: str) -> None:
    import json
    import shutil

    scratch = built[2]
    folder = scratch / "broken" / defect.replace(" ", "_")
    game = _copy(exported, "adventure", folder / "game")
    lost = ("config.json", "assets/sprites/starter_hero.png", _REMOVED)
    assert all((REPO / rel).is_file() for rel in lost), "the checkout has what the export loses: only the guard hides it"
    if defect == "missing runtime module":
        (game / _REMOVED).unlink()
    elif defect == "missing start room":
        (game / "packs/core_regions/scenes/start.json").unlink()
    elif defect == "missing config":
        (game / "config.json").unlink()
    elif defect == "missing picture":
        (game / "assets/sprites/starter_hero.png").unlink()
    elif defect == "content resolved in the checkout":  # a developer's own path left in the game's config
        config = json.loads((game / "config.json").read_text(encoding="utf-8"))
        (game / "config.json").write_text(json.dumps({**config, "content_roots": [str(REPO)]}), encoding="utf-8")
    else:  # an export without its engine, played where the checkout is importable (a developer's own machine)
        shutil.rmtree(game / "engine")
    run = ipc.play(player, game, folder / "evidence", leaky=defect == "engine imported from the checkout")
    start, hd2d = ipc.EXPORTS["adventure"]
    found = ipc.game_problems(game, run, start=start, hd2d=hd2d)
    assert any(expected in line for line in found), found
    if defect == "missing config":
        # (#910: the export's folder is its project, packs/ and all: the file it names is the game's own)
        assert f"No config file at '{(game / 'config.json').resolve()}'" in run["stdout"], "the game says why"
    if defect != "missing picture":
        assert run["code"] != 0, "the game stops: it doesn't carry on half-loaded"
