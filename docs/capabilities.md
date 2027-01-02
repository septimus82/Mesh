# What Mesh can do

One line per feature: what it does, how a game turns it on, its main limit, and where the full help is. Read this
before building a feature in a game's own code, or before saying the engine can't do something. If a feature is here,
use it; if it is missing or too limited, report the gap to the engine instead of rebuilding it in the game. Where
each feature's code lives, and who owns it: [architecture/subsystems.md](architecture/subsystems.md).

How to turn things on:

- **Studio:** Mesh Studio (`mesh edit`), the editor. Panels named below.
- **Look at the running game:** the MCP tool `debug_look` gives an AI a picture of Studio's play-test as the player sees it, 2D
  or HD-2D, with each object's id and box in it ([mcp_server.md](mcp_server.md)).
- **Let an AI play-test:** the MCP tool `debug_play_action` plays Studio's play-test with the player's controls. With `hold` a
  play-test the AI started stands still while it thinks, `until` ends an action when someone is hit, a conversation opens or a
  room changes, and `look` adds the picture. Any key of the person's lets the game run on ([ai_playtesting.md](ai_playtesting.md)).
- **Ask why a character does what it does:** the MCP tool `debug_inspect(entity_id)` tells, in Studio's running play-test, what an
  enemy, a walker or the player is doing and why, in words and numbers: why it stands still, why a blow missed or did nothing, when
  the next lands. A game's own behaviours appear by their plain fields, or in their own words if they have an `explain()`
  ([ai_playtesting.md](ai_playtesting.md)).
- **Look at a room being built:** `look_at_room` shows a room as it is being edited in Studio, unsaved changes included,
  through the game's camera at the player's start, an object, a structure or a spot; the same room gives the same picture.
  The person can turn both off for a project (Studio's AI panel, `ai_pictures` in `config.json`); the words still work.
- **Room edit:** a checked edit an AI or a script makes with `mesh author apply` (JSON in and out; `mesh author ops`
  lists every edit and its settings) or the MCP tool `apply_changes` (`propose_changes` to propose)
  ([mcp_server.md](mcp_server.md)); `apply_ops` is an older tool with its own operation types.
  Studio makes the same edits. Writing room JSON by hand skips the checks.
- **Behaviour:** add it to an object (Studio's **+ Add behaviour**, or the room edits `add_behaviour`,
  `set_behaviour_param` (replaces one setting as a whole), `set_behaviour_params` (adds the behaviour if missing and sets several; an object value is merged into the current one, so a partial patch keeps the rest), `remove_behaviour`). An older room whose objects share an id is refused everywhere (Studio's Delete and Copy too): `give_entity_new_id` (by the object's place in the room's list) gives one of them an id of its own. Every behaviour's settings are in [behaviours.md](behaviours.md).
- **Room setting:** a key in the room file's `settings` (HD-2D ones under `settings.hd2d`), normally set by a room edit.

tests/test_capabilities_catalogue.py fails when a behaviour, an HD-2D room key, or a room or project edit is added
without a line here.

## HD-2D rooms (3D world, pixel-art characters)

- **HD-2D room** - a 3D room of Blender models with sprite characters; `mesh new X --template hd2d_rpg`. Room setting
  `settings.hd2d`. Limit: models are static (no animated 3D characters). [hd2d_preview.md](hd2d_preview.md)
  A setting there that is wrong, or that this Mesh doesn't know (a newer one's), is left out by itself with a warning in
  the log and in Studio, and the room stays 3D; its file keeps it. `mesh validate`, an export and the online server still
  refuse it by name. A model file that is missing or broken still shows the whole room in 2D.
- **Structures** - placed `.glb` models with their collision and walkable floors: `settings.hd2d.structures`; room
  edits `place_structure`, `set_structure`, `remove_structure`. `cutaway` hides the part between camera and player
  (only the player is revealed). `surface` gives its floors a footstep ground type. `show_when` (set by `place_structure` / `set_structure`, null or `{}` clears: `{"require_flags": [...], "forbid_flags": [...]}`, as
  an entity's Show when) draws it, and collides with it, only while the flags allow, and follows them live and on load
  (a portcullis that rises, a village that burns: one structure each way); Studio shows it as authored. A
  character a change leaves unable to stand (a structure appears over it, its floor goes) is moved: a floor that goes
  drops it to the floor below, a structure that appears puts it on the nearest free spot at the same height (not
  necessarily the same connected floor), else at any height. That spot may be on the other side of a wall. It is the
  player and whoever has moved on the room's floors. Limits: not run online (a shared room with `show_when` is
  refused); lamps and fixtures attached to a structure ignore it; a malformed `show_when` fails the room's 3D (played in
  2D, like `cutaway`).
  **Moving structures** (a gate that rises, a cart that rolls): `move` on a structure,
  `{"to": {"x": m, "y": m, "up": m}, "seconds": s, "when": {"require_flags": [...], "forbid_flags": [...]}}`. The offsets are
  in METRES from where the structure is placed (its own x and y are pixels); `when` is a `show_when`'s; it goes there over
  `seconds` while the flags hold and back when they don't (a reversal goes on from where it is, at the same speed); a
  `move` without `when` moves only by a game's call, `engine.hd2d.movers.move_structure(window, id, x=, y=, up=, seconds=)`
  (all three left out: back to what its flags say; forgotten when the room is left or a save is loaded: only flags are
  saved). Its floors and walls move with the picture every frame, so a gate opens the way where its lower edge clears the
  head; routes, the minimap and who stands where take the new layout when the movement has ended. Whoever could stand
  where it is going and could not once it is there (alive, shown, anything that walks: judged by its feet, whatever its height,
  a guard that has not taken a step too; not a coin, a drop or a chest: under a closed gate they are there when it opens again)
  holds it where it is until they step out, so a coming-down gate waits for them, for ever if they never do (nobody is crushed:
  `structure_move_held` (`id`, `who`) is sent once for each wait, with one log line; listen for it, or lead people away first; a
  gate that must shut whatever happens: hide and show it); those already stuck in it are not waited for, and when a movement
  ends (or a room is entered or loaded with the gate shut on them) whoever cannot stand there is put on a free spot as `show_when` does, the player too, on the side of it they were on, and nobody while a cutscene runs (it may hold them in the air). Whoever walks, whoever the room has stood on a floor, and whoever has a person's behaviour (`Dialogue`, `Vendor`, `QuestGiver`, `NpcSchedule`, `SequencePlayer`) holds a gate; a pickup, a chest or a sign does not. People a cutscene left in a gate are put out once it is over. While a gate shuts, routes lead
  through it until it is down; a deck rising under somebody goes on while they shuffle their feet. Only a structure's OWN
  flags, when they change, take it back from a call; a frame of no length does nothing; `seconds: 0` goes there at once.
  A room entered or loaded with its flags set starts at the moved place: no movement, no events. That happens in the room's first update, so a frame drawn between loading and that update shows the structures at their places. `structure_move_started`
  (`id`, `to`) and `structure_move_finished` (`id`, `at`: "home", "moved" or "place") go to the event bus, one pair for each
  movement (finished is sent a frame after it is there, late while somebody is in the way, and not at all when the room is
  left meanwhile); a cutscene can `wait` the move's seconds. Away from its place a structure is drawn on its own (a few draw
  calls: keep the number that stay moved small), at its place it is batched with the rest; starting and stopping cost
  nothing, by a flag or a call. (`show_when` does: the first time each mix of shown and hidden structures comes up, the
  room's batches are made again, about a quarter of a second with a hundred structures; change it behind a fade.) Limits: no turning and nobody is
  carried (a lift or cart under someone holds once it has risen a step, so it never carries them off); a solid floor stays solid down to the ground
  when it rises (use an open deck, kind floor); a lamp (an entry of the scene's `lights`) never moves with it: a lantern that rises leaves its light where it was, and a lamp post's own lantern still lets its light out while it is drawn on its own; two structures pass through each
  other; not run online (a shared room with a `move` is refused); no Studio form yet; a malformed `move` fails the room's 3D like `show_when`.
  **Making one**: the room edits `set_structure` and `place_structure` take `move=` (null or `{}` clears), through
  `mesh author apply`, the MCP authoring tools and an AI's proposal, which Studio shows as "rises 3 m in 2 s when gate_open is
  set" and undoes like any edit. A part given merges into the move it has (`{"seconds": 5}` keeps its `to` and `when`; a list
  replaces whole; to take a part out, clear the move and give it whole again). It is checked in the settings' own words
  (metres). Example: `{"op": "set_structure", "structure_id": "gate", "move": {"to": {"up": 3}, "seconds": 2, "when":
  {"require_flags": ["gate_open"]}}}`. A `move` with no `when` moves only by the game's call; an empty `when` holds always, so it stands at its
  moved place from the start. What checks what: the room edit refuses a malformed `move` (the settings' own words), and
  `mesh validate` warns of a move whose offsets are all 0 metres; nothing checks that a flag a structure waits for is ever set
  (the game's own code sets flags too, so such a check would often be wrong).
- **Model sources** - the model catalogue, Studio's model picker and `place_structure` use the project's own `.glb` files;
  any folder holding `bundle_manifest.json` (an exported build kept inside the project) is never a model source, and a
  model there is refused; `mesh doctor` warns for a room's structure that already points into one. The catalogue notes
  where a model was imported from relative to the project, or as `~/...` under the person's own folder.
- **Room size** - grow a flat HD-2D room east and north up to 256 m: `expand_hd2d_room`.
- **Gameplay camera** - long-lens follow camera clamped to the room: `settings.hd2d.camera` (pitch, fov, distance,
  height, ortho, follow, bounds, view_scale); Studio **Camera and sun...**; room edit `set_hd2d_camera` (presets
  outdoor, indoor, close, wide; view, pitch, fov, height, bounded, ortho, view_scale).
- **Character size** - `settings.hd2d.body_scale` (0.5 to 3, default 1: no key): the room's characters are that many times
  the engine's size, for a game drawn bigger than the base (the same 32 px a metre, taller people). The step they climb
  (0.35 m), the height they stand under a deck (1.5 m), the water they wade (0.5 m), the wall height a sound can't pass
  (1.5 m) and how far the player reaches to talk (72 px) are all times it: 1.65 gives 0.5775 m, 2.475 m, 0.825 m and
  118.8 px. An object's own `interact_radius`, attack reach, speeds, the camera, sprite sizes, campfire and river limits and
  2D rooms don't follow. A value outside the range is refused when saving and checking; in play it counts as 1 with one
  logged reason (never a 2D room), and the online server refuses such a room. A save loaded into a room whose size isn't 1,
  with the player where they no longer fit, puts them on the nearest free spot they could have walked to when it was saved (straight line, same floor, no wall,
  solid, ledge or deep water between, within 10 m, never up on a deck above); none: they stay, one warning (never on a door
  or respawn); companions and enemies who no longer fit are put on such a spot when they first walk, or, where there is
  none, on the nearest free one. A loaded player on a kerb they can't step off at a size under 1 (under 10 m2 to walk on) is
  put beside it; a wall or a rail too high for their own step keeps them in. Studio **Camera and sun...** > Character size (it names the project's other HD-2D rooms with another
  value); room edit `set_body_scale` (one call a room; a batch can name many). A game that sets
  `PlayerController.INTERACT_RADIUS` itself keeps its number (E and R use it; the interaction prompt still shows the engine's reach times the size).
- **Bigger window, more world** - `settings.hd2d.camera.view_scale`: `"fixed"` (default: every window shows the same
  view, scaled up) or `"window"` (per room: a window H pixels tall shows H / 720 times as much of the world, at the
  pixel density a 720-line window shows the authored camera: at the focus, sprites keep their 720-line size).
  Height-driven: a wider screen also shows more across (3440x1440: 2x the 720 view up, 2.7x a 1280 one across).
  Picking, the follow and its bounds, the cutaway, haze, depth of field and bloom (blur and glows keep their size in
  the world), and weather (its box repeats across and deep to fill the window, wider than 16:9 more across) follow
  it; a backdrop without a `span` widens to fill the window. A perspective lens stops widening 1 degree short of the
  horizon (default `fov` 30 at `pitch` 32: about 1610 lines; the template's `fov` 12: about 3800); a taller window
  then scales that view up. Once its top edge is within 12 degrees of the horizon (default lens: from about 980
  lines; the template's: about 2230) the follow fits the room to that 12-degree lens instead of the real picture, whose
  floor runs off hundreds of metres: big rooms are still followed, with sky past their far edge, and the player is
  never held at the picture's top edge; a little of the area nearest the camera (south of the room) can show too
  (default lens, player at the south edge: about 0.5 m at 1080 lines, 1.8 m at 1440; the template's: only above
  about 2230). Cost, measured on one desktop GPU (RTX 4070): no measurable frame-time cost, but at 4K a window room's
  bloom chain has about 9x the texels of a fixed room's and its rain is drawn up to 9 times, so on a lower-end or
  integrated GPU prefer `"fixed"`. Limits: a small room (an interior) reaches its bounds sooner and shows the
  `sky` colour round it, so leave it `"fixed"` there; a room smaller than the picture is centred in floor metres, not
  on screen, and the far floor is foreshortened, so in a very tall or big picture a small room sits high with sky
  below it; Studio's
  editing view and its camera **See it** show the authored (720-line) view; the light budget is unchanged (the
  room's first 8 lamps, then the campfires nearest the camera; the 16 nearest campfires smoke), so in a big window a
  fire at the edge can show without its light or smoke.
- **Sun, ambient, sky** - `settings.hd2d.sun`, `settings.hd2d.ambient`, `settings.hd2d.sky`; room edit
  `set_hd2d_sun` (presets morning, noon, evening, overcast, night).
- **Light changes while a room is shown** - game Python `engine.hd2d.runtime.set_hd2d_light(window, seconds=...,
  sun=, sun_color=, sun_intensity=, ambient=, ambient_color=, sky=, lamps=, post=, haze=, reset=)` eases the shown
  HD-2D room's light there on the game clock (stops while paused; values as `settings.hd2d` writes them; `lamps`
  scales the room's lamps; `reset=True` goes back to the room's own light, named keys excepted); `post` and `haze`
  switch at once. Runtime only: not saved, the next room or a load shows its own light. Lamp heads keep their glow.
  No room edit, cutscene or dialogue action.
- **Distant backdrop** - a panorama picture behind everything, in place of the sky colour, as if infinitely far and
  fixed to the world: turning the camera scrolls it, tilting it moves it up or down, moving it never shifts it; hard
  pixels, square on screen. `settings.hd2d.backdrop`: `image`; `span` (degrees round the camera its width covers,
  repeating; default the room's game camera's view across a 16:9 screen); `horizon` (optional: the picture's row on the
  world's horizon, 0 top, 1 bottom, beyond allowed; default its middle row at the game camera's view centre); `tint`.
  Room edit `set_hd2d_backdrop` (`image` None: off). With the defaults a 16:9 picture's width fills the game's screen
  and its height all but slivers at the top corners and bottom edge (1-4% of the screen at the presets): draw it
  3:2 to cover the screen; make
  it about as wide in pixels as the game's screen for 1:1 pixels. Its middle faces north (the game's camera). A camera
  tilted up at run time (a reveal) sees it lower on screen, the sky colour above it: draw it taller than 16:9 (it
  grows up and down from its middle row) or use `horizon` for that. The sky colour
  shows above, below and through it. Not hazed (blurred by depth of field as the farthest thing), graded; unlit, never
  glows. One layer. Shared (online) rooms draw it too. Not in Studio's panels (room edit only).
  [engine/hd2d/backdrop.py](../engine/hd2d/backdrop.py)
- **Shadows** - sun and lamp shadows: `settings.hd2d.shadows` (on by default), `settings.hd2d.shadow_resolution`
  (1024/2048/4096); room edit `set_hd2d_shadows`. More than 2.5 m above everything the room is built of, things still cast
  a sun shadow but may receive none (the crowns of very big scattered trees).
- **Ground: sculpt, paint, edges** - `settings.hd2d.ground`; Studio **Sculpt** / **Paint**; room edits
  `sculpt_terrain`, `sculpt_terrain_stroke`, `flatten_all_terrain`, `paint_terrain_stroke`, `set_terrain_paint`,
  `clear_terrain_paint`, `set_terrain_edges`, `settle_on_ground`. Materials: grass, earth, stone, mud, sand. Paint
  never changes where anyone can walk. Ground raised or lowered at the room's edge is closed by an earth skirt down
  (or up) to the ground's level; under a pond's or river's water it stops at the water's surface.
- **Scatter** - grass, flowers, bushes, reeds, rocks, branches, torches, banners, small trees, glowcaps, dripping rock,
  by brush and rules: `settings.hd2d.scatter`; Studio **Scatter**; room edits `scatter_stroke`, `set_scatter`,
  `clear_scatter`, `clear_scatter_in_rivers`. A torch's flame lights nothing: add a lamp. Off structures means off
  where they stand on the ground: their colliders that reach it (not a deck or beam overhead), or, for a model without
  colliders (a path, lanes), what it draws; not their whole box.
- **Wind and moving decoration** - plants sway, gusts roll, torches flicker, banners stream: `settings.hd2d.motion`;
  Studio **Wind and motion**; room edit `set_motion`. The wind itself is `settings.wind` (below).
- **Effect particles in 3D** - hit, pickup and death bursts and `ParticleEmitter` particles drawn on their character's
  floor. Not shown in Studio's editing view. [design/hd2d-particles.md](design/hd2d-particles.md)
- **Billboard feet** - an HD-2D picture (and its water wading and particle anchors) stands on its lowest non-transparent pixel; an object with `"feet": "frame"`
  (`set_entity_fields`) stands on its whole frame's bottom edge instead (embers, hovering effects, frames that differ).
- **Art below the feet** - a club or sword swung down in front of a character reaches below its feet. `"feet_up": 24` on the
  object or its prefab (`set_entity_fields`) says that 24 rows of its picture (before `scale`) lie below its feet; `0`: none.
  An Animator clip drawn differently has its own `feet_up` beside its `sheet` (the object must have one too). The feet stay on
  one spot whichever clip plays, whatever its frame size: the one of the resting picture (the `idle_clip`, else the first clip),
  which the automatic footprint is made for too, so a drawn club never changes what the character bumps into or how far its
  blows reach. A mere touch (`DamageOnTouch`, projectiles, coins, doors) goes by the picture drawn, as for every object. In HD-2D
  the rows below lie over the floor in front, up to the first wall, crate or other block straight ahead of the feet (a club as
  wide as the picture may show beside a doorway or a wall's end), and cast no shadow; people and things nearer hide them.
  A 2D room sorts and shades the character by the line; its picture stays centred on the object there, so clips of different
  height still hop. Refused with a reason: less than 0, more than the frame's rows, text.

## Water

- **Ponds and puddles** - `WaterSurface` behaviour; room edits `set_water`, `remove_water`. Presets muddy_puddle,
  natural_pond, stone_pool, puddle, pond; shore, depth colour, waves, reflection, rain ripples, footstep ripples,
  step sound; `passable` auto / wade (up to a depth) / block. Ripples only for its target tags (player by default).
  An HD-2D pond that blocks the way goes on blocking it until the room is entered again if its object is removed in play.
- **Reflections** - puddles and ponds mirror the scene: `settings.hd2d.water_reflections` (full, half, sky);
  room edit `set_water_reflections`.
- **Rivers and streams** - flowing ribbons of water with banks, mouths and ends: `settings.hd2d.rivers`; Studio
  **River**; room edits `add_river`, `set_river`, `remove_river`, `carve_river_bed`. Wading by depth or blocked.
  A width, flow or look outside its limits in a room file is played at the limit, with a warning (not saved; `mesh
  validate` names it); a course that can't be sets all the room's rivers aside.
  Limits: HD-2D rooms only; rivers don't join; no swimming, no wading slowdown or wading sound.
  [hd2d_preview.md](hd2d_preview.md)
- **Waterfalls** - a river stretch that drops at least 0.5 m becomes a waterfall with foam and spray: Studio
  **River** panel; room edits `set_waterfall`, `remove_waterfall`. Nothing is relevelled for it: sculpt the ledge first.

## Weather, wind, fire, light

- **Wind** - speed, direction, gusts; moves rain, snow, leaves and decoration: `settings.wind`; room edit `set_wind`.
- **Rain, snow, windborne leaves** - up to 4 effects per room, in 2D and HD-2D: `settings.particles`; room edits
  `set_weather` (light / steady / heavy), `set_rain`, `set_particles`.
- **Weather by flags** - an effect's `show_when` (`{"require_flags": [...], "forbid_flags": [...]}`, as a structure's;
  `show_when` on `set_rain` / `set_weather`, null or `{}` clears, or in `set_particles`) shows it only while the
  game's flags allow, followed live and on load (rain that stops when `storm_over` is set, in the room); the rain's
  weather sound stops with it (indoors, the rain heard from outside too), its ripples and wet prints too. Read from
  the flags only (nothing saved); presentation only (nothing in the game reads it). Studio's editing view shows it
  as authored; Studio has no control for it yet (room edit only).
- **Indoor rooms** - no rain or snow inside: `settings.weather_exposure` "indoor"; room edit
  `set_weather_exposure`. The weather outside can still be heard (below).
- **Wet ground** - while rain falls outdoors, `SurfaceFX` steps on stone, wood, earth, sand and snow leave wet prints
  (and raise no dust); `settings.wet_ground` true keeps the ground wet without rain (after the rain); room edit
  `set_wet_ground`. 2D and HD-2D. Prints only: no puddles or sheen. In HD-2D only a structure's floor over the head (a
  deck, an upper storey: a collider) keeps the ground under it dry; a roof without a collider doesn't.
- **Campfire** - logs, flames, embers, smoke, light and crackle, lit or cold: `Campfire` behaviour; room edit
  `set_campfire`. HD-2D rooms draw it. `flame: false` hides the logs and flames and
  keeps the embers, smoke and light (smoke or glow with no fire to see); `logs: false` hides only the logs (a fire in a
  brazier's bowl); `smoke_amount` (0 to 4, default 1) is how much smoke (1 is a campfire's wisp: puffs a hand wide, rising a metre or
  two, thin; more is higher, in bigger, thicker puffs, more of them: 2 for a cottage's chimney, 3 a big hearth's, 4 a
  factory's. A puff's pixels grow with the amount (at 4 they are four times the size of the picture's other pixels), so keep to
  about 2. Under 1 the smoke is soon gone (at 0.3 nothing shows on grass); `smoke: false` or 0 is none); `sparks: false` takes away the embers and sparks. `offset_x`, `offset_y` (-50 to 50) and
  `offset_up` (-10 to 100), in metres, say where its light, sparks and smoke start, measured from where the object stands
  (the logs and flames, the object's own sprites, stay put); default 0 changes nothing. A chimney: an object on the
  roof with `{"flame": false, "sparks": false, "light": 0, "smoke_amount": 2, "offset_up": 4.5}` is smoke alone, from 4.5 m up (behind roofs,
  over terraces, leaning in the wind, lit by the room's light as a fire's smoke is; the 16 nearest the camera smoke, as
  fires do). A fire that is part of a picture: put the object where the picture's fire is, with
  `{"logs": false, "flame": false, "light": 1.5, "smoke_amount": 1.5, "offset_up": 0.8}` for its light, sparks and smoke
  over the picture, no logs or flames added. Room edit `set_campfire(..., sparks=, smoke_amount=, offset_x=,
  offset_y=, offset_up=)`; a Campfire in a 2D room draws none of it. Size 0.5-1.5, light 0-3, smoke_amount 0-4, light_radius 32-1280 px (its light throws no shadows). A room
  shows at most eight lights: its lamps first, then the fires nearest the camera. A number outside those limits in a
  room file is played at the limit, with a warning in the log and in Studio, and `mesh validate` names it; a room edit
  (`set_behaviour_param` too) refuses to set one, or any setting the game can't use.
- **Aimed particles** - `ParticleEmitter` keys `angle_deg` (90 = up; unset = every way), `spread_deg` (cone width),
  `gravity` (px/frame/frame, negative rises: embers; positive falls: ash), `wind` (0-1, how far an HD-2D room's
  `settings.wind` carries them, read at birth; only its east-west part is shown) and `glow` (HD-2D only: drawn
  unlit and emitting, so it shows at night and blooms; in 2D use `additive`). An aimed particle moving down lands
  on its emitter's feet line (one born below it rises as it goes).
- **Picture particles** - `ParticleEmitter` `sprite`: a whole picture, or a piece of a sheet: `frame` with `frame_size`
  and `grid_cols`, `frame_xy` ([column, row]) with `frame_size`, or `rect` ([x, y, width, height] in the picture). One at random:
  `frames`, `frame_range`, `frame_weights`; moving: `anim_frames` or `anim_frame_range` with `anim_fps`. Frame 0 is the
  sheet's top left, counted along the rows, as `Animator` counts. A frame outside the sheet shows a small white dot.
- **Lamps and lights** - point lights with colour, radius, flicker, wall shadows: room edits `add_light`, `set_light`,
  `duplicate_light`, `remove_light`; `LightSource` and `ToggleSceneLights` behaviours. Room lighting settings:
  `set_room_lighting`; 2D lamp shadows are `lighting_shadows_mode` `none`, `hard` or `direct`, per room or in the
  config. Character shading is in their art: lamps don't side-light them.
- **Day and night** - a 24 h cycle tints the ambient light: config `day_night_enabled`,
  `day_night_cycle_length_seconds`, `day_night_start_hour`; per room `settings.day_night_enabled`,
  `settings.time_of_day_hour` (resets the clock on every entry); `TimeOfDayGate` and `NpcSchedule` behaviours (also in
  HD-2D rooms). Saves keep the hour (game-state var `time_of_day_hours`): a load brings it back; a new game starts at
  its first room's hour, else `day_night_start_hour`. Config `day_night_world_clock: true`: one clock for the whole
  game: a room's hour only seeds a new game, and the clock runs in every room (a room's `day_night_enabled` only
  says whether it is tinted). Hold it for story lighting: `window.day_night.held = True` (it stops, so no jump on
  release; runtime only, a load or a new game lets go). Tint: 2D rooms only: an HD-2D room keeps its own
  `settings.hd2d.sun` and ambient.
  [developer_guide.md](developer_guide.md)

## Picture (HD-2D post-processing, off until chosen)

- **Colour grade and vignette** - `settings.hd2d.post`; room edit `set_hd2d_post` (natural, golden_hour, moonlight,
  interior_warm).
- **Haze** - distant scenery fades into lit haze: `settings.hd2d.haze`; room edit `set_hd2d_haze` (daytime, evening).
- **Bloom** - glow around light emitters only (lamps, flames, glowing plants): `settings.hd2d.bloom`; room edit
  `set_hd2d_bloom` (subtle, warm).
- **Depth of field** - sharp around the player, softer near and far: `settings.hd2d.depth_of_field`; room edit
  `set_depth_of_field` (subtle).

## Characters and objects

- **Objects and prefabs** - `place_prefab`, `place_blank`, `paste_entity`, `move_entity`, `rename_entity`,
  `remove_entity`, `set_entity_fields`, `set_picture`, `set_look`, `set_solid`, `set_collider`, `set_shadows`. In an HD-2D
  room Studio's right-click Place / Paste / Add door here and Ctrl+V put the object on the floor under the mouse, at that
  floor's height, as a click does (`paste_entity` takes an `elevation`, `link_rooms` an `elevation_a`). In Studio a door on a floor
  brings whoever comes back onto that floor. Right-click opens the menu of what a left click picks, and also reaches an object without a picture (a trigger
  zone, an arrival spot, a light) at the floor point under the mouse, even on a path, a terrace or a deck.
- **Renaming an object** - `rename_entity` changes the name shown (Studio's lists, a conversation's speaker, door, switch and chest
  labels, boss names). What the game finds the object by (its `mesh_name`: quests, followers, arrival spots, `main.py`) changes
  with it **unless something uses the old name**: then the old name is kept as `mesh_name` and the answer says so ("Renamed.
  Players see 'Mira'. Your quest 'Wolf Hunt' and main.py go on finding it as 'Person', so nothing breaks."). A room or file that
  can't be read counts as a use. Used = a string of a project JSON file (a value, a key, or one of a list in one text) or a quoted
  string of a `.py` file (its words anywhere), in a content folder too when it can be read, compared without spaces around and in
  any case; saves are never read; shown words (a speaker, a line, a title), the objects' and items' own names and Mesh's own keys
  are not uses. If the NEW name is named already (by a quest, a file) nothing is kept: both names change as always (three people
  called "Wolf" are all wolves to a quest) and the answer says "Quest 'Wolf Hunt' now counts this one too." What writes a name
  somebody is found by ("Who has to be defeated?", `set_step_done`, a follow/target/zone setting typed or set by an AI) writes the
  game's name when given the visible name of exactly one object, said. The player is renamed like anybody. A renamed one stays kept;
  its old name again drops it. A copy is found by its own name; a cut and paste keeps it (nobody in the room pasted into has it: paste first and delete later loses it). Limits: a name the
  game's code builds or reads from elsewhere can't be seen (both names change); a save from before ids, taken by name, of an object
  nothing uses, is not found after a rename; a cutscene step typed with the visible name is not translated.
  In Studio, type the new name in the object's **Name** box: under it stands what goes on finding it by the old one. Studio's lists (who has
  to be defeated, who asks, whose answer), the places something is used in and the templates' table name such a one both ways: "Beast (found as
  Wolf)"; the debugger and `debug_interaction` give its `shown_name` beside its `name`.
- **Renaming a room** - in Studio: **Rooms**, "Rename this room" under the list: its name, and above it the tick "Doors that lead here too". `rename_room` (`key`, `label`, `doors` on by default) changes the name Studio shows: the world's label and the room file's
  `name` (unless that was set to something else). The room's key, its file and saves don't change. With `doors` on (the default)
  the doors that lead to it and the arrival spots named after it ("Door to <old>", "Arrival from <old>", in every room) are
  renamed as any object is (`rename_entity`: what uses the old name keeps it, said). Refused: an empty name, one with a line
  break, over 80 letters, or one another room has (capitals don't tell apart), with nothing written. A room that can't be read is
  skipped and said; the answer says once how many doors and arrival spots were renamed, and how many doors keep the name of an older one. One undo step. A game that translates
  the room's name (a language file keyed by the old name) shows the new name untranslated until that file is changed.
- **Conditions** - an object with `require_flags` / `forbid_flags` (its own: `set_entity_fields`; or its prefab's) is in the
  room only while the flags allow, also while playing: it goes, or is there, in the next frame, with its wall, shadow,
  light, sound and behaviours ([mesh_scene_spec.md](mesh_scene_spec.md), Entity Flag Gating). Studio shows such objects
  see-through while editing. Limits: not the player; not the objects a game makes itself; a pond with a condition never
  blocks the way in an HD-2D room; online rooms refuse conditions. A "Show when" is such a condition too (since 2026-12-28): an
  object that isn't to be shown is not there at all, so an enemy waiting for its flag does not think and cannot be hit.
  Limits: what points at an object by name finds nothing until it shows (a cutscene step is passed over and logged, a
  follower keeps looking; `mesh validate` names a `target_name` whose only holders wait for flags); a Show when needing
  a flag that only the hidden object itself can set can never show it (set the flag from something that is there); the
  game's own code that finds an object by name gets nothing while it waits, and sees it one frame after the flag is set.
- **Shadow of one object** - `cast_shadow` (Studio: **Look** > **Shadows** > **From lamps**, in an HD-2D room **From the
  sun**; room edit `set_shadows`, `cast`). In a 2D room lamps cast it: for players and NPCs unless you turn it off, for
  anything else only if you turn it on. In an HD-2D room the sun casts it for everything unless you turn it off: for a
  door set in a wall, say, whose shadow falls into the room. The object still takes shadows. Limits there: its height, darkness and length are for lamps; lamps cast no
  shadow of pictures; the soft shadow of a room without shadows stays.
- **Collision shape** - an object's or prefab's `collision_poly` (`[[x, y], ...]`, 3 or more corners, px from its centre;
  it is mirrored, scaled and turned with the object, but not by a mirrored clip): what touches the object goes by the
  shape instead of the whole picture, and it blocks and is blocked by the box round the shape. No room edit or Studio field: written in the file (or drawn in the old editor).
  Limits: a shape with a dent counts as filled in parts; keep it inside the picture; `components.collider`, where there is
  one, still decides walls; in an HD-2D room the picture stands on the shape's lowest point (or set `"feet": "frame"`).
- **Sprite animation** - named clips, auto walk/idle by movement: `Animator`; room edits `set_animation`, `set_clip`,
  `reset_animation`, `animation_use_picture`. The object's own `sprite_sheet` + `animations` (room edit
  `set_entity_fields`) can also blend; `AutoAnimationByMovement` switches those. No frame events: the room and prefab
  formats refuse a clip's `events`. When to use which: [mesh_scene_spec.md](mesh_scene_spec.md#two-ways-to-animate)
- **Pictures by flags, showing by flags** - `PictureByFlags`; room edits `set_picture_rules`, `set_show_when` (the object is not in the room until the flags allow).
- **Footstep effects (SurfaceFX)** - dust, footprints and wet prints by ground type: `SurfaceFX` behaviour. Cosmetic;
  at most 160 prints and 128 puffs per room. [hd2d_preview.md](hd2d_preview.md)
- **Player** - `PlayerController`, `CameraFollow`; one shared player across rooms. The player is the entity tagged
  `player` (any case, tag or tags), else the one with a `PlayerController`; in a multiplayer client, only this window's
  own avatar (`engine/player_identity.py`).
  A 2D room's camera is on the player in the first picture after a room change (door, Continue, respawn, New Game: no
  glide from where the last room left it; HD-2D rooms always did); moving the player inside the room, or a camera your
  game's own code moved before the first follow, still glides.
- **Movement AI** - `Wander`, `Patrol`, `PatrolPath`, `FollowPath`, `FollowTarget`, `ChaseTarget`, `FleeFromTarget`,
  `PatrolChase`, `NpcSchedule`, `FloorRoute` (routes over HD-2D floors). In an HD-2D room with floors (a World:
  structures with colliders, sculpted ground or rivers) all of them, `EnemyAI`, `RangedEnemyAI`, `PatternAttacker` and
  `SequencePlayer`'s `move_to` walk as the player does: up and down steps and slopes, through a ford, over a bridge or
  under it, stopped by walls, ledges, deep water and the solids on their level. Limits there: straight lines
  between points or to the target (no way found round a wall or over stairs elsewhere: `FloorRoute` does that, and its
  route goes round the room's solid things too (a crate, a pipe, a blocking water surface: not the player or anyone with a walking behaviour: those move), as it
  finds them when it plans; a gap between solid things must be about 0.4 m wider than the character's feet to be found
  always, 1 m is enough for a person; and a walker stands for a moment while a very long way is looked for: the room
  spreads such a search over updates, and a way is not found while a structure of the room (a gate, a lift) comes to rest every 2 s or oftener: a rest changes the room, and a search under way starts again), so a
  point it can't reach, or a target on another floor, holds it against what is in the way or under it (`Wander` gives up and
  strolls elsewhere). So a `FollowTarget` companion does not find its way round a house: it slides along what is in its
  way and waits where the player is straight behind it, in 2D rooms and here alike.
  These characters walk on the ground: none of them flies. To keep a picture in the air (a bat, a spirit), draw it with
  empty rows under it and give the object `"feet": "frame"` (`set_entity_fields`): it stands on the ground, looks as if it
  hovers, and can be fought. One that can't stand where it is (placed, saved, or set down there by a cutscene or a
  script: in the air, in the ground, in a wall) is put on the floor under it, else on the nearest free spot (one buried in a
  hill: beside it, at its own height), one log line each, whether it chases, waits or strolls: half a second after
  the last thing that moved it, and not while a conversation shows or input is locked. While a cutscene runs it may hold
  anybody in the air; when it is over they stand at once, those it moved on the floor at that very spot (up on a
  terrace, not at its foot), and so does the player it moved, or a loaded player who can't stand (a game's own script may set the
  player's height: that is left alone). Three limits: a script that is carrying somebody when a cutscene ends loses them for that one
  frame; one that pauses longer than half a second between two steps loses them at each pause (run it as a cutscene, or lock the
  input meanwhile); somebody without any walking behaviour (a talker) stays hanging where a cutscene leaves them. In water too deep for it, one stays until it walks out.
  `NpcSchedule`'s next place is on the floor there. A cutscene's `move_entity` slides at the height it has, and so does a
  `move_to` of something that lies on a river's or pond's water or hangs in the air as the step begins (a boat).

## Combat and progression

- **Combat** - `Combat`, `Health`, `Hitbox`, `DamageOnTouch`, `Projectile`, `Shooter`, `EnemyAI`, `RangedEnemyAI`,
  `RangedAttackAI`, `DropTable`, `GrantExperience`, `OfferPerkChoice`, `EncounterCleared`.
  A new project's player has `Health` (30 of 30, shown as a health bar; the bar, the level and the experience bar are hidden during a monster battle; defeat is the
  game-over screen unless `defeat_mode` says respawn). `DamageOnTouch`'s `target_name` and `Collectible`'s
  `collect_by_name` (both default `player`): "player" in any case means whoever is the player (`engine/player_identity.py`),
  whatever it is named (not the behaviour's own sprite), and a sprite named exactly that still counts; any other name must match a sprite's name exactly
  (a misspelt one matches nothing, silently). `EnemyAI` and `PickupCollectible` go by tag.
  Who an attack can hurt goes by tag too: `Combat` hits what has its `target_tag` (default `enemy`). Studio's "Enemy: ..." behaviours give a
  person that tag, and **Behaviours** > "The player can hit it: On/Off" (on an object that has health) sets it by hand (the tag;
  what the object does stays, but an attack of something that hunts the player is aimed at the player if it still looked for enemies; not shown in a project whose player's attacks look for another tag); `add_behaviour` as a room edit
  doesn't: set the tag with `set_entity_fields`. An attack or a hazard added in Studio (`Combat`, `Shooter`,
  `Projectile`, `DamageOnTouch`) to anything but the player starts with damage 5, more than a new player's defence (2, taken off each
  hit), and `DamageOnTouch` with 1 s between hits; added as a room edit, or left out in a room written by hand, they are 1 and 0 (every frame): set them.
- **Telegraphed melee (prototype C1)** - on fixed 20 Hz combat ticks (engine.combat_phases). The player's `AutoAttack`:
  Space engages the nearest enemy in front (pressed again: cancels), swings every `swing_interval` while it is in
  `reach`, at most one approach step (no chasing); Heavy Strike (F) on a cooldown; Guard (Left Shift, held) cuts damage
  by `guard_share` and drops a swing still winding up. An enemy's `PatternAttacker`: attack patterns that wind up,
  commit, land once and recover; engages a target in sight on its level within `aggro_range`, never leaves
  `leash_range` of home. One it merely loses sight of (a pillar's corner) it goes on after for one second, beginning no blow
  (held against the pillar it shows no walk), then lets go and walks home; a target beyond its leash, or dead, is let go at
  once; a packmate's alert gives a fresh second. A chase held up for 0.4 s by water or an obstacle it can see across (a blocking lake, a pond, a gap in the floor) looks for a way round (`goes_round`, on by default, per enemy; the route goes round the room's solid things too, stays within the leash, and is asked for again when the target has moved 2 m, at most every 1.5 s; the search is the room's, spread over updates, and the enemy stands facing its target while it is looked for); with none it stands idle facing the target and tries again after 2 s or when the target has moved. `goes_round` off: it stops at the bank idle, facing the target, and goes on when the straight way is free, so water is a defence. Walking a way round it does not let go for lost sight alone (a railing or a crate may hide the target for a moment) and, unseen, asks for no new way: it goes to where it last saw them, then lets go and walks home; a first step of a way that could not be walked is left out of the next tries. In an HD-2D room a way round a wall is not looked for (a wall between them still loses sight); in a 2D room with tile walls, walls do not hide the target, and a chase does find a way round one. Packs: give enemies the same `pack` name (`"pack": "north"`; empty: alone) and when one
  engages a target or is hurt by one (a killing blow too), the others in the room engage it too, each only within its
  own leash, level and sight (dead, hidden or frozen members don't join; one alert per engagement, in entity id order).
  An alerted member is provoked, so it fights even before its `require_flag` is set. Hits that count are direct ones
  whose source is the target itself (AutoAttack's melee); a `Projectile`, `Hitbox` or `DamageOnTouch` hit names itself
  as the source, so it only provokes the member it hurts, as without a pack. Chasers keep apart: in the rest after its own blow (not one a game rule set, a stun), an enemy in reach whose body is over half covered by a settled mate (same tag, same target) with a lower id steps round its target (once stepping, until a fifth is covered, facing the target), always the same way for that target, as long as its own blow would still hit from there and it still sees the target; walls, ledges, water and its leash stop it, and with no room (a corridor, a crowd) they overlap as before: nobody waits, no attack is delayed or dropped. A pattern with `telegraph` shows its area
  on an HD-2D floor while winding up. A pattern with `travel` (`"travel": {"distance": 2.0, "short": 0.3, "over_s": 0.25, "when": "before", "clip": "leap"}`; metres and seconds; only `distance` is required) carries its attacker along the locked facing, through the room's own movement (walls, solids, ledges and water, in 2D and HD-2D). `when` `"before"` (default): from the moment the aim locks to the impact, so the body is where the blow lands as it lands (needs `lock_s` above 0 and a windup long enough to hold one: otherwise the pattern is refused). `"after"`: from the blow on, to the end of the attack (a charge that runs on). `over_s` spreads it over that much of the span (the last part before the blow, the first part after it; above 0, at most 30; default and at most the whole span). `short` is the clear gap kept between the two bodies' edges along the facing and the edge of every `target_tag` body on its level that stands in its path (default 0; below 0 the bodies overlap by that much, and a far negative value carries the body through the player; the player can always walk out, except of a `solid` attacker, which always stops at least 1 mm short of the edge, a negative `short` counting as 0 with one log line); a body beside the path is passed. `clip` is an Animator clip stem (`leap` plays `leap_<facing>`) played for the time the travel is planned for, so a body stopped early by a wall keeps the picture on until then (react to `enemy_attack_blocked`); (before the blow from the first frame it moves, the windup's clip until then; after the blow through the whole travel, the recovery's clip coming when it is over); without it, or if it names no clip of the Animator, the windup's clip (before) or the active clip (after) goes on. `enemy_attack_recovery` is always sent when the recovery starts; only its clip waits. The area stays laid where it locked, so what is drawn is what hits, also when the body is stopped. It stops at its `leash_range` and when something solid stops it: then one `enemy_attack_blocked` event says so (`attacker`, `pattern`, `travelled` m, `distance` m; also at a ledge or water; not for the leash, and not when a `solid` target body stands in its path). It waits with the attack while paused, in a conversation or a cutscene, is dropped with it when the enemy is hidden or beaten, and stops for good where it is if its target leaves its leash or floor; the blow still lands. One blow per attack: a body running on after it hurts nobody on the way. A hit doesn't stop an attack in this engine, so there is no stagger to interrupt it. **On the way home** (no target): it walks straight; held up for 0.4 s by water, a wall or a corner, it asks the room for a way round and follows it, to its `home` on the floor it was made on. HD-2D: a search over the World's own floors for the enemy's own feet, inside its leash circle (plus 2 m); 2D: the room's tile grid, for its own body (a body wider than a tile only finds ways its width fits). The search is spread over frames and shared by all enemies of the room (at most about 80 evaluations a frame together), the enemy standing still meanwhile. With no way, or after three routes in a row that got blocked again, it stands still (idle picture) for 1 s and takes the place where it stands as its `home`. A `home` set from outside (a script, or the room putting the enemy down on a floor) starts the walk afresh, on the level the enemy is on then, and a new chase forgets the old walk home. Limit: whether it is home is judged by x and y, so a home on a deck above ground it can walk on is "reached" from under the deck. Without `travel` nothing changes; a bad `travel` (distance not above 0, `short` not a number, `over_s` not above 0 or over 30, `when` not before/after, not an object) refuses that pattern only, as any bad pattern is refused. `Effect`: a short frame strip (slash, spark, shield)
  that removes itself. Entity field `respawn: true`: back each time its room is entered. Combat waits while a
  conversation shows or input is locked (a cutscene). Limits: prototype; single player (`mesh_net` does not run them);
  telegraphs draw in HD-2D rooms only; a cutscene that locks input can't wait for a combat event (nothing fights during
  it).
- **Coin drops** - a `DropTable` with `coins` (tiers `{"value": 100, "sprite": "assets/sprites/coin_gold.png"}`,
  optional `sound`, `scale`) drops its rolled gold as coins, biggest first (123: 1 x 100, 2 x 10, 3 x 1), scattered
  round where the enemy fell (clear of walls; `scatter`: [nearest, farthest] px, default [8, 22], wider for big enemies), popping out 0.07 s apart and bouncing; the player walks into one to
  collect it (`CoinPickup`): its value goes to the counter `currency` (default "gold") with a floating "+N" and its
  `sound`. A sprite with a sidecar `.json` (`{"w", "h", "frames", "fps"}`, a horizontal strip) spins. 2D and HD-2D.
  Limits: coins are never saved (gone on a room change or a load); at most 40 per drop (the rest is paid at once);
  not in online rooms (`mesh_net` rolls its own loot and ignores `coins`).
- **Equipment slots** - config `equipment_slots` (default `["weapon", "armor", "accessory"]`; at least one): the slots
  the character panel lists, in that order. A slot named `<kind>_<n>` (`accessory_2`) is of kind `<kind>`; any other
  slot is its own kind (`main_hand` is a kind of its own; with both `accessory` and `accessory_2` configured,
  `accessory` is an exact-name slot beside the kind's `accessory_2`). An item (`assets/data/items.json`) goes in the
  slot or kind named by its `slot` field, else the first slot whose kind is one of its `tags` (tags match kinds, not
  `_n` names); equipping a kind takes its first free slot (skipping slots another item blocks), or replaces the first
  when all are full, and `equip <item> <slot>` / `equip_item(id, slot)` names one. `blocks` (`["offhand"]`) makes an
  item occupy those slots too: equipping it takes their items off, and equipping into a blocked slot takes the blocker
  off. `equip_item` / `unequip` report every item that came off in `unequipped` (`[{slot, item}]`, in slot order);
  items stay in the bag. `Combat` without a `damage` of its own hits for the player's attack as the character page shows
  it, the weapon counted once; with one, the weapon in the first filled slot of kind `weapon` (`weapon`, `weapon_1`,
  ...) is added to it. A save missing a slot loads it empty; slots a save holds that the config lacks are kept in the save
  but inert (no bonus, not shown; `unequip <slot>` clears them). Equipment is part of game state. Limits: no per-slot
  item rules beyond tags, no stats system. In the bag E puts the chosen item on, and takes it off when it is worn (marked `[E]`;
  with a spare copy and a free slot the second goes on first, then all come off). The character panel needs about 240 + 20 px per slot of window height, and
  a shorter window cuts its bottom (the last slots and the close hint).
- **Equipment layers** - item field `layers` (`items.json`): `{"<body sheet>": "<layer sheet>"}`, keyed by the `sheet`
  path exactly as the player's `Animator` clip names it. While equipped, the layer sheet's frame (same grid, read
  with the clip's own `frame_width`/`frame_height`/`frames`/`start`/`flip_x`) is drawn over the player's frame:
  same facing, position, scale, billboard, hit flash; the body frame keeps its hit box, shadow and depth sort. Layers
  stack in `equipment_slots` order (the first slot lowest, the body under all); a clip whose sheet an item doesn't map
  (combat clips from another sheet, say) shows no layer for that item. It changes on the next frame after an equip,
  unequip or load, and follows room changes and a game swapping `animator.animations[clip]` (same grid). A missing
  layer file warns once and shows nothing. 2D and HD-2D. Limits: the player only (the one the game finds, `engine/player_identity.py`); `Animator` sheet
  clips only (not picture-path clips, `engine/animation.py`, PictureByFlags); no per-item order; reordering
  `equipment_slots` at runtime shows at the next equipment change; JSON only (the legacy editor's item form keeps the
  field but can't edit it, and Mesh Studio's Items panel names it under More and keeps it).
- **Healing items** - item field `effects.heal` (`assets/data/items.json`): a number above 0, the health it gives back.
  Every new project has one, `healing_potion` (heals 2; the player starts with 30). The player uses it in the bag
  (`show_inventory`, Tab; Enter or Space): up to the maximum, one used up, a click. At full health a message says so and
  nothing is used up. A code behaviour can call the player's `Health.heal(amount)` too. A game's own behaviour with a
  `heal(amount)` method says what became of the item: 0 or False keeps it, None or a number above 0 uses it up. The bag
  also opens and works during a conversation. 2D and HD-2D. Limits: the player (`engine/player_identity.py`) needs
  `Health` (Studio: "Has health"): a new project's player has it (30 of 30, and a health bar), a project made before
  that or a player you took it off may not. Without it a message says the item has no
  effect (in `mesh play` and Studio's Play also why) and nothing is used up; every other effect, or a `heal` that isn't
  such a number, does nothing (the old editor's item form refuses a bad `heal`; `mesh validate <scene>` warns about items a scene names that its project doesn't have, or asks for more than can be carried, and doesn't read an item's `heal`); no
  cooldown; no healing in online rooms (no health, no bag).
- **Armour that cannot swallow a blow** - config `defense_least_share` (0 to 1, default 0: nothing changes): the share of a
  blow that always gets through the player's defence (`Health.apply_damage`, the one place every blow goes through: melee,
  projectiles, travel attacks, hazards, thorns, damage over time). The damage is the larger of "the blow minus defence" and
  "the share x the blow"; with a share above 0 a blow of 1 or more lets at least one whole point through, and a blow under 1
  keeps the exact share (health is a number with decimals; a damage number shows at least 1). At defence 2
  and 20 %: a blow of 1 does 1 (0 before), 2 does 1 (0), 3 does 1 (1), 10 does 8 (8). A blow that armour still swallows
  whole (the share is 0) is the same `combat_miss` as ever, now with `reason: "armour"` in its payload, so a game or a sound
  can tell it from a miss; the number shown is still "Miss" and the event tells the reason. Wrong values (above 1, below 0, not a number) are refused by the config's schema when the game starts and when an
  export is made. Not applied online (the server has no armour).
- **Floating damage numbers** - config `damage_numbers` (off by default): a number rises and fades over whoever is hit,
  bigger for crits, another colour for damage the player takes, "Miss" for a blocked hit; 2D and HD-2D rooms. Colours:
  `damage_number_colors` (`normal`, `crit`, `taken`: `[r, g, b]`). Freezes while paused; cleared on room change.
- **Hit flash** - config `hit_flash` (off by default): whoever is hit flashes for about 0.14 s (holds, then fades), in 2D
  (the sprite's colour tints toward it) and HD-2D (the billboard's pixels mix toward it). Colour: `hit_flash_color`
  (`[r, g, b]`, default red). Freezes while paused; cleared on room change; in HD-2D a game can set a sprite's
  `mesh_flash` (`(r, g, b, amount)`) itself for other flashes (only the HD-2D renderer reads it). Hit and death particle bursts need no setting (both kinds of room).
- **Defeat and respawn** - config `defeat_mode`: "game_over" (default: the game-over screen) or "respawn": the player
  comes back in `respawn_room` (a room file or world room key; default: the room they were defeated in) at
  `respawn_spawn` (a spawn point, as a door's `spawn_id`; default: where that room puts its player) through the ordinary
  room load (the transition fade if on; what they defeated stays defeated), 2D and HD-2D, and is then given full health
  (whatever HP that room's player has). `respawn_message`: a toast then (a locale key such as `UI_DEFEAT_RESPAWNED`, or
  text). Events `player_defeated` (payload `scene`, `mode`; either mode) and `player_respawned` (`scene`, `spawn`; after
  the room change, player placed). A Continue or New Game during the fade is not a respawn. Limits: single player
  (online rooms never defeat the player); no invulnerability after respawning; a `respawn_room` that isn't there gives
  the game-over screen. Esc on that screen opens the pause menu's Settings page alone (going back closes it).
- **Monster battles** - `MonsterEncounterZone`, `BreedingShrineZone`; battle engine in `engine/monster`.
  [design/monster_battle_core.md](design/monster_battle_core.md)
- **Items** - `Collectible`, `PickupCollectible`, `InventoryHolder`, `Vendor`, `RewardChest`; inventory and character
  screens built in.
- **Shops remember** - what was bought from a shop's limited stock (`Vendor`, a `quantity` of 1 or more) stays sold out after
  leaving the room, in a save, until a new game; if a game update changes a quantity, it counts from the new number. Set
  `restock` on a shop that should refill each visit and each load. Limits: only a shop with an `id` of its own in its room
  remembers (shared or missing: it refills, and the log names the shared id); items sold to a shop are not put on its
  shelf; a shop a game opens with a stock list of its own is not remembered; older saves start full once. A limited item the story needs (a quest item) can now run out for good, used or sold back: tick `restock` on that shop, or leave the item's number unlimited.
- **Gold and other counters** - money is the game-state counter `gold` (saved; `DropTable` and `Vendor` pay and charge
  it, a dialogue choice's `inc_counters` changes it). HUD counter: config `hud_counter` (off by default), e.g.
  `{"counter": "gold", "icon": "assets/ui/coin.png", "show": "on_change"}` (`{}` shows gold always): one number at the
  top right, below the objective, in the toasts' box and font; `on_change` shows it for 2 s after the value changes,
  then fades. 2D and HD-2D rooms; only in a room with a player, not in Studio's edit view or while the Quest Log is
  open. A missing icon draws the placeholder picture.
- **Quests** - quest data, stages, rewards and a journal: `QuestGiver`, `QuestHook`, `QuestProgressOnEvent`.
  [quests.md](quests.md)

## Story, logic and events

- **Dialogue** - conversations with lines, choices, flags and start rules: `Dialogue`; room edits
  `set_dialogue_text`, `add_line`, `set_line`, `remove_line`, `add_choice`, `set_choice`, `remove_choice`,
  `set_conversation`, `set_start_rules`. Shown in the engine's dialogue box (no speech bubbles). A choice can deal
  with items without game code: `give_item` and `take_item` (an item id, `{"id": "rope", "count": 2}` (count
  defaults to 1) or a list of these) and `require_items` (greyed out, like `require_flags`, until every item is
  held). A `take_item` needs what it takes, so it is greyed out unless the player holds that much and never goes
  below 0. The whole choice is refused, with nothing spent or applied, and the conversation closes (talk again once there is room), when the bag can't take its gives (the
  player sees "Can't carry any more ..."; an unknown item id is only logged). Each give and take shows a
  "Received: Rope" / "Handed over: Rope" toast. These keys go in the scene's `Dialogue` config; the scene
  validator warns about malformed ones (the game ignores them), and Studio's conversation tester follows the
  greying rule with pretend items and gold you give the player there (not the full-bag refusal). `require_counters` (`{"gold": 50}`) greys a choice out
  the same way while any counter is below its amount; a fee is `require_counters: {"gold": 50}` with
  `inc_counters: {"gold": -50}` (a negative `inc_counters` alone needs nothing: counters can go below 0). Studio's
  tester starts its pretend counters at 0 (its "Pretend gold" box and earlier `inc_counters` in the same test raise them). The
  `set_choice` room edit sets all four (`require_counters`, `give_item`, `take_item`, `require_items`; empty removes
  one), refusing a malformed value with the validator's reason, so `mesh author apply`, MCP and AI plans can author
  them. Studio: the choice editor's **Takes**, **Gives**, **Costs gold** (needs that much and takes it) and **Must have**
  (only asked for) rows, see "Items picked in Studio" below. **Hide an answer instead of greying it:** `"when_unmet": "hide"` on a choice (default `"grey"`; any other value is a `mesh validate` error, in an object's own dialogue, a behaviour's inline params or its prefab; the game greys it and logs one line). While its conditions aren't met (flags, items, counters, or a spent `once`) the choice isn't in the box at all: no room, no cursor stop by key, mouse or pad, and paging is as for any line (answers come with the last page). It is decided when the line appears (a flag set while the line is on screen shows it the next time the line is shown), as greying is. A line whose choices are all hidden behaves as a line without choices: its `next` is followed, else it ends. The interaction debugger still lists a hidden choice and says why (`hidden_while_unmet`); an AI play-test sees only what the box shows. Studio: the choice editor's "Hide until allowed" toggle, and the conversation tester leaves it out too; `set_choice` takes `hide_when_unmet`. **To show a conversation, use `Dialogue`**: it opens when the
  player talks to the object, on an event (`start_event`) or as the room loads (`auto_start`: once no other talk,
  shop or cutscene is on; if another object's talk cuts that one off before an answer, it opens again from its
  beginning. With `require_flags` it does open in a cutscene, when a `set_flag` step allows it. A `SequencePlayer`'s
  scene doesn't hold it back, as the scene may be waiting for that talk: give it a flag of its own). In a cutscene, give the
  `start_dialogue` step its own `lines` and add `wait_dialogue_end`.
- **Dialogue as events** - `DialogueRunner` steps through a script and emits events (`dialogue_started`,
  `dialogue_node`, `dialogue_choice`, `dialogue_completed`, and those a node names). A cutscene's `start_dialogue` with
  a `target` or `dialogue_id`, and `ActionListRunner`'s `start_dialogue`, start one. With `show_box: true` its lines and
  choices are shown in the dialogue box and the player steps and answers them with the keys (the sample episodes do
  this). A line too long for the box is read page by page with E; its answers come with the last page, and a save made while the lines show keeps them. **Without it nothing in the engine draws it** and the player can't answer: that is for a game whose own code
  shows the text and calls `advance()` and `choose()`.
- **Interaction** - press-to-use objects: `Interactable`. Why something can't be used:
  [interaction_debugger.md](interaction_debugger.md). Two things in reach at once (a bed and the chest at its foot):
  action `interact_next` (R, gamepad RB, rebindable in `input_bindings`) moves E to the next one, best first, round
  again after the last; the choice holds while the same things stay in reach and resets when that set changes. The
  engine's prompt adds "· R next" then; a game's own prompt reads `others` (how many more are in reach) on the
  provider's `InteractionCandidate` (`engine.interaction.resolve_interaction_candidate`, what E uses). Facing is
  still 4-way: the next one is reached by R, not by turning.
- **Zones and triggers** - `TriggerZone`, `TriggerVolume`, `MessageOnZoneEnter`, `CutsceneTrigger`; room edits
  `set_trigger_zone`, `remove_trigger_zone`.
- **Events, flags, counters** - `ListenForEvent`, `EmitEventOnEvent`, `SetGameStateOnEvent`,
  `IncrementCounterOnEvent`, `ConditionalActivator`, `EventLogger`, `Timer`.
- **Scripted sequences** - `ActionListRunner`, `SequencePlayer`.
- **Room loaded, the player** - event `scene_loaded` (payload `scene`: the room file, forward slashes, also after a
  Continue; `entered`: true for a real entry, a door into another room or a new game (New Game, Studio's Play; also
  Studio's Stop and a room opened in the edit view, where no game UI runs), false for a save loading (an older
  single-file save's Continue too), a hot reload, a reload of the same room or a respawn into the room the player fell
  in) once each
  room is built, its player placed and its UI up; `window.player` is the room's player sprite (None in a room without
  one).
- **Puzzles** - `ToggleSwitch`, `SwitchInteract`, `DoorLock`. A `ToggleSwitch` keeps its position (after leaving the room, in a save, until a new game; it needs an `id` of its own in its room) but sends nothing again when it is restored. What it sets going has to remember for itself: a flag, a counter, a door that remembers. Room lights (`ToggleSceneLights`), an object moved by a `SequencePlayer` (a gate, a platform) and an action list's tags or timers start as the room has them on each visit, so after leaving the room they no longer match the lever. What works, in 2D and in HD-2D (a test builds it with Studio's own steps and plays it): 1) the lever gets a "Set a flag" (`SetGameStateOnEvent`): event `switch_toggled`, `payload_field` `state`, `payload_value` `True`, and "Sets flags" wants `{"lever_on": true}`; 2) any other object that is always in the room (not the gate or the lamp) gets the second "Set a flag" (an object holds one of each, so not the lever again): the same event and field, `payload_value` `False`, and "Clears flags" takes `lever_on` (capital letters: "true" never matches); 3) the lamp has Show when on that flag: a `LightSource` in a 2D room, but in an HD-2D room (where `LightSource` gives no light) a `Campfire` with `flame` and `smoke` off; 4) a gate that opens when the lever is on has the flag in Show when's "Gone once set" list (`forbid_flags`). This is for one lever in a room: a second one would set and clear the same flag.
- **Menus** - `MainMenuBehaviour`; pause menu with settings (volumes, fog, calmer flicker, window, text size, controls)
  built in.

## Rooms and the world

- **Doors and room changes** - `SceneTransition`, `SceneExit`; room edits `set_door` (door, passage or map art;
  touch or interact), `link_rooms`. Arrival spots keep elevation and facing. Every pair of doors has arrival-spot names of its own (`from_<room>`, then `from_<room>_2`, ...), so a second door between two rooms leads to its own spot. `link_rooms` without `at_b` puts the other room's door where the player can stand and walk to from where it starts (and says so when there is no such place). In an HD-2D room a door's arrival spot is one the player can stand on and walk away from (never inside a wall), on the door's own floor when it has a height. A touch door the player is already in when
  the room loads (arrival, Continue, respawn) or its touch comes on doesn't fire until they step out and back in.
  A room that can't be entered (missing, not JSON, failing validation, or failing while it is built) is never loaded
  empty: the game says which room and why (a toast, the log, diagnostics `scene.room_entry_refused` / `_failed`) and
  stays in, or goes back to, the room it was in; with no room to go back to, an empty room and the main menu. A New
  Game or a loaded save whose room fails never goes back (that room with the other game's state could be saved): no
  room, saving refused, the main menu. A game whose start room fails stops with one line naming it (exit 1). Studio's
  Play goes back to editing with the error in the status line. In Studio's editing (opening, an edit, undo/redo, a
  map, Stop) such a room leaves the map empty, the status line naming it and why until it shows again (undo or fix
  it); rooms, unsaved changes, history and selection are kept. Switching to one stays in the room being edited.
- **Room-name card** - config `room_name_card` (off by default): on a real entry into a room (`scene_loaded`'s
  `entered`) its name fades in, holds and fades out at the top centre, clear of the HUD: `true` or `{"seconds_in":
  0.4, "hold": 1.6, "seconds_out": 0.6, "first_visit_only": false}`. Room setting `settings.room_name_card`: the same
  plus `text`, or `false` for none there; the room's wins. Room edit `set_room_name_card` (`enabled` true / false /
  null = as the config says, `text`). Text: the room's `text`, else its world label, else the room file's `name`
  (through the locale, so a locale key works). `first_visit_only` remembers rooms in the game-state variable
  `rooms_entered` (noted as the room loads, before `scene_loaded`; saved; New Game clears it). Its clock holds while
  paused, during the transition fade and while the main menu shows; never in a room without a player or in Studio's
  edit view. Look: `ui_theme.room_name`; a game draws its own by replacing
  `RoomNameCard.draw_card(self, text, alpha)` (engine.ui_overlays.room_name_card). Limit: one line (80 characters; a name wider than the window is cut with an ellipsis).
- **Minimap** - config `minimap` (off by default): the room's collision as a small map at the bottom right of the
  game, with the player and the doors (`SceneTransition` / `SceneExit`, labelled with the target room's world label)
  on it. Room setting `settings.minimap: false` hides it there. HD-2D rooms show floors, walls, ponds and rivers from
  the collision World (baked as the room loads and again when a `show_when` hides or shows structures); 2D rooms show
  the tile map's `collision_layer_id` layer. A room with `settings.hd2d.camera.bounds` is framed by them: ground
  laid past them is not on the map. It keeps clear of the boxes the HUD drew and of the room-name card;
  nothing in Studio's edit view, in a room without a player or without collision data. Look: `ui_theme.minimap`
  (`accent` the player's mark, `text` the doors'); a game draws its own by replacing
  `MinimapOverlay.draw_minimap(self, bake, marks)` (engine.ui_overlays.minimap). Hidden while a dialogue box, the
  character panel or the quest log is up.
  Limits: it is the collision, not the art (floor, wall or blocked, water; a wall over head height or a step-high
  kerb isn't a wall), ponds are their bounding box, a 2D map over 256 tiles is pooled down (a cell with any wall is
  wall, so thin walls stay), a 2D room without a tile map has none, the doors are those there when the room loaded
  (a hidden one drops off by its flags), and a door's label is kept inside the map.
- **Transition fade** - config or room setting `scene_fade_enabled`, `scene_fade_out_s`, `scene_fade_in_s`. Off by
  default. Loads block the game; repeat visits are cached. [design/room-transitions.md](design/room-transitions.md)
- **Camera shake** - 2D and HD-2D rooms: `GameWindow.start_camera_shake` or `add_camera_trauma` (not stable API),
  console `camera shake`. In an HD-2D room the amplitude is in the room's pixels (32 to a metre).
- **Rooms and start room** - Studio Rooms > **Set as starting room** (not a room edit). New rooms and 2D maps: project
  edits `add_room`, `add_map`, `link_rooms`; room edits `paint_tiles`, `resize_map`. Studio's "new room with a door"
  is one undo step (the room and both doors), as the same pair through `authoring.apply` is; a door that can't be
  placed adds no room.
- **HD-2D room for AI/CLI** - project edit `add_hd2d_room` (`label`, `width_m`, `depth_m`, `outdoor`; grass ground, a
  framed camera, the default sun) through `authoring.apply` (`mesh author apply`, MCP `apply_changes`). Precondition:
  the project already has Mesh's HD-2D starter kit, complete and current (the HD-2D RPG template has it; adding an
  HD-2D room in Studio, or placing a campfire there, installs or refreshes it; a model import does not). A change never
  installs or refreshes files, so without it the change is refused with that reason, dry run included, and nothing is
  created. A refused batch leaves the files as they were; after an undo the new room's map file stays until the
  project is closed, as with `add_room`.
- **Start room and shared player for AI/CLI** - project edits `set_start_room` (`key`: a room key; the world's
  `start_scene`) and `share_player` (`source`: a room that still has its own player, default the start room; every room keeps only where its
  player starts). Both go through `authoring.apply` (`mesh author apply`, MCP `apply_changes`): validated, one
  transaction, one undo step, reviewed as "Start room: a -> b" and "Every room now shares one player". A new game starts
  in the world's start room, at its start spawn, whichever menu starts it (the web and `mesh play` too; the runtime-only
  run and the export check agree on the room);
  `config.json`'s `start_scene` is used only when the world names no real room.
- **Items for AI/CLI/Studio** - project edits `add_item`, `set_item` and `remove_item` change `assets/data/items.json`
  through `authoring.apply` (`mesh author apply`, MCP `apply_changes`, proposals in a running Studio), validated, one
  transaction, one undo step (rooms and items together), reviewed as "New item: Wolf Pelt". `add_item(name, use, amount,
  slot, carry, description, picture)`: `use` is `nothing` (just an item: carries up to 99, so "bring five pelts" can be
  finished), `heal` (eat/drink, `amount` = health given back, default 5, above 0), `weapon` (`amount` = attack, default
  5) or `worn` (`amount` = defence, default 2, `slot` default `armor`); weapons and worn items carry 1 unless `carry`
  says. The id is made from the name once (unique) and never changes: `set_item(item_id, ...)` (an id or a unique name)
  renames the name people see only. `set_item` writes exactly what it is given and nothing else: a value the item already
  has changes nothing (no undo step), every other field, effect and tag stays, and only a real change of `use` takes
  away what the old use put there (its own effect, and the slot unless one is given) and puts the new use's
  default amount. An item whose fields aren't what the game reads (`"tags": null`) is kept as it is and not edited.
  An empty name, a name another item has, a name with a line break or half a character, a description that isn't text,
  a picture that isn't a picture file in the project, a number above 1,000,000, `heal` of 0 or less and `carry` below 1
  are refused. `remove_item` is refused, with the places, while anything names the item: a room's answer (gives, takes,
  asks for), a shop (stock and what it buys), a drop table, a chest in any form, a pickup or treasure chest, in a room,
  in a template (also a pack's) or in the shared player; the table of those settings is `ITEM_SETTINGS`. An item named in a room that this project
  doesn't have, or asked for in a number that can't be carried, is a warning (`warnings` in the answer, "Warning:" in a
  proposal, WARN lines in `mesh validate <scene>`), never a refusal. Saving writes only the entries that changed onto the
  file as it is then, in its own layout (the order of entries and of fields, spacing, line endings); an unchanged project
  is not a byte different; an unreadable or damaged items file refuses the edit in plain words and is never replaced; a
  file changed outside since it was read is kept as `items.json.outside-change.bak` and its other changes stay.
  Studio's play-test and rooms use unsaved items; stopping writes nothing. An item added to the file by something else
  while Studio is open is never written over: the add is refused, naming it, and a save that merged it knows it
  afterwards. `read_project` lists `items` (`data` holds the file's own entries; `items_error` says why there are none
  when the file can't be read). Studio: the Items panel (next entry). Limits: the game itself reads only the project's file, so items packs bring
  are neither listed nor in the way of a name; a separate game process reads the items when it starts.
- **Quests for AI/CLI/Studio** - project edits `add_quest`, `set_quest`, `remove_quest`, `link_answer` and `set_step_done` change
  `assets/data/quests.json` (a list of quests, or an object holding them by id: both are kept) through `authoring.apply`,
  as the items do: validated, one transaction, one undo step (rooms and quests together), reviewed as "New quest: Wolf
  Pelts" with its steps, what finishes them and its pay (what is removed is said first, nothing that changed is left out). `add_quest(title, description, start, steps,
  gold, xp, flags)`: `steps` is the whole list (a quest needs one), each a title or an object like `{"title": "Bring the
  pelts", "text": "Bring five pelts to the Hunter"}`; `start` is `answer` (default: an answer starts it, see `link_answer`) or
  `game`; `gold`, `xp` and `flags` (names set) are paid at the end, `start_flags` (names set as it starts, a quest field the
  game reads: `start_flags`, an object like `reward.set_flags`) as it starts. The id is made from the title once and never changes, so
  `set_quest(quest, ...)` (an id or a unique title) renames the title people see only; progress in saves is by id. It writes
  exactly what it is given: fields no form knows (toasts, requirements, other events), a trigger no form knows (a zone, a
  counter) and the order of the file stay; a step given with the id of one the quest has keeps that step's other fields;
  `steps` replaces the list. `link_answer(entity_id, node_id, index, quest, step, room)` makes an answer of a person's
  conversation start the quest (`step` `"start"`) or finish one of its steps (a step's id or title; `quest` none unlinks): the
  answer gets a fixed id (one it has is kept; one another person's answer has too is given an id of its own if nothing
  listens to it in any form, else refused naming who and the quest, unless `own_id` is true: then this answer gets an id of its own and
  that quest goes on with the others, said in the answer; unlinking is never refused for it, and says who else no longer does it) and the quest listens for that id, so rewording the answer or renaming the person
  breaks nothing. The answer sets no flag: the quest does (`start_flags`, `reward.set_flags`), true whoever starts it, and the
  first link gives a quest that has none `<quest>_started` and `<quest>_done` (a name used elsewhere, by another quest, an answer or an object's `SetGameStateOnEvent`, gets a free one, said in
  the answer); unlinking leaves them. Linking the start of a quest that started with the game says it no longer does. A step something else starts or finishes (a zone, a counter, an answer of one person)
  is refused, and named, never replaced; a link is exactly the trigger Mesh writes. `set_step_done(quest, step, defeated, flags)`
  has a step finished by somebody defeated (`defeated`: a name, the first of that name; it counts only while that step is the one to do), or by
  flags being set, or, given neither, by nothing: an answer linked to it is let go, whoever has it (`step` `"start"`: the one that starts the quest, which
  the game then doesn't start by itself). A copy of a person (paste) keeps its answers' ids, except
  ones a quest listens to, so that quest stays with the original. Limit: the quest hears the answer one frame after it is chosen, so the answers of
  the line that follows directly on the linking answer still see the flags as they were; a later line, a conversation opened
  afterwards and "Show when" see them. A save in which the quest was already running before `start_flags` was added does not
  get them afterwards. A "Choice once" answer that gets its id is
  remembered by its id from then on, so a player with an older save who took it before can choose it once more: the answer
  says so as a warning. An empty title, a quest with no step, a step with no title, two steps with one id, a reward the game
  would drop, a negative or non-finite amount, a title with a line break and a flag name with a space are refused;
  `remove_quest` is refused, with the places, while an object names the quest (`QuestGiver`, `QuestHook`,
  `QuestProgressOnEvent`, a counter hook: `QUEST_SETTINGS`), an object's event filter or another quest's step does, or an
  answer is linked to it, unless `unlink` is true: then those answers are let go first (the old AI delete tool, with Studio closed, refuses the same).
  `set_quest` taking steps away says what happens to a player at them. Quests packs bring are listed (`pack`, `readonly`) and refused for
  any change. A quest step or an object's event filter that names an item (`item_id` in what the event carries, or the value of a
  `payload_field` of it) counts as a use of that item: it keeps `remove_item` from removing it and an item that isn't there
  is a warning. A quest nothing starts, and one that waits for an answer nobody has (its person was deleted), is a
  warning. An odd file (an entry that is no object, an id that isn't text) lists and edits what it can and keeps the rest as
  it is; one that can't be used (not JSON, not an object holding quests) refuses every edit and is never replaced. While
  Mesh Studio has the project open the old AI tools (`add_quest_definition`, `update_quest_definition`, `edit_quest`,
  `delete_quest_definition`) are proposed there like the rest (with nothing open they write the file as before, through the
  same operations); Studio's play-test uses unsaved quests. `read_project` lists `quests` (with `answers`: where each linked answer is and
  what it does; `quests_error` says why there are none). Limit: `mesh validate <scene>` doesn't read quests.
- **Quests panel** - Studio, Objects tools, **Quests...**: every quest with a search; **+ New quest** (a title and its first step); a click opens
  a quest's form: title, how it starts (**With an answer**, chosen from every answer of every person, or **As the game starts**), its steps
  in order (what there is to do, what the log says, **Done when**: an answer, a defeat, a flag is set; up, down, take it out), gold and
  experience at the end. **Go to this answer** opens its conversation. The other way round, an answer in **Dialogue** has a **Quest** row: what
  it starts or finishes, **+ New quest** there makes one it starts. Beside a box of flags, **Pick** lists the flags the rooms
  use, then "Wolf Pelts is started" and "is finished" of every quest, with a search. Taking a step out, or a quest that answers are linked to, says first what that means for players' saves and for
  the answers. **More** has the description, the flags the quest sets, what else the file holds for it (kept, changed only in the file) and its id. What
  starts or finishes a step in a way no form has is named "made in the file" and kept; quests packs bring are shown, not changed. The same
  edits as `add_quest`, `set_quest`, `remove_quest`, `link_answer` and `set_step_done`; looking changes nothing. Limits: one thing finishes a
  step; renaming somebody who has to be defeated doesn't rename them in the quest (it says that nobody is called that); requirements before a quest and toasts are made in the file.
- **Templates: change one, use for all** - project edits `make_template`, `update_template`, `rename_template` and
  `remove_template` change `assets/prefabs.json` (the templates an object is placed from) through `authoring.apply`: validated,
  one transaction over the template and every room it touches, one undo step, saved with the rooms (all or none). Placing a
  template (`place_prefab`) notes it on the object (`placed_from`, a note the game ignores; a room file from an older Mesh that
  has it is refused: the entity schema is strict); nothing already placed is rewritten to add it. `make_template(entity_id,
  name)` makes a template from an object (its id from the name, never changed) and notes the object. `update_template(template,
  entity_id, settings)` makes one object's settings the template's and brings **copies** along **where they still equal the
  template's old value**: a copy with its own value keeps it and the summary says so. Objects that **follow** the template (they
  have a `prefab_id`, like many in older rooms) change by themselves in every room, also ones nobody opened, except where they
  have their own value: no room is written for them. Place, name, height, walking route, `layer`, the link to the template, and
  what belongs to the room (the flags it shows when, whom it follows or hurts, where a door leads) are never copied
  (`not copied` is said). A setting is one field (`scale`), one setting of one behaviour (`Health.max_hp`) or a behaviour being
  there (`+Loot`); lists and conversations are compared whole. Where a whole behaviour comes or goes, a copy with a value
  of its own in it keeps all of it. Who speaks: an object's own name, or that of another one made from the template, is no setting, and nobody's is changed. The summary starts with the totals and every object that keeps its
  own value, then the template's changes, then every object that changes (all of them, whole values); `template_plan` is the same
  computation without doing it. Refused while a room can't be read, for a template a pack brings or one that builds on another
  (`base`), and `remove_template` while an object follows it. `rename_template` changes the shown name only. The shared player
  is an entry of the same file and is saved with the same rule as any template: only changed entries are written, onto the file as
  it is at that moment, with the order, spacing and unknown fields of the rest kept (the player entry no longer moves to the front
  and nothing is re-sorted). `read_project` lists `templates` (with how many objects are made from each and follow it).
  What stays with each object is one table by behaviour (`PLACE_KEYS`, `PLACE_WHOLE`: routes, whoever of the room is named,
  doors whole, lights, unlock events, a daily schedule, "Show when"), named once in plain words ("Stays with each Wolf: walking
  route, whom it follows"); answers a quest listens to stay with the original; the template is checked as the game loads it
  before it is written; two objects with one id in a room, and two templates with one id, refuse the change; `remove_template`
  also refuses while an encounter set or a pack's variant names it. `template_plan` gives the same plan and `notices()`.
  Limits: objects placed before this have no note and stay unconnected; a variant (`variant_id`) may set some of
  the settings on top (said); `mesh validate` doesn't read templates.
- **Templates in Studio** - on every object one row says what it was made from: **Made from Wolf (7 in 3 rooms)**, or **Follows Wolf**; a click opens Wolf's page. **Make a
  template from this...** makes one of anything placed, also of something placed from another template (a wolf begins as a Person): it is made from the new one then and that is
  at once among the objects to place, saved or not. **Use this one's settings for every Wolf...** lists what this one has that the template hasn't, each with a tick, how many change and,
  by name, who keeps their own (Health 14), what stays with each one (walking route, whom it follows); **Change them** does just that, one undo step over every room. **What it says**
  isn't ticked at first. Loot and other lists are told by their rows ("Wolf Pelt x3 (was x1), 50 gold (was 5)"). On one of the pieces a project starts with (Person, Sign), a template of its own is offered first, and it is said when every Person would look and act like this one.
  **Templates...** (Objects tools) lists them with a search: rename, where they are, put one in this room, delete (it asks; what is placed stays). Looking changes nothing. The same edits
  as `make_template`, `update_template`, `rename_template`, `remove_template`. Limits: objects placed before the template was made aren't found; the tabs of one that follows show empty boxes
  where the template gives the value.
- **Items panel** - Studio, Objects tools, **Items...**: the project's items with their pictures and a search; **+ New item**; a
  click opens an item's form: name, picture, what it is for, how much it heals / its attack / its defence, where it is worn
  (the game's `equipment_slots`), how many can be carried, and where it is used. **Put one in this room**: a click on the map
  places it to be picked up (it needs a picture). **Delete** is refused, with the places, while something uses it; undo brings a deleted
  one back (and while a room's file can't be read: "Village: can't be read"). A change of what it is for says first what the item would lose (its healing, where it is worn). **More** has the
  description, names what else the file holds for it (bonuses, layers, tags: kept, changed only in the file) and its id, which never
  changes. The same edits as `add_item`, `set_item` and `remove_item`; looking changes nothing.
- **Bring me something** - Studio, **Quests...**, **Bring me something...**: who asks, what they want and how many, what they give (an item, gold, or only
  thanks). Mesh makes the quest and the talk in one undo step: a line that asks ("I'll do it" starts the quest), one while the player is at it
  ("Here you are" needs and takes the things, gives the pay and ends the quest) and one of thanks, all ordinary lines to rewrite. What the person
  said before stays: "Not now" and "Not yet" lead to it, and after the quest it is what they say. An opening of theirs with an answer a quest waits for
  comes before the errand; their other openings wait until it is done, and a second errand until the first is: both are said. "Only once" of the talk goes
  off, and an old answer that gave something once becomes "Choice once": said. Deleting such a quest names the lines made for it and takes them along (one
  given other answers stays); what waited for it goes on. For AIs and the CLI: `add_errand` (`entity_id, item, count, give, give_count, gold, title, room`),
  which returns the quest's id, and `remove_quest` with `unlink` true. A proposal says "Al asks for 2 x Wolf Pelt and gives 5 gold". Refused: more than can
  be carried, an item that isn't there, the player, words made in the file in a way Mesh can't change (`dialogue_text`, `lines`, settings beside the
  behaviour), somebody whose opening a quest waits for always applies. Limit: an opening for a quest
  that is started, without "and not set" for the finished one, goes on hiding the errand after that quest: said, with the way out.
- **Items picked in Studio** - wherever Studio shows a setting that names an item, a button picks it by name and picture;
  no id is typed: a conversation choice's Takes, Gives and Must have (how many of each) and Costs gold; `PickupCollectible`
  (with how many), `RewardChest` and `InventoryHolder` in the Behaviours tab; what a `Vendor` sells (item, price, how many are
  left: empty is no end of them) and buys, what a `DropTable` drops (an item, from how many to how
  many, or an amount of gold; the chance in percent); the conversation tester's pretend items. The picker
  searches as you type (Enter takes the first), and **+ New item** makes one there (a name, and what it is for: just an item,
  eat/drink, weapon, worn), used where it was asked for in the same undo step. A number that can't work is refused in words
  beside its box, which keeps it to correct (a comma is a decimal point in every number box of Studio, `2,5`; `1,500` and
  `1.000` are refused, as they could be thousands); an item the project doesn't have, more of it than can be carried and an object
  with no picture (E doesn't reach one) are said, not refused. What a row can't show is named "made in the file" and kept as it is, also
  when a row beside it changes. Limits: a new item starts with its kind's defaults (the Items panel changes them); a setting
  written beside the behaviour in `behaviours`, or on the object itself, is named and not changed there; coin pictures (`DropTable` `coins`) are still typed as JSON.
- **2D parallax backgrounds** - `background_planes` (and legacy `background_layers`) in the room file. The old editor's light keys (`color_rgba`, `cookie_id`, `cookie_scale`, `cookie_rotation_deg`, `cookie_offset_px`) are in the room format too. 2D rooms only: an HD-2D room draws neither planes nor cookies.
  [mesh_scene_spec.md](mesh_scene_spec.md)
- **Saves** - exported games keep each player's saves and settings in their own folder. A game's own autosave can
  skip the "Game saved" toast: `window.save_manager.save_game(slot, quiet=True)` (a failed save still says so).
  An object a game spawns during play (`scene_controller.create_sprite`, then `add_sprite_to_layer`; a dropped item)
  stays through saves and loads in that room, but is gone once the player leaves the room and comes back. Give a new
  object a new `id`, never one the room's own objects use. One that reuses the id of an object that is gone starts as
  new: what the room remembered of the gone one (a looted chest) is forgotten.
  One save store: save slots (F5/F9 and the `quick_save`/`quick_load` actions use the `quicksave` slot). The title
  menu's Continue loads the newest slot that loads (by the time saved in it, then the file's), passing over damaged,
  newer-version or room-missing ones. Older `saves/save_1.json` and `quick.json` saves still load, as their own rows
  in the Load lists ("Older save (save_1)", "Older quick save"; Continue's only when no slot loads); they are never
  written, and new saves can't use the names `save_1`/`quick` (a slot saved under them before is still a slot, read
  only). Limit: the title menu shows only where it opens (the engine
  checkout, the web, a `main_menu_scene` project). A project's saves are always its own: one chosen in the project
  browser (a `config.json` or a `packs/` folder; one with no `config.json` runs on the engine defaults, based in its
  folder; found from the current folder, a `packs/` folder that the `config.json` project above it lists in its
  `content_roots` is that project's, but one chosen is opened as given) never saves into, or loads from, the folder Mesh started in; a recent project that is no longer one is
  refused, named. Saves that landed elsewhere (before #910) are copied in with
  `mesh saves import <folder> [--project DIR]`: copy only, the originals kept as they are, never over an existing
  save (`<name>_2`...), one line per file; files that don't load, or are already there byte for byte (a second run), are skipped, named.
  [save_roundtrip.md](save_roundtrip.md)

## Sound

- **Buses and volumes** - music, ambience and SFX buses under master, player sliders in Settings.
  [audio.md](audio.md)
- **Room music** - track, continue or silence on entry, with crossfades: room edit `set_room_music`.
- **Sounds in the world** - positional loops (a stream, birds) with radius, distance, pan: `SoundEmitter`
  behaviour; room edit `set_sound_emitter`. `occlusion` makes them quieter behind walls (no real filtering).
  From game code: `window.audio.play_loop(key, path, volume=, pan=, pitch=)` (`pitch` 1.0 as recorded, 2.0 an
  octave up and twice as fast; asked again it changes) and `stop_loop(key)`. [audio.md](audio.md)
- **Weather sounds** - rain as loud as it falls, wind as hard as it blows: `settings.weather_sounds`; room edit
  `set_weather_sounds`; `indoors` hears the weather outside in an indoor room (quieter, not muffled). The wind's
  gusts follow the picture's clock, so while paused its loudness holds.
- **Limits** - no reverb or filters (a one-shot behind a wall plays its `*_muffled` file if the game has one); music
  and ambience loop without a gap (WAV everywhere, MP3 and OGG on Windows), but an MP3 holds about 40 ms of silence
  of its own: use WAV or OGG for loops. OGG on Windows needs Microsoft's codec extension. Sound plays on through
  room loads (about 2 s queued ahead; a single stall longer than that still breaks up).

## Game UI look

- **UI theme** - config `ui_theme` (off by default: the engine's own look): `fonts` (project .ttf/.otf files to
  register), `font` (a family or a list, the first installed wins), `text` / `text_dim` / `accent` colours
  (`[r, g, b]` or `[r, g, b, a]`), and `frames`: named 9-slice pictures (`{"image": path, "slice": [left, right, top,
  bottom]}`; corners kept, edges and middle tiled, drawn pixelated; a frame drawn smaller than its borders shrinks
  them in proportion, keeping their outer pixels). Then per element `font`, `font_size`, `text`,
  `text_dim`, `accent`, `fill`, `outline`, `outline_width`, `frame` (a frame's name) and `pad` (`[x, y]`); an element's
  value wins over the top level's, which wins over the engine default. Themed now: `toast` (also the HUD counter; `top`:
  the first toast's distance from the window top), `objective` (the pinned objective; a box only when given a frame,
  fill or outline), `hud` (HP/XP bars: `bar_frame` around both, `hp_fill`, `xp_fill`; `fill` is the plain bars'
  background), `prompt` (the interaction prompt; `anchor` "default" or "bottom_center", `keycap` true draws its key
  as a keycap sized to its `font_size`, its letter in the prompt's `fill` colour), `quest_log` (`selected_fill`, `selected_outline` behind
  the chosen quest; `text_dim` also greys done quests), `dialogue` (the dialogue box: `font_size` the text's,
  `speaker` / `speaker_font_size` the name's, `speaker_frame` a plaque behind the name, `choice_font_size`, the chosen
  choice in `accent` on `selected_fill`, the others in `text_dim`, `disabled` ones in that colour; `pad` and the sizes
  lay the box out, the line heights following the sizes; the text wraps by an estimate of the font's width, not
  measured; the box grows until the text, as the font draws it, ends above the answers) and `pause_menu` (`backdrop` over the game, the panel's `frame` / `fill` / `outline`, `selected_fill` /
  `selected_outline` on the chosen button or save row, `row_fill` behind the other save rows, `slider_track` / `slider_fill` /
  `slider_knob`; texts in `text`, gray ones in `text_dim`, the chosen in `accent`; `font_size` is the buttons' (20 by
  default) and scales the other texts with it, not the rows; `pad` replaces each page's own padding) and
  `room_name` (the room-name card; `top`: its distance from the window top, 40 by default), `minimap` (the minimap). `shop`,
  `character`, `game_over` and `help` are accepted but not drawn themed yet. A value of the wrong kind or out of range, or a misspelt key, makes the config invalid (refused, as any
  config.json error). An unknown frame name, an uninstalled font family or a missing or unreadable font or frame file
  warns once while the game runs and falls back (the default font, the plain box); `mesh check` reports those files
  and names and `mesh export build` refuses them. Studio's own panels never use it.
  E.g. `{"font": ["Georgia"], "text": [250, 244, 226], "frames": {"thin": {"image": "assets/ui/panel_thin.png",
  "slice": [28, 28, 28, 28]}}, "toast": {"frame": "thin", "pad": [18, 10]}}`.

## Window and screen

- **Window size, fullscreen** - config `width`, `height`, `fullscreen`, `resizable`: the game's own window. A small 2D
  room is framed in black; an HD-2D room renders at the window's size (a bigger window shows the same world, larger).
- **Player's window settings** - the pause menu's and main menu's Settings, kept per player with the other settings
  (`user_settings.json` `window_mode`: windowed, fullscreen or borderless; `window_size`: a preset that fits the
  screen's work area with its title bar, or the game's own size). Applied when the game starts; windowed/fullscreen
  and the size also at once; borderless (a borderless window at screen size) at the next start. Fullscreen covers the
  screen at the desktop resolution (no display-mode change). Only a game's own window: its `main.py` makes it with
  `GameWindow(..., player_window=True)` (new projects' and Mesh's do; an older project adds it). Tools (`mesh perf-run`,
  `mesh trace`, the public runtime API), `mesh play`, Mesh Studio and its play-tests keep the window they ask for (no
  window rows there). Older settings files load and save unchanged. Limit: the primary monitor's work area.
- **Text size** - Settings **Text Size** (75% to 200%): the player's `text_scale` for engine text (not in Studio's
  play-tests). Pixel-sized boxes and pictures don't scale.
- **Native pixels (Windows, opt-in)** - config `native_pixels` true, or `MESH_NATIVE_PIXELS=1` (`0` forces it off),
  read by the game's `main.py` (`set_game_dpi_mode()`) before the engine loads. Mesh is normally DPI-unaware, so on a
  scaled display Windows stretches the game (125%: a 1920 x 1080 window is 2400 x 1350 on screen, soft, and with its
  title bar it doesn't fit a 1440p screen). Native pixels draws in the screen's own pixels: crisp, the size it says;
  UI drawn in pixels looks smaller (by the display's scale). Only `python main.py` (the game's own or Mesh's): not
  `mesh play`, never Studio or the editor (Studio, `mesh edit`'s editor and the legacy editor's F4 all refuse such a
  process). A project made before needs its `main.py` to call `set_game_dpi_mode()` instead of
  `set_process_dpi_unaware()`. Native only when Windows accepts the awareness; else the game runs as always.

## Making and checking games

- **Starting Mesh** - `Mesh Engine.bat` (Windows) opens the launcher with Python 3.13, 3.12 or 3.11, the first one that
  has the packages Mesh needs; if none has, it names what is missing or damaged and the command that installs or
  repairs it. `mesh play`, `mesh edit` and `mesh doctor` in a folder that isn't a Mesh project say so in one line, before
  any window, and exit with status 1 (`mesh play ROOM.json` still plays a room file on its own). `mesh play` also works
  from a folder inside the project; `mesh edit` and `mesh doctor` then name the project's own folder.
- **Checking a project** - `mesh doctor`: every failure names an error (for a `config.json` it can't read, the file and
  the place in it), and names the rooms its quality gate refuses. A missing `content.lock.json` is a warning only when
  there are packs to lock: more than one content root, or one with a `manifest.json`. Both it and `mesh validate ROOM`
  warn about settings that would do nothing in the game: several flags written as one name, flags on the object itself or
  wrong in its prefab, and a `target_name` / `collect_by_name` nothing in the room has. An object your own code makes
  while playing isn't known there: ignore the warning for it. `mesh doctor` also says when an object needs a quest and
  the project has no `quests.json`; the game itself says nothing of it.
- **Mesh Studio** - the editor: rooms, objects, behaviours, dialogue, lighting, sound, HD-2D tools, undo, save.
- **Legacy editor** - the old in-game editor (HD-2D look presets, parallax planes, asset renames). Only `mesh edit` on a
  project without a world, or any launch with `MESH_LEGACY_EDITOR=1` set before it starts; F4 opens and closes it. A game,
  `mesh play` and an export don't have it: `window.editor_controller` is `None`. When `mesh edit` opens it, one line in
  the terminal says why and what to add to `config.json` to get Mesh Studio. [developer_guide.md](developer_guide.md)
- **AI authoring** - checked room edits from an AI, with previews and undo: `mesh author`, MCP server.
  [mcp_server.md](mcp_server.md), [ai_authoring.md](ai_authoring.md)
- **Runtime debugger** - an AI reads a running play-test's state. [runtime_debugger.md](runtime_debugger.md)
- **AI playtesting** - an AI plays a running play-test. [ai_playtesting.md](ai_playtesting.md)
- **Dev console** - in-game commands. [console.md](console.md)
- **Debug mode** - `mesh play` (or a play-test in Mesh Studio), then Shift+F3: the command palette (Ctrl+F1), tile paint (F11), entity paint (Home) and
  capture (F2), without the legacy editor. Not in a game as players run it. Changes stay in memory until the room is
  saved: Ctrl+Shift+S arms saving, then Ctrl+S writes the room's file. Ctrl+Z undoes a tile stroke. Adding an
  entity has no undo of its own: Ctrl+Z goes back to before the last tile stroke or removal, and takes entities added
  since with it.
  A save writes only what was edited with these tools, never what the game changed; with nothing edited it writes
  nothing. In a Studio play-test these tools work but saving is refused: what is changed there ends with Stop.
- **Input** - rebindable keys and gamepad: `config.json` `input_bindings`; quick save F5, quick load F9;
  `interact_next` R (a config without it gets R unless another action already has R).
  [input.md](input.md)
- **Controls page** - Settings, **Controls**, in the pause menu and on the title screen: the player gives an action
  another key, kept for the next starts (`keybinds`, one key an action; it wins over `config.json`): in the game folder's
  `artifacts/settings.json`, an exported game's in its player's own folder ([packaging.md](packaging.md)). Listed are the actions the game gives a key: `"attack": []` in `input_bindings` leaves Attack
  out. A key another listed action has is swapped; the engine's own keys (Esc, Enter, P, the F keys the engine uses...),
  Heavy Strike's and Guard's as the game's prefabs and rooms set them, and a key bound to an action the engine doesn't know are refused. So a game whose code reads
  a key itself names it, `"dash": ["K"]`, and no player can put Attack on K. The E prompt, Help, the first hint, the
  quest log, the character page and the bag then show the player's key. A game whose code reads the actions' keys itself
  can take the page away: `window.pause_menu.saved_keys = None` (the title screen's too; keys a player saved earlier then don't count
  either). When an update of the game puts something else on a key a player chose, both hear it and the page says so.
  Limits: no gamepad buttons; keys written into a room's own texts stay ("talk with E").
- **Languages** - engine and project locales (`engine/i18n.py`); exports ship them.
- **Tweens and cutscenes** - `engine/tweens.py`, `engine/cutscene_runtime`, `CutsceneTrigger`. The camera steps
  `camera_focus` (cuts to an object) and `camera_pan` (to `x`, `y` in `duration` seconds) work in 2D and HD-2D rooms. The
  camera stays where the step put it until the next camera step or the end of the cutscene (a 2D room's `CameraFollow`
  does not pull it back), inside the room's camera bounds, then glides back to the player.
  A cutscene cut off by a defeat or another cutscene gives the camera back; a room change puts it on the player, and a `camera_pan` that is still running carries on without holding the new room. A camera step that comes right after a step that changes the room isn't held either (put a `wait` longer than the room's fade-out before it). Limits: no
  zoom or shake step; a save made in the middle loads with the camera on the player until the next camera step.
- **Export** - `mesh export build` writes `dist/bundle`, played with `python main.py`. No `.exe` or installer. It bundles each HD-2D model, ground texture and backdrop image named by each room the export reaches (start, menu, world rooms and door targets), found as the game finds them; it refuses, naming the room, when one is missing, absolute, outside the game's content, linked out of the project, or the room's HD-2D settings are ones the game can't read. It also bundles the game's own Python files that `main.py` imports (`import helpers`, `from rules import combat`, `from rules import *` with a literal `__all__`; through packages, relative imports and imports inside functions), and nothing else of the project's Python: the build prints their names. It refuses, naming the line, only an import that certainly runs (module level of `main.py` or of a file such imports reach) and is found neither in the project nor installed, a file reached through a link pointing out of the project, and `mods/`, which is never exported. An import that may not run (in a `try` that catches `ImportError`, an `if`, `with contextlib.suppress`, a function, or a name found in `assets/`, `packs/`, `scenes/` or `worlds/`, which ship whole, or in a folder of the game that a file puts on `sys.path`) that is not found is a printed warning and the export goes on. Names made at run time (`importlib.import_module`) and files a module reads beside itself (`table.json`) are not followed or shipped. Its `bundle_manifest.json` names the engine's own git commit (`git_commit`) and the game's (`game_git_commit`): [versioning_and_provenance.md](versioning_and_provenance.md).
- **Which Mesh is this** - one line with Mesh's version and git commit, Python, arcade, pyglet and the system (no path or
  name): `mesh --version`, the top of `mesh doctor` (`engine` in its `--json`), and the first line a game's or Studio's
  log gets from Mesh (`engine/version_info.py`). The log adds the graphics card and driver once the window is there. What
  can't be known is `unknown`; the log leaves uncommitted changes `not checked`, since asking git would slow the start.
- **OpenGL checks** - a game, `mesh play`, an export and Mesh Studio ask the graphics driver for errors after the calls it
  can refuse (reserving memory, making textures, buffers and shaders), not after every one as pyglet does by itself: about
  half the time of a frame. What it refuses to make goes off alone, as before (water, bloom, a room's 3D), and the log says
  so. An error of another call is logged once, and the game goes on; out of memory while drawing also tells the player once,
  to save and start again (text `UI_GRAPHICS_MEMORY_FULL`). A refused draw is only missing (water, footprints, a campfire,
  bloom, character shadows, the rain's shelter), never a black screen: a 2D room is then lit without shadows, a 3D room drawn
  without its colour grade, haze and blur (at most a second late). On Windows, a mod that calls OpenGL through
  `pyglet.gl.gl_compat` gets no checks there (`pyglet.gl` has them). `MESH_GL_CHECK=1` checks every call, to find the one behind a logged error:
  it raises there. Nothing to set in a game's `main.py`; an older one gets it too (`engine/gl_checks.py`).
- **A game that can't start, with no console** - a game started with `pythonw` (or a shortcut or file association to
  it, or a frozen `--windowed` build: Windows, no `sys.stderr`) that fails before its loop runs (its config, its window,
  its first room) shows one message box: the reason, its log (`<Mesh's user folder>\logs\game-<game folder>.log`, with
  the details) and "The game will now close"; after OK it exits with status 1. Every `main.py` gets it, old ones too
  (`load_config` installs it: `engine/startup_errors.py`). Never with a console, nor in an automated run (pytest, a
  hidden window), a headless run (`MESH_HEADLESS`, `PYGLET_HEADLESS`, `ARCADE_HEADLESS`), a `mesh_net` server, host or
  client, nor for an error after the game is running. `MESH_NO_ERROR_DIALOG=1` turns the box off (for automated pythonw
  launches); the log stays. A project's own `sys.excepthook` still runs, after the box. With no place for the log (the
  user folder can't be made) the game runs as before, with no log and no box. Limits: a failure before `load_config`
  (an engine or arcade import error, DPI setup) still exits silently; a `mesh_net` server started by its script path
  instead of `-m` isn't recognised as a net launch (harmless: a server isn't run under pythonw).
- **Multiplayer (experimental)** - local loopback co-op server, shared rooms, parties, persistent characters.
  A project's own room: `python -m mesh_net.server --project DIR --scene ROOM` and
  `python -m mesh_net.scene_client --project DIR --scene ROOM` (loopback only). A room it can't run is refused,
  naming every reason; what it shows but doesn't run online (dialogue, quests, shops, wandering NPCs...) is printed
  by the server and each window. `--strip-unsupported` is a DEGRADED diagnostic, never real play nor a
  compatibility mode: it shows how much of a refused room the server could run, printing each thing left out as
  DEGRADED and marking each window's title. `python -m mesh_net.audit --project DIR` lists every room it can't
  host and why. Limits: one room per server (no doors), no game flags or time of day (gated objects refused), no
  rivers or ponds, no solid or enemy movers but FloorRoute, no game's own behaviours, no links out of the project
  (links, junctions and hard links are not copied); a trusted, operator-supplied project on a stable filesystem
  only: not a sandbox for an untrusted project, nor safe while the project is being changed. Not an online or MMO
  service.
  [networking/README.md](networking/README.md), [n6_scene_integration.md](networking/n6_scene_integration.md)
- **Game Python** - a game's own `main.py`; only `engine.public_api` is a stable API.
  [public_api.md](public_api.md)
- **Project mods (`mods/`)** - the way a project's own Python (a behaviour, an event hook) runs in Mesh Studio, its
  play-tests and `mesh play`: each `mods/<id>/` holds a `mod.json` (`id`, `entry_point`, `dependencies`) and an entry
  module whose `create_plugin()` returns an `engine.plugin_system.MeshPlugin`; its hooks get a `PluginContext`
  (`event_bus`, `scene_controller`, `console`, `audio`, `engine_config`, `asset_manager`). Loaded and enabled when a
  window opens the project, one INFO log line per mod (its id and folder); on a project switch the last project's are
  unloaded and the behaviours they registered removed. The console's `reload_behaviours` keeps them. Limits: runs the
  project's code when it opens, with no prompt (open only projects you trust); an internal API, not
  `engine.public_api`; not exported (`mesh export build` warns, naming the folder); not seen by MCP or CLI authoring;
  not online; no hot reload. `engine/plugin_system.py`

## Not in the engine (a game builds these, or asks for them)

Speech bubbles, hit stop, screen flash, swimming, animated 3D models,
rivers in 2D rooms, standalone executables, online multiplayer.
