# Online game rules: the Step 5 contract (investigation, nothing built)

Status: architecture study for staged online Step 5 ("game rules on the server"), revised after owner and challenge
reviews. No engine change. Sources: engine `4b6a5786` (`mesh_net` unchanged since), Saltwake at `3cb3b00` (the
`main.py` inventory) and `32498ff` (world, rooms, flags, boss, cutscenes), Mesh branch `feat/c1-combat-rules` at
`aaab0c47`. **[V]** = verified in code at those commits. **[I]** = inference or recommendation.

## 1. Principle and summary

> **One rule, one implementation.** Every gameplay rule (combat outcome, drop, quest step, reward, buff) exists
> once, in graphics-free code over plain state, and both `GameWindow` (single-player) and the server run that same
> code. No second rule set, ever.

Three layers, accepted in principle: **definitions** (JSON both runtimes read), **authoritative simulation** (one
tick-stepped implementation) and **presentation** (subscribes to events, decides nothing).

Today Saltwake's rules run inside `main.py`, which replaces the window's handlers **[V]** (`main.py:6294-6397`);
`mesh_net` runs none of it, only engine models for movement, levers, doors, enemy HP and drops **[V]**
(`scene_room.py:1-45`). Where the server mirrors instead of importing, the principle is already broken in small:
`roll_drops` re-implements `DropTable` **[V]** (`scene_room.py:1056`): debt to fold back.

**Recommendation [I]:** data first, engine features second, bespoke rules as pure functions third; where those run
online stays open until Step 5 (§3). The larger problems are state ownership (§4), the online opening and capacity
(§5) and progression in party instances (§6).

## 2. Inventory of `main.py` (lines at `3cb3b00`)

| Class | Systems **[V]** |
|---|---|
| **Engine does it already** | errand item moves (#816 choices, `QuestGiver`), wake at home (`defeat_mode`), `Story.lit` (`set_hd2d_light`), fades, damage words |
| **Pure rules, ready** | `Progression` (142-243), `SkillTree` (2497-2550) |
| **Rules tangled with presentation** | `Growth` writes behaviour fields every frame and pays quest rewards only when the HUD is visible (244-425); Crabs rolls on an unseeded `random.Random()` (903-910), keys on `mesh_name`; boss rules move sprites, integrate `dt` (1643-1820); meals are unsaved attributes; fishing uses module `random` |
| **Presentation** | HUD, gull, ambience, skin, bubbles, raid followers; patches engine UI classes (5913-6260) |
| **Presentation plus one commit** | the five cutscenes (4283-4869): flags set at the end |
| **Single-player only** | autosave, title and save slots |

## 3. Where bespoke rules run: two open options

Generic rules belong in the engine regardless (§8). Open: the **bespoke remainder** (Big Ladle's charge, stew and
stagger; Over Here!). Both options satisfy the principle; neither is preferred now **[I]**.

| | **A. Engine behaviours and data** | **B-lite. One trusted game-rules module** |
|---|---|---|
| What | A behaviour with parameters per mechanic | One project-named module of pure functions, loaded by both runtimes; the server checks it imports without Arcade, pyglet or `GameWindow`, then calls `handle(state, player_id, command, ctx) -> events` and `tick(state, ctx)` |
| Trust | Engine code | Supplied by the server operator, never by clients |
| For | Smallest attack surface; Studio and AI see it; reusable | Behaviours don't grow into a rules language |
| Cost | An engine change per mechanic | A stable state-view API: a lasting commitment |
| Not | | Not the parked plugin system: one module, no lifecycle, UI, mods folder or dependencies. `engine/plugin_system.py` loads `mods/` (`game.py:707-719` **[V]**) while capabilities.md says "No plugin system": don't build on it |

**Decision criteria for Step 5 [I]:** (1) *reuse*: would another game use it with other numbers? A. (2) *shape*: a
handful of parameters favours A; multi-entity, multi-tick state (a boss sequence) favours B-lite. (3) *count*: two or
three mechanics, A; a growing stream, B-lite's one-time API cost wins. (4) *authoring*: must Studio or AI edit it? A.
(5) *state view*: B-lite only if the view below plus returned events suffices; needing engine internals means the
plugin system by accretion: refuse.

Rejected: **C. server-side scripting** (a second language and sandbox); **D. separate rule sets** (drift).

**Definitions [I]:** `state` = the game-state view: flags, counters, vars, inventory, quests, playtime. `ctx` =
`{rng, tick}`. Data comes from the JSON the module loads. `player_id` = the character record's `id`; single-player
passes its one character's.

**What the gameplay session does now:** write each bespoke rule as `verb(state, player_id, args, ctx) -> events`
in `main.py`'s pure section, with no window, sprites, module RNG, wall time or names. For most rules either route is
then a move, not a rewrite. Not for boss movement: Big Ladle's charge moves the enemy (`attack._move`, 1672), and the
server moves enemies only along a `FloorRoute` (`scene_room.py:144-149`) **[V]**, so both options need server-side
enemy movement first.

## 4. Who owns which state

Today these are not distinct: one global flags dict, N8 stores only items and unlocks, room state dies with its
instance **[V]**. The target:

| Kind | Owner and lifetime | Saltwake examples | Name |
|---|---|---|---|
| **World** | The server; across restarts | a siege of Lingard, a hub's market day | `world.` |
| **Room instance** | One instance of one room; ends with it **[V]** (`persistence.py:222-225`) | crabs cleared, a lever pulled, `broken <goblin>` | `room.<room key>.`; enemies, levers, drops |
| **Party** | In memory, resets with the server **[V]** (`persistence.py:3`) | membership, leader, instance access | none |
| **Character** | The character record; permanent | quests, story flags, inventory, gold, xp, unlocks, buff expiries | unprefixed |

**Prefix decision [I]:** keep `world.` and unprefixed. Keep `room.`, redefined as room-instance state, with the
room key (`room.the_gully.gate_open`): one global dict otherwise collides across rooms, and the server needs the key.
No `party.` prefix: parties own nothing durable. A `run.` prefix waits for a mechanic that needs it.

**Transient flags [V/I]:** "unprefixed = character" today also holds request flags, mirror flags (`has_fish`,
`bucket_full`) and phase flags (`on_the_road`, cleared at 512 and 4185). Request flags are commands in disguise:
online they become the command and are never stored. Mirrors become `require_items`. Phase flags are real
character state, but not monotonic (§6).

## 5. Saltwake's opening online, and capacity

The opening (cottage, village, gully and camp, raid, Novice chapter) is part of the online experience. Online play
does **not** start in Lingard.

Today **[V]**: the world starts in the cottage (`packs/core_regions/worlds/main.json`) and has a `start` room. The
server refuses an expedition start room (`world.py:178-179`); new joins, players leaving a party's expedition and
failed resumes enter the shared start instance (`world.py:329`, `340`, `473`, `493`). An expedition refuses a
party-less player (`world.py:546-548`). Story rooms are flag-gated throughout, which a server room refuses
(`scene_room.py:401-411`); so is the gully's river.

**No "automatic party of one" [V/I]:** a player in a party can't accept an invitation (`world.py:437-438`), and
leaving a party ejects them from its expedition (`world.py:462-473`): "join a friend" would end their opening.

**Smallest change [I]: a private instance owner.** An `Instance` belongs to a party or nobody (`world.py:111`, `247`).
Let one character own it: an expedition room entered without a party opens a private instance. About six sites in
`world.py` (owner key, `_cleanup`, resume check 322-324, transfer 546-560). **S-M.** Then either (a) start in the
shared `start` room, whose door leads into the private cottage; or (b) start new characters in their private
cottage: split the fallback hub from the start room, lift 178-179, store each character's room (N8 has none,
`characters.py:110-115` **[V]**). **M.** (a) first. Content needs §8's L work anyway.

**Accepting an invite mid-opening [V/I]:** allowed today (`world.py:437`; refused only when already partied). With a
private owner, the player stays in their private run until they walk out; it then ends (`_cleanup`'s rule), and
they enter the party's run. Progress is committed per step, so only instance state is lost. Owner decision.

**Capacity [V]:** a world may list at most 8 rooms (`world.py:142-143`) and run at most 8 instances, hub included
(`world.py:45`, `262`, `557`). Saltwake's world lists 11 rooms, so it is **refused at load today**. A run keeps every
room instance it has entered while one member is in any of them (`_cleanup`, `world.py:289-296`): a solo player
through the opening's ~6 rooms holds 6, so 8 solo players need ~48 plus the shared rooms. **Budget [I]:** separate
the room cap from the instance cap; end a run's room instance when its last member leaves it, except a declared
layered set (Saltwake re-arms `crabs_cleared` on arrival anyway, 1940); then 8 players need ~8-16 private instances.
Every instance steps every tick (`world.py:509`), so the cap must come from a measured tick budget. Code **S**,
measurement **M**.

## 6. Progression in party instances

Today **[V]**: loot is personal, rolled per present character and claimed once (`persistence.py:7-10`, `231-237`);
unlocks go to every present character, counted once (`persistence.py:11-13`, `238-244`). "Present" means online: a
member held for resume earns nothing (`persistence.py:228-229`). Completions are keyed per server run
(`characters.py:75-80`). The leader is the longest-standing *online* member (`world.py:479-485`). The first player
through a door creates that room's instance (`world.py:557-560`). Saltwake clears story flags as well as setting
them: `on_the_road` is cleared yet gates 21 `require_flags` and 4 `forbid_flags`.

| Option | Verdict **[I]** |
|---|---|
| **Leader's state** | Wrong: the leader changes on a disconnect, so the story would change mid-run; a leader can drag others past content. |
| **Lowest common progress (intersection)** | Wrong: instances are created by the first walker, so it collapses to them, room by room; and with cleared flags, an intersection is a state nobody had, against which `forbid_flags` misfire. |
| **Entry requirements** | Right as a guard. |
| **Per-member credit** | Right: already N8's rule for loot and unlocks. |
| **Frozen run view from one real character** | Right: taken once per run (party or private owner, until the run ends) and shared by all its rooms. |

**Which character [I], an owner decision:** (i) **the opener**, whoever starts the run; or (ii) **the least-advanced
comparable member**, whose story flags are a subset of everyone else's, refusing entry when none is. **Recommend
(i)** with an entry check refusing members on another opening: (ii) would refuse often in Saltwake, because cleared
phase flags make most pairs incomparable.

**Recommendation [I]:**
1. Character progression is written only by server commands, paid once per character under a key with no run id
   (the quest step id; plus a cycle id for repeatable and daily quests).
2. Instance state never writes character state; character state never moves backwards.
3. Solid and interactive `show_when` / `ConditionalActivator` content evaluates against the run view; cosmetic
   content may gate per character on the client.
4. A story command in the run credits each present member whose own state is at that step. **Member already
   done:** helps; dialogue is evaluated against the talker, so NPCs offer nothing done; repeats are no-ops by key.
   **Member behind the view:** sees later content, credited only for steps that match their own state; their own
   story waits for their own run.
5. **Join** mid-run: as it is. **Leave:** credit stays (committed per step). **Rejoin:** same run while it lives
   (322-324). Members held for resume should still be credited: **S**.

**The gameplay session now:** key quest steps and rewards per character with paid keys; keep instance facts as
`room.<room>.` state; never derive a story flag from a room flag.

## 7. The contract (follow from today)

For **new and touched code** only: no rewrite of `main.py`. Each rule: what, why, check.

1. **State lives in game state, not Python attributes.** *Why:* only game state saves and maps to a character
   record. *Check:* save mid-effect, load: same outcome.
2. **Rules never read the window, sprites, pixels or UI.** *Check:* with
   `sys.modules["arcade"] = sys.modules["pyglet"] = None`, importing `main` succeeds.
3. **Each rule change is one named command,** `verb(state, player_id, args, ctx) -> events` (§3), called from a
   key, a dialogue request flag or an engine event. *Check:* key handlers call one function and mutate nothing.
4. **Data and engine features first** (`docs/capabilities.md`): choice `give_item` / `take_item` / `require_items`
   / `require_counters` / `inc_counters` (refused when items don't fit, `dialogue.py:854-866`), `QuestGiver`,
   `DropTable`, `defeat_mode`, `set_hd2d_light`, `ui_theme`. *Check:* no new flag that only moves an item.
5. **Time comes from the game clock.** Combat in `ctx.tick` (C1's `combat_phases`, else 1/`protocol.HZ`); long
   durations as an expiry on `get_playtime_seconds()`. `time.monotonic` is presentation only. *Check:* a headless
   step at `dt` 1/30 and 1/144 ends the same.
6. **Outcome randomness belongs to the authority, via `ctx.rng`;** never module `random.*`. The server makes one RNG
   per instance from a secret seed (`secrets`), logs it privately for replays, and never sends seeds or RNG state;
   the client never rolls an outcome. Fixed seeds are for tests and server-side replays only. An authored
   `DropTable` seed (meant for tests, `drop_table.py:46`) is honoured online today and gives every character the same
   drop, readable from the scene file **[V]** (`scene_room.py:1061-1062`, `persistence.py:234-235`): the server must
   ignore it. Cosmetic randomness may stay unseeded. *Check:* a seeded fight replays identically.
7. **Presentation subscribes and never decides.** *Check:* headless, a scripted fight ends in the same state.
8. **Ids are stable; names are presentation.** Never key on `mesh_name`; never rename shipped ids.
9. **Never assume one player.** Area rules take the list they affect. *Check:* signatures.
10. **Every flag has an owner, by name** (§4): unprefixed = character; `room.<room key>.` = room-instance state;
    `world.` = everyone. `room.` state must be safe to lose online (it vanishes with the instance), though
    single-player saves keep it. Room memory (`room_memory.py:1-28`) is also kept in game state and saved: it
    records removed objects and behaviour facts. Never derive character state from room state.
11. **A cutscene commits once.** Its outcome is one command, applied in one transaction (flags, items, gold, quest
    step) under a per-character paid key, sent at the trigger or at the end. At the end suits Saltwake, whose
    cutscenes set gating flags last (`ladle_gone` hides 4 entities, `patrol_gone` 3; 4462, 4641, 4839): committing
    earlier would flip them mid-scene. A quit mid-scene replays a scene that paid nothing; a resend pays nothing
    twice. NPCs it walks are cosmetic. *Check:* each cutscene sends one command with a paid key.
12. **Never trust a derived or client value.** Gold changes only through drops, `inc_counters` or a rule command.
    Rewards pay through a paid list (as `Growth`'s `paid`), never gated on presentation.

**Migrate when touched:** errand flags to choice items; mirrors to `require_items`; `Story.lit` to `set_hd2d_light`;
unseeded RNGs to `ctx.rng`; meals to state vars with expiry; name checks to ids. Lingard's gate square gates
entities on flags **[V]**: as a shared hub, those become cosmetic or move.

## 8. Engine implications for Step 5 [I]

| Need | Size |
|---|---|
| Per-character state in the N8 store: flags, counters including gold, vars, quests, xp, room, playtime (single-player's accumulates frame `dt` per save **[V]**, `game_state_controller.py:496`); paid keys with no run id. Restarts are safe only after this | L |
| Importing a single-player character: no N8 code path exists **[V]** | M, if wanted |
| Server-side dialogue choices checked against the talker's character, through the engine's quest, inventory and dialogue models | M-L |
| Room cap separate from instance cap; per-run room ending; measured tick budget (§5) | S + M |
| Private instance owner, then optionally start-in-instance | S-M, then M |
| Frozen run story view with entry check, for gated content | M |
| Server-side enemy movement beyond `FloorRoute` (boss charge) | M |
| Credit for members held for resume | S |
| Secret per-instance RNG, logged privately; ignore authored seeds | S |
| Fold `roll_drops` into one shared drop function | S |
| Generic rules: consumables, timed buffs, attribute-to-stat tables, a crit/defence table, repeatable quests | M each |
| The rules module (B-lite), if chosen | M + lasting API |
| Public update and input hooks | S-M |

Risks: window monkey-patching won't compose with `mesh_net`'s client loop; frame-integrated rules differ at 60 fps
and 20 Hz; M4's open items gate anything public (`m4_checkpoint.md` §4 **[V]**).

## 9. What not to build [I]

- No scripting language, DSL or general plugin system; don't revive `engine/plugin_system.py`.
- No separate online rule set, networking code in Saltwake, `main.py` rewrite or command-bus framework.
- No phasing in shared rooms, and no automatic party of one.
- No server-side cutscenes or client prediction of quests and inventory.

## 10. Open questions for the owner

1. Step 5 bespoke rules: A or B-lite by §3's criteria. Anything missing?
2. Online start: an arrival room before the private cottage (a), or straight in (b)?
3. Capacity budget: how many rooms and instances per server (8 players)?
4. Party story view: the opener's state (recommended), or the least-advanced comparable member?
5. A solo player who joins a party mid-opening: keep the private run until they walk out (recommended), or give it
   up at once?
6. Members on different openings: refuse a shared run?
7. Which state is world-wide (a siege of Lingard)? Is `run.` needed?
8. Order of these requests against DN1, DN2 and E50.

**Feature requests for #806:** §8's generic rules and public update and input hooks.
