# Room transitions: what a load costs, and what is kept

Going through a door blocks the game while the next room is built. There is no fade, cooldown or input lock unless a
project turns `scene_fade_enabled` on: what a player feels is the work below, and the player can move on the first frame.

## What was slow

Measured in an HD-2D RPG (a village of 264 structures, 54 models, 185,674 batched vertices and a 88 x 132 cell sculpted
ground; a cottage of 16 structures and 15 models), vsync off, hidden window, NVIDIA RTX 4070, Python 3.13. It was all on
the CPU (`glFinish` moved nothing): pure-Python work done again on every load.

| Cost (ms) | Village, first visit | Village, again | Cottage, again |
|---|---|---|---|
| Sprite-sheet clips: every frame before a clip's was cut, hashed, given a hit box and dropped | 1947 | 0 | 0 |
| Static batches, vertex by vertex | 392 | 407 | 44 |
| GLB files decoded again | 369 | 387 | 77 |
| `resolve_path`: three folder look-ups a call to see whether the content roots still held | 362 | 234 | 46 |
| `Model.bounds`, a vertex walk per structure | 82 | 83 | 19 |
| Sculpted ground's chunks | 109 | 110 | - |

With what is below (door to first frame, median): the village's first visit 3449 -> about 1170 ms, going back to it 1510 ->
391 ms, going back to the cottage 336 -> 168 ms.

## What is kept

Only data in memory, never a GPU object: each room's renderer still makes and frees its own.

| What | Where | Keyed by | At most |
|---|---|---|---|
| Models | `engine.hd2d.glb.shared_glb` | path and SHA-256 of the file's bytes, read on every load | 64 MB; a model over 16 MB isn't kept |
| Static batches | `engine.hd2d.renderer._baked_batches` | every structure's fields, the lamp heads, the Model objects | 64 MB with their models; a room over 32 MB isn't kept |
| Ground chunks | `engine.hd2d.renderer._baked_chunks` | the ground's place, size, base, cell and every height | 32 MB; a ground over 16 MB isn't kept |
| A sheet's digest | `AssetManager._sheet_files` | path, and the whole texture already kept there (weakly held) | a path, a weak reference, a 32-byte digest a sheet |
| Content roots | `engine.paths._PLAIN_ROOTS` | the pinned config object, its folder and path as written | one |

The least recently used goes first. The worst case is about 160 MB (the same models may be
counted twice); the two rooms above hold about 15 MB.

- **A changed file** is seen when it was before: models are compared by content on every load, so equal sizes and times
  don't hide a change, and a new sprite-sheet clip compares its sheet's bytes. Clips already cut stay until the asset
  cache is cleared, as before.
- **Paths** are resolved, and contained in the content roots, on every load: a folder swapped for a link out of the
  project is refused on the next load.
- **Mesh Studio**: while structures are dragged, batches are made for the moment and not kept; sculpting makes its own
  chunks, and measures the room's box, by the old arithmetic at its old cost: the terrain gate (#422, CI-422A) compares
  sculpting's frames with recorded ones, and this is about loading. So a first visit makes its ground's chunks as before
  (about 100 ms in the village), and only loads use `Model.box`, worked out once; `Model.bounds` is as it was. A room
  reloaded after an edit has other fields, so other keys.
- **Another project** has other paths, models and fields. Nothing needs clearing.
- **Content roots** are taken as they were only while the pinned config names its folder absolutely with no link on the
  way; through a link, relative, or with nothing pinned they are worked out every time. What is new: if the project's
  folder itself is replaced by a link while the game runs, paths keep the folder's own spelling (the same files, through
  the link) where they used to be spelled through the link's target; content roots that are themselves links are not
  followed anew until something is pinned or set. A path that climbs out of the folder with `..` then means what the
  operating system makes of it through the link (POSIX follows the link first, Windows drops the two names as text).

What is kept is immutable (`bytes`, frozen dataclasses) or never written (`Model`): tests compare every byte of it before
and after playing, drawing, dragging and sculpting. The old algorithms live in the tests as the oracles.

## What is left

A village revisit still makes 2,904 sprites of a 2D tile map an HD-2D room doesn't draw (about 60 ms), validates the scene
against its schema (46 ms), builds its scatter (25 ms), uploads its textures and buffers (about 45 ms) and draws a first
frame with its shadow maps (about 45 ms). The first update after a load is also given the whole load's time as its
`delta_time`, so a held key moves the player further on that one frame.
