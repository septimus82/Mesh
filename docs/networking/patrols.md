# Solid patrols on the server (Online Step 3, owner decision D-H)

A solid character that walks a `Patrol` or `PatrolPath` route is walked by the server, so every window in that room
copy sees it in the same place and bumps into it in the same place. This works for any game: nothing here is specific
to one project.

## What runs

- **Who.** A solid entity that is not an enemy, whose only moving behaviour is `Patrol` or `PatrolPath`. An
  enemy's FloorRoute (HD-2D) is the other mover the server runs (M4-4). Every other mover, on a solid or an enemy, is
  still refused at load. A walker that isn't solid isn't run online at all: the server doesn't walk it, and the
  windows keep only its Animator, so it stands still in every window.
- **How.** The server builds the engine's own behaviour, the same way single-player does (`create_behaviour`, with
  the same settings), on its body, and updates it once a tick with 1/20 s of the game clock (`SceneRoom._walk_patrols`).
  That covers waypoints given as points, marker names or a `waypoint_tag`; wait times; `loop`, `pingpong` and `once`;
  `speed`; `arrive_radius`; `start_on_create` and `enabled`. The same tick always gives the same position.
- **Timing.** The server steps at 1/20 s; single-player steps at its frame time. Given the same step they trace
  the same walk, tick for tick. At different steps they drift apart over a lap: `PatrolPath` spends one update
  standing still on each arrival and at the end of each wait, which online is 50 ms each (about 100 ms per
  waypoint) against about 17 ms each (about 33 ms per waypoint) at 60 fps. Every window shows the server's walk, so
  the windows never disagree with each other.
- **HD-2D rooms.** It walks over the floors with `engine.hd2d.world.walk`, as in single-player: World.move with the
  server's own collision sweep (the World's private `_sweep`, set by the server), so it goes up and down stairs as it
  does there (the same path at the same step). It needs a sized box or circle collider, which Studio characters start with.
- **2D rooms.** Single-player moves it using Arcade's picture hit boxes, which the server doesn't have. So the server
  runs a 2D patrol only if nothing solid could ever touch its route. Each leg is swept by everything its picture could
  block with (allowing for rotation, plus its collider), widened by its arrival radius, and must stay clear of every
  other solid, painted collision tile and other patroller's route. It must also stay inside the room's edges, which
  single-player's 2D move keeps every mover within (`keep_inside`). The server checks every rectangle those edges
  could be (the scene's camera bounds, its map's size, its world size). Along such a route the walk is the same free
  walk in both. The check errs on the safe side: a route that passes close to a wall may be refused even though it
  would get by.
- **Players.** Single-player's player isn't solid, so a patroller walks straight through a player standing in its
  way, and does so here too. A standing player isn't moved. The patroller is a solid for players: a player walking
  into it stops at its box, on the server and in the window's own prediction.
- **Order.** Each tick, enemies walk first, then patrollers by id, then players. Single-player updates in layer
  order instead. The two can differ only when two movers block each other.

## Wire (protocol version 4)

A scene snapshot adds `movers`: `[id, x, y, elevation, floor]` for each patroller, sorted by id (`[]` in a room with
none). A client checks each row against its own room, as it checks enemy rows. It shows patrollers the way it shows
enemies (two ticks behind, interpolated, never predicted) and predicts its own avatar against them where the row puts
them. Following decision D1, the version moved from 3 to 4. A peer speaking another version is refused at the
handshake, never downgraded.

## Refused at load (named, with `--strip-unsupported` standing it still)

- a 2D patrol that anything solid could touch, or whose picture size isn't known (a frame-list animation, a
  collision polygon);
- a 2D patrol whose route could reach the room's edge, or in a room whose map size can't be read;
- every 2D patrol in a room that holds another solid whose size isn't known (a frame-list animation, a collision
  polygon), however far away: the server can't rule it out, and the message names it;
- an HD-2D patroller without a sized collider;
- a solid player template (in single-player, the player would block the patroller);
- a waypoint that is the player (online there are many players);
- a solid with any other mover, or with more than one.

## Limits

- The server doesn't apply 2D room edges to players (a gap that predates this). For patrollers it refuses a route
  that could reach them instead (above).
- Markers named as waypoints are read where the scene places them. A marker that is itself moving is read where it
  starts.
- Patrol events (`patrol_started`, `reached_waypoint`, `patrol_completed`) aren't sent anywhere online.
- `NpcSchedule` (time-of-day schedules) still needs a server clock (Stage 5), so it stays refused on solids.

Tests: `tests/test_mesh_net_patrols.py`.
