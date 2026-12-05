# Online game rules: the Step 5 contract (investigation, nothing built)

Status: architecture study for staged online Step 5 ("game rules on the server"). No engine change. Sources read at
engine `4b6a5786`, Saltwake's combat branch at `3cb3b00` (its `main.py`, 6,433 lines), and Mesh branch
`feat/c1-combat-rules` at `aaab0c47`. **[V]** means verified in code at those commits. **[I]** means inference or
recommendation.

## 1. Summary and recommendation

Saltwake's rules all run inside one `main.py` that replaces the window's update and key handlers **[V]**
(`main.py:6294-6397`). `mesh_net` runs none of it. The server simulates its own hand-written subset of the engine:
movement, levers and doors, enemy HP and drops, using pure engine models (`combat_model`, `physics_model`, the HD-2D
`World`, `FloorRoute`) **[V]** (`mesh_net/scene_room.py:1-45`). The client keeps only `Animator` **[V]**
(`scene_client.py:25`).

Two findings shape the answer:

1. **Part of `main.py` now duplicates engine features** that landed after it was written: dialogue
   `give_item` / `take_item` / `require_items` (#816), `defeat_mode: "respawn"`, `set_hd2d_light` (#834), scene
   fades, `ui_theme`, damage numbers and hit flash.
2. **The game already writes its core rules the right way in places.** `Progression` and `SkillTree` are pure,
   data-driven and documented "so a server can run the same" **[V]** (`main.py:142-243`, `2497-2550`). The rest
   (combat outcomes, buffs, food, skills' effects) is tangled with sprites, frame `dt`, unseeded RNG and display names.

**Recommendation [I]: data first, then engine features, then one pure rules layer. No plugin system and no
scripting.**

- **Shared definitions** stay in project JSON: the engine's own files where they exist (items, quests, dialogue,
  `DropTable`, `PatternAttacker` patterns), the game's data files (`progression.json`, `skills.json`,
  `defences.json`, `big_ladle.json`) for the rest.
- **Generic RPG rules move into the engine,** so both runtimes get them: consumables, timed buffs,
  attribute-to-stat tables, a crit/defence table, repeatable quests.
- **Bespoke rules** (Big Ladle's stew and stagger, Over Here!) stay game Python, written as pure functions over
  plain state with a player id and an injected RNG and clock.
- **At Step 5,** the server would import exactly those functions through one narrow, project-declared hook. That
  is a decision for the owner then, not now. The contract below keeps either outcome cheap: if the hook is refused,
  the same pure functions become engine behaviours.

## 2. Inventory of `main.py` (line ranges at `3cb3b00`)

Classes:
- **(a)** the engine already does it;
- **(b)** pure rules that could be a graphics-free model;
- **(c)** presentation;
- **(d)** single-player by design.

| System | Lines | Class | Touches (window / sprites / input / time) **[V]** |
|---|---|---|---|
| Character record (`schema_version`, `id`, `name`, `appearance`), appearance swap | 72-127 | b + c | state var; rewrites Animator textures each update |
| `Progression` (XP curve, attributes, stats) | 142-243 | b, already pure | none |
| `Growth`: earn XP, level-up, quest rewards paid once, stats pushed onto behaviours | 244-425 | b tangled with c | writes `Health.max_hp` and AutoAttack fields every frame; toasts, sound |
| Errands: request flags become item moves, quests started by flags, inventory-mirror flags | 426-580 | mostly **a** (#816 choice items, `QuestGiver`, `QuestProgressOnEvent`), rest b | inventory, quests, toasts, polled every frame |
| Autosave on progress | 581-612 | d | save manager |
| Crabs combat layer: crit and miss/dodge/parry/block rolls, hit share, shell and shield, damage overrides | 965-990, 1185-1300, 1887-1987 | b tangled with c | unseeded `random.Random()` (903-910); keyed by `mesh_name`; mutates `fighter.damage` per frame |
| Boss rules: charge carry, wall daze, stun, knock-back, stagger, call for help, stew | 1313-1349, 1643-1820 | b tangled with c | moves sprites with `attack._move`; `dt`-integrated |
| Defeat: wake at home | 1415-1430, 1897-1903 | **a** (`defeat_mode: "respawn"`) + d | clears `game_over`, requests a scene |
| Regeneration, food and drink buffs, Sharpened, potions | 1988-2035, 524-534, 2336-2353 | b | Python-attribute timers on `Crabs.clock`, not saved |
| Squire skills: `SkillTree` pure, `SquireSkills` effects and cooldowns | 2497-2899 | b (tree pure) + c (tab) | effects act on sprites and behaviours |
| Fishing | 2072-2186 | b + c | module `random.uniform` / `random.choice` |
| Gull, glints, NPC manners | 2187-2296, 3494-3556 | c | sprites |
| Action bar, HUD, damage words, swing smears | 2297-2476, 2900-3271 | c (partly **a**: `damage_numbers`, `hit_flash`) | `time.monotonic` blinking |
| Title screen and save slots | 3272-3493 | d + c | input, text |
| Fade with timed words | 3557-3716 | c (partly **a**: scene fade) | replaces `window.request_scene_change` (3576); runs rule callbacks at its midpoint |
| Story: mood picked from flags, supper, sleep, rest, herbs, auto-started talks | 3738-3953 | b (mood, handlers) + c (light: **a** `set_hd2d_light`) | moves the player, heals, writes renderer settings (3783-3789) |
| Raid: followers, horns, portcullis, flags derived from other flags | 3994-4268 | d + b | moves NPC sprites, `random` horns |
| Cutscenes: Entrance, Quay, Ashes, Patrol, Reveal | 4283-4869 | d | camera, input block, NPC walks, flags at the end |
| Coast ambience, music | 4878-5097 | c (partly **a**: `SoundEmitter`, `set_room_music`) | wall-clock time |
| Bag (equip, eat, drink), skin, speech bubbles, controls help | 5098-6260 | c; Bag's equip/eat are b commands | patches `DialogueBox`, `PlayerHUD`, `HelpOverlay`, `PauseMenu` (5913-6260) |
| Room border | 6276-6293 | b (should be room collision, **a**) | moves the player sprite |
| Wiring | 6294-6400 | none | replaces `on_update`, `on_key_press`, `on_key_release`, `on_text`, `audio.bus_gain` |

The module's top level imports only the standard library and reads JSON **[V, by reading; not executed]**. A
graphics-free importer could therefore load its pure classes today.

## 3. The split, and the options

The target has three layers:

- **(i) Definitions:** JSON, read by both runtimes.
- **(ii) Simulation:** one graphics-free, tick-stepped implementation, run by `GameWindow` in single-player and by
  `mesh_net` online. This is M4's pattern (the shared movement and hitbox model). C1's `combat_phases`, on the unmerged
  `feat/c1-combat-rules` branch, also runs at `TICK_HZ = 20`, equal to the protocol's rate **[V on that branch]**.
- **(iii) Presentation:** subscribes to events and state and decides nothing.

Options evaluated **[I]**:

| Option | Verdict |
|---|---|
| **A. Everything as engine behaviours and data; no game code online** | Right for everything generic: the server already speaks only `behaviours.json`, data has the smallest attack surface, and Studio and AI authoring see it. Wrong as the *only* route: every one-off boss mechanic would turn behaviours into a rules language. |
| **B. A game-rules module behind a narrow command/event API, loaded by both runtimes** | Right for the bespoke remainder. Minimum: the project names one module (today `main.py`'s pure section); the server checks it imports without Arcade, pyglet or `GameWindow`, then calls `handle(state_view, player_id, command, ctx) -> events` and `tick(state_view, ctx)`, with `ctx` carrying the clock, a seeded RNG and data. That *is* an extension point, but not the parked plugin system: one module, no lifecycle, UI, mods folder or dependencies; supplied by the server's operator, never by clients. Its cost is a stable state-view API. (`engine/plugin_system.py` already loads a `mods/` folder from `game.py:707-719` **[V]**, while capabilities.md says "No plugin system": don't build on it.) |
| **C. Server-side scripting (Lua, a DSL)** | Rejected: a second language, sandbox and debugger for one game, duplicating Python and action lists. |
| **D. Separate rule sets for single-player and online** | Rejected: guaranteed drift. `mesh_net` already mirrors `DropTable` in `roll_drops` (`scene_room.py:1056`) **[V]**, which shows the cost even at small scale. |

**Recommendation: A by default; B-lite only if the bespoke remainder grows**, decided at Step 5. Today A covers
everything the game has except the Big Ladle boss and Over Here!, which can become two engine behaviours. B's
state-view API is the expensive part and a lasting commitment, so it has to earn its place. Until then, the gameplay
session writes rules so that either route is a move, not a rewrite.

**Per-player world state** is the larger Step 5 problem, more than code location. Every Saltwake flag is one global
`GameState` **[V]**. The server refuses any room whose entities or structures are gated by flags, because "a shared
room does not have" them **[V]** (`scene_room.py:401-411`). **Don't build phasing [I].** N7 already gives each party
its own instance of an `expedition` room **[V]** (`world.py:1-8`). Story rooms (the cottage, the camp, the burning
village) become party instances that read the party leader's character flags. Shared hubs (Lingard's square) use
only character-independent content, plus per-character visibility of purely cosmetic things on the client.
Two constraints apply **[V]**: an expedition refuses a player with no party (`world.py:546-548`, `NO_PARTY`), so
solo story play needs an automatic party of one; and the start room can't be an expedition (`world.py:178-179`),
so online play should start in a shared hub such as Lingard.

## 4. The contract (follow from today)

Each rule: what, why, and how to check. It applies to **new and touched code**: no rewrite of working systems.

1. **State lives in game state, not in Python attributes.** Use flags, counters, vars, inventory, quests,
   level/xp and equipment. Python attributes are only for presentation or per-visit transients.
   *Why:* only game state saves, and only it maps to a server's character record. *Check:* save mid-effect, quit,
   load: the outcome matches. Grep new `self.*_until`, `self.buffs` and similar outside presentation classes.
2. **Rules never read the window, sprites, pixels or UI.** They take ids, metres, state and data. `main.py`'s top
   level stays standard-library only. *Why:* the server has no window. *Check:* with arcade and pyglet blocked
   (`sys.modules["arcade"] = sys.modules["pyglet"] = None`), importing `main` succeeds. New rule functions take no
   `window`.
3. **Each rule change is one named command.** Write it as `verb(state, player_id, args, ctx) -> events`, called
   from a key, a dialogue request flag or an engine event. *Why:* online, input arrives as an intent (a target id,
   skill id, item id or dialogue choice) that the server validates and applies. `design/direction.md` already says
   this. *Check:* key handlers call one function and mutate nothing themselves.
4. **Data and engine features first.** Read `docs/capabilities.md` before writing rules. Use:
   - choice `give_item` / `take_item` / `require_items` / `require_counters` / `inc_counters` (a choice whose items
     don't fit is refused, `dialogue.py:854-866`, so it replaces `inv.can_add` guards);
   - `QuestGiver` and `QuestProgressOnEvent`;
   - `DropTable` coins;
   - `defeat_mode`;
   - `set_hd2d_light`, the scene fade, `ui_theme`, `damage_numbers`, `set_room_music` and `SoundEmitter`.

   *Why:* engine features are what the server will understand first. *Check:* no new request flag that only moves
   an item.
5. **Time comes from the game clock, never frames or wall time.** Combat goes in ticks (`combat_phases.ticks` on the C1 branch; elsewhere a fixed step of 1/`mesh_net.protocol.HZ`).
   Anything lasting beyond a fight is an expiry time on a saved clock: `get_playtime_seconds()` now, DN1's world
   clock later (saved expiries will need migrating when it arrives). `time.monotonic` is for presentation only. *Why:* the server runs fixed ticks and must give the same
   result at any frame rate. *Check:* a headless step at `dt` 1/30 and 1/144 reaches the same state; grep
   `time.monotonic` in rules.
6. **Outcome randomness is seeded and injected.** Rolls that decide outcomes (crit, defence, a fishing catch, a
   drop) use an RNG created in one place and passed in; never module `random.*` in rules. Cosmetic randomness
   (barks, taunts, horn timing) may stay unseeded. *Why:* reproducible tests now; server-owned rolls later (a client never rolls its own
   crit). *Check:* a seeded fight replays identically; grep `random\.(random|uniform|choice|randint)` in rules
   finds nothing.
7. **Presentation subscribes and never decides.** Poses, barks, shakes, sounds and words react to events. Crit,
   defence and damage are decided first, in rule code. *Why:* online, the client only learns outcomes. *Check:*
   with presentation off (headless), a scripted fight ends in the same state.
8. **Ids are stable; names are presentation.** Rules key on entity `id` or a data `kind`, never on `mesh_name`
   such as "Big Ladle" or "Crab 1". Never rename shipped flag, quest or item ids. *Why:* names get localised and
   duplicated; saves and the server store key on ids. *Check:* grep `mesh_name ==` and `in CRAB_NAMES` in new rule
   code.
9. **Never assume one player.** New rules take a `player_id` or character record. Area rules (Over Here!,
   regeneration) take the list of characters they affect. *Why:* the server holds many. *Check:* function
   signatures.
10. **Give every flag a scope, by name.** Mesh has one global flags dict and no scoping, so the scope is a naming
    convention: an unprefixed flag is character (story) state; `room.` marks per-visit state that must survive a
    save (`broken <goblin>` is a flag on purpose so a mid-fight save keeps it); `world.` marks state shared by every
    player. Engine room memory (`engine/scene_runtime/room_memory.py`) fits per-visit state that needn't be saved.
    Inventory mirrors (`has_bucket`) are derived views: replace them with `require_items` when you touch them.
    *Why:* the server must know which record a flag lives in, and renaming later breaks saves. *Check:* every new
    flag is unprefixed character state or carries `room.` / `world.`.
11. **Cutscenes are per-player presentation with one commit.** A cutscene may choose *when* a command is sent
    (at a fade's midpoint), never *what* it does. It sets flags only through that command. NPCs it walks are
    cosmetic. Story-gated content (`show_when`, `ConditionalActivator`) goes in rooms that can become party
    instances, not shared hubs. *Why:* the server can't play a cutscene for one player in a shared room. *Check:*
    each cutscene class calls at most its start and end commands; the Lingard square gates no solid or interactive
    entity on flags.
12. **Never trust a derived or client value.** Gold changes only through `DropTable`, `inc_counters` or a rule
    command; never set it from UI. Rewards are paid once through an idempotent record (`Growth`'s `paid` list is
    the model). *Why:* online, any value the client sends is an attack surface. *Check:* grep
    `set_counter("gold"`; every reward has a "paid" key.

**Fine as they are:** `Progression` and `SkillTree` with their JSON; the character record with an `id`; the
progression var with its `paid` list; the defence and boss data files; reacting to engine events (`auto_attack_*`,
`enemy_attack_*`); emitting `squire_skill` for quests; `Crabs.clock` pausing with the game; the autosave policy
(single-player only).

**Migrate when touched:** errand request flags to choice items (#816); mirror flags to `require_items`;
`Story.lit` to `set_hd2d_light`; `defeated` to `defeat_mode` where its limits allow; unseeded RNGs to injected ones;
buffs, meals and Sharpened to state vars with expiry; name-keyed checks to ids or kinds; the border to room
collision; `install_skin` to `ui_theme` where it covers.

## 5. Engine implications for Step 5 [I]

| Need | Size |
|---|---|
| Per-character game state in the N8 store: flags, counters including gold, vars, quests, level and xp. Today it holds items and unlocks only, "no currency" **[V]** (`persistence.py:9`). Schema migration and save-to-character mapping. | L |
| Server-side dialogue choices: the client sends `choose(dialogue, node, choice)`; the server checks `require_*` against the character's state and applies give, take, flags and counters through the engine's own quest, inventory and dialogue models (graphics-free imports **[V]** for `game_state_controller`, `quests`, `inventory`) | M-L |
| Flag-gated content in party-instanced rooms: lift the `show_when` / `ConditionalActivator` refusal where an instance has an owning party | M |
| Generic rules in the engine: consumables, timed buffs, attribute-to-stat tables applied to behaviours, a crit/defence table in `AutoAttack`/`combat_model`, repeatable quests | M each |
| The rules hook (option B), if the owner approves: load check, command dispatch, state view, per-instance seeded RNG, rate limits | M, plus a lasting API cost |
| Public update and input hooks, so a game stops replacing `on_update` and `on_key_press` | S-M |

Risks:

- **Authority versus cutscenes.** Cutscenes that move NPCs and set flags mid-way (the Raid's followers, the Quay
  walk) have no server meaning: keep them cosmetic or in party instances (rule 11).
- **Window monkey-patching.** `mesh_net`'s client builds its own loop and strips behaviours; a `main.py` that
  replaces window methods won't compose with it. It needs public hooks.
- **Determinism.** Frame-integrated rules (regeneration, the boss's dash) differ between a 60 fps window and a
  20 Hz server; `FloorRoute`'s frame-rate dependence is a known case **[V]** (`m4_checkpoint.md` §4).
- **Security.** Intents only (move, target, skill, item, choice); never gold, XP, quest stages or flags. M4's open
  items (greedy-liar burst, `view_tick` bound) gate anything public **[V]** (`m4_checkpoint.md` §4).
- **Hook scope creep.** One module of pure functions, or it becomes the plugin system by accretion.

## 6. What not to build [I]

- No scripting language, DSL or general plugin system; don't revive `engine/plugin_system.py`.
- No separate online rule set, and no networking code in Saltwake now.
- No ECS or "rules engine" rewrite of `main.py`, and no file split (an export ships only `main.py` as game Python).
- No command-bus framework: plain functions plus the existing gameplay event bus are enough.
- No per-player phasing in shared rooms: use N7 party instances.
- No server-side cutscenes; no client prediction of quests or inventory (only movement and combat need it).
- No missions or daily rotation in `main.py`: ask the engine (`docs/after_the_tutorial.md` already says so).

## 7. Open questions for the owner

1. At Step 5, may the server import a project's pure rules module (option B-lite), or must every online rule be an
   engine feature?
2. Story rooms as party instances, led by the party leader's flags: acceptable for co-op story, and for strangers
   meeting in the hub?
3. Which flags are world-wide, if any (a server event such as a siege of Lingard)?
4. Should single-player Saltwake keep its three openings and cutscenes offline-only, with online starting in Lingard
   (Chapter 2)? That would cut Step 5's scope sharply.
5. Order of the engine requests below against DN1, DN2 and E50.

**Feature requests for #806:** consumable "use item" effects (heal, heal over time, out of combat); timed buffs on
the game clock; repeatable and daily quests (the duty board, bounties); a seeded crit/miss/dodge/parry/block table
scaled by stats in C1 combat; stats from attributes applied to `Health` and `AutoAttack` by the engine; public
update and input hooks to replace window monkey-patching.
