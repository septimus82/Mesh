# AI Authoring Guide

This guide explains how to use the Mesh Engine's AI Authoring Kit to generate and apply content plans using external AI agents.

## Workflow Overview

1.  **Generate Schema**: Export the simplified AI Plan Schema.
2.  **Export Context**: Export a compact snapshot of the scene(s) for the AI.
3.  **Generate Plan**: Use an LLM (like GPT-4 or Claude) to generate a plan JSON based on the schema.
4.  **Lint**: Validate the plan against strict AI safety rules.
5.  **Test**: Run the plan in a sandbox environment to verify correctness.
6.  **Apply**: Apply the plan to the workspace.

## 1. Generate Schema

Export the schema to a file that can be provided to an AI agent.

```bash
mesh plan schema --ai-out docs/plan_ai_schema.json
```

The schema defines the allowed actions (`create_scene`, `add_npc`, etc.) and their arguments.

## 2. Export Context

Before asking an AI to modify a scene, it helps to provide the current state of that scene. The `ai-export-context` command generates a simplified, token-efficient JSON summary.

```bash
mesh ai-export-context scenes/hub_town.json --out context.json
```

This file contains:
*   Scene dimensions and properties.
*   List of NPCs (IDs, names, positions).
*   List of transitions (targets, positions).
*   List of quest triggers.

**Example Prompt for AI:**

> Here is the current state of the scene: [paste context.json].
> Please generate a plan to add a new NPC named "Guard" near the east exit.

## 3. Generate Plan

You can use the `ai-generate-plan` command to create a template skeleton.

```bash
mesh ai-generate-plan --out my_plan.json "Create a dungeon with a boss"
```

This creates a file with TODOs. You can then ask an AI to fill it in, or provide the schema to the AI and ask it to generate the full JSON from scratch.

**Example Prompt for AI:**

> I have a game engine that accepts JSON plans. Here is the schema: [paste schema].
> Please generate a plan to create a new scene called "scenes/dungeon_01.json" using the "dungeon" template, and add a "goblin_king" NPC at (10, 10).

## 4. Lint Plan

Run strict validation on the generated plan.

```bash
mesh plan lint-ai my_plan.json
```

This checks for:
*   Disallowed actions (e.g., file deletion).
*   Unsafe paths (e.g., `../`).
*   Missing required arguments.

## 5. Test Plan

Run the plan in a sandbox without modifying your actual workspace.

```bash
mesh plan test-ai my_plan.json
```

This will:
1.  Create a temporary sandbox.
2.  Apply the plan.
3.  Infer and run tests (e.g., check if the scene loads, if the NPC is present).

## 6. Apply Plan

Once verified, apply the plan to your workspace. Use `--ai-safe` to re-run checks automatically.

```bash
mesh apply-plan --ai-safe my_plan.json
```

With `--ai-safe`, each of these is refused before anything is written:

*   **Changing a file the plan doesn't list.** Put every file it creates or changes in `inputs.meta.touches`, for example
    `"inputs": {"meta": {"touches": ["scenes/dungeon_01.json", "worlds/main_world.json"]}}`. A file an action finds for
    itself counts too: `auto_wire_transitions` also changes the rooms it adds doors to (its `scene_ids` keeps it to the
    rooms you name). The refusal names each missing file.
*   **Replacing a room.** `create_scene` can't take the path of a room that already exists.
*   **Changing which room a reference means.** Every room name, path and door that finds a file before the plan must find the
    same one after it. So a new room can't take a name the world has, a path a door already uses, or the place of a room in
    another content root. The refusal says what the reference means now and what it would mean.

## Allowed Actions

*   `create_scene`: Create a new scene from a template.
*   `add_npc`: Add an NPC to a scene.
*   `add_npc_dialogue`: Give an NPC its lines.
*   `add_transition`: Add a transition trigger.
*   `add_puzzle_switch_door`: Add a switch that opens a door.
*   `create_quest`: Define a new quest.

See `docs/plan_ai_schema.json` for their arguments.

## Examples

Each lists the files it changes in `touches`, so that `--ai-safe` accepts it.

### Example 1: Add a Vendor to a Hub

```json
{
  "wizard": "ai-generated",
  "version": 1,
  "inputs": {
    "prompt": "Add a vendor to the hub",
    "meta": {"touches": ["scenes/hub_town.json"]}
  },
  "actions": [
    {
      "type": "add_npc",
      "args": {
        "scene_path": "scenes/hub_town.json",
        "role": "merchant",
        "name": "Market Vendor",
        "x": 240,
        "y": 320
      },
      "description": "Add the market vendor"
    }
  ]
}
```

### Example 2: Add a Puzzle and a New Floor to a Dungeon

```json
{
  "wizard": "ai-generated",
  "version": 1,
  "inputs": {
    "prompt": "Add a puzzle and a new floor to the dungeon",
    "meta": {"touches": ["scenes/dungeon_entrance.json", "scenes/dungeon_floor1.json"]}
  },
  "actions": [
    {
      "type": "create_scene",
      "args": {
        "path": "scenes/dungeon_floor1.json",
        "template": "dungeon"
      },
      "description": "Create the next floor"
    },
    {
      "type": "add_puzzle_switch_door",
      "args": {
        "scene_path": "scenes/dungeon_entrance.json",
        "switch": {"x": 320, "y": 160},
        "door": {"x": 640, "y": 160}
      },
      "description": "Add a switch that opens the gate"
    },
    {
      "type": "add_transition",
      "args": {
        "scene_path": "scenes/dungeon_entrance.json",
        "target_scene": "scenes/dungeon_floor1.json",
        "x": 672,
        "y": 160
      },
      "description": "Add transition to the next floor"
    }
  ]
}
```
