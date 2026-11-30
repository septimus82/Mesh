# SurfaceFX: Phase 1 design

Status: proposed, awaiting review. No production code yet. Branch `feat/surfacefx` (from b7d32d1f).

SurfaceFX is an optional, cosmetic behaviour. A character that has it leaves dust, footprints and wet prints that
match the ground under its feet. The design adds one behaviour, one engine module, and a few call sites in code that
already exists. There is no new framework, no shader system, and no second terrain database.

## 1. Reuse map

| Existing system | Where | What SurfaceFX reuses |
|---|---|---|
| Behaviour registry, generic Studio form, add/remove/set ops, undo, save | `engine/behaviours/registry.py:157`, `engine/studio.py:2364-2421`, `engine/project_ops.py:365-461`, `engine/studio_project.py:458-466` | All of it, unchanged. SurfaceFX is an ordinary behaviour. |
| AI/MCP authoring | `engine/authoring.py:47-62` (`add_behaviour`, `set_behaviour_param`, `set_structure`) | All of it, unchanged. |
| Water presence | `engine/water.py:265` `inside`, `:296` `Body.place` (centre and level), `:1402` `bodies_of`; `engine/hd2d/world.py:477` `World.water_at` (rivers, bridge-aware) | The same tests WaterSurface and the river wading use, called once per footstep. |
| Water ripples, splash, step sound, `water_step` event | `engine/behaviours/water_surface.py:89-120`, `engine/hd2d/runtime.py:47-56` (`_wade`) | Left as they are. SurfaceFX draws nothing in water (section 5). |
| HD-2D contact floor | `engine/hd2d/world.py:374` `World.stand(x, y, z)` returns (elevation, floor id); `:244` `elevation_of`; `:232` `floor_near`; `:55` `STEP` | `stand` gives the floor at the feet at the character's own level. A probe on `stone_crossing.glb` gives `crossing/col_bridge_deck` at z=2 and `ground` below it at z=0. `floor_near` places each corner of a footprint. |
| HD-2D ground material | `engine/hd2d/terrain.py:49` `MATERIALS`, `:363` `Terrain.material_at` (already used by `engine/hd2d/scatter.py:270`) | The Studio terrain paint is the ground's surface type. |
| Per-structure cosmetic flag | `cutaway`: `engine/hd2d/settings.py:44-55,195-213`, `project_ops.set_structure` `:3708-3732`, Studio button `engine/studio_hd2d.py:2883-2886` | The exact template for a new optional `surface` field on a placed structure. |
| 2D tile metadata | `engine/tilemap.py:66-84` (`TilemapInstance.layer_data`, `tilesets`, `draw_layers`), `:101` and `:360-385` (`Tileset.tile_properties`), `assets/tilesets/starter.json` (already carries `layer` and `label` per tile) | A `surface` tile property, read from data already in memory. |
| Room registry, reset and release pattern | `engine/fire.py:82-100` and `engine/water.py:309-334`; `engine/scene_lifecycle_controller.py:347-348` (reset on every room load); `engine/game.py:1040-1051` (release on window close) | The same pattern for the room's marks. |
| Ground-level quad in HD-2D | `engine/hd2d/renderer.py:1204-1216` (blob shadow at feet z + 0.01 m), `:185` `SHADOW_FS`, `:1507-1517` (shadows drawn before billboards, blended, no depth write) | Same placement, depth state and draw slot for footprints. |
| 2D "on the ground, under the characters" slot | `engine/scene_controller_parts/rendering.py:86-88` (`water.draw_2d`) | The same slot for the 2D draw. |
| Fade curves | `engine/particles_core.py:264` `apply_curve` | Used for opacity fades. |
| Animation frame | `engine/behaviours/animator.py:190` `frame_index`, `current_state` | Read only, for the optional foot-contact frames (section 4). The Animator is not changed. |

**Not reused, and why.** `ParticleEmitter` / `ParticleManager` (`engine/particles.py`) particles have no elevation,
and an HD-2D room never draws them: `engine/game_runtime/tick.py:146-148` calls `hd2d.draw()` instead of
`particle_manager.draw()`. `engine/scene_particles.py` is stateless, looping GPU weather; it cannot spawn a puff once.

## 2. Smallest viable architecture

Three pieces:

1. **`engine/behaviours/surface_fx.py`**, the `SurfaceFX` behaviour, about 120 lines. It goes on the player prefab or
   an NPC. Each `update` it reads the feet position (`center_x`, `bottom`, as WaterSurface does), works out step
   timing (section 4), and on each step resolves the surface and adds marks to the room store.
2. **`engine/surface_fx.py`**, about 250 lines and importable without arcade:
   - the presets and `parse_surface_fx` (validation);
   - `surface_at(window, sprite)` (section 3);
   - the room store `Marks`: two `collections.deque(maxlen=CAP)` (prints, puffs) holding plain tuples, with a room
     clock;
   - `reset` / `advance` / `release`;
   - `MarkLayer`, one GL program and one fixed-size vertex buffer that draws in both 2D and HD-2D.
3. **Call sites**, about 12 lines:
   - `reset` beside `reset_water` (`scene_lifecycle_controller.py:347`);
   - `advance` beside `water.advance` (`tick.py:248`);
   - `release` in `GameWindow.close` (`game.py:1048`);
   - `draw_2d` after `water.draw_2d` (`rendering.py:88`);
   - two calls in `Hd2dRenderer.draw` (prints before the billboards, puffs after them, `renderer.py:1507-1518`).

**Each frame:**
1. The behaviour measures how far the feet moved.
2. The step clock fires: at most one step a frame, at most about 4 per second.
3. On a step it runs `surface_at` → the surface rule → `Marks.add_print` / `add_puffs`.
4. The draw builds at most CAP quads from the store's tuples. Age and alpha come from the room clock, and positions
   are worked out at draw time (a puff rises and spreads with time). No mark is simulated per frame.
5. Expired marks are popped from the left of the deque, which is time-ordered.

**Behaviour parameters** (generic Studio form; each defaults to the preset's value):

| Parameter | Type | Meaning |
|---|---|---|
| `enabled` | bool, default true | Off draws nothing. |
| `preset` | `standard` / `subtle` / `strong` | The starting values below. |
| `dust` | float 0–2, -1 = preset | Dust strength. 0 is none. |
| `footprint_lifetime` | seconds, -1 = preset | How long a print lasts. |
| `footprint_opacity` | 0–1, -1 = preset | How dark a fresh print is. |
| `wet_prints` | bool | Wet footprints after leaving water. |
| `stride` | px, 0 = auto, else 8-128 | Distance-fallback step length. Auto is 0.75 × sprite height (36 px for 48 px: about 4 steps/s at 150 px/s). |
| `contact_frames` | int array | Optional animation contact frames (section 4). |

A preset also fixes the fade start (70% of the lifetime), wet step count (6) and wet expiry (8 s); puffs live 0.3-0.6 s.

## 3. Surface detection

Surfaces: `dirt`, `sand`, `grass`, `stone`, `wood`, `water`, and optionally `snow`. Anything else, or nothing, is
`None`, and `None` draws nothing. An unknown 2D tile value is logged once per room; an unknown structure value is set
aside when the room loads (logged then, the room staying HD-2D: review B1) and refused by `set_structure`.

`surface_at` runs only on a step, never per frame, in this order:

1. **Water** comes first:
   - an active pond (`water.bodies_of`) where `water.inside(feet)` holds and the feet are not above the pond's level
     (`Body.place()[2]`, HD-2D only);
   - or, in HD-2D, a river: `World.water_at(x, y, z)`, which already returns None on a bridge deck.
2. **HD-2D, with a World:** `World.stand(x, y, elevation_of(sprite), 0, 0)` gives `(z, floor)`. If it returns None,
   there is no effect.
   - `floor == "ground"`: `terrain.material_at(x, y)` mapped as earth→dirt, mud→dirt, stone→stone, sand→sand.
     Unpainted or flat ground is an unknown surface: no effects. Its data can't be told apart from ground painted
     Grass, so painted Grass also gives none (Grass gives no dust and no prints anyway).
   - Otherwise the floor is `"<structure id>/<collider>"`. The answer is that structure's new optional `surface`
     field, or None. The id→surface table is built once per room from `renderer.settings.structures`.
   - `stand` is used, not the cached `mesh_hd2d_floor`, because only `PlayerController` and `FloorRoute` move through
     `World.move` (`player_controller.py:113-115`). Other NPC movers never refresh that attribute.
3. **HD-2D without a World:** the ground's material at the sprite's own elevation.
4. **2D:**
   - `scene_controller.tilemap_instance`: the cell under the feet;
   - the `draw_layers` with z < 0, from the top layer down;
   - the first non-empty gid whose tile has a `surface` property wins.
   - This is a few list lookups on data already in memory, with no file access.

**How creators assign surfaces**

| Where | How | Status |
|---|---|---|
| HD-2D ground | Studio's existing terrain paint (Earth, Sand, Stone, Mud). | Nothing new. |
| HD-2D structure | New "Ground type" cycle button in the structure panel, beside "See-through in play". It writes `settings.hd2d.structures[].surface` through `set_structure`, so undo, save and AI ops come for free. | New, minimal (the cutaway template). |
| 2D tiles | `surface` tile property in the tileset, the same channel as the existing `label` and `layer`. The starter tileset gains it on its ground tiles: Grass and Flowers → grass, Path → dirt, Stone floor and Cobbles → stone, Wood floor → wood, Sand → sand, Carpet → none. | Data only. Existing projects keep their old copy, so they are unchanged. Custom tilesets: see blocker B1. |

## 4. Footstep timing

- **Movement source:** the actual feet displacement since the last update, not `mesh_velocity`. A character walking
  into a wall, stopped by dialogue or turning in place has no displacement, so it makes no steps. This works the
  same for the player, NPCs, 4-way and 8-way characters, and diagonals: a diagonal is just a longer displacement
  vector, and its angle orients the print.
- **Distance fallback (default):**
  - `travelled += |d|`; a step fires when `travelled ≥ stride`, then `travelled -= stride`.
  - At most one step a frame, and `travelled` is clamped to below 2 × stride, so a hitch never makes a burst.
  - A fresh start begins at `stride / 2`, so the first step comes soon.
- **Contact frames (optional, the "real contact" source):**
  - The Animator has no frame events. The legacy `engine/animation.py:381` events reach the bus as `animation_event`
    (`animation_event_sink.py:24`), but Studio never authors them, they are keyed by name, and they arrive a frame
    late. So they are not used.
  - Instead, if `contact_frames` is set and the entity has an Animator, a step fires when the Animator's
    `frame_index` changes to a listed frame while the character is moving. Only the frame counts, never the clip:
    a directional turn keeps the frame (#778), so a turn on a contact frame is no second step.
  - The distance fallback stays armed as a safety net: no contact within 2 × stride forces one step.
- **Sudden stop:** no displacement means no step, and the remaining distance is kept. Dust fades out on its own.
- **Teleport** (a door, respawn or room load): a displacement over 64 px in one update resets the clock with no step.
  The behaviour is rebuilt on every room load anyway.
- **Speed:** `intensity = clamp((speed - 20) / 180, 0, 1)` px/s. The puff count per step is `round(1 + (3 + 4 × intensity)
  × min(1.5, dust))` (standard dirt 4-8, subtle 3-4, strong 6-12), and 0 at dust 0. Puff size and drift scale with intensity; each puff has its own size, place, life
  and drift (a repeatable jitter per step).
- **Side:** left and right alternate. Each print is offset ±4 px across the direction of travel.
- **Surface transitions, and entering or leaving water:** the surface is resolved at every step, so a transition
  takes effect at the next step. The first dry step after a step in water starts the wet trail.

## 5. Water de-duplication rule

**SurfaceFX never draws anything for a step that lands in water.** Ripples, splash pixels, the step sound and the
`water_step` event stay with WaterSurface (ponds) and `World.on_wade` (rivers), exactly as today. SurfaceFX only
records that the feet are wet. Duplicates are therefore impossible by construction, with no coordination needed.

One known effect: an NPC whose tag is not in the pond's `target_tags` gets no ripples. That is existing behaviour, and
the fix is to add the tag (see open question Q3).

**Wet trail:**
- Leaving water sets `wet = steps` (preset value 6).
- Each later dry step on dirt, sand, stone, wood or snow adds a wet print: darker and cooler in tint, at opacity
  `opacity × wet / steps`. Then `wet -= 1`. Grass takes no wet prints.
- Wetness also ends 8 s after leaving the water.
- It lives only on the behaviour instance. It is never saved and never changes the terrain. (What is saved, as for
  `cutaway`: a save slot keeps the room as authored, so a structure's `surface` and the SurfaceFX settings are in it;
  no mark, wetness or step state ever is.)

## 6. Rendering

- **Footprints** are small flat quads, about 0.22 × 0.12 m (7 × 4 px), rotated to the direction of travel.
  - HD-2D:
    - Each corner's z is `floor_near(world, corner, contact_z)` plus 0.01 m, as the blob shadow uses.
    - If any corner differs from `contact_z` by more than `STEP` (a deck edge, a ledge), the print is dropped. A
      print is never stretched down to the ground below, and never floats.
    - The corners are fixed when the print is made, never per frame.
  - 2D: z = 0.
  - Prints are drawn before the billboards, with depth test on, depth write off, and blending. So characters always
    cover them, structures in front hide them, and the cutaway's discarded pixels show them.
  - The fragment is a soft ellipse snapped to the art's 32 px/m texel grid, with `f_emit` written as `SHADOW_FS`
    does, so bloom, haze, grade and depth of field treat it like the ground.
- **Dust puffs** are small, squat billboards about the foot (3-6 px across, up to 10 px from the foot, rising at most 8 cm, drifting back and to the sides),
  drawn after the billboards with depth test on, depth write off and blending. Their colour is the preset's dust
  tint × the room's light, as the prints are (review N1: no glowing prints at night). The renderer already works out that light for weather (`renderer.py:1523`,
  repeated at `:1824` and `:1872`); it becomes one small helper all three use.
- **2D:** one call after `water.draw_2d` draws prints and puffs, on the ground and under the characters, through the
  same `MarkLayer` with the 2D camera matrix, as `water._draw_2d` does. Puffs under the feet are a deliberate
  simplification (see the risks).
- **Caps and pooling:**
  - Per room: `MAX_PRINTS = 160`, `MAX_PUFFS = 128`. These are the deques' `maxlen`: the oldest gives way, as
    `water.MAX_STEPS` does.
  - One vertex buffer sized for the caps is made once and rewritten each frame: nothing is allocated on the GPU per
    frame. On the CPU a frame with marks builds a new Python list (at most 288 quads, about 41 KB) and one array copy
    of it; a frame with none builds nothing.
  - 160 prints: the player and two others walking at the default speed with the strong preset's 10 s prints make
    about 126, so theirs fade before the cap takes any (a fast test walks it).
  - At most 2 draw calls a frame, and none when the store is empty. The layer is never created in a room where
    nothing has stepped.

## 7. Studio integration

| Need | Path | Status |
|---|---|---|
| Add or remove, enable, preset, dust, lifetime, wet prints | The generic Behaviours tab (bool → On/Off button, float/string → text box) plus a `GUIDES` entry ("Footstep effects": basics `enabled`, `preset`, `dust`, `footprint_lifetime`, `wet_prints`). | Exists. |
| A bad preset or value is refused | A three-line `parse_surface_fx` hook in `set_behaviour_param` (`project_ops.py:445-460`), as for SoundEmitter and WaterSurface. | Minimal addition. |
| Undo, save, ownership | `Project.edit_scene` → snapshot undo → `Project.save(owner=)`. On the player, the behaviour saves to `assets/prefabs.json` (shared player). | Exists. |
| See it while play-testing | F4 play installs the unsaved documents and loads the room (`studio.py:1150-1171`). `update` never runs while editing, so no marks appear in edit view. | Exists. |
| Structure surface | `surface` on Structure plus parse (`settings.py`), `set_structure(surface=)`, and a cycle button. | Minimal addition. |
| AI | `add_behaviour`, `set_behaviour_param`, `set_structure` are already in `EDIT_OPS`. | Exists. |

**Blockers and gaps:**
- **B1 (gap, not blocking):** Studio cannot edit a tile's properties. A 2D project with its own tileset sets
  `surface` in Tiled or in the tileset JSON. The starter tileset is covered. The smallest fix, if wanted, is an
  `ops.set_tile_property` plus one row in the tile palette (project-wide tileset file, outside room undo).
  Proposed: defer.
- **B2 (cosmetic):** no dropdown widget, so `preset` is a validated text box.

## 8. Lifecycle, budgets, performance

- **Cleanup:** `surface_fx.reset(window)` on every room load (the same call site as water and fires) empties the
  store and releases the layer's GL objects. Project switch, Studio play, stop and edit reloads, Continue and new
  game all load through `scene_lifecycle_controller.load_scene`. `GameWindow.close` releases the layer while the
  context still exists.
- **Memory:** at most 224 tuples plus a buffer of about 224 × 4 × 9 floats (about 32 KB), and 1 program.
- **Per-frame CPU:** per character, one subtraction and compare; a step adds 1–3 dictionary lookups or one `stand`.
  The draw is one buffer write and at most 2 draw calls. No file access ever happens on the update or draw path.
- **Budgets:** the layer reports `draw_calls` and `gl_objects()`. The tests assert the counts stay within the caps,
  draw calls stay at 2 or fewer, none are added when disabled or empty, and GL object counts stay level across room
  changes (as `test_water_gpu.py:80` does).
- **No timing benchmarks are added.** CPU heat on the owner's machine rules them out, and the counts are the
  contract.

## 9. Test plan

Each new test is marked. Fast and unit tests import no arcade.

**Fast** (`@pytest.mark.fast`, `tests/test_surface_fx_fast.py`, about 12 tests):
- Step clock: straight line, diagonal, stop, turn in place, teleport reset, hitch clamp, speed → puff count, contact
  frames with a fake Animator, and the safety net.
- `surface_at`:
  - a 2D fake `TilemapInstance` (top layer wins, no property → None);
  - a headless `build_world` on `tooling/hd2d_assets/stone_crossing.glb`: deck with surface `wood` → wood, under the
    deck → the ground's material, an unset structure → None;
  - painted terrain;
  - a pond, a river (`water_at`), and a bridge above the river (not water).
- Wet trail: fading opacities, no prints on grass, expiry.
- Caps (deque eviction), expiry pruning, corner conform and drop at an edge, `enabled=false` makes no marks.
- `parse_surface_fx` refusals; `set_structure(surface=)` round trip and refusal.

**Integration** (`@pytest.mark.integration`, hidden real window via `tests/_real_game.py`):
- A `SurfaceFX` row in `tests/test_picker_behaviour_contract.py`: a 2D room of starter Sand and Path tiles. Walk the
  player: prints and puffs are in the store with the right surfaces, and none while standing.
  - Persistence rule `AGAIN`: leaving the room and coming back starts empty; a save and load keeps nothing.
- One wiring test that `load_scene` resets the store (room transition and project switch share it).

**GPU lane** (`tests/test_surface_fx_gpu.py`, a module gated on `MESH_GL_SMOKE`, so conftest marks it `gl`):
- Uses one module-scoped `HiddenGame` (`tooling/hd2d_demo.py:110`) and a study module `tooling/surfacefx_study.py`
  that returns dicts, as `tooling/m19_water_study.py` does.
- 8 tests:
  - **A dust:** walking on earth-painted terrain gives puff pixels near the feet; after the puff life with the
    character still, there are none.
  - **B water:** walking through a pond increases `water_steps` (WaterSurface), and SurfaceFX adds 0 marks inside.
  - **C wet prints:** stepping out onto stone gives 6 wet prints, opacity strictly decreasing, then none after expiry.
  - **D bridge and stairs:** over `stone_crossing` with deck `surface: wood`, print z equals the deck elevation; a
    print in shot shows pixels on the deck and none on the river bed. A print behind a wall is hidden (solid-pass
    mask). The stairs give a monotone z.
  - **E disabled:** `enabled=false` and no behaviour give a pixel-identical frame, an empty store and the same
    `draw_calls`.
  - **Diagonal:** print angle within 45° ± 5°.
  - **Budgets:** forced steps stay within the caps, at most 2 draw calls, and GL objects stay level over 3 room
    changes.
  - **2D path:** a 2D room renders print pixels under the character.
- That is 8 of the about 20 headroom. The gpu floor (625) may need bumping in the same PR under the 5% contract
  (`tests/test_test_lanes_contract.py:166-186`).
- **Acceptance lane: no tests added** (floor 22, 0 headroom).

**Export:** no new test. The module ships in the package, and the starter tileset's `surface` properties are covered
by one fast test that every starter ground tile has a valid `surface`. The existing installed-export acceptance still
runs.

**Contract updates in the same PR:**
- `_BUILTIN_MODULES`;
- `_SAVE_EXEMPT` ("cosmetic; transient");
- the docs freshness count 67→68 (`tests/test_generated_docs_freshness_contract.py:23`), with `docs/behaviours.md`
  regenerated;
- `mesh_net/behaviours.json` regenerated (`tooling/write_net_behaviours.py`);
- no event-bus subscription, so the removal contract is untouched.

## 10. Risks and unknowns

1. **An unrelated prerequisite gap (stated plainly):** `ParticleEmitter` and the built-in hit, collect and death
   effects are never drawn in HD-2D rooms (`tick.py:146-148`), and nothing documents it. SurfaceFX does not depend on
   them (it has its own layer), but HD-2D games silently lose those effects today. I recommend a separate issue; I am
   not fixing it here.
2. **Unpainted HD-2D ground is an unknown surface** whatever its texture, so a flat dirt-textured room gives no dust
   until it is painted Earth (decided: Q1).
3. `contact_frames` reads the Animator's `frame_index` and `current_state`, which are public attributes but not an
   API. A fast test pins the contract.
4. **2D puffs are drawn under the characters** (one hook). If they look wrong, a second call goes beside
   `particle_manager.draw()` (`tick.py:153,163`).
5. **Soft alpha prints in a pixel-art engine:** the fragment is snapped to the texel grid; the look still needs the
   owner's review.
6. **The lane floor** may need a bump (see section 9).
7. Multiplayer clients run SurfaceFX locally only, for local entities. No sync, by scope.

## 11. Proposed commit sequence (Phase 2)

1. `engine/surface_fx.py` pure core (presets, parse, step clock, `Marks`, `surface_at` for 2D and HD-2D) plus the
   fast tests.
2. The `SurfaceFX` behaviour plus registry and contract updates (`_BUILTIN_MODULES`, `_SAVE_EXEMPT`, docs count,
   regenerated docs and net catalogue) plus the `set_behaviour_param` validation hook.
3. The structure `surface` field: settings parse, `set_structure`, the Studio cycle button, and tests.
4. Starter tileset `surface` properties plus their fast test.
5. `MarkLayer` GL drawing plus the lifecycle hooks (reset, advance, release, the 2D draw, the two renderer calls).
6. The `GUIDES` entry plus the picker contract row and the load-reset wiring test.
7. The GPU study and `tests/test_surface_fx_gpu.py` (A–E, diagonal, budgets, 2D), plus a lane-floor bump if needed.
8. A docs note in `docs/hd2d_preview.md`: how to assign surfaces.

## Decisions (coordinator review, 2026-11-30)

The design was approved as written, with these answers: Q1, unpainted ground is an unknown surface, no room-level
field; Q2, per placement; Q3, no, creators add the tag (documented); Q4, B1 deferred, with the tile property
documented for hand editing; B2 accepted. Leave the HD-2D ParticleEmitter gap alone.

## Phase 2 deviations from this design

- Prints lie **5 cm** above their floor, not 1 cm. At the HD-2D long lens's distance (about 100 m), 1 cm was at the
  depth buffer's precision: prints sank into a deck and flickered on the ground.
- Prints are crisp pixel ovals (alpha constant inside, a lighter rim) and puffs stay soft, so a 2D room uses two draws
  (prints, then puffs), not one. The cap of two draws a frame holds in both kinds of room.
- The final sizes and colours were set from hidden-window evidence: prints 0.32 x 0.22 m, darker; wet prints fade from
  a dry print's strength to half of it; dust is paler than its ground and bigger (puff life 0.6 s).
- Commit steps 1 and 2 were merged into one commit, so every commit stays green under the registry contracts.
- `engine/surface_fx.py` came to about 500 lines with its docstrings, against the 250 estimated.

## Review round 1 changes

- **B1:** a structure `surface` this engine doesn't know (say "Wood", or a later engine's "mud") is set aside on a
  lenient load. That structure gets no surface, `Hd2dSettings.surface_error` keeps the reason, the runtime logs it once
  when the room loads, and the room stays HD-2D. `set_structure` (authoring) still refuses it.
  - Forward compatibility, documented only: a project that sets a structure's `surface`, opened in an engine older than
    this change, meets that engine's refusal of unknown structure keys, so the room is drawn 2D there. `cutaway` had the
    same situation when it was added.
- **S1:** a pond wets the feet by the World's own rule. A floor from a body's height under the pond's level to 5 cm
  over it is wet (`World.excess`); for a pond whose shore is the sculpted ground, any floor under its level is.
- **S2:** a print corner with no floor under it (deep water, past the world's edge) drops the print.
- **S3:** the layer's geometry is flushed on release.
- **S4:** the auto stride is 0.75 × height (it was 0.33, about 9 steps a second), and the print cap is 160 (it was 96).
- **S5:** contact frames count frame changes only, never a clip change that keeps the frame.
- **N1:** prints are lit as the puffs are.
- **N2:** the 2D draw catches the GPU's refusals as the renderer does: off in that room, logged once.
- **N5:** the shortest stride that can be set is 8 px.
- **Dust look:** each step raises 4-8 small, squat puffs at the standard preset (3-6 px across, under 0.6 s, rising at most 8 cm, apart),
  each with its own size, place and drift, mostly back from the way it walks, bigger and quicker with speed. This
  replaces 1-4 large round puffs, which read as bubbles.

## Open questions for the owner (answered above)

- **Q1:** Should unpainted HD-2D ground stay "grass" (nothing happens), or should a room get a one-field "ground
  type" (`settings.surface_fx_ground`) for unpainted ground? The default proposed is grass, with no new field.
- **Q2:** Is a structure's surface set per placement (the cutaway precedent, proposed) or per catalogue model (one
  setting for every copy, but a project-wide file outside room undo)? Some structures mix materials, such as a stone
  stair and a wooden deck. Collider names already tell the floors apart, so a per-collider override could come later.
- **Q3:** Should SurfaceFX also ripple water for characters a pond doesn't target, by calling `water.add_step` itself
  only when no WaterSurface or river would? This is proposed as no: creators add the tag.
- **Q4:** Is deferring B1 (Studio editing of tile properties) acceptable?

## Review round 2 nits

- The model catalogue's reimport impact report reads rooms leniently, as the runtime does, so a room with a ground
  type this engine doesn't know is still in the report.
- `engine.hd2d.world.floor_at` is the one floor rule: `floor_near` returns `z` where it finds none, and a footprint's
  corners drop the print there.
- `draw_3d` catches the GPU's refusals as `draw_2d` does: off in that room, logged once, the room drawn on.
- Standard dust is a little denser and larger: 4-8 specks a step on dirt. The dust setting scales the count and,
  slightly, the size, so the subtle and strong presets stay in proportion.
