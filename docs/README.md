# Mesh's documents

Every document in this folder and in the repository's root, and which of them describe Mesh as it is today. Each is in
one of four groups:

- **[Current](#current):** describes Mesh today.
- **[About the sample game](#about-the-sample-game):** describes the rooms and stories in this repository, not the engine.
- **[Historical](#historical):** describes Mesh as it was. Its first line says so, and what to read instead.
- **[Evidence and studies](#evidence-and-studies):** what was found or measured on one day. Not kept up to date.

A new document gets a line here; `tests/test_readme_claims.py` fails without it.

## Current

### Start here

- [README.md](../README.md): what Mesh is, how to install it, make a game and export it.
- [capabilities.md](capabilities.md): everything Mesh can do, one line each, how to turn it on, and its limits.
- [architecture/subsystems.md](architecture/subsystems.md): where each part of the code lives, and where a change starts.
- [CLAUDE.md](../CLAUDE.md): what an AI assistant working on Mesh reads first.
- [AGENT_RULES.md](../AGENT_RULES.md): the rules every change to Mesh follows.

### Making a game

- [hd2d_preview.md](hd2d_preview.md): working on an HD-2D game: cameras, models, ground, rivers, wind, footsteps.
- [behaviours.md](behaviours.md): every behaviour you can give an object, with its settings (generated).
- [quests.md](quests.md): the quest file, the quest log, and starting and finishing quests.
- [audio.md](audio.md): music, sounds in the world, weather sounds, and their volumes.
- [mesh_scene_spec.md](mesh_scene_spec.md): the room file format.
- [input.md](input.md): every action and its keys (generated).
- [INPUT_BINDS.md](INPUT_BINDS.md): the player's own keys, which tests keep free of conflicts.
- [console.md](console.md): every command of the developer console (generated).
- [packaging.md](packaging.md): what an installed Mesh and an exported game contain, and where players' saves go.
- [starter_art.md](starter_art.md): the pictures a new project gets, and how they are made.
- [asset_licensing.md](asset_licensing.md): which art and sound may be shipped, and the decisions behind it.

### Working with an AI assistant

- [mcp_server.md](mcp_server.md): connecting an assistant to Mesh, its tools, and working together with Mesh Studio.
- [runtime_debugger.md](runtime_debugger.md): an assistant looks at a game running in Mesh Studio.
- [interaction_debugger.md](interaction_debugger.md): it finds out why the player can't use an object.
- [ai_playtesting.md](ai_playtesting.md): it plays the running game with the player's own controls.
- [ai_authoring.md](ai_authoring.md): plan files, for an assistant that isn't connected: write, check, try, apply.
- [ai_workflow.md](ai_workflow.md): the list of job operations, and running a job from the console.
- [plan_ai_schema.json](plan_ai_schema.json): the format of a plan file, for the assistant.

### Working on Mesh itself

- [developer_guide.md](developer_guide.md): setup, tests, command-line tools, and how the parts work, the old editor included.
- [ci.md](ci.md): what the automatic checks on GitHub run, and how to run the same here.
- [mypy_island.md](mypy_island.md): the modules held to strict type checks, and how to add one.
- [debug_diagnostics.md](debug_diagnostics.md): the reports `verify-all` writes, debug mode, and safe room reloading.
- [SCENE_INDEX.md](SCENE_INDEX.md): how the engine finds an object in a room by id, zone or name.
- [save_roundtrip.md](save_roundtrip.md): the rule that saving and loading again changes nothing.
- [public_api.md](public_api.md): the few functions whose names and behaviour stay the same.
- [versioning.md](versioning.md): what a new version number promises about those functions.
- [versioning_and_provenance.md](versioning_and_provenance.md): the version and commit that builds and reports record.
- [architecture_hardening_phase38.md](architecture_hardening_phase38.md): the input, saving and replay services beside
  `GameWindow`, and the rule for shared single objects.
- [content_audit.md](content_audit.md): the check that events, quests, dialogues and prefabs refer to things that exist.
- [content_scaffold.md](content_scaffold.md): the command that writes the skeleton of a new sample episode.
- [keymap.example.json](keymap.example.json): an example of your own shortcuts for the old editor.

### Checking and releasing Mesh itself

Mesh has had no release yet. To ship a game you made, see [Exporting a game](packaging.md) instead.

- [replay_suite.md](replay_suite.md): the recorded playthroughs that must give the same result every time.
- [episode_replay_check.md](episode_replay_check.md): playing one episode from a script, twice, and comparing.
- [campaign_replay_check.md](campaign_replay_check.md): the same for the first sample campaign.
- [new_game.md](new_game.md): the command that writes a fresh save of a sample campaign.
- [demo_run.md](demo_run.md): one command that checks, replays and exports the sample.
- [Commands.md](Commands.md): four commands only: `package-player`, `play-runtime`, `ship-check` and `verify-local`. All
  commands are in [generated/commands.md](generated/commands.md).
- [ci_verify_bundle.md](ci_verify_bundle.md): example workflows that run `verify-all` on GitHub or GitLab.
- [PlayerBuild.md](PlayerBuild.md): the package that proves a game runs without the editor.
- [ShippingReadiness.md](ShippingReadiness.md): which checks must pass before Mesh can be released.
- [ReleaseChecklist.md](ReleaseChecklist.md): those checks as a list to tick off.
- [release_ship.md](release_ship.md): the whole release in one command, from the content audit to the final file.
- [release_rc.md](release_rc.md): the release candidate step on its own.
- [release_promote.md](release_promote.md): turning a candidate into the final file.
- [release_bundle.md](release_bundle.md): what the release file contains, and how to check it.
- [release_notes.md](release_notes.md): notes made from the commit messages, and the local version tag.
- [releasing.md](releasing.md): the GitHub workflow that drafts a release from a tag.
- [version_bump.md](version_bump.md): changing the version number.

## About the sample game

This repository's own game: a gallery of rooms, and older stories and test rooms that also serve as test material.

- [user_guide.md](user_guide.md): playing it: how to start, the keys, saving.
- [scenes.md](scenes.md): every room in `scenes/` (generated).
- [DEMO.md](DEMO.md): the two older demos in one run: Golden Slice, then Act 1.
- [ACT1.md](ACT1.md): the Act 1 story: how to run each chapter, and what to do in it.
- [Act1_ReleaseChecklist.md](Act1_ReleaseChecklist.md): what to check in Act 1, chapters 2 to 7.
- [Act2_ReleaseChecklist.md](Act2_ReleaseChecklist.md): what to check in Act 2, chapters 1 to 5.
- [GOLDEN_SLICE_DEMO.md](GOLDEN_SLICE_DEMO.md): running the Golden Slice demo and its variants.
- [GOLDEN_SLICE_VARIANTS.md](GOLDEN_SLICE_VARIANTS.md): adding a Golden Slice variant.
- [episode_01_intro.md](episode_01_intro.md): Episode 1, a talk, a choice and a door.
- [episode_02_ep02.md](episode_02_ep02.md): Episode 2, repair a signal or shut it down.
- [episode_03_ep03.md](episode_03_ep03.md): Episode 3, three signs in the right order.
- [episode_04_ep04.md](episode_04_ep04.md): Episode 4, a fight on an easy or a hard road.
- [episode_05_ep05.md](episode_05_ep05.md): Episode 5, a market that follows the time of day.
- [episode_06_ep06.md](episode_06_ep06.md): Episode 6, a fight and a puzzle.
- [mini_campaign_01.md](mini_campaign_01.md): the town, puzzle room 3 and the fight, played as one story.
- [mini_campaign_02.md](mini_campaign_02.md): episodes 1 to 3 as one story.
- [mini_campaign_03.md](mini_campaign_03.md): episodes 1 to 4, where an early choice changes the reward.
- [mini_campaign_04.md](mini_campaign_04.md): episodes 1 to 5, with two possible rewards.
- [mini_campaign_05.md](mini_campaign_05.md): episodes 1 to 6.
- [puzzle_room_01.md](puzzle_room_01.md): a puzzle with three runes.
- [puzzle_room_02.md](puzzle_room_02.md): the runes with a timer and a guard.
- [puzzle_room_03.md](puzzle_room_03.md): two levers and a rune, in order and in time.
- [combat_vignette_01.md](combat_vignette_01.md): one fight with an archer, and its reward.
- [town_schedule_01.md](town_schedule_01.md): a shopkeeper with a daily routine, and a gate that opens at night.

## Historical

The date is when a document stopped being kept up, or when what it describes was replaced.

- [MESH_VISION.md](../MESH_VISION.md): the aims the redesign of October 2026 started from.
- [MESH_REBUILD.md](../MESH_REBUILD.md): the log of that redesign, milestones 1 to 14.
- [content.changelog.md](../content.changelog.md): what changed in versions 0.4.0 and 0.5.0.
- [arcade3_migration.md](arcade3_migration.md): the move to version 3 of the Arcade library.
- [editor_design_system.md](editor_design_system.md): the old editor's colours, spacing and wording.
- [map_collision_paint.md](map_collision_paint.md): painting blocked ground in the old editor.
- [monster_rpg_roadmap.md](monster_rpg_roadmap.md): the plan for a monster-catching game, which was a test of the engine.

## Evidence and studies

- [MESH_SALVAGE.md](../MESH_SALVAGE.md): what the redesign kept, repaired and removed, why, and how to get it back.
- [Untitled-1.txt](Untitled-1.txt): two lines of output from an old test run.

## Folders

- [architecture/](architecture/): the list of subsystems (current).
- [generated/](generated/): lists written by Mesh itself: every command, pack, recipe and plan action (current).
- [examples/](examples/): an example plan file (current).
- [licensing/](licensing/): two drafts, not in force: a licence for the starter art, and a question to an art service.
- [networking/](networking/): the experimental online room: how to try it, and the study of each step.
- [design/](design/): designs and proposals. Some were built, some not; [capabilities.md](capabilities.md) says what exists.
- [plans/](plans/): plans and status of the work on reliability and online play, November 2026.
- [reviews/](reviews/): the report and evidence of each larger change, as it was then.
- [s1/](s1/): the study of November 2026 into Mesh's technical debt, and its closing record.
- [audits/](audits/): an outside check of the running engine, November 2026.
