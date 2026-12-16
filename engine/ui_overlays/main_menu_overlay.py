"""Main-menu / title-screen overlay and project browser."""

from __future__ import annotations

import importlib.util
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade
from engine.logging_tools import get_logger
from engine.swallowed_exceptions import _log_swallow
from engine.window_pause import set_paused

from ._settings_data import choice_text, cycle_choice, settings_rows, toast_settings_not_saved, toast_settings_saved
from .common import (
    UIElement,
    _draw_rectangle_filled,
    _draw_tb_rectangle_outline,
    truncate_text_to_width,
)

if TYPE_CHECKING:  # pragma: no cover
    from ..game import GameWindow

logger = get_logger(__name__)


@dataclass(frozen=True)
class ProjectBrowserRect:
    left: float
    right: float
    bottom: float
    top: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2.0

    @property
    def center_y(self) -> float:
        return (self.bottom + self.top) / 2.0


@dataclass(frozen=True)
class ProjectBrowserLayout:
    panel: ProjectBrowserRect
    title_x: float
    title_y: float
    subtitle_x: float
    subtitle_y: float
    cards: list[ProjectBrowserRect]
    selected_card: ProjectBrowserRect | None
    footer_x: float
    footer_y: float
    first: int = 0  # the row the first card shows (more rows than fit: the ones around the selection)


def compute_menu_panel_layout(
    width: float,
    height: float,
    item_count: int,
    selected_index: int,
) -> ProjectBrowserLayout:
    panel_width = min(720.0, max(420.0, float(width) - 96.0))
    panel_height = min(520.0, max(360.0, float(height) - 112.0))
    row_height = 52.0
    gap = 10.0
    first_row = 120.0  # below the title and subtitle
    rows = max(0, int(item_count))
    need = first_row + rows * (row_height + gap) - gap + 48.0  # the title, the cards, the footer's room below
    if rows and need > panel_height:  # more rows than this window shows (Settings at 640 x 480: Milestone 21B.1)
        panel_height = max(panel_height, min(need, float(height) - 16.0))  # use more of the window first,
        first_row, gap = 100.0, 6.0  # then close up: the cards just under the subtitle, the rows nearer
        pitch = (panel_height - first_row - 44.0 + gap) / rows
        row_height = max(48.0, min(row_height, pitch - gap))  # (48 px: a card's name and its value still fit)
        rows = min(rows, max(1, int((panel_height - first_row - 44.0 + gap) / (row_height + gap) + 1e-6)))  # those that fit
    first = min(max(0, selected_index - rows + 1), max(0, int(item_count) - rows))
    left = (float(width) - panel_width) / 2.0
    bottom = (float(height) - panel_height) / 2.0
    panel = ProjectBrowserRect(left=left, right=left + panel_width, bottom=bottom, top=bottom + panel_height)

    card_left = panel.left + 34.0
    card_width = panel.width - 68.0
    cards: list[ProjectBrowserRect] = []
    for index in range(rows):
        row_top = panel.top - first_row - index * (row_height + gap)
        cards.append(
            ProjectBrowserRect(
                left=card_left,
                right=card_left + card_width,
                bottom=row_top - row_height,
                top=row_top,
            )
        )

    selected_card = cards[selected_index - first] if 0 <= selected_index - first < len(cards) else None
    return ProjectBrowserLayout(
        panel=panel,
        title_x=panel.center_x,
        title_y=panel.top - 34.0,
        subtitle_x=panel.center_x,
        subtitle_y=panel.top - 76.0,
        cards=cards,
        selected_card=selected_card,
        footer_x=panel.center_x,
        footer_y=panel.bottom + 28.0,
        first=first,
    )


def compute_project_browser_menu_layout(
    width: float,
    height: float,
    item_count: int,
    selected_index: int,
) -> ProjectBrowserLayout:
    return compute_menu_panel_layout(width, height, item_count, selected_index)


def _is_web_runtime() -> bool:
    return sys.platform == "emscripten" or os.environ.get("PYGBAG") == "1"


def _tool_available(module: str) -> bool:
    """Whether a developer tool (a ``tooling`` module of the engine checkout) can be imported here."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def get_menu_legend(input_source: str) -> str:
    source = str(input_source or "").strip().lower()
    if source == "gamepad":
        return "A Select  B Back  D-pad Navigate"
    return "Enter Select  Esc Back  Up/Down Navigate"


class MainMenuOverlay(UIElement):
    def __init__(self, window: "GameWindow") -> None:
        super().__init__(window)
        self.visible = False
        self._selection_index = 0
        self.state = "main"  # project_browser, main, settings
        self._settings_index = 0
        self._project_index = 0
        self._create_name: str = ""
        self._create_path: str = ""
        self._create_error: str = ""
        self._create_template_id: str = "blank"
        self._template_index: int = 0
        self._open_path: str = ""
        self._open_error: str = ""
        self._project_error: str = ""  # (a project in the browser refused: not a Mesh project any more, #910)
        self._start_error: str = ""  # (a new game refused: on the title screen, MAIN-001)
        self._continue_slot: str | None = None  # (what Continue loads: looked for once per open, D2)
        self._continue_found = False
        self._title = optional_arcade.arcade.Text(
            text="MAIN MENU",
            x=0,
            y=0,
            color=optional_arcade.arcade.color.WHITE,
            font_size=20,
            anchor_y="top",
            anchor_x="center",
        )
        self._text_lines: list[Any] = []  # Cache for arcade.Text objects
        self._cache_valid: bool = False

    @property
    def blocks_input(self) -> bool:
        return bool(self.visible)

    def open(self) -> None:
        self.visible = True
        self._selection_index = 0
        self._project_index = 0
        self.state = "main" if _is_web_runtime() or not self._should_show_project_browser() else "project_browser"
        self._settings_index = 0
        self._start_error = ""
        self._continue_found = False
        self._cache_valid = False
        set_paused(self.window, True, "main menu open")

    def _editor_is_active(self) -> bool:
        """The legacy editor is open (#917 T1c-2, D-8): a project switch is refused, whatever the launch says."""
        editor = getattr(self.window, "editor_controller", None)
        return bool(editor is not None and getattr(editor, "active", False))

    def _editor_allows_project_switch(self) -> bool:
        editor = getattr(self.window, "editor_controller", None)
        return bool(editor is not None and getattr(editor, "active", False))

    def _should_show_project_browser(self) -> bool:
        if _is_web_runtime():
            return False
        if self._editor_allows_project_switch():
            return True
        from ..repo_root import get_launched_project_root  # noqa: PLC0415

        if get_launched_project_root() is not None:
            return False
        return True

    def close(self) -> None:
        self.visible = False
        self.state = "main"
        set_paused(self.window, False, "main menu close")

    def _project_items(self) -> list[dict[str, str]]:
        from ..repo_root import get_repo_root, is_project_root  # noqa: PLC0415

        items: list[dict[str, str]] = []
        editor = getattr(self.window, "editor", None)
        if editor is not None and hasattr(editor, "workspace"):
            roots = editor.workspace.get_recent_projects()
        else:
            from ..projects import get_recent_projects  # noqa: PLC0415

            roots = get_recent_projects()
        for root in roots:
            label = Path(root).name or root
            if not is_project_root(Path(root)):  # (kept in the list; choosing it says why it won't open, #910)
                label += " (not a project any more)"
            items.append({"root": root, "label": label, "kind": "recent"})

        current_root = str(get_repo_root())
        items.append({"root": current_root, "label": "Use current repo", "kind": "current"})

        if not _is_web_runtime():
            items.append({"root": "", "label": "Create New Project...", "kind": "create"})
            items.append({"root": "", "label": "Open Existing Project...", "kind": "open"})
        return items

    def _apply_project_root(self, root: str) -> bool:
        """Switch to the project at ``root``; False (nothing changed) if refused. A folder that isn't a Mesh project
        (a recent one moved, emptied or deleted since) is refused with a message, never opened as another (#910)."""
        from ..paths import reset_path_caches  # noqa: PLC0415
        from ..repo_root import (  # noqa: PLC0415
            get_repo_root,
            is_project_root,
            is_standalone_project_root,
            launched_project_root_blocks_switch,
            pin_launched_project_root,
        )

        root_text = str(root or "").strip()
        if not root_text:
            return False
        if self._editor_is_active():
            # (#917 T1c-2, owner D-8: the editor holds its project and every legacy form writes the selected one; a switch
            # would write the new project under the old one's hold, or under none. Nothing changes. So the standalone-launch
            # block below never sees an active editor.)
            same = Path(root_text).resolve() == Path(get_repo_root()).resolve()
            self._project_error = (f"{root_text} is the project the editor has open" if same else
                                   f"{root_text} can't be opened: close the editor to open another project")
            return False
        if launched_project_root_blocks_switch(root_text):
            logger.info(
                "[MainMenu] Ignoring project-root switch to '%s' during standalone launch",
                root_text,
            )
            self._project_error = f"{root_text} can't be opened: this game was started for its own project"
            return False
        if not is_project_root(Path(root_text)):
            self._project_error = f"{root_text} isn't a Mesh project any more (no config.json or packs/)"
            logger.warning("[MainMenu] %s", self._project_error)
            return False
        from ..config import load_config  # noqa: PLC0415
        from ..schema_validation import SchemaValidationError  # noqa: PLC0415

        try:  # (its own config.json, or the engine defaults based there when it has none: read before anything changes)
            new_config = load_config(str(Path(root_text).expanduser().resolve() / "config.json"))
        except (OSError, ValueError, SchemaValidationError) as exc:
            self._project_error = f"{root_text} can't be opened: its config.json can't be read ({exc})"
            logger.warning("[MainMenu] %s", self._project_error)
            return False
        self._project_error = ""
        editor = getattr(self.window, "editor_controller", None)
        flusher = getattr(editor, "_flush_workspace_autosave", None) if editor is not None else None
        if callable(flusher):
            flusher()
        from ..project_context import select  # noqa: PLC0415
        from ..repo_root import get_repo_root  # noqa: PLC0415

        previous_project = Path(get_repo_root()).resolve()  # (what the menu lists as "Use current repo")
        select(root_text, source="switch")
        reset_path_caches()
        workspace_owner = getattr(self.window, "editor", None)
        if workspace_owner is not None and hasattr(workspace_owner, "workspace"):
            workspace_owner.workspace.record_project_open(root_text)
        else:
            from ..projects import add_recent_project, set_last_project  # noqa: PLC0415

            add_recent_project(root_text)
            set_last_project(root_text)

        # Reload config and world from the new project root
        self._reload_project_config(new_config)
        if is_standalone_project_root(Path(root_text)):
            pin_launched_project_root(Path(root_text), config=self.window.engine_config)
            setattr(self.window, "standalone_launch", True)
        # The game's saves and cutscenes are the new project's now, not the folder Mesh runs in (#623); the item
        # database follows engine.paths.project_root by itself.
        relocate = getattr(getattr(self.window, "save_manager", None), "relocate", None)
        if callable(relocate):
            relocate()
        self._continue_found = False  # (the other project's saves)
        reload_cutscenes = getattr(getattr(self.window, "cutscene_controller", None), "load_project_cutscenes", None)
        if callable(reload_cutscenes):
            reload_cutscenes()
        relocate_quests = getattr(getattr(self.window, "quest_manager", None), "relocate", None)  # (#675)
        if callable(relocate_quests):
            relocate_quests()
        # (#675: another project starts as New Game does: none of the previous one's progress, nor its room, goes into
        # this one's saves. Choosing the project already open keeps the game going.)
        if Path(root_text).expanduser().resolve() != previous_project:
            fresh = self._reset_session()  # (on_project_switched doesn't reset the session again)
            # (#721: until a room of this project loads, the previous one's room is still built: no save or load)
            setattr(self.window, "switch_room_pending", True)
            # (#719: the window's effect presets, perks, lighting, day/night and mods are this project's)
            switched = getattr(self.window, "on_project_switched", None)
            if callable(switched):
                switched()
            if fresh:  # (else the last project's game must not reach this one's room or saves: it waits, reported)
                self._request_start_scene()
            editor = getattr(self.window, "editor_controller", None)
            enqueue = getattr(getattr(self.window, "player_hud", None), "enqueue_toast", None)
            if editor is not None and getattr(editor, "active", False) is True and callable(enqueue):
                enqueue(f"Switched to {Path(root_text).name}: its start room loads when the editor closes; "
                        "saving waits until then", seconds=6.0)

        # Reload workspace settings if editor is present
        if hasattr(self.window, "editor") and callable(getattr(self.window.editor, "load_workspace", None)):
            self.window.editor.load_workspace()
        return True

    def _reload_project_config(self, new_config: Any) -> None:
        """Take the chosen project's config (``_apply_project_root``: its own ``config.json``, or the engine defaults
        based in its folder when it has none, a ``packs/``-only project; never a project found elsewhere, #910) and
        reload its world."""
        import json

        from ..migrations import migrate_payload  # noqa: PLC0415
        from ..paths import resolve_path  # noqa: PLC0415
        from ..world_controller import WorldController  # noqa: PLC0415

        self.window.engine_config = new_config

        world_file = getattr(new_config, "world_file", None)
        if world_file:
            try:
                path = resolve_path(world_file)
                if path.exists():
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    raw = migrate_payload("world", raw)
                    self.window.world_controller = WorldController(raw)
                    logger.info(
                        "[MainMenu] Reloaded world '%s' from %s",
                        self.window.world_controller.id,
                        world_file,
                    )
                else:
                    self.window.world_controller = None
                    logger.warning("[MainMenu] World file not found: %s", world_file)
            except Exception as exc:
                self.window.world_controller = None
                logger.error("[MainMenu] Failed to reload world '%s': %s", world_file, exc)
        else:
            self.window.world_controller = None

    def _activate_project_selection(self) -> None:
        items = self._project_items()
        if not items:
            self.state = "main"
            self._selection_index = 0
            return
        self._project_index = max(0, min(self._project_index, len(items) - 1))
        selected = items[self._project_index]

        if selected.get("kind") == "create":
            self.state = "create_project_template"
            self._create_name = ""
            self._create_path = ""
            self._create_error = ""
            self._create_template_id = "blank"
            self._template_index = 0
            return

        if selected.get("kind") == "open":
            self.state = "open_project_path"
            self._open_path = ""
            self._open_error = ""
            return

        if not self._apply_project_root(selected["root"]):
            return  # (refused: the browser shows why)
        self.state = "main"
        self._selection_index = 0

    def on_text(self, text: str) -> None:
        if not self.visible:
            return

        logger.info("[MainMenu] on_text received: '%s' (state=%s)", text, self.state)

        if self.state == "create_project_name":
            filtered = "".join(ch for ch in text if ch.isprintable() and ch not in "\\/:*?\"<>|")
            self._create_name += filtered
            self._cache_valid = False
            return

        if self.state == "create_project_path":
            filtered = "".join(ch for ch in text if ch.isprintable())
            self._create_path += filtered
            self._cache_valid = False
            return

        if self.state == "open_project_path":
            filtered = "".join(ch for ch in text if ch.isprintable())
            self._open_path += filtered
            self._cache_valid = False
            return

    def _attempt_create_project(self) -> None:
        from ..project_ownership import project_root  # noqa: PLC0415
        from ..project_scaffold import create_project, validate_new_project_target  # noqa: PLC0415

        if self._editor_is_active():  # (D-8: refused before anything is created, not after)
            self._create_error = "No project was created: close the editor to open another project."
            return
        path = Path(self._create_path).expanduser()
        valid, msg = validate_new_project_target(path)
        enclosing = project_root(path.parent)
        if valid and enclosing is not None:  # (#675: a project inside another's folder becomes part of that one)
            valid, msg = False, f"That folder is inside the Mesh project {enclosing}; pick a folder outside it."
        if not valid:
            self._create_error = msg
            return

        try:
            create_project(path, self._create_name, template_id=self._create_template_id)
            if not self._apply_project_root(str(path)):  # (refused: said here, where the creator is looking)
                self._create_error = self._project_error or f"{path} couldn't be opened (see the log)"
                return
            self._create_error = ""
            self._handle_start_game_impl()
        except Exception as e:
            self._create_error = str(e)

    def _attempt_open_project(self) -> None:
        from ..projects import is_valid_project_root  # noqa: PLC0415

        path = Path(self._open_path)
        if not is_valid_project_root(path):
            self._open_error = "Invalid project directory (missing config.json or packs/)"
            return

        if not self._apply_project_root(str(path)):  # (refused: said here, where the creator is looking)
            self._open_error = self._project_error or f"{path} couldn't be opened (see the log)"
            return
        self.state = "main"
        self._open_error = ""

    def _has_continue(self) -> bool:
        """Whether there's a save for Continue: SaveManager.continue_save, the newest slot that loads (D2). Looked for
        once per open (the menu asks every frame)."""
        if not self._continue_found:
            self._continue_found = True
            self._continue_slot = None
            manager = getattr(self.window, "save_manager", None)
            if manager is not None and not _is_web_runtime():
                try:
                    self._continue_slot = manager.continue_save()
                except Exception as exc:  # (no Continue, said: D-8)
                    logger.exception("[Mesh][MainMenu] %s", "Couldn't look for a saved game")
                    self._continue_failed("Couldn't look for a saved game", exc)
        return self._continue_slot is not None

    def _continue_failed(self, what: str, exc: BaseException) -> None:
        """D-8: a Continue that fails says so (logged by the caller, reported, a line on the menu), never silently."""
        from ..diagnostics import error as diag_error  # noqa: PLC0415

        diag_error("main_menu.continue_failed", f"{what} ({type(exc).__name__}: {exc})",
                   "engine.ui_overlays.main_menu_overlay")
        self._start_error = f"{what} (see the log)"
        self._cache_valid = False

    def _items(self) -> list[tuple[str, str]]:
        items: list[tuple[str, str]] = []
        if self._has_continue():
            items.append(("Continue", "continue"))
        items.extend(
            [
                ("Start Game", "start_game"),
                ("Settings", "settings"),
            ]
        )
        if not _is_web_runtime():
            # Developer tools from the engine checkout's tooling/: shown only where they can run. In a creator's
            # own game (or a pip install) they weren't there, and the items did nothing.
            if _tool_available("tooling.web_preview"):
                items.append(("Run Web Demo (Local Preview)", "run_web_preview"))
            if _tool_available("tooling.release_web_demo"):
                items.append(("Export Web Demo (.zip)", "export_web"))
            items.append(("Quit", "quit"))
        return items

    def get_lines(self) -> list[str]:
        if self.state == "project_browser":
            project_items = self._project_items()
            lines = ["PROJECT BROWSER", ""]
            if not project_items:
                lines.append("  (No projects)")
            else:
                for idx, item in enumerate(project_items):
                    prefix = ">" if idx == self._project_index else " "
                    label = item["label"]
                    root = item["root"]
                    lines.append(f"{prefix} {label} ({root})")
            lines.append("")
            if self._project_error:
                lines.append(f"Error: {self._project_error}")

            input_source = "keyboard_mouse"
            manager = getattr(getattr(self.window, "input_controller", None), "manager", None)
            if manager is not None:
                input_source = str(getattr(manager, "input_source", input_source))
            lines.append(get_menu_legend(input_source))
            return lines

        if self.state == "create_project_template":
            from ..project_templates import list_templates  # noqa: PLC0415
            templates = list_templates()
            lines = [
                "CREATE NEW PROJECT",
                "",
                "Choose Template:",
                ""
            ]

            for idx, tmpl in enumerate(templates):
                prefix = ">" if idx == self._template_index else " "
                lines.append(f"{prefix} {tmpl.title}")

            lines.append("")
            if 0 <= self._template_index < len(templates):
                desc = templates[self._template_index].description
                lines.append(f"Info: {desc}")

            lines.append("")
            lines.append("[Enter] Next  [Esc] Cancel")
            return lines

        if self.state == "create_project_name":
            return [
                "CREATE NEW PROJECT",
                "",
                "Enter Project Name:",
                f"> {self._create_name}_",
                "",
                "[Enter] Next  [Esc] Cancel"
            ]

        if self.state == "create_project_path":
            lines = [
                "CREATE NEW PROJECT",
                "",
                "Enter Project Path:",
                f"> {self._create_path}_",
                "",
                "[Enter] Create  [Esc] Cancel"
            ]
            if self._create_error:
                lines.append("")
                lines.append(f"Error: {self._create_error}")
            return lines

        if self.state == "open_project_path":
            lines = [
                "OPEN EXISTING PROJECT",
                "",
                "Enter Project Path:",
                f"> {self._open_path}_",
                "",
                "[Enter] Open  [Esc] Cancel"
            ]
            if self._open_error:
                lines.append("")
                lines.append(f"Error: {self._open_error}")
            return lines

        if self.state == "settings":
            return []

        menu_items = self._items()
        lines = ["TITLE SCREEN", ""]
        for idx, (label, _) in enumerate(menu_items):
            prefix = ">" if idx == self._selection_index else " "
            lines.append(f"{prefix} {label}")
        lines.append("")
        if self._start_error:
            lines.append(f"Error: {self._start_error}")
            lines.append("")

        input_source = "keyboard_mouse"
        manager = getattr(getattr(self.window, "input_controller", None), "manager", None)
        if manager is not None:
            input_source = str(getattr(manager, "input_source", input_source))
        lines.append(get_menu_legend(input_source))
        return lines

    def on_key_press(self, key: int, modifiers: int = 0) -> bool:  # noqa: ARG002
        if not self.visible:
            return False

        self._cache_valid = False

        if self.state == "project_browser":
            project_items = self._project_items()
            if not project_items:
                return True
            if key in (optional_arcade.arcade.key.UP, optional_arcade.arcade.key.W):
                self._project_index = max(0, self._project_index - 1)
                return True
            if key in (optional_arcade.arcade.key.DOWN, optional_arcade.arcade.key.S):
                self._project_index = min(len(project_items) - 1, self._project_index + 1)
                return True
            if key in (optional_arcade.arcade.key.ENTER, optional_arcade.arcade.key.SPACE):
                self._activate_project_selection()
                return True
            if key == optional_arcade.arcade.key.DELETE:
                self._remove_selected_project()
                return True
            return True

        if self.state == "create_project_template":
            from ..project_templates import list_templates  # noqa: PLC0415
            templates = list_templates()

            if key in (optional_arcade.arcade.key.UP, optional_arcade.arcade.key.W):
                self._template_index = max(0, self._template_index - 1)
                return True
            if key in (optional_arcade.arcade.key.DOWN, optional_arcade.arcade.key.S):
                self._template_index = min(len(templates) - 1, self._template_index + 1)
                return True
            if key in (optional_arcade.arcade.key.ENTER, optional_arcade.arcade.key.SPACE):
                if 0 <= self._template_index < len(templates):
                    self._create_template_id = templates[self._template_index].id
                    self.state = "create_project_name"
                return True
            if key == optional_arcade.arcade.key.ESCAPE:
                self.state = "project_browser"
                return True
            return True

        if self.state == "create_project_name":
            if key == optional_arcade.arcade.key.BACKSPACE:
                self._create_name = self._create_name[:-1]
                return True
            if key == optional_arcade.arcade.key.ENTER:
                if self._create_name.strip():
                    self.state = "create_project_path"
                    safe_name = self._create_name.strip().replace(" ", "_").lower()
                    from ..projects import default_projects_dir  # noqa: PLC0415

                    # (#675: Documents/Mesh Projects, as the launcher offers; the current folder can be a project's)
                    self._create_path = str((default_projects_dir() / safe_name).resolve())
                return True
            if key == optional_arcade.arcade.key.ESCAPE:
                self.state = "create_project_template"
                self._create_name = ""
                return True
            return True

        if self.state == "create_project_path":
            if key == optional_arcade.arcade.key.BACKSPACE:
                self._create_path = self._create_path[:-1]
                self._create_error = ""
                return True
            if key == optional_arcade.arcade.key.ENTER:
                if self._create_path.strip():
                    self._attempt_create_project()
                return True
            if key == optional_arcade.arcade.key.ESCAPE:
                self.state = "create_project_name"
                self._create_error = ""
                return True
            return True

        if self.state == "open_project_path":
            if key == optional_arcade.arcade.key.BACKSPACE:
                self._open_path = self._open_path[:-1]
                self._open_error = ""
                return True
            if key == optional_arcade.arcade.key.ENTER:
                if self._open_path.strip():
                    self._attempt_open_project()
                return True
            if key == optional_arcade.arcade.key.ESCAPE:
                self.state = "project_browser"
                self._open_error = ""
                return True
            return True

        if self.state == "settings":
            if key in (optional_arcade.arcade.key.UP, optional_arcade.arcade.key.W):
                return self._handle_settings_action("up")
            if key in (optional_arcade.arcade.key.DOWN, optional_arcade.arcade.key.S):
                return self._handle_settings_action("down")
            if key in (optional_arcade.arcade.key.LEFT, optional_arcade.arcade.key.MINUS):
                return self._handle_settings_action(
                    "left",
                    large_step=bool(modifiers & optional_arcade.arcade.key.MOD_SHIFT),
                )
            if key in (optional_arcade.arcade.key.RIGHT, optional_arcade.arcade.key.EQUAL):
                return self._handle_settings_action(
                    "right",
                    large_step=bool(modifiers & optional_arcade.arcade.key.MOD_SHIFT),
                )
            if key in (optional_arcade.arcade.key.ENTER, optional_arcade.arcade.key.SPACE):
                return self._handle_settings_action("confirm")
            if key == optional_arcade.arcade.key.ESCAPE:
                return self._handle_settings_action("back")
            return True

        items = self._items()
        if not items:
            return False

        if key == optional_arcade.arcade.key.ESCAPE:
            self.state = "settings"
            self._settings_index = 0
            return True

        if key in (optional_arcade.arcade.key.UP, optional_arcade.arcade.key.W):
            self._move_selection(-1)
            return True
        if key in (optional_arcade.arcade.key.DOWN, optional_arcade.arcade.key.S):
            self._move_selection(1)
            return True

        if key in (optional_arcade.arcade.key.ENTER, optional_arcade.arcade.key.SPACE):
            self._activate_current()
            return True

        return True

    def _remove_selected_project(self) -> None:
        from ..projects import remove_recent_project  # noqa: PLC0415

        items = self._project_items()
        if not items:
            return

        self._project_index = max(0, min(self._project_index, len(items) - 1))
        selected = items[self._project_index]

        if selected.get("kind") == "recent":
            remove_recent_project(selected["root"])
            new_items = self._project_items()
            self._project_index = max(0, min(self._project_index, len(new_items) - 1))

    def _handle_continue(self) -> None:
        manager, slot = getattr(self.window, "save_manager", None), self._continue_slot
        if manager is None or slot is None:
            return
        try:
            if self._confirm_unsaved_action("Load Game", lambda: manager.load_game(slot)):
                return
            loaded = manager.load_game(slot)
        except Exception as exc:
            logger.exception("[Mesh][MainMenu] %s", "Couldn't continue")
            self._continue_failed("Couldn't continue", exc)
            return
        if loaded:
            self.close()
            return
        self._start_error = "Couldn't continue: the save didn't load (see the log)"
        self._continue_found, self._cache_valid = False, False

    def _handle_start_game(self) -> None:
        if self._confirm_unsaved_action("Start Game", self._handle_start_game_impl):
            return
        self._handle_start_game_impl()

    def _confirm_unsaved_action(self, reason: str, action) -> bool:
        editor = getattr(self.window, "editor_controller", None)
        if editor is None or not getattr(editor, "active", False):
            return False
        blocker = getattr(editor, "confirm_unsaved_changes", None)
        if callable(blocker):
            blocked = blocker(reason, action)
            return isinstance(blocked, bool) and blocked
        return False

    def _handle_start_game_impl(self) -> None:
        if not self._reset_session():
            return  # (the menu stays open, the refusal on its title screen; the log and the diagnostics have it too)
        if self._request_start_scene():
            self.close()

    def _request_start_scene(self) -> bool:
        """Ask for the project's start scene on the next frame; False when it has none (or the window can't)."""
        from ..game_runtime.scene_flow import resolve_game_start_scene  # noqa: PLC0415

        target_scene = resolve_game_start_scene(
            engine_config=getattr(self.window, "engine_config", None),
            world_controller=getattr(self.window, "world_controller", None),
        )

        requester = getattr(self.window, "request_scene_change", None)
        if callable(requester) and target_scene is not None:
            requester(target_scene)
            return True
        return False

    def _reset_session(self) -> bool:
        """What a new game starts with (``game_state_controller.reset_session``): a clean game state (flags, counters,
        values: inventory, room memory, quest progress; quests restart as in a fresh game) and none of the last
        session's hints, toasts, cutscene, fade or held keys. New Game, and a project switch (#675: the previous
        project's progress was saved into the new project's saves). False, reported, when the game state can't be
        replaced: the old game must not go on as a "new" one (MAIN-001)."""
        from ..game_state_controller import reset_session  # noqa: PLC0415

        try:
            reset_session(self.window)
        except Exception as exc:  # (any failure refuses the new game: shown on the menu, logged, reported)
            logger.exception("[Mesh][MainMenu] New game refused: the game state could not be reset")
            from ..diagnostics import error as diag_error  # noqa: PLC0415

            diag_error("main_menu.new_game_refused",
                       f"New Game refused: the last game's state could not be cleared ({type(exc).__name__}: {exc})",
                       "engine.ui_overlays.main_menu_overlay")
            # (on the menu itself: it is drawn over the HUD, so a toast would be hidden)
            self._start_error = "Couldn't start a new game: the last game could not be cleared (see the log)"
            self.state, self._cache_valid = "main", False
            return False
        self._start_error = ""
        return True

    def _rebuild_text_cache(self, left: float, top: float) -> None:
        self._text_lines.clear()
        lines = self.get_lines()
        text_x = left + 24.0
        text_y = top - 24.0
        line_height = 20.0

        for line in lines:
            t = optional_arcade.arcade.Text(
                text=line,
                x=text_x,
                y=text_y,
                color=optional_arcade.arcade.color.WHITE,
                font_size=16,
                anchor_y="top",
                font_name=("Consolas", "Courier New", "Courier"),
            )
            self._text_lines.append(t)
            text_y -= line_height
        self._cache_valid = True

    def _draw_menu_text(
        self,
        text: str,
        x: float,
        y: float,
        *,
        color: tuple[int, int, int, int],
        font_size: float,
        anchor_x: str = "left",
        anchor_y: str = "top",
        bold: bool = False,
        max_width_px: float | None = None,
    ) -> None:
        display = str(text or "")
        if max_width_px is not None:
            display = truncate_text_to_width(display, max_width_px, font_size)
        optional_arcade.arcade.Text(
            text=display,
            x=x,
            y=y,
            color=color,
            font_size=font_size,
            font_name=("Calibri", "Arial"),
            anchor_x=anchor_x,
            anchor_y=anchor_y,
            bold=bold,
        ).draw()

    def _draw_menu_panel(self, layout: ProjectBrowserLayout) -> None:
        panel = layout.panel

        gradient_colors = [
            (22, 28, 36, 245),
            (20, 25, 33, 245),
            (18, 22, 29, 245),
            (15, 19, 25, 245),
            (12, 16, 22, 245),
        ]
        band_height = panel.height / len(gradient_colors)
        for index, color in enumerate(gradient_colors):
            top = panel.top - index * band_height
            bottom = panel.top - (index + 1) * band_height
            _draw_rectangle_filled(
                center_x=panel.center_x,
                center_y=(top + bottom) / 2.0,
                width=panel.width,
                height=band_height + 1.0,
                color=color,
            )
        _draw_tb_rectangle_outline(panel.left, panel.right, panel.top, panel.bottom, (72, 180, 205, 220), 2)
        _draw_tb_rectangle_outline(
            panel.left + 6.0,
            panel.right - 6.0,
            panel.top - 6.0,
            panel.bottom + 6.0,
            (120, 220, 210, 90),
            1,
        )

    def _draw_menu_title(self, layout: ProjectBrowserLayout, subtitle: str) -> None:
        panel = layout.panel
        title_width = panel.width - 40.0
        self._draw_menu_text(
            "MESH",
            layout.title_x,
            layout.title_y,
            color=(232, 248, 246, 255),
            font_size=34,
            anchor_x="center",
            bold=True,
            max_width_px=title_width,
        )
        self._draw_menu_text(
            subtitle,
            layout.subtitle_x,
            layout.subtitle_y,
            color=(142, 178, 190, 255),
            font_size=15,
            anchor_x="center",
            max_width_px=title_width,
        )

    def _draw_menu_cards(
        self,
        layout: ProjectBrowserLayout,
        rows: list[tuple[str, str]],
        selected_index: int,
    ) -> None:
        selected_index = selected_index if 0 <= selected_index < len(rows) else -1
        for index, ((label, subtitle), card) in enumerate(zip(rows, layout.cards)):
            selected = index == selected_index
            bg = (35, 58, 70, 245) if selected else (24, 32, 42, 230)
            border = (108, 224, 210, 255) if selected else (80, 110, 125, 150)
            _draw_rectangle_filled(
                center_x=card.center_x,
                center_y=card.center_y,
                width=card.width,
                height=card.height,
                color=bg,
            )
            if selected:
                _draw_rectangle_filled(
                    center_x=card.left + 2.5,
                    center_y=card.center_y,
                    width=5.0,
                    height=card.height,
                    color=(116, 241, 218, 255),
                )
            _draw_tb_rectangle_outline(card.left, card.right, card.top, card.bottom, border, 2 if selected else 1)

            text_left = card.left + 18.0
            text_width = max(0.0, card.width - 36.0)
            self._draw_menu_text(
                str(label),
                text_left,
                card.top - 12.0,
                color=(232, 242, 244, 255),
                font_size=16,
                bold=selected,
                max_width_px=text_width,
            )
            if subtitle:
                self._draw_menu_text(
                    str(subtitle),
                    text_left,
                    card.top - 32.0,
                    color=(150, 164, 174, 230),
                    font_size=11,
                    max_width_px=text_width,
                )

    def _draw_menu_footer(self, layout: ProjectBrowserLayout, text: str) -> None:
        panel = layout.panel
        _draw_rectangle_filled(
            center_x=panel.center_x,
            center_y=layout.footer_y,
            width=panel.width - 68.0,
            height=24.0,
            color=(255, 255, 255, 18),
        )
        self._draw_menu_text(
            text,
            layout.footer_x,
            layout.footer_y + 7.0,
            color=(166, 187, 196, 230),
            font_size=12,
            anchor_x="center",
            max_width_px=panel.width - 68.0,
        )

    def _input_legend(self) -> str:
        input_source = "keyboard_mouse"
        manager = getattr(getattr(self.window, "input_controller", None), "manager", None)
        if manager is not None:
            input_source = str(getattr(manager, "input_source", input_source))
        return get_menu_legend(input_source)

    def _draw_card_menu(
        self,
        *,
        rows: list[tuple[str, str]],
        selected_index: int,
        subtitle: str,
        footer: str,
    ) -> None:
        layout = compute_menu_panel_layout(self.window.width, self.window.height, len(rows), selected_index)
        self._draw_menu_panel(layout)
        self._draw_menu_title(layout, subtitle)
        self._draw_menu_cards(layout, rows[layout.first:], selected_index - layout.first)
        self._draw_menu_footer(layout, footer)

    def _draw_project_browser(self) -> None:
        rows = [(str(item.get("label", "")), str(item.get("root", "") or "")) for item in self._project_items()]
        self._draw_card_menu(
            rows=rows,
            selected_index=self._project_index,
            subtitle="Project Browser",
            footer=f"Error: {self._project_error}" if self._project_error else self._input_legend(),
        )

    def _draw_title_screen(self) -> None:
        self._draw_card_menu(
            rows=[(label, "") for label, _action in self._items()],
            selected_index=self._selection_index,
            subtitle="Title Screen",
            footer=f"Error: {self._start_error}" if self._start_error else self._input_legend(),
        )

    def _draw_template_menu(self) -> None:
        from ..project_templates import list_templates  # noqa: PLC0415

        templates = list_templates()
        self._draw_card_menu(
            rows=[(str(template.title), str(template.description)) for template in templates],
            selected_index=self._template_index,
            subtitle="New Project",
            footer="[Enter] Next  [Esc] Cancel",
        )

    def _settings_value_text(self, key: str, kind: str) -> str:
        settings = self._runtime_settings()
        if kind == "slider":
            if key in ("music_volume", "sfx_volume", "ambience_volume"):
                return f"{int(round(float(getattr(settings, key, 1.0)) * 100.0))}%"
        if kind == "toggle":
            return "ON" if bool(getattr(settings, key, False)) else "OFF"
        if kind == "choice":
            return choice_text(self.window, settings, key)
        return ""

    def _draw_settings_cards(self) -> None:
        self._draw_card_menu(
            rows=[(label, self._settings_value_text(key, kind)) for key, label, kind in settings_rows(self.window)],
            selected_index=self._settings_index,
            subtitle="Settings",
            footer="Enter/A: Toggle   Left/Right: Adjust   Esc/B: Back",
        )

    def _draw_input_menu(self, *, subtitle: str, value: str, error: str, footer: str) -> None:
        layout = compute_menu_panel_layout(self.window.width, self.window.height, 1, -1)
        self._draw_menu_panel(layout)
        self._draw_menu_title(layout, subtitle)

        field = layout.cards[0]
        _draw_rectangle_filled(
            center_x=field.center_x,
            center_y=field.center_y,
            width=field.width,
            height=field.height,
            color=(24, 32, 42, 230),
        )
        _draw_tb_rectangle_outline(field.left, field.right, field.top, field.bottom, (80, 110, 125, 150), 1)
        self._draw_menu_text(
            f"{value}_",
            field.left + 18.0,
            field.center_y + 8.0,
            color=(232, 242, 244, 255),
            font_size=16,
            anchor_y="center",
            max_width_px=max(0.0, field.width - 36.0),
        )
        if error:
            self._draw_menu_text(
                str(error),
                field.left + 18.0,
                field.bottom - 18.0,
                color=(255, 220, 120, 255),
                font_size=12,
                max_width_px=max(0.0, field.width - 36.0),
            )
        self._draw_menu_footer(layout, footer)

    def draw(self) -> None:
        if not self.visible:
            return

        width = min(560.0, max(320.0, self.window.width - 120.0))
        height = min(380.0, max(240.0, self.window.height - 200.0))
        from engine.resize_diagnostics import maybe_log_menu_draw_sizes

        maybe_log_menu_draw_sizes(self.window, panel_width=width, panel_height=height)
        left = (self.window.width - width) / 2.0
        right = left + width
        bottom = (self.window.height - height) / 2.0
        top = bottom + height

        _draw_rectangle_filled(
            center_x=self.window.width / 2,
            center_y=self.window.height / 2,
            width=self.window.width,
            height=self.window.height,
            color=(8, 10, 14, 255),
        )
        if self.state == "project_browser":
            self._draw_project_browser()
            return
        if self.state == "main":
            self._draw_title_screen()
            return
        if self.state == "create_project_template":
            self._draw_template_menu()
            return
        if self.state == "settings":
            self._draw_settings_cards()
            return
        if self.state == "create_project_name":
            self._draw_input_menu(
                subtitle="Project Name",
                value=self._create_name,
                error="",
                footer="[Enter] Next  [Esc] Cancel",
            )
            return
        if self.state == "create_project_path":
            self._draw_input_menu(
                subtitle="Project Location",
                value=self._create_path,
                error=self._create_error,
                footer="[Enter] Create  [Esc] Cancel",
            )
            return
        if self.state == "open_project_path":
            self._draw_input_menu(
                subtitle="Open Project",
                value=self._open_path,
                error=self._open_error,
                footer="[Enter] Open  [Esc] Cancel",
            )
            return

        _draw_rectangle_filled(
            center_x=(left + right) / 2.0,
            center_y=(top + bottom) / 2.0,
            width=width,
            height=height,
            color=(0, 0, 0, 220),
        )
        _draw_tb_rectangle_outline(left, right, top, bottom, optional_arcade.arcade.color.SKY_BLUE, 2)

        if not self._cache_valid:
            self._rebuild_text_cache(left, top)

        for text_obj in self._text_lines:
            text_obj.draw()

    def update(self, dt: float) -> None:  # noqa: ARG002
        if not self.visible:
            return
        manager = getattr(self.window, "input", None)
        if manager is None:
            return
        if getattr(manager, "input_source", "keyboard_mouse") != "gamepad":
            return

        if self.state == "settings":
            if manager.was_action_pressed("move_up"):
                self._handle_settings_action("up")
            if manager.was_action_pressed("move_down"):
                self._handle_settings_action("down")
            if manager.was_action_pressed("move_left"):
                self._handle_settings_action("left")
            if manager.was_action_pressed("move_right"):
                self._handle_settings_action("right")
            if manager.was_action_pressed("interact"):
                self._handle_settings_action("confirm")
            if manager.was_action_pressed("toggle_help"):
                self._handle_settings_action("back")
            return

        if manager.was_action_pressed("move_up"):
            self._move_selection(-1)
        if manager.was_action_pressed("move_down"):
            self._move_selection(1)
        if manager.was_action_pressed("interact"):
            self._activate_current()
        if manager.was_action_pressed("toggle_help"):
            self.state = "settings"
            self._settings_index = 0
            self._cache_valid = False

    def _move_selection(self, delta: int) -> None:
        items = self._items()
        if not items:
            self._selection_index = 0
            return
        next_index = self._selection_index + int(delta)
        if next_index < 0:
            next_index = 0
        if next_index >= len(items):
            next_index = len(items) - 1
        self._selection_index = next_index
        self._cache_valid = False

    def _activate_current(self) -> None:
        items = self._items()
        if not items:
            return
        _, action = items[self._selection_index]
        if action == "continue":
            self._handle_continue()
            return
        if action == "start_game":
            self._handle_start_game()
            return
        if action == "settings":
            self.state = "settings"
            self._settings_index = 0
            return
        if action == "run_web_preview":
            self._attempt_run_web_preview()
            return
        if action == "export_web":
            self._attempt_export_web_demo()
            return
        if action == "quit":
            try:
                optional_arcade.arcade.close_window()
            except Exception:
                _log_swallow("MAIN-003", "engine/ui_overlays/main_menu_overlay.py pass-only blanket swallow")
                pass
            return

    def _attempt_export_web_demo(self) -> None:
        try:
            from tooling.release_web_demo import build_and_zip_web_demo  # noqa: PLC0415
        except ImportError:
            logger.warning("Export tool missing (tooling.release_web_demo)")
            return

        from ..repo_root import get_repo_root  # noqa: PLC0415

        repo_root = get_repo_root()
        logger.info("Exporting web demo for %s", repo_root)

        hud = getattr(self.window, "player_hud", None)
        enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None

        try:
            out_zip = build_and_zip_web_demo(repo_root)
            if callable(enqueue):
                enqueue(f"Exported: {out_zip.name}", seconds=4.0)
        except Exception as e:
            logger.error("Export failed", exc_info=True)
            if callable(enqueue):
                msg = str(e) or "Check logs"
                enqueue(f"Export Failed: {msg}", seconds=4.0)

    def _attempt_run_web_preview(self) -> None:
        try:
            from tooling.web_preview import start_web_preview  # noqa: PLC0415
        except ImportError:
            logger.warning("Preview tool missing (tooling.web_preview)")
            return

        from ..repo_root import get_repo_root  # noqa: PLC0415

        repo_root = get_repo_root()
        logger.info("Starting web preview for %s", repo_root)

        hud = getattr(self.window, "player_hud", None)
        enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None

        try:
            _, url = start_web_preview(repo_root)
            if callable(enqueue):
                enqueue(f"Preview: {url}", seconds=5.0)
        except FileNotFoundError:
            if callable(enqueue):
                enqueue("Build web demo first", seconds=3.0)
        except Exception as e:
            logger.error("Preview failed", exc_info=True)
            if callable(enqueue):
                enqueue(f"Preview Failed: {e}", seconds=4.0)

    def _runtime_settings(self):
        from ..runtime_settings import ensure_runtime_settings  # noqa: PLC0415

        return ensure_runtime_settings(self.window)

    def _apply_runtime_settings(self) -> None:
        settings = self._runtime_settings()
        settings.apply(self.window)
        saver = getattr(self, "_save_runtime_settings", None)
        if callable(saver):
            saver()

    def _save_runtime_settings(self) -> None:
        editor = getattr(self.window, "editor", None)
        if editor is not None and hasattr(editor, "workspace"):
            saved = editor.workspace.save_user_settings() is not False
        else:
            from ..runtime_settings_storage import save_runtime_settings  # noqa: PLC0415

            path = getattr(self.window, "runtime_settings_path", None)
            settings = self._runtime_settings()
            saved = save_runtime_settings(path, settings)
        if saved:
            toast_settings_saved(self.window)
        else:
            toast_settings_not_saved(self.window)

    def _handle_settings_action(self, action: str, *, large_step: bool = False) -> bool:
        action = str(action)
        if action == "up":
            self._settings_index = (self._settings_index - 1) % len(settings_rows(self.window))
            return True
        if action == "down":
            self._settings_index = (self._settings_index + 1) % len(settings_rows(self.window))
            return True
        if action in ("left", "right"):
            delta = 0.1 if large_step else 0.05
            if action == "left":
                delta = -delta
            return self._adjust_setting(delta)
        if action == "confirm":
            return self._confirm_setting()
        if action == "back":
            self.state = "main"
            self._cache_valid = False
            return True
        return False

    def _adjust_setting(self, delta: float) -> bool:
        key, _label, kind = settings_rows(self.window)[self._settings_index]
        settings = self._runtime_settings()
        if kind == "choice":
            cycle_choice(self.window, settings, key, -1 if delta < 0 else 1)
            self._apply_runtime_settings()
            return True
        if kind != "slider":
            return False
        if key in ("music_volume", "sfx_volume", "ambience_volume"):
            setattr(settings, key, max(0.0, min(1.0, float(getattr(settings, key, 1.0)) + delta)))
        else:
            return False
        self._apply_runtime_settings()
        return True

    def _confirm_setting(self) -> bool:
        key, _label, kind = settings_rows(self.window)[self._settings_index]
        settings = self._runtime_settings()
        if kind == "choice":
            cycle_choice(self.window, settings, key, 1)
            self._apply_runtime_settings()
            return True
        if kind == "toggle":
            current = bool(getattr(settings, key, False))
            setattr(settings, key, not current)
            self._apply_runtime_settings()
            return True
        if kind == "action" and key == "back":
            self.state = "main"
            return True
        return False

