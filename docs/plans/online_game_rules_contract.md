# Online game rules: the Step 5 contract (investigation, nothing built)

Status: architecture study for staged online Step 5 ("game rules on the server"), revised after owner review. No
engine change. Sources: engine `4b6a5786` (`mesh_net` unchanged since), Saltwake's combat branch at `3cb3b00` for the
`main.py` inventory and at `32498ff` for its world, rooms and quests, and Mesh branch `feat/c1-combat-rules` at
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
`roll_drops` re-implements `DropTable` **[V]** (`scene_room.py:1056`): debt to fold back, not a pattern.

**Recommendation [I]:** data first, engine features second, bespoke rules as pure functions third; where those run
online stays open until Step 5 (§3). The larger problems are state ownership (§4), the online opening (§5) and
progression in party instances (§6).

## 2. Inventory of `main.py` (lines at `3cb3b00`)

| Class | Systems **[V]** |
|---|---|
| **Engine does it already** | errand item moves (#816 choices, `QuestGiver`), wake at home (`defeat_mode`), `Story.lit` (`set_hd2d_light`), fades, damage words |
| **Pure rules, ready** | `Progression` (142-243), `SkillTree` (2497-2550) |
| **Rules tangled with presentation** | `Growth` writes behaviour fields every frame (244-425); Crabs combat rolls on an unseeded `random.Random()` (903-910) and keys on `mesh_name`; boss rules move sprites and integrate `dt` (1643-1820); regeneration, food and Sharpened are unsaved attribute timers (1988-2035); fishing uses module `random` (2072-2186); Bag's equip and eat |
| **Presentation** | HUD, action bar, gull, ambience, skin, bubbles; patches engine UI classes (5913-6260) |
| **Single-player by design** | autosave, title and slots, raid followers, the five cutscenes (4283-4869, flags set at the end) |

The top level imports only the standard library **[V, by reading]**.

## 3. Where bespoke rules run: two open options

Generic rules belong in the engine regardless (§8). The open question is the **bespoke remainder**: Big Ladle's
charge, stew and stagger, and Over Here!. Both options satisfy the principle; neither is preferred now **[I]**.

| | **A. Engine behaviours and data** | **B-lite. One trusted game-rules module** |
|---|---|---|
| What | A behaviour with parameters per mechanic | One project-named module of pure functions, loaded by both runtimes; the server checks it imports without Arcade, pyglet or `GameWindow`, then calls `handle(state_view, player_id, command, ctx) -> events` and `tick(state_view, ctx)` |
| Trust | Engine code | Supplied by the server operator, never by clients; same trust as engine code |
| For | Smallest attack surface; Studio and AI see it; reusable | Behaviours don't grow into a rules language |
| Cost | An engine change per mechanic; one-off behaviours | A stable state-view API: a lasting commitment |
| Not | | Not the parked plugin system: one module, no lifecycle, UI, mods folder or dependencies. `engine/plugin_system.py` loads a `mods/` folder (`game.py:707-719` **[V]**) while capabilities.md says "No plugin system": don't build on it |

**Decision criteria for Step 5 [I]:**
1. *Reuse:* would a second game use the mechanic with different numbers? Yes: A.
2. *Shape:* does it fit a behaviour with a handful of parameters, or does it need multi-entity, multi-tick game state
   (a boss sequence)? The latter favours B-lite.
3. *Count:* two or three mechanics at Step 5: A is cheaper than any API; a growing stream (bosses per chapter):
   B-lite's one-time API cost wins.
4. *Authoring:* must Studio or AI tools edit it? Then A.
5. *State view:* B-lite only if a read-only view (entities by id, character and instance state) plus writes through
   returned events is enough. If rules need arbitrary engine internals, it is the plugin system by accretion: refuse.

Rejected: **C. server-side scripting** (a second language, sandbox and debugger); **D. separate rule sets** for
single-player and online (guaranteed drift; `roll_drops` shows the cost).

**What the gameplay session does now so both stay possible:** write each bespoke rule as
`verb(state, player_id, args, ctx) -> events` in `main.py`'s pure section: no window, sprites, module RNG, wall time
or display names. It is both B-lite's body and an A behaviour's specification: either route is a move, not a rewrite.

## 4. Who owns which state

Today these are not distinct: Mesh has one global flags dict, N8 stores only items and unlocks, and room state
lives and dies with its instance **[V]**. The target gives each kind one owner:

| Kind | Owner and lifetime | Saltwake examples | Name |
|---|---|---|---|
| **World** | The server; lasts across restarts | a siege of Lingard, a shared hub's market day | `world.` flags |
| **Room instance** | One instance of one room; shared rooms have one, expeditions one per party (or player, §5 **[I]**). Ends with it **[V]** (`persistence.py:222-225`, `world.py:289-296`) | crabs cleared on this run, a lever pulled, `broken <goblin>` | `room.<room key>.` flags; enemies, levers, drops |
| **Party** | In memory, resets with the server **[V]** (`persistence.py:3`) | membership, leader, instance access | none |
| **Character** | The character record; permanent | quests, story flags, inventory, gold, level, xp, unlocks, skills, buff expiries | unprefixed flags, counters, vars |

**Prefix decision [I]:** keep `world.` and unprefixed. Keep `room.` but redefine it as *room-instance state* and add
the room key (`room.the_gully.gate_open`): one global dict in single-player otherwise collides across rooms, and the
server needs the key to route it. In a shared room, `room.` state is shared by everyone there; in an expedition, it
belongs to that run. **No `party.` prefix:** parties are transient and own nothing durable; what a party "did" is
either instance state or each member's character state. A cross-room run prefix (`run.`) is not needed by anything
in Saltwake today; add it only when a mechanic needs it.

## 5. Saltwake's opening online

The opening (the cottage, the village, the gully and camp, the raid, the Novice chapter) is part of the intended
online experience. Online play does **not** start in Lingard.

Today **[V]**: the world's start room is the cottage (`worlds/main.json`), and a `start` room exists. The server
refuses a start room that is an expedition (`world.py:178-179`); every new join enters the shared start instance
(`world.py:340`), as do players leaving a party's expedition and failed resumes (`world.py:329`, `473`, `493`). An
expedition refuses a party-less player (`world.py:546-548`). The story rooms are flag-gated throughout (the village alone
has hundreds of flag conditions), which a server room refuses (`scene_room.py:401-411`); so is the gully's river.

**The "automatic party of one" is the wrong tool [V/I].** A player in a party can't accept an invitation
(`world.py:437-438`), and leaving a party ejects them from its expedition to the hub (`world.py:462-473`). So
"join a friend" would throw the player out of their own opening.

**Smallest engine change [I]: a private instance owner.** An `Instance` today belongs to a party or to nobody
(`world.py:111`, `247`). Make its owner a party *or one character*: an expedition room entered by a party-less
player opens that player's private instance instead of refusing. About six sites in `world.py` change (the owner key,
`_cleanup`, the resume check at 322-324, the transfer at 546-549). Size **S-M**. Then either:

- **(a)** the world starts in a small shared arrival room (Saltwake's `start`, which can double as character select)
  whose door leads into the private cottage: no other routing change; or
- **(b)** new characters start directly in their private cottage: separate the *fallback hub* from the *start room*,
  lift the restriction at 178-179, and record each character's room so a returning one resumes there (N8 stores no
  location **[V]**, `characters.py:110-115`). Size **M**.

(a) first, (b) if the arrival room harms the opening. A partied player gets the party's instance (co-op). Routing is small; the content needs §8's L work, which Step 5 needs anyway.

## 6. Progression in party instances

Today **[V]**: loot is personal: every character present when an enemy dies gets its own roll and claims it once
(`persistence.py:7-10`, `231-237`). Unlocks go to every character present, each completion counted once
(`persistence.py:11-13`, `238-244`). "Present" means online: a member held for resume earns nothing
(`persistence.py:228-229`). Completions are keyed per server run (`characters.py:75-80`): a story reward keyed so
would pay again after a restart. The leader is the
longest-standing *online* member and changes when they disconnect (`world.py:479-485`). Story flags and quests aren't stored per
character yet.

| Option | Verdict **[I]** |
|---|---|
| **Leader's state** | Wrong. The leader changes mid-run on a disconnect, so the instance's story would change underneath the party. A finished leader drags others past content; the leader can grief by choice. |
| **Lowest common progress** | Right for the *instance's* story view: nobody skips content. Generic form: the instance sees the intersection of the members' story flags, which equals the least-advanced member while story flags are only ever set. Branches (the three openings) can intersect to a state nobody had: the entry check catches it. |
| **Entry requirements** | Right as a guard, not a model: refuse a story instance whose members' branches are incompatible (different openings), never refuse merely uneven progress. |
| **Per-member credit** | Right: kills, items and quest steps go to each present member against their own character state. Already N8's rule for loot and unlocks. |

**Recommendation [I]:**
1. Character progression (quest steps, story flags, items, gold, xp) is written only by server commands, each
   paid once per character under a run-independent key (the quest step id, as `Growth`'s `paid` list).
2. Instance state (enemies, levers, doors, `room.` flags) belongs to the instance and never writes character state.
3. At creation, a story instance takes its story view from the members present: the intersection of their story
   flags. A story command done in the instance advances the instance's view and credits each present member whose own
   state is at that step. Nobody's character state ever moves backwards.
4. **Member already done:** sees the earlier stage as a helper; dialogue is evaluated against *the talker's*
   character, so NPCs offer them nothing done; they earn kills and own loot; repeated steps are no-ops by key.
5. **Member not started:** credited for each step done while present; nothing skipped.
6. **`show_when` / `ConditionalActivator`:** solid and interactive content gates on the instance's view (one
   shared world); purely cosmetic content may gate per character on the client.
7. **Join mid-instance:** enter as it is; credit only for steps done while present. If the instance is past the
   joiner's own progress, they keep their own state and play those steps later in their own instance: no skip, no
   loss. **Leave:** everything credited stays (committed per step, not at the end); they return to the hub as today.
   **Rejoin:** back into the same instance while it lives and they're still a member (today's rule, 322-324).
   Credit should also reach members held for resume (a 30 s drop during the boss mustn't cost the step): S.

**What the gameplay session does now:** key every quest step and reward by character with a paid key; keep
instance-only facts (`broken <goblin>`, crabs cleared) as `room.<room>.` state, never as story flags; never derive a
story flag from a room flag.

## 7. The contract (follow from today)

It applies to **new and touched code** only: no rewrite of `main.py`. Each rule: what, why, check.

1. **State lives in game state, not Python attributes.** *Why:* only game state saves and maps to a character
   record. *Check:* save mid-effect, load: same outcome.
2. **Rules never read the window, sprites, pixels or UI;** they take ids, metres, state and data. *Check:* with
   `sys.modules["arcade"] = sys.modules["pyglet"] = None`, importing `main` succeeds.
3. **Each rule change is one named command,** `verb(state, player_id, args, ctx) -> events`, called from a key, a
   dialogue request flag or an engine event. *Why:* online, input arrives as an intent the server validates.
   *Check:* key handlers call one function and mutate nothing.
4. **Data and engine features first** (`docs/capabilities.md`): choice `give_item` / `take_item` / `require_items` /
   `require_counters` / `inc_counters` (refused when items don't fit, `dialogue.py:854-866`), `QuestGiver`,
   `DropTable`, `defeat_mode`, `set_hd2d_light`, `ui_theme`.
   *Check:* no new request flag that only moves an item.
5. **Time comes from the game clock,** never frames or wall time. Combat in ticks (`combat_phases.ticks` on the C1
   branch, else 1/`mesh_net.protocol.HZ`); long durations as an expiry on `get_playtime_seconds()` (DN1's world clock
   later). `time.monotonic` is presentation only. *Check:* a headless step at `dt` 1/30 and 1/144 ends the same.
6. **Outcome randomness is owned by whoever is authoritative, and injected.** Rules take an RNG in `ctx`, never
   module `random.*`. The server makes one per instance from a secret seed (`secrets`) and never sends seeds or RNG state to clients; the client never rolls an outcome (crit, defence,
   catch, drop) and only shows results. Fixed seeds are for tests and server-side replays only. An authored
   `DropTable` seed (meant for tests, `drop_table.py:46`) is honoured online today and gives every character the same
   drop, readable from the scene file every client has **[V]** (`scene_room.py:1061-1062`, `persistence.py:234-235`): the
   server must ignore it. Cosmetic randomness may stay unseeded. *Check:* a seeded fight replays identically; grep
   `random\.(random|uniform|choice|randint)` in rules finds nothing.
7. **Presentation subscribes and never decides.** Crit, defence and damage are decided first, in rule code.
   *Check:* headless, a scripted fight ends in the same state.
8. **Ids are stable; names are presentation.** Key on entity `id` or data `kind`, never `mesh_name`. Never rename
   shipped flag, quest or item ids. *Check:* no `mesh_name ==` in new rule code.
9. **Never assume one player.** Rules take a `player_id`; area rules take the list they affect. *Check:* signatures.
10. **Every flag has an owner, by name** (§4): unprefixed = character; `room.<room key>.` = room-instance state;
    `world.` = shared by every player. Room memory (`room_memory.py`) suits per-visit state that needn't save.
    Mirror flags (`has_bucket`) become `require_items` when touched. Never derive character state from room state.
    *Check:* every new flag is unprefixed story state or carries one of the two prefixes.
11. **Cutscenes are presentation of an outcome already committed.** The trigger (a dialogue choice, a door, a
    defeat) sends one command; the server applies all its effects in one transaction (flags, items, gold, quest
    step) under a per-character paid key; the cutscene then shows it. A disconnect mid-cutscene loses nothing (it was
    committed) and a replay or resend duplicates nothing (the key). On reconnect the client sees the state and may
    skip the scene. NPCs a cutscene walks are cosmetic. Shared rooms gate no solid or interactive entity on
    character flags. *Check:* no cutscene sends commands; each trigger sends one, with a paid key.
12. **Never trust a derived or client value.** Gold changes only through drops, `inc_counters` or a rule command,
    never from UI. Every reward has an idempotent paid key per character. *Check:* grep `set_counter("gold"`.

**Migrate when touched:** errand flags to choice items; mirror flags to `require_items`; `Story.lit` to
`set_hd2d_light`; unseeded RNGs to injected ones; buffs and meals to state vars with expiry; name checks to ids; the
border to room collision. Lingard's gate square already gates entities on flags and uses `ConditionalActivator`
**[V]**: as a shared hub, those become cosmetic or move.

## 8. Engine implications for Step 5 [I]

| Need | Size |
|---|---|
| Per-character state in the N8 store: flags, counters including gold, vars, quests, level, xp, room; run-independent paid keys. Today: items and unlocks only (`persistence.py:9`) **[V]** | L |
| Server-side dialogue choices: `choose(dialogue, node, choice)` checked against the talker's character, applied through the engine's quest, inventory and dialogue models (graphics-free **[V]**) | M-L |
| Private instance owner (§5), then optionally start-in-instance | S-M, then M |
| Flag-gated content in owned instances: the instance's story view (intersection) for solid content | M |
| Story credit to members held for resume | S |
| Server-owned secret RNG per instance; ignore authored seeds online | S |
| Fold `roll_drops` back into one shared drop function | S |
| Generic rules: consumables, timed buffs, attribute-to-stat tables, a crit/defence table, repeatable quests | M each |
| The rules module (B-lite), if chosen: load check, dispatch, state view, rate limits | M + lasting API |
| Public update and input hooks, so a game stops replacing window handlers | S-M |

Risks: window monkey-patching won't compose with `mesh_net`'s client loop; frame-integrated rules differ at 60 fps
and 20 Hz; M4's open items gate anything public (`m4_checkpoint.md` §4 **[V]**).

## 9. What not to build [I]

- No scripting language, DSL or general plugin system; don't revive `engine/plugin_system.py`.
- No separate online rule set, networking code in Saltwake, `main.py` rewrite or command-bus framework.
- No per-player phasing in shared rooms, and no automatic party of one: private and party instances.
- No server-side cutscenes or client prediction of quests and inventory.

## 10. Open questions for the owner

1. Step 5 bespoke rules: A or B-lite, judged by §3's criteria then. Is anything missing from the criteria?
2. Online start: an arrival room before the private cottage (a), or straight into it (b)?
3. May a party play the opening together, and friends on different openings share one (the entry check refuses)?
4. Mixed parties: is "the instance shows the least-advanced member's story; ahead members help" acceptable?
5. Which state is world-wide, if any (a siege of Lingard)? Does anything need cross-room run state (`run.`)?
6. Order of these engine requests against DN1, DN2 and E50.

**Feature requests for #806:** §8's generic rules (crit table scaled by stats in C1 combat; buffs on the game clock)
and public update and input hooks.
