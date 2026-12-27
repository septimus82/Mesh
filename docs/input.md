# Input Bindings

Runtime bindings are configured via `config.json` -> `input_bindings`.

For the canonical, player-facing keybind contract, see `docs/INPUT_BINDS.md`.

A player's own keys (Settings, Controls) win over it: `engine.settings.SavedKeys`, kept in `artifacts/settings.json` (an exported game: `keys.json` in its player's own folder). The page lists `engine.input_runtime.bindings.PLAYER_ACTIONS` as far as the game gives them a key; `taken_keys` there says which keys no action can have.

Engine fallback defaults are bound via `InputManager.bind_default_actions(arcade)` when config bindings are absent.

| Action | Default Key Name |
| --- | --- |
| `attack` | `SPACE` |
| `interact` | `E` |
| `interact_next` | `R` |
| `move_down` | `S, DOWN` |
| `move_left` | `A, LEFT` |
| `move_right` | `D, MOTION_RIGHT` |
| `move_up` | `W, MOTION_UP` |
| `pause_menu` | `ESCAPE` |
| `quick_load` | `F9` |
| `quick_save` | `F5` |
| `quickload_last_save` | `F10` |
| `save_game` | `Ctrl+F5` |
| `show_character` | `C` |
| `show_inventory` | `TAB` |
| `show_quests` | `J, Q` |
| `toggle_editor` | `F4` |
| `toggle_help` | `H` |
| `toggle_inspector` | `I` |

Note: debug/authoring hotkeys (for example `F3` debug HUD, `Shift+F3` debug mode, `Ctrl+F1` debug command palette, `F4` legacy editor) are handled in `engine/game_runtime/input_dispatch.py` and the key router (`engine/input_runtime/capture_key_router_model.py`), not the action bindings table above. Quick save and quick load are `F5` and `F9` (`quick_save`, `quick_load` above), in every launch. `F6` and `Ctrl+F6` quick-load only in a developer launch (`mesh play`, Mesh Studio's play-test) and do nothing in a game as players run it, unless the game binds `F6` itself. `F10` opens the scene inspector overlay: the `quickload_last_save` binding above never fires (`Ctrl+F7` loads the last save). `Esc` closes an open console, debug palette or capture mode first, then opens the pause menu.

Which launches have them: a game as players run it (`main.py`, an export) has only the `F3` debug HUD. `mesh play` and a Mesh Studio play-test also have debug mode and, in it, the command palette and the paint and capture modes (`F2`, `F11`, `Home`). `F4` works only where the window has the legacy editor: `mesh edit` on a project without a world, or any launch with `MESH_LEGACY_EDITOR=1` set before it starts. Elsewhere there is no such editor and `F4` does nothing.

---

## Input Architecture

### Keyboard Input

Keyboard events flow through `capture_runtime.py` -> `capture_key_router.py` which resolves keys to action IDs based on the current focus scope, then dispatches to handler modules.

### Mouse Input

Mouse events are handled by the **capture mouse router** (`engine/input_runtime/capture_mouse_router.py`).

**Architecture:**
- **Router** (`capture_mouse_router.py`): Glue-only module that builds/caches the route table, resolves events to action IDs, and dispatches via prefix registry. Contains no handler logic.
- **Model** (`capture_mouse_router_model.py`): Route table schema (`MouseRouteSpec`), builder (`build_mouse_routes()`), validation (`validate_route_table()`), and audit functions.
- **Per-scope handlers** (`capture_mouse_router_handlers_<scope>.py`): Each scope (tile_paint, entity_select, confirm_modal, etc.) has its own handler module with a `dispatch_*_mouse()` function.

**Key files:**
| File | Purpose |
| --- | --- |
| `capture_mouse_router.py` | Main router (glue + prefix dispatch) |
| `capture_mouse_router_model.py` | Route specs, builder, validation |
| `capture_mouse_router_handlers_*.py` | Per-scope handler modules |
| `capture_mouse_router_handlers_*_base.py` | Shared helper utilities (no routes) |

**Adding new mouse handlers:**
1. Create `capture_mouse_router_handlers_<scope>.py` with a `dispatch_<scope>_mouse()` function
2. Add routes in `build_mouse_routes()` in the model
3. Register prefix in `MOUSE_PREFIX_DISPATCH` in the router

See module docstrings in `capture_mouse_router.py` for detailed developer notes.
