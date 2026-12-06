# World server bench (Online Step 3, measurement)

`tooling/net_world_bench.py` measures what the online world server (`mesh_net.world.World`, [N7](n7_multi_room.md))
costs per tick, per room instance and per player, so that capacity defaults can later be chosen from measurements. It
reports numbers only. It sets no limit, changes no default and recommends no number.

## Run it

```sh
python tooling/net_world_bench.py --out bench-out            # the default sweep: about a minute
python tooling/net_world_bench.py --players 2,8 --instances 2,4 --ticks 20 --tracemalloc --out bench-mem
python tooling/net_world_bench.py --fixtures generated --generated-shared 7 --players 4,8 --instances 8,12,16 \
    --ticks 100 --beyond-ceilings --out bench-beyond
```

`--out DIR` writes `world_bench.json` (every number) and `world_bench.md` (summary tables). Without it, the Markdown
goes to stdout. Progress goes to stderr.

| Option | Default | Meaning |
|---|---|---|
| `--fixtures` | `expedition,generated,hd2d` | Which worlds (below) |
| `--kinds` | `shared,party` | Shared rooms, or a party of one per player (private copies) |
| `--players` | `1,2,4,8` | Players per scenario. At most `MAX_CONNECTIONS`: every player joins in the hub, one room |
| `--instances` | `1,2,4,8` | Room instances per scenario, the hub included |
| `--ticks`, `--warmup` | 200, 20 | Measured ticks (20 Hz: 200 is 10 s of game time), after unmeasured warm-up ticks |
| `--seed` | 1 | The input script's seed |
| `--tracemalloc` | off | Memory each created instance holds. Only creation is traced, so only creation times are inflated |
| `--generated-shared`, `--generated-layers` | 3, 4 | The generated world's extra shared rooms and expedition depth |
| `--beyond-ceilings` | off | Lifts `MAX_INSTANCES` (instances and world rooms) inside the bench process only, with a warning |

## What it does

The bench runs headless, in one process: no sockets, windows or audio. For each scenario (fixture, kind, players,
instances), it does the following:

1. It builds a fresh `World` from the fixture's files in a disposable folder.
2. It joins the players. In `party` scenarios, each player creates a party of one.
3. It walks players through doors with `World.transfer`, the call `World.step` makes when a player walks into a door,
   until the scenario's instances exist:
   - **shared**: the first N shared rooms are each entered. Players end spread round-robin over them.
   - **party**: each extra instance takes one party one expedition layer deeper.

   Rooms left behind stay alive. N7 keeps a shared room once it has started, and keeps a party's earlier layers
   while the party is deeper. These are the **kept** instances: copies held alive with nobody in them, and still
   stepped every tick. A scenario a fixture can't reach is listed as skipped, with the reason.
4. It steps the world for `--ticks` ticks. Every tick, each player sends one input frame, as a client does at 20 Hz.
   The input script is deterministic: the same seed gives the same script (its SHA-256 is in the report). It holds
   a direction for 1 to 4 ticks, then the reverse for as long, so a player stays within 30 px of where it arrived and
   never walks back into a door. It attacks about once every 25 ticks.

Everything is timed from outside `World`, so `world.py` has no hook in it:

| Number | How it is taken |
|---|---|
| World step (ms) | Around `World.step()` |
| Instance step (ms), occupied or kept | Around each instance's `room.step()`, wrapped on that instance in the bench's own process. A step counts as kept when the room had no player as it started |
| Instance creation (ms, per room key) | Around `World._create` (the deep copy of the room's prototype). The hub's creation at start is included |
| Memory | Process RSS (bytes) before the world is built, after placement, and at the end. Optionally (`--tracemalloc`), the bytes each new instance still holds when `_create` returns |
| Deliver and encode (ms) | Around `World.deliver()` and `mesh_net.protocol.encode`, done as `WorldServer._send` does it: one encoding per frame object |
| `room_state` bytes | Each delivered instance's encoded state frame (rooms with a player in them; kept rooms send none), per tick, as the server encodes it |
| Wire bytes per tick | All frames to all players in one tick, as written to the sockets (a shared room's state counts once per player) |
| `enter` bytes | The room-entry frames after placement |
| Transfers | Every `TransferResult`, during placement and during the run |

The report also records the cost of one timer pair (`timer_overhead_ns`). Each timed sample includes it once.

## Fixtures

All the fixtures are made by Mesh itself:

- **`expedition`**: the packaged N7 sample (`mesh_net/expedition`). It has a hub (shared) and two expedition layers.
- **`generated`**: the sample, grown with Mesh Studio's own edits (`engine.project_ops`, as
  `tooling/make_expedition.py`). It adds `--generated-shared` shared rooms off the hub, and extends the expedition
  to `--generated-layers` layers. Each new room is a 48 × 32-tile map with three enemies and a lever-opened gate.
  The defaults make 8 rooms, the current room limit.
- **`hd2d`**: M4's demonstration world (`tooling/m4_demo_world.py`). It has an HD-2D crossing where three enemies
  walk FloorRoutes, plus a 2D room. Both are shared.

## What the numbers mean, and what they don't

They do mean:

- The server-side CPU cost of stepping rooms and encoding frames, on the machine that ran the bench, for these
  fixtures and this input script.
- How that cost grows with players and instances, what a kept instance costs per tick, and what a room copy costs
  to create.
- The application-level bytes each room's state takes on the wire.

They don't mean:

- **They are not a capacity number.** Choosing defaults from them is the owner's decision, made separately.
- No network is involved: no TCP, no OS buffers, no latency, no input-rate limiting. A socket run with
  `tooling/net_lan_check.py` measures bytes on the wire.
- No client cost is measured: no rendering, no world load in a window.
- They don't cover other content. A room with more enemies, walkers, or a larger HD-2D world costs more. The
  `hd2d` fixture's kept crossing is far dearer than a kept 2D room, because its enemies walk even when nobody is
  there.
- They are not stable across machines, Python versions or load. p95 and max are the noisiest (garbage
  collection, the OS scheduler). Repeat a run to see its noise before comparing two.
- RSS is the whole process's, and Python seldom returns freed memory to the OS. Read it across a run, not per
  scenario. The tracemalloc figure is the bytes the new instance holds. An HD-2D room's collision world is shared
  by every copy, so it isn't counted per copy.
- Walking players through doors with `World.transfer` skips the walk to the door. A door's gate or a lever is not
  in the way.
- Players never exceed the protocol's 8 per room (`wire.MAX_PLAYERS`, tied to the 8 KiB frame). The bench never
  lifts it.

## Ceilings

`MAX_INSTANCES`, `MAX_CONNECTIONS`, `MAX_CHARACTERS` and `wire.MAX_PLAYERS` are unchanged. `--beyond-ceilings` is the
only way past `MAX_INSTANCES`:

- It patches `mesh_net.world.MAX_INSTANCES` for the length of the run, in the bench's own process only.
- It prints a warning, and the report records `"beyond_ceilings": true` and the lifted value under `"lifted"` (`"ceilings"` keeps the server's defaults). If nothing needs lifting, nothing is lifted and both say so.
- The server's defaults never change.
