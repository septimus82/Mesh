# HD-2D rooms draw the room's effect particles (#780): design

Status: implemented on branch `fix/780-hd2d-particles` (from `b7d32d1f`); this note was written before the code (Phase 1),
its decisions and the billboard nudge are recorded below.

## Root cause

`engine/game_runtime/tick.py:144-148`: an HD-2D room draws `hd2d.draw()` *instead of* the 2D world pass, and only
the 2D branches (`tick.py:153`, `tick.py:163`) call `window.particle_manager.draw()`. The manager still updates
(`tick.py:249`), so every `ParticleEmitter` particle and the built-in hit, pickup and death bursts
(`engine/particles.py:214-299`) are simulated and never drawn. `Hd2dRenderer.draw` (`engine/hd2d/renderer.py:1401`)
draws the scene's sprites, the weather (`scene_particles`) and campfire embers, but nothing reads the particle
manager. (`docs/reviews/m23b_campfire.md:11` noticed this but recorded it wrongly: it said the particles were drawn
over everything. In fact they're never drawn.)

## What the particles are

- `ParticleData` (`engine/particles_core.py:12`) holds `x, y` in **2D world pixels**. Each particle moves on its own
  (velocity, gravity, drag) and is never tied to its emitter. There's no local or `world_space` mode. The emitter adds
  its `offset` and spawn-shape jitter once, at spawn (`engine/behaviours/particle_emitter.py:215-246`).
- 2D draw: `ParticleManager` keeps one pooled arcade `Sprite` per particle (`_sync_sprites`) with its texture (a
  `make_circle_texture` of size and colour, or a sheet frame), `scale_now` and `alpha_now`. It draws them in two
  SpriteLists, normal then additive blend, with the world camera. The colour is baked into the texture. Alpha fades
  are real translucency.
- Spawn sites: `events.py:37` (death, actor), `events.py:61` (hit, target), `projectile.py:189` (hit, target),
  `events.py:67` (pickup: the payload carries only the item's centre, plus the collector's name), and
  `ParticleEmitter.update` (its entity).

## How HD-2D places things

The mapping is 1:1 with the 2D map: metres = px / 32, X east, Y north, Z up. A character's billboard stands at its
**feet**: `(center_x, bottom)/32`, at `z = elevation/32`, where `elevation` is the entity's
`mesh_entity_data["elevation"]` px, kept current by `World.move` on stairs, platforms and bridges. The billboard is
`width` across along `cam.right()` and `height × stretch` tall in +Z, with `stretch = 1/cos(pitch)`
(`_sprite_quads`, `renderer.py:1204`). So a sprite pixel `v` px above its bottom edge sits at
`z = (elevation + v·stretch)/32`, and the tilted camera shows it in the same place it has on the 2D map. Blob shadows
use `SHADOW_FS`: blended, no depth writes. Weather and embers are drawn after the billboards and water, depth-tested,
with no depth writes. All of these go into `world`, the bloom MRT or the FBO, **before** the DoF, haze, grade and
bloom composite, so post-processing applies to them automatically.

Drawing the 2D pass over the finished 3D frame is not an option. The 2D camera is orthographic top-down and the HD-2D
camera is tilted and perspective, so the projections differ and depth is lost.

## Chosen approach: (a) a small translucent billboard per particle, inside the HD-2D pass

**Position rule ("a particle is a pixel of its emitter's billboard").** At spawn, each particle records its emitter's
feet line and floor: two new `ParticleData` fields, `base_y: float | None` (px, the emitter's `bottom`) and
`base_z: float = 0.0` (px, its `elevation`). They're used only in HD-2D, and they're not saved or networked. When
drawn:

- anchored: `(x/32, base_y/32, (base_z + (y - base_y)·stretch)/32)`. This is the same rule the billboard uses, so a
  hit spark at the target's centre shows mid-body, on the target's floor (ground, platform or bridge deck), and the
  burst looks as it does in 2D from the game camera.
- not anchored (`base_y is None`: particles spawned by third-party code): on the floor where the particle is,
  `ground_height(x, y)`, lifted by half its height.

The anchor comes from `particles_core.anchor_of(sprite)`, which returns `(bottom, elevation)` or `None`, read with
`getattr` so headless doubles keep working. `emit_hit_effect`, `emit_collect_effect` and `emit_death_effect` take an
optional `anchor=` sprite. The actor or target is passed at `events.py:37` and `61` and `projectile.py:189`. For a
pickup, `on_collectible_event` resolves the collector by name, as `on_damage_event` already does, because the
collector stands on the item. `ParticleEmitter` stamps its entity's anchor on each particle it spawns. The RNG order
is unchanged, so the determinism contracts still hold.

**Drawing** (`Hd2dRenderer.draw`, right after `_draw_fire_particles`, `renderer.py:1529-1530`, and only when
`solid is None and camera is None`):

- A new `ParticleManager.live()` returns `zip(system.particles, _sprites)`, the same texture, scale and alpha as 2D.
- The quads go through `self._sprite_texture(sprite.texture)`, the existing per-texture GL cache, which is already
  freed in `release()`. Each quad is centred on the point, `width` along `cam.right()`, `height·stretch` in +Z, and
  grouped by (texture, additive).
- **One small program**, the only new GL program: `PARTICLE_VS` is `SPRITE_VS` plus an `in_alpha` attribute.
  `PARTICLE_FS` computes `a = tex.a·v_alpha` (discarded under 0.004),
  `f_color = (tex.rgb·light_at(world, (0,-1,0), true), a)` and `f_emit = (0,0,0,a)`, the same contract as smoke. It's
  needed because `SPRITE_FS` is binary-alpha and depth-writing, so it can't show fades or additive blending. The
  program is built lazily on first use, so rooms with no particles pay nothing.
- Depth test on, depth mask off, blended. The normal range draws first, then the additive range with
  `ctx.blend_func = BLEND_ADDITIVE`, restored in a `finally`. Draw calls: one per texture per blend mode, usually 1-4.
- A second reusable dynamic buffer: `_upload_dynamic` gets a slot and format parameter instead of a copied twin. The
  `3f 2f 1f` layout can't share the sprite buffer.
- `gl_objects()` lists the program and the buffers, and `release()` deletes them, following the existing pattern.
  A `particle_draws` counter supports the tests.

**Occlusion.** The depth test against the frame's depth means structures, terrain, scatter and characters in front
hide the particles, and cutaway walls don't. Particles write no depth, so they never hide each other or a character.

**Not changed:** `tick.py` (the renderer reads `window.particle_manager` itself), the 2D path, saves, multiplayer,
gameplay, and Saltwake.

## Files and size (Phase 2)

| File | Change | ≈ lines |
| --- | --- | --- |
| `engine/hd2d/renderer.py` | shader pair, `_particle_quads`, the draw step, `_upload_dynamic` slot, release and gl_objects | 70 |
| `engine/particles.py` | `anchor_of`, `anchor=` on three emitters, `live()` | 25 |
| `engine/particles_core.py` | 2 fields | 3 |
| `engine/behaviours/particle_emitter.py` | stamp the anchor in the existing per-particle loop | 4 |
| `engine/game_runtime/events.py`, `engine/behaviours/projectile.py` | pass `anchor=` | 8 |
| tests (below) | | 180 |

That's about 110 production lines and about 290 lines in total.

## Test plan

- **Fast, headless** (`tests/test_hd2d_particles.py`, about 4 tests): the position rule (anchored on the ground and
  on a 1 m platform, drift, the unanchored floor fallback); `emit_*` with `anchor=` stamps `base_y` and `base_z`, and
  without it leaves `None`; `ParticleEmitter` stamps its entity, with its offset showing as height; the RNG sequence
  is unchanged.
- **GPU, hidden window** (`tests/test_hd2d_particles_gpu.py`, **2 tests**, gl-marked like `test_hd2d_runtime_gpu.py`,
  using `tooling/hd2d_demo.py`'s `build` and `HiddenGame`). Static magenta particles (`vx = vy = 0`, long life) are
  spawned through the manager and counted in `HiddenGame.draw()`, the final post-processed picture:
  1. Anchored to the Keeper on the outpost's 1 m platform: the centroid of the magenta pixels is within a few px of
     `last_vp` projecting the rule's point, and the count drops to 0 when the particles expire.
  2. The same particle in front of the outpost is visible (>0 px), and behind it is hidden (0 px). Leaving for the 2D
     room returns the live GL counts to the baseline (`_gl_counts`).
- Lanes: gpu +2 (within the ~15 headroom, no floor change); default +4 (no change); **acceptance +0**. Run
  `pytest -k lane_floor` with full collection before the PR (stacking with SurfaceFX).
- Regression: the existing `tests/test_particles_*`, `test_b04*`, `test_hd2d_runtime_gpu.py` and
  `test_hd2d_billboard_camera_gpu.py`.

## Risks

- **Below the feet line** (decided: question 1): the lower part of a burst lies on the emitter's floor towards the
  camera, `1/sin(pitch)` as far, so it shows where 2D shows it and never sinks in. Every particle's picture rests on
  the floor at least (half its height up), and an anchored one stands `PARTICLE_NUDGE` (0.1 m) in front of its
  emitter's billboard: in its plane, the billboard's depth (GL_LESS) would hide a hit spark on its target.
- DoF and haze apply to the depth *behind* a particle, because particles write no depth. Weather and embers behave
  the same way.
- Lighting: particles are lit like characters, so a night room dims them. A 2D room under its LightLayer does the
  same. Additive sparks don't bloom.
- CPU: one Python loop over the live particles a frame, 2000 at most (the system cap), the same kind of cost as
  `_sprite_quads`. Typical effects are 8-20 particles.
- Particles that outlive a room change (pre-existing, 2D too) show briefly in the next room.
- Studio's edit view doesn't draw them, which matches its 2D edit view (`studio.py:2709` draws no particles). Studio
  Play and exported games go through `tick.on_draw`, so they do.

## Conflict with the SurfaceFX branch

- `tick.py`: none. This fix doesn't touch it.
- `renderer.py`: SurfaceFX adds `from engine import surface_fx`, `sun_light()` after `elevation_of` (~1190), one
  draw before and one after the billboard loop, the weather-block `light` and `_draw_fire_particles`'s `light`. This
  fix's hunks are the shader constants after `SHADOW_FS`, `_upload_dynamic` and a new method after it (~1237-1253),
  `gl_objects` and `release`, and two lines after `self._draw_fire_particles(...)` at 1530. Unchanged lines separate
  every pair of hunks, so a textual merge should be clean. Still, test the combined tree before the second merge
  (#600/#601 lesson), because both change `draw()`'s call counts.

## Decisions (coordinator, after review of 04bbfc9b)

1. Below-feet offsets map onto the ground plane towards the camera: bursts never vanish into the floor.
2. Additive particles don't bloom, as in 2D.
3. The pickup burst is anchored to its collector.
