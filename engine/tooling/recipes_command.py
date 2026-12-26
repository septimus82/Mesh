import argparse

from engine.config import load_config_json

# Every command here runs as it is written in a project from `mesh new` (tests/test_recipes_command.py runs them), with the
# project's own world in WORLD's place. The docs page shows WORLD, Mesh's own world.
WORLD = "worlds/main_world.json"

RECIPES = {
    "ai_region_creation": {
        "title": "AI-Assisted Region Creation",
        "steps": [
            "1. Export Schema:  mesh plan schema --ai-out docs/plan_ai_schema.json",
            "2. Generate Plan:  (Use external AI to generate plan.json based on schema)",
            "3. Lint Plan:      mesh plan lint-ai plan.json",
            "4. Test Plan:      mesh plan test-ai plan.json",
            "5. Apply Plan:     mesh apply-plan --ai-safe plan.json"
        ]
    },
    "new_scene_flow": {
        "title": "Create New Scene & Polish",
        "steps": [
            "1. Create scene:   mesh new-scene my_scene --template topdown",
            "2. Edit scene:     (Open scenes/my_scene.json in Mesh Studio: mesh edit)",
            "3. Validate:       mesh validate scenes/my_scene.json",
            "4. Polish:         mesh polish scenes/my_scene.json"
        ]
    },
    "add_pack": {
        "title": "Add New Content Pack",
        "steps": [
            "1. Init pack:      mesh init-content-pack my_mod --type mod --wip",
            "2. Add assets:     (Copy files to my_mod/assets/)",
            "3. Lock:           mesh lock-packs",
            "4. Verify:         mesh validate-packs"
        ]
    },
    "demo_build": {
        "title": "Create Demo Build",
        "steps": [
            f"1. Check:          mesh release-check {WORLD} --profile demo",
            "2. Build:          mesh export build --out dist/demo_v1"
        ]
    },
    "release_build": {
        "title": "Create Release Build",
        "steps": [
            f"1. Audit:          mesh audit-content {WORLD}",
            "2. Lock:           mesh lock-packs",
            "3. Check:          mesh doctor",
            "4. Build:          mesh export build --out dist/release"
        ]
    },
    "update_snapshots": {
        "title": "Update CLI/Schema Snapshots (Mesh's own repository)",
        "steps": [
            "1. CLI Snapshot:   mesh cli-snapshot --out docs/generated/cli_snapshot.json",
            "2. Plan Schema:    mesh plan schema --out docs/generated/plan_schema.json",
            "3. Verify:         mesh cli-snapshot --out docs/generated/cli_snapshot.json --verify"
        ]
    },
    "encounter_check": {
        "title": "Check Encounter Balance",
        "steps": [
            f"1. Before:         mesh encounter-report {WORLD} --only-dungeons --json --out .mesh/reports/encounters_before.json",
            "2. Change:         (Change the enemies in your rooms)",
            f"3. After:          mesh encounter-report {WORLD} --only-dungeons --json --out .mesh/reports/encounters_after.json",
            "4. Compare:        mesh encounter-report diff .mesh/reports/encounters_before.json "
            ".mesh/reports/encounters_after.json --max-spawn-delta 2 --fail-on-overrun"
        ]
    },
    "v0_5_demo": {
        "title": "Build a Demo Region (Zero-Hand-Edit)",
        "steps": [
            "1. Plan Region:    mesh wizard new-region --name demo_region --template hub-interior-dungeon "
            f"--into-world {WORLD} --plan region.json",
            f"2. Create Region:  mesh pipeline --plan region.json --world {WORLD} --ai-safe",
            "3. Add Quest:      mesh new-quest demo_quest",
            "4. Add NPC:        mesh place-npc vendor --into scenes/demo_region_hub.json --x 300 --y 300",
            "5. Add Puzzle:     mesh add-puzzle --scene-path scenes/demo_region_dungeon.json --prefix demo --item potion "
            "--switch-x 400 --switch-y 400 --door-x 500 --door-y 400 --reward-x 500 --reward-y 500",
            f"6. Auto-Wire:      mesh auto-wire-transitions {WORLD} --apply",
            f"7. Polish:         mesh polish {WORLD}",
            f"8. Validate:       mesh validate-all {WORLD}"
        ]
    }
}

def recipes_command(args: argparse.Namespace) -> None:
    """Show curated workflow recipes."""
    world = str(load_config_json().get("world_file") or WORLD)
    print("\n=== Mesh Workflow Recipes ===\n")

    for key, recipe in RECIPES.items():
        print(f"[{recipe['title']}]")
        for step in recipe['steps']:
            print(f"  {step.replace(WORLD, world)}")
        print("")

    print("Run 'mesh --help' for the everyday commands, 'mesh --help-all' for all of them.")
