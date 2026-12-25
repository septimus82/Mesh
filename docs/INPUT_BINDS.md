# Mesh Engine -- Canonical Input Bindings

This document locks the **canonical** (player-facing) keybind contract for Mesh Engine.

Source of truth:
- Runtime bindings are configured via `config.json` -> `input_bindings`.
- Tests enforce that the core controls below do not conflict (no duplicate keys).

## Core controls

### Movement
- `move_up`: `W`
- `move_down`: `S`
- `move_left`: `A`
- `move_right`: `D`

### Interact / Attack
- `interact`: `E`
- `interact_next`: `R` (gamepad RB): E's target moves to the next thing in reach
- `attack`: `SPACE`

### UI overlays
- `toggle_help`: `H`
- `toggle_variant_picker`: `V` (developer launches only; in a player's game it does nothing)
- `toggle_inspector`: `I`
- `show_quests`: `Q`
- `show_inventory`: `TAB`
- `show_character`: `C`

### Save / Load
Snapshot (tooling-style quick actions), in every launch:
- `quick_save`: `F5`
- `quick_load`: `F9`

SaveManager (in-game save slots / last-save convenience):
- `save_game`: `Ctrl+F5`
- `quickload_last_save`: `Ctrl+F7`. Its default binding `F10` never fires: `F10` opens the scene inspector overlay (owner decision 2026-12-12), and the binding stays only because tests pin it.

`F6` and `Ctrl+F6` quick-load only in a developer launch (`mesh play`, Mesh Studio's play-test). In a game as players run it (`main.py`, an export) they do nothing, unless that game binds `F6` to an action of its own (owner decision 2026-12-25). To try your own `F6` binding, run the exported game: in `mesh play` and the play-test `F6` always loads. Old projects' `toggle_shadowmask: F6` line is ignored when the bindings are read (the file is not changed). `F9` loads in every launch.

### Pause
- `pause_menu`: `Esc`. An open console, debug palette or capture mode takes the first `Esc` and closes; the next one opens the pause menu.

## Notes
- Editor-specific actions (e.g. `editor_dialogue`, `editor_tile`) are intentionally excluded from the "core controls conflict" test because they may reuse keys already used by gameplay.
- `save_game` is owned by the capture route table because it uses a modifier chord. It is intentionally not represented as a configurable bare-key binding in `config.json`.
