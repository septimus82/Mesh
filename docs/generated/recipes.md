# Workflow Recipes

Common workflows and how to execute them.

## AI-Assisted Region Creation
```bash
1. Export Schema:  mesh plan schema --ai-out docs/plan_ai_schema.json
2. Generate Plan:  (Use external AI to generate plan.json based on schema)
3. Lint Plan:      mesh plan lint-ai plan.json
4. Test Plan:      mesh plan test-ai plan.json
5. Apply Plan:     mesh apply-plan --ai-safe plan.json
```

## Create New Scene & Polish
```bash
1. Create scene:   mesh new-scene my_scene --template topdown
2. Edit scene:     (Open scenes/my_scene.json in Mesh Studio: mesh edit)
3. Validate:       mesh validate scenes/my_scene.json
4. Polish:         mesh polish scenes/my_scene.json
```

## Add New Content Pack
```bash
1. Init pack:      mesh init-content-pack my_mod --type mod --wip
2. Add assets:     (Copy files to my_mod/assets/)
3. Lock:           mesh lock-packs
4. Verify:         mesh validate-packs
```

## Create Demo Build
```bash
1. Check:          mesh release-check worlds/main_world.json --profile demo
2. Build:          mesh export build --out dist/demo_v1
```

## Create Release Build
```bash
1. Audit:          mesh audit-content worlds/main_world.json
2. Lock:           mesh lock-packs
3. Check:          mesh doctor
4. Build:          mesh export build --out dist/release
```

## Update CLI/Schema Snapshots (Mesh's own repository)
```bash
1. CLI Snapshot:   mesh cli-snapshot --out docs/generated/cli_snapshot.json
2. Plan Schema:    mesh plan schema --out docs/generated/plan_schema.json
3. Verify:         mesh cli-snapshot --out docs/generated/cli_snapshot.json --verify
```

## Check Encounter Balance
```bash
1. Before:         mesh encounter-report worlds/main_world.json --only-dungeons --json --out .mesh/reports/encounters_before.json
2. Change:         (Change the enemies in your rooms)
3. After:          mesh encounter-report worlds/main_world.json --only-dungeons --json --out .mesh/reports/encounters_after.json
4. Compare:        mesh encounter-report diff .mesh/reports/encounters_before.json .mesh/reports/encounters_after.json --max-spawn-delta 2 --fail-on-overrun
```

## Build a Demo Region (Zero-Hand-Edit)
```bash
1. Plan Region:    mesh wizard new-region --name demo_region --template hub-interior-dungeon --into-world worlds/main_world.json --plan region.json
2. Create Region:  mesh pipeline --plan region.json --world worlds/main_world.json --ai-safe
3. Add Quest:      mesh new-quest demo_quest
4. Add NPC:        mesh place-npc vendor --into scenes/demo_region_hub.json --x 300 --y 300
5. Add Puzzle:     mesh add-puzzle --scene-path scenes/demo_region_dungeon.json --prefix demo --item potion --switch-x 400 --switch-y 400 --door-x 500 --door-y 400 --reward-x 500 --reward-y 500
6. Auto-Wire:      mesh auto-wire-transitions worlds/main_world.json --apply
7. Polish:         mesh polish worlds/main_world.json
8. Validate:       mesh validate-all worlds/main_world.json
```
