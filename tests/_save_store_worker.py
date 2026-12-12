"""D2 worker: ONE step of a player's session as its own process (``python -m tests._save_store_worker``).

    python -m tests._save_store_worker save SAVES SLOT GOLD           save the game (gold = GOLD) to SLOT
    python -m tests._save_store_worker crash SAVES SLOT GOLD WHERE    the same save, the process killed mid-write:
                                                                       WHERE = "write" (half the new file on disk) or
                                                                       "replace" (all of it, not yet put in place)
    python -m tests._save_store_worker continue SAVES                 a fresh game's title menu: what it offers, then
                                                                       Continue

A headless window with the real game state, SaveManager (saves in SAVES) and title menu. Prints ONE JSON line.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

ROOM = "scenes/room.json"


def menu_project(tmp_path: Path, monkeypatch: Any) -> None:
    """The title menu's "Use current repo" is ``tmp_path``, a project of its own, whose saves are ``tmp_path/saves``
    (S6b). Without its config.json the menu's project switch loaded the config, and so the saves folder, of the folder
    pytest runs in: the checkout, where a test's save then offered Continue to the next run. Its recent projects are
    its own too: the menu lists the session's earlier ones first."""
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.delenv("MESH_SAVE_DIR", raising=False)  # (the chosen project's own saves folder, not an override)
    monkeypatch.setenv("MESH_PROJECTS_PATH", str(tmp_path / "recent_projects.json"))


class Window:
    """What SaveManager and the title menu use of a game window; the room is ROOM, built from its file."""

    def __init__(self, saves: Path) -> None:
        from engine.game_state_controller import GameStateController
        from engine.save_manager import SaveManager

        self.width, self.height, self.paused = 800, 600, False
        self.scene_changes: list[str] = []
        self.game_state_controller = GameStateController(self)
        self.scene_controller = MagicMock(current_scene_path=ROOM)
        self.scene_controller.build_scene_snapshot.return_value = {"entities": [], "settings": {}}
        self.scene_loader = MagicMock()
        self.scene_loader.saved_room.side_effect = lambda room, **_kw: {"entities": []} if room == ROOM else None
        self.player_hud = MagicMock()
        self.save_manager = SaveManager(self, save_dir=saves)  # type: ignore[arg-type]

    def request_scene_change(self, path: str) -> None:
        self.scene_changes.append(str(path))


def run_step(*args: str) -> tuple[int, dict[str, Any]]:
    """Run one step in a new process: (exit code, its JSON line or {})."""
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run([sys.executable, "-m", "tests._save_store_worker", *args], cwd=repo, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("S6_RESULT ")]
    return proc.returncode, (json.loads(lines[0][len("S6_RESULT "):]) if lines else {"stderr": proc.stderr[-2000:]})


def _save(saves: Path, slot: str, gold: int) -> Window:
    window = Window(saves)
    window.game_state_controller.state.counters["gold"] = gold
    window.game_state_controller.state.flags["saved_with_gold"] = True
    return window


def _kill_mid_write(where: str) -> None:
    import engine.json_io as json_io

    def half_written(fd: int) -> None:  # (durable write: fsync follows the temp file's write)
        os.ftruncate(fd, os.fstat(fd).st_size // 2)
        os._exit(17)

    def not_yet_replaced(_src: Any, _dst: Any) -> None:
        os._exit(17)

    if where == "write":
        json_io.os.fsync = half_written  # type: ignore[assignment]
    else:
        json_io.os.replace = not_yet_replaced  # type: ignore[assignment]


def _continue(saves: Path) -> dict[str, Any]:
    import engine.optional_arcade as optional_arcade
    from engine import arcade_fallback

    optional_arcade.arcade = arcade_fallback  # type: ignore[assignment]  # (headless: the menu's text objects)
    from engine.ui import MainMenuOverlay

    window = Window(saves)
    menu = MainMenuOverlay(window)  # type: ignore[arg-type]
    menu.open()
    menu.state = "main"  # (a launched game's title menu: no project browser)
    items = [action for _label, action in menu._items()]
    out: dict[str, Any] = {"items": items}
    if "continue" in items:
        menu._selection_index = items.index("continue")
        menu._activate_current()
    state = window.game_state_controller.state
    out.update(scene_changes=window.scene_changes, menu_open=bool(menu.visible), gold=state.counters.get("gold"),
               flag=state.flags.get("saved_with_gold"))
    return out


def main(argv: list[str]) -> int:
    step, saves = argv[0], Path(argv[1])
    os.environ["MESH_SAVEGAME_PATH"] = str(saves / "save_1.json")  # (an older save_1.json is looked for there)
    out: dict[str, Any] = {}
    if step in ("save", "crash"):
        window = _save(saves, argv[2], int(argv[3]))
        if step == "crash":
            _kill_mid_write(argv[4])
        out["saved"] = window.save_manager.save_game(argv[2])
    elif step == "continue":
        out = _continue(saves)
    else:
        raise SystemExit(f"unknown step {step}")
    print("S6_RESULT " + json.dumps(out, sort_keys=True))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
