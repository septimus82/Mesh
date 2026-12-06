# N6: a Studio-authored scene played cooperatively

Design recorded at integration head `0513d5ac` (after #482 merged as `14e9d4f`), before the client and server were written, and revised after independent review. This extends the N0–N4 experiment. A normal Mesh scene can now be hosted by the graphics-free authority and played by two ordinary Mesh windows. This is not a general multiplayer mode: one room, one server process, loopback only. The trust limits listed in the [README](README.md) still apply.

## Run it

| Terminal | Command |
|---|---|
| Server | `python -m mesh_net.server --coop --port 46870` |
| First window | `python -m mesh_net.scene_client --port 46870` |
| Second window | `python -m mesh_net.scene_client --port 46870` |

The packaged room is *Co-op Gate*, in `mesh_net/coop/`. A wall with a locked gate divides the room. The lever on the near side opens the gate, and a bandit waits on the far side. Use arrows or WASD to move (eight directions). E pulls a lever in reach, or picks up a drop if one is in reach. Space attacks in the direction you last moved. F2 leaves, R resumes, N rejoins as a new character, and Escape closes the window. The caption shows the gate, the bandit's HP and your loot. Your own avatar is untinted; the other player's is tinted gold.

`mesh_net.scene_room.SceneRoom(scene_path, project_root)` is the reusable authority. Its process must run with the project as its current folder, because prefabs resolve from there. With `--coop` the command line and the window client host the packaged room; with `--project` a project's own (below). The server sets up a bare folder holding just what the room needs: the scene, its map, the project's prefabs and the starter tileset. Each window plays in a whole new Studio project with those files written over it.

### A project's own room

| Terminal | Command |
|---|---|
| Can it be hosted? | `python -m mesh_net.audit --project DIR` |
| Server | `python -m mesh_net.server --project DIR --scene ROOM --port 46870` |
| Each window | `python -m mesh_net.scene_client --project DIR --scene ROOM --port 46870` |

`ROOM` is a room key of the project's world file (`packs/core_regions/worlds/main.json`) or a scene file's path inside `DIR`; a path that leaves the project is refused, and so is a scene under `.mesh/` or `.git/`. The project is only read. The server and each window copy its regular files (all but `.mesh/` and `.git/`) into a disposable folder and play there. No filesystem indirection is followed: symbolic links, junctions (to files or folders) and hard-linked files are not copied, and each is printed as the process starts (and listed by the audit). Every path a room names (pictures, maps, tilesets and their pictures, HD-2D models) must be relative and inside the project: absolute, drive and network paths, and `..` that leaves it, are refused. They play there, with that folder as the current folder, so prefabs, tilesets and pictures resolve from the project's own. There is no `--host`: the server binds 127.0.0.1 only. Nothing in Mesh knows any particular game.

**Supported boundary.** `--project` is for a trusted project the operator supplies, on a stable local filesystem. The copy rules above stop a project from pulling files from outside it by accident (a link, a junction, a hard link, a named pipe or other non-regular file, the world file included; an unreadable entry is named and left out). They are not a sandbox. Not defended: an untrusted or hostile project (its rooms run as the engine runs them), and the project being changed while the server or a window reads it (a file is checked, then read: whoever can write there in between can change what is copied, as they can change the room anyway).

The server loads the room as a window does. The loader leaves out an entity whose behaviours, its prefab's included, this engine doesn't register (a game's own); such a room is refused, naming the entity, since a room without it is not the room authored. A room the server can't host is refused with every reason at once, each naming its object: entities the loader leaves out, game flags (`require_flags`/`forbid_flags`, a structure's `show_when`, a `ConditionalActivator`), the time of day (`TimeOfDayGate`) or a solid `CoinPickup` with a delay (both hide an object as a window builds it), a solid or enemy that moves by anything but `FloorRoute`, this engine's scene schema, no single player template, more than 32 networked objects. What a hosted room shows but the server runs nothing of (a non-solid wanderer, `Dialogue`, `QuestGiver`, `Vendor`, a `SceneTransition` that isn't a world door, `DamageOnTouch`, `PictureByFlags`, `Health` on something other than the template's target tag...) is printed by the server and each window as it starts: "does NOT run online".

`--strip-unsupported` (on the server and on each window alike) is an explicitly DEGRADED diagnostic: it shows how much of a refused room the server could run. It is not for real play and not a compatibility mechanism. Every line it prints starts with `DEGRADED (diagnostic)`, and each window's title and caption start with it too. What it changes: a game's own behaviours are taken off every prefab source (`assets/prefabs.json` and each `packs/*/data/prefabs.json`) and off the room's objects (so a player whose prefab has one still spawns); entities the loader still leaves out are named; flag gates resolve as in a fresh game with no flag set (a hidden `ConditionalActivator` object stays, neither solid nor run, as a window keeps it invisible); and movers stand. What it can't make agree (schema, a river single-player sets aside, the time of day) is still refused. The room's identity includes what was stripped, so a window started without the flag refuses a stripped server.

**Water (Online Step 3, owner decision D-B, reopening D4).** An HD-2D room's rivers (`settings.hd2d.rivers`) and ponds (`WaterSurface` objects) are run on the server by the same `engine.hd2d.world.World` single-player builds: `World.move` stops each body at deep or blocking water, lets it wade to each river's or pond's limit, and lets one put in water over its limit only wade out (its escape cap, `mesh_hd2d_deep_cap`, held per body). One
difference from single-player, by design: single-player lets a character start or arrive in deep or blocking water and
wade out; online, a player template or a `FloorRoute` enemy standing in such water refuses the room (its message names
the deep or blocking water), and an N7 door arriving there fails (`TransferResult.FAILED`). Speed is unchanged in water, as in single-player (no slow-down, no current). The server's `Body` gives `World.move` what it reads of a sprite (`bottom`, `mesh_behaviours`); nothing in `mesh_net` decides water itself. The water is in the room's collision digest, so a client whose files give other water is refused. Nothing new is on the wire (still v3): a player only ever joins and arrives where `World.stand` stands it, within the limit, and every step ends within it, so the server never holds a cap for a player and a window's prediction replays the same steps. Wading ripples, splashes, `water_step` events and step sounds are presentation: the server sends none, and the windows (which keep only `Animator`) don't show them yet. A 2D room has no wading in single-player; a pond that blocks is a solid object there (`project_ops.set_water`), which the server already ran. `tests/test_hd2d_net_water.py` is the parity test.

`mesh_net.audit` dry-loads each room of the world file (else each scene file) through `SceneRoom` itself, as it is and as `--strip-unsupported` would play it, and reports in Markdown: files the copy leaves out (links), every refusal, what strip would leave out, doors and world limits the world server (N7) would refuse, entities the loader leaves out, unknown behaviours, and behaviours that do not run online.

`tooling/net_project_demo.py PROJECT ROOM OUT [--strip-unsupported]` is checkout tooling, never CI: it starts the server and two hidden windows (key events dispatched into each window, no OS input) and checks loopback, one room identity, authoritative walking up to a wall, and that each window draws the other player where the server has it. `tests/test_mesh_net_project.py` covers the same on a generic fixture.

The room was built by `tooling/make_coop_scene.py` with Mesh's own authoring code. It starts from Studio's New Project (blank template), then applies the `engine.project_ops` edits that Studio's tools perform: painted wall tiles, placed objects, pictures, the "Set up walking" animation, and behaviours with their settings. It keeps Studio's layout: a thin player reference in the room, with the shared `player` prefab in `assets/prefabs.json`. A test rebuilds it and compares it with the committed files (as JSON, since a Windows checkout may use CRLF). The same room also loads as an ordinary single-player scene (the strict loader keeps every object and behaviour).

## Where each system sits

| System (path) | Owner in N6 | How it connects |
|---|---|---|
| Scene loading: `SceneLoader` (engine/scene_loader.py), `load_scene` (engine/scene_lifecycle_controller.py) | Both | The client loads the room through the unchanged `GameWindow.load_scene`. The server applies the same migrations, schema check, scene/entity defaults and prefab resolution (`SceneLoader.apply_scene_defaults` / `apply_entity_defaults`). It skips behaviour-registry validation, because importing the behaviour modules imports Arcade. **Reused.** |
| Room identity | Both | `SceneRoom.identity` is the SHA-256 of two things: the resolved scene (shared player prefab included) and the collision geometry the process builds from its own files (every tile box, every object that can block, the player's size). Each window builds a `SceneRoom` from its own project to compute it. The server sends it in every snapshot, and a window whose files would give another room refuses the session. **Adapter.** |
| Entity identity: `id` (`project_ops.unique_entity_id`), `scene_entity_store_controller` | Both | Authored objects are named by their Studio `id`, which must be unique and present on both sides. The client checks that its loaded sprites are exactly the scene's ids, and that each snapshot names only those. Connected players get server-issued integer ids that are never reused within a process, drawn as sprites named `net_player_<n>`. The scene's own player entity is only a template: the server never simulates it and the client removes it, so no authored player duplicates a networked one. **Adapter** (`mesh_net.scene_client`). |
| Entity lifecycle: `entities.enqueue_spawn/enqueue_despawn`, `_create_sprite`, `_rebuild_behaviours_for_sprite` | Client (presentation), driven by snapshots | Avatars and drops are spawned and despawned through the scene's own entity queue, so they render, sort and light like any scene object. **Reused.** |
| Collision and movement: `engine.physics_model.sweep_axis_separate`, collider shapes, `engine.physics_runtime.move_entity_with_physics`, `engine.tilemap` | Server | The pure collider-shape helpers (box, circle, auto footprint, picture box) moved from `physics_runtime` into `physics_model`. `physics_runtime` keeps the old names as aliases, so its behaviour is unchanged. The server builds plain records with the same fields a sprite has and runs the same sweep. Blocking objects are: solid entities, locked `DoorLock` doors, living solid enemies, and painted collision tiles. Tiles are read as `engine.tilemap` reads them: the scene's inline Studio `tiles` grids, JSON tilesets (first gid, tile count, tile size), and the map's layer offsets. Each tile is a box of its tileset's tile size at the map-grid position, and a tile no tileset has blocks nothing, as in the engine. Three tests check that this is the engine's own collision: (1) the authority and `move_entity_with_physics` are stepped side by side and must agree every tick; (2) the engine's tile collision sprites, built headless, must equal the server's tiles for the room and for edited maps (an unknown tile id, a 16 px tileset); (3) a real-window test requires the window's tile sprites and object sizes to equal the server's. **Reused; no second collision engine.** |
| Combat rules: `engine.combat_model.resolve_attack`, `Combat`, `Health`, `DropTable` | Server | Damage goes through `resolve_attack`, as single-player's `Health.apply_damage` does, including invulnerability. The player's `Combat` settings give damage, range, hitbox size and cooldown (seconds rounded up to ticks). The enemy's `Health` gives max and starting HP. As `Health` does, those can also come from the entity's own top-level fields. `DropTable` is rolled with its normalisation, seed and draw sequence (a roll, then a quantity, per drop), and a test compares that with the behaviour's own result. **Reused rules; adapter for the hitbox** (below). |
| Behaviours and interactions: `engine/behaviours/*`, `engine.interaction` | Server reads definitions; the client keeps presentation only | The server never instantiates behaviour classes. It reads their authored settings: `PlayerController.speed`, `Combat`, `SwitchInteract` (`event_id`, `one_shot`), `DoorLock` (`unlock_event`, `starts_locked`), `Health`, `DropTable`. A test keeps the server's defaults equal to the classes' `PARAM_DEFS`. Levers are chosen by `engine.interaction`'s rule: only a lever with a picture can be used; it must be within 72 px (or a smaller positive authored `interact_radius`); not behind the player beyond contact distance; ranked by priority, then facing, then distance, then id. On clients, every behaviour except `Animator` is removed after load. The local avatar also keeps `CameraFollow`. Nothing local can arbitrate a shared outcome. **Adapter.** |
| Camera and rendering: `GameWindow.on_draw` (engine/game_runtime/tick.py), `CameraFollow`, `camera_controller` | Client | Each frame the client places what the snapshot says, runs `scene_controller.update` (Animator, the local avatar's `CameraFollow` with the room's authored settings), updates lighting, and calls the ordinary `on_draw`. Positions on the wire are scene coordinates; the moving camera is entirely the client's. The server imports nothing from the renderer. **Reused.** |
| `GameStateController`, event bus, input: `engine/game_state_controller.py`, `engine/events.py`, `engine/input_controller.py` | Not part of shared play | The client never calls `GameWindow.on_update`. The window's input map, quests, flags, saves, menus and event dispatch stay idle. Its key handler takes the keys first. A lever's event is never put on a local bus. Objects gated on flags (`require_flags`/`forbid_flags`, `show_when`, `ConditionalActivator`) are refused, because a shared room has no flags. |
| Scene transitions: `SceneTransition`, `scene_flow.request_scene_change` | None | One room per server process. Transition objects are scenery on the server and lose their behaviour on clients. |
| Save/load: `engine/save_manager.py` | None | Room state lives in the server's memory only, as in N4. |

### Authority rules the server enforces

- **Ownership, ordering and quotas.** These are N4's: inputs are tied to the connection's entity and to increasing sequence numbers, with bounded frames and backlog. The frame rate is limited by N4's token bucket (README, Protocol version 2): it refills at 40 frames a second up to a burst of 60, and a new session may send 8 at once. A replayed sequence number neither steers nor acts. A spent resume credential is refused.
- **Movement.** Each component of the direction is -1, 0 or 1. Diagonals are normalised, as `PlayerController` does. Speed is `PlayerController.speed`, divided across 20 Hz ticks. Input expires after five ticks. Positions stay within ±100,000 px, the limit clients accept, on maps without walls at the edge.
- **Lever.** A lever is chosen by the interaction rule above. A one-shot lever works once, for everyone. A gate can only change from locked to open. Players are resolved in entity-id order, so two players pulling in the same tick give one activation.
- **Attack.** An attack is a `hitbox_size` square, `range` ahead of the player in the direction of the last move, tested against each living enemy's collider shape. Two hits in one tick on a dying enemy: the second finds it dead (`resolve_attack`'s rule). Cooldown is counted in ticks.
- **Loot.** A drop appears when an enemy with loot dies. The first `take` within reach claims it, in entity-id order. The loot exists exactly once. Under N4's rule, an offline holder's character keeps it for 600 ticks. If the holder resumes in time, the loot follows; if not, it is lost and stays reported as held by nobody.
- **Disconnect.** Leaving clears the latched action and movement. An action sent just before disconnecting has no effect. The character comes back with a new entity id.

### Wire changes

The join, welcome, resume and quota rules are N4's (now protocol version 2). Hosting a scene changes two messages:

- **`input`** may carry the action `use`, and diagonal directions.
- **`scene_state`** replaces `state`. It carries:
  - `tick`
  - `scene` (the identity)
  - `players` as `[entity, x, y, facing, elevation, floor]`, with scene coordinates rounded to 0.01 and facing 0–3 (right, up, left, down); clients don't use facing yet. `elevation` (px) and `floor` (the collision world's floor id, `"ground"` for its ground) are where the server stands the body in an HD-2D room; a 2D room sends `0` and `null`. Clients place avatars there, refuse rows their own collision world contradicts, and never send either (protocol version 2, M3-2)
  - `open` (ids of unlocked doors)
  - `used` (ids of used levers)
  - `enemies` as `[id, hp]`
  - `drops` (ids of enemies whose loot is on the ground)
  - `loot` as `[id, holder]` (holder is null while offline)

A room holds at most 32 networked objects. At load the server also builds the largest snapshot the room could ever send, and refuses the room if that would not fit in one 8 KiB frame (for example, because of long ids). The co-op room's largest real snapshot, with eight players, is 367 bytes.

## Code that changed outside `mesh_net/`

- **engine/physics_model.py and engine/physics_runtime.py.** The collider-shape helpers moved, unchanged, and `physics_runtime` keeps their old names. Nothing else in the engine, Studio, the scene format or saves changed.
- **pyproject.toml.** Ships `mesh_net/coop/*.json`.
- **Tooling.** `tooling/make_coop_scene.py` (the room's build) and `tooling/net_scene_probe.py` (the hidden-window test driver; checkout only, like N4's).
- **Tests.**
  - `tests/test_mesh_net_scene.py` (new)
  - a two-window test added to `tests/test_mesh_net_gpu.py`
  - the wheel test's package list and an installed co-op run in `tests/test_wheel_bundles_engine_data.py`

`mesh_net.demo` gained hooks used by the scene client: pluggable validators, a status line, and an arena factory. The disposable project moved into `mesh_net.scene_room.disposable_project`, with no behaviour change to the N4 demo.

## Refused at load (never simulated differently)

- **HD-2D rooms**, meaning any `settings.hd2d` value: their floors, heights and ramps (`engine.hd2d.world`) are not reproduced.
- **Collision tiles the authority cannot read as the engine does:** a collision layer kept only in the map file, a missing or non-orthogonal map, a missing or TSX tileset, a tileset without a picture, its size or a tile count. Studio writes every painted layer into the scene inline and uses JSON tilesets.
- **Blocking objects and levers whose drawn size is unknown without Arcade:** frame-list animation (`animations`/`sprite_sheet`) without a box or circle collider, an unreadable picture, an Animator clip without a frame size. Animator-driven pictures use their starting clip's frame size, and plain pictures use the image size (Pillow).
- **A player template without a sized box or circle collider.** Studio characters start with an auto footprint. Arcade's alpha-trimmed hit boxes, which single-player uses otherwise, cannot run without Arcade.
- **Objects gated on game flags** (`require_flags`/`forbid_flags`), and **rooms whose largest snapshot would not fit one frame.**

## Not covered (shared play leaves them out)

- Players do not block each other. All players spawn at the template's position.
- The enemy does not move or fight back. `EnemyAI` and other gameplay behaviours are scenery to the server. Patrols, chasing, projectiles, triggers, dialogue, pickups, quests, transitions and inventory have no multiplayer contract.
- E only ever reaches levers and drops. In single-player, a closer or higher-priority NPC or sign would take that E press instead.
- When `Combat.damage` is not set, single-player uses the player-stats attack value; the authority uses the default 1.0. Studio writes the setting when the behaviour is added, as in the co-op room.
- The client hides an opened door and a dead enemy by making the sprite invisible. That suits objects with pictures, like the co-op room's.

## Differences from single-player found on the way (not changed by N6)

1. **A `DoorLock` door stays solid after it unlocks in single-player.** `DoorLock._update_collision` writes `entity.properties["solid"]`, which no collision code reads. The networked gate stops blocking when opened, which is what the behaviour's own comments intend.
2. **Single-player `Combat` aims at `sprite.angle`, or at `change_x/change_y`, which `PlayerController` never sets.** So a player's hitbox always appears to the right. The authority aims along the last movement direction.
3. **Single-player `Hitbox` overlap uses Arcade hit boxes.** For pictures without a collider, those are alpha-trimmed. The authority uses each enemy's collider shape (the co-op bandit's auto footprint).
4. **`project_ops.add_behaviour` on a prefab instance writes a `behaviours` list that replaces the prefab's when it resolves.** Adding `Combat` to an unexpanded player reference drops `PlayerController`. The generator edits the expanded player, as Studio does, so it is unaffected. Whether any Studio path calls it on other prefab instances is unverified.
5. **The client does not update the bandit's `HealthBar` from server HP.** The scene UI registers a bar for the bandit, but the client removed the `Health` behaviour that bar reads, and the client does not feed it the server's HP. The caption shows the server's HP instead.

## Evidence

All on Windows 11 with CPython 3.13.3 and Arcade 3.3.3, at the branch head named in the PR.

| Check | Result |
|---|---|
| `tests/test_mesh_net_scene.py` (19 tests) | The room is a fresh Studio build, and the authority's defaults are the behaviours'. It runs without arcade, pyglet, `engine.game` or `engine.studio`. Identity and entity mapping are consistent, and the identity changes when the shared player or the map changes. Movement matches `move_entity_with_physics` tick for tick across 220 ticks. Tiles equal the engine's own for the room and two edited maps; a missing tileset is refused. One-shot use is observable: after re-locking the gate by hand, the one-shot lever no longer works, a reusable one does, and a replayed frame does nothing. A lever behind the player beyond contact distance is out of reach. A disconnect during an interaction has no effect. Two players kill the bandit, and loot is exclusive under a race and kept while offline. An invulnerable enemy takes no damage. Drops equal `DropTable`'s. Positions stay inside the wire's bounds. Inputs and snapshots are validated. Eight kinds of unsupported scene are refused. Two socket clients share the room, resume without a ghost or duplicate, and a spent credential is refused. The room loads as a single-player scene. |
| `tests/test_mesh_net_gpu.py::test_two_windows_play_the_studio_scene_together` | Two hidden `GameWindow` processes, a real loopback server and the real renderer. Both windows build tile collision equal to the server's and object sizes equal to the server's. Both draw both avatars where the scene camera projects them (pixel difference with and without avatars). The template is gone and only presentation behaviours remain. The camera follows. Movement stops at the locked gate. The lever opens the gate in both windows. Both players strike the bandit, and death, the drop and one owner of the loot are shown in both. Disconnecting and resuming gives one avatar per player in each window, and the loot follows the character. 21 s, together with N4's window test. The Extended `gpu` lanes run it on Ubuntu (xvfb) and Windows, because it is gated on `MESH_GL_SMOKE`. |
| Installed wheel (`tests/test_wheel_bundles_engine_data.py`) | The wheel carries the co-op files. In an isolated venv, from a scratch folder, the installed server hosts the room with its tileset and pictures from `share/mesh-engine`, loads no graphics, and two socket clients play it. One walks until the locked gate stops it at x 390.5. |
| Authority cost (8 players moving, 2,000 ticks, `perf_counter`) | Step: median 1.97–1.98 ms, p95 3.2–3.6 ms, maximum 3.8–4.3 ms, over two runs (the second while the full test suite was running). That is 4% of the 50 ms tick at the median. N4's arena takes 0.003 ms. Snapshot encode: median 0.034 ms, at most 367 bytes. Scene load: 0.28–0.32 s. These numbers are descriptive only; no CI threshold is set. Each move scans all 90 colliders, so a spatial index is the upgrade if rooms grow. |

## Rollback

Revert the N6 commits. Nothing persists: there are no settings, save data, scene-format changes or migrations. Studio is unaffected, and existing scenes load as before. If only the engine move must go, restore the helper definitions in `physics_runtime`. The only users of the new names are `physics_runtime` itself, `mesh_net` and its tests.
