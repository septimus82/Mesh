# Mesh's bundled files: provenance and licences

A pip-installed Mesh carries these files under `<prefix>/share/mesh-engine/` (`pyproject.toml`,
`[tool.setuptools.data-files]`; `docs/packaging.md`). New projects copy what they use from here.

| Files | What and where from | Licence |
|---|---|---|
| `config.json` | Mesh's default settings and input bindings | Mesh's own: Mesh's licence (`pyproject.toml`) |
| `assets/data/monster_*.json` | The monster template's species, moves and type chart | Mesh's own |
| `assets/sprites/starter_hero.png`, `starter_villager.png`, `starter_sign.png`, `hd2d_hero.png`, `hd2d_villager.png`, `hd2d_merchant.png` | Starter characters and sign, drawn in code by `tooling/make_starter_art.py` (`docs/starter_art.md`) | Mesh's own |
| `assets/sprites/door.png` | The door Mesh Studio puts in a room, drawn in code by `tooling/make_sample_sprites.py`. On 2026-12-24 it replaced a door with no proof of its origin; projects made before keep theirs | Mesh's own |
| `assets/tilesets/starter.png`, `starter.json` | The starter tileset, drawn in code by `tooling/make_starter_tileset.py` | Mesh's own |
| `assets/ambience/rain_loop.wav`, `birds_loop.wav`, `stream_loop.wav`, `forest_loop.wav` | Mesh Studio's sound library: 10 s mono loops cut by `tooling/make_ambience_library.py` from CC0 recordings: rain by Ylmir ("Rain (loopable)", opengameart.org/content/rain-loopable), birdsong by isaiah658 ("Ambient Bird Sounds", opengameart.org/content/ambient-bird-sounds), river water by RandomMind ("Sea and River Wave Sounds", opengameart.org/content/sea-and-river-wave-sounds), forest ambience by TinyWorlds ("Forest Ambience", opengameart.org/content/forest-ambience); sources, hashes and excerpts in `tooling/audio_test_assets.json` | CC0 1.0 (public domain; the authors credited although CC0 doesn't require it) |
| `assets/ambience/wind_loop.wav` | Wind, synthesised by `tooling/make_ambience_library.py` | Mesh's own |
| `assets/sounds/ui_open.wav`, `ui_close.wav`, `ui_click.wav`, `ui_hover.wav`, `attack.wav`, `shoot.wav`, `hit.wav`, `die.wav`, `footstep.wav`, `assets/music/dungeon_theme.wav` | Tones and a loop synthesised by `tooling/generate_sounds.py` and `tooling/generate_music.py` | Mesh's own |
| `assets/templates/blank.png`, `adventure.png`, `hd2d_rpg.png` | The launcher's template pictures, rendered from Mesh's own templates | Mesh's own |
| `docs/hd2d_preview.md` | The HD-2D RPG (Preview)'s creator help (copied into each new HD-2D project as `HD-2D Help.md`) | Mesh's own |
| `locales/en.json` | The engine's interface text (`engine.i18n`), written for Mesh | Mesh's own |
| `assets/hd2d_starter/**` | The HD-2D starter kit: models built by Mesh's Blender scripts, pixel textures drawn in code, CPU previews | Mesh's own: see `assets/hd2d_starter/PROVENANCE.md` |
| `assets/branding/mesh_studio_icon_16.png`, `mesh_studio_icon_24.png`, `mesh_studio_icon_32.png`, `mesh_studio_icon_48.png`, `mesh_studio_icon_64.png`, `mesh_studio_icon_256.png`, `mesh_studio_mark_64.png`, `mesh_studio_mark_128.png`, `meshmind_studios_wordmark.png`, `NOTICE.md` | The MeshMind Studios brand: Mesh Studio's application icon and the publisher's wordmark | © MeshMind Studios, all rights reserved; **not** covered by Mesh's code licence: see `assets/branding/NOTICE.md` |
| `assets/icons/*.png`, `assets/icons/lucide/*.svg`, `assets/icons/NOTICE.md`, `assets/icons/lucide/LICENSE` | Mesh Studio's button icons, from [Lucide](https://lucide.dev) (`lucide-static@1.61.0`) | ISC licence: the notice is `assets/icons/lucide/LICENSE`, kept with every copy (`assets/icons/NOTICE.md`) |
| `assets/NOTICE.md` | This file | Mesh's own |

## In the repository, not in a pip install

The sample game's files, and the developers' (`tooling/`), which are recorded in `tooling/hd2d_assets/PROVENANCE.md`.
`footstep.wav` and `shoot.wav`, above, aren't bundled either.

| Files | What and where from | Licence |
|---|---|---|
| `assets/sprites/sproutling.png`, `shelltide.png`, `goblin.png`, `animated_player.png`, `assets/tilemaps/basic_tiles.png` | Two monsters, a goblin, a placeholder player and the demonstration map's four plain tiles, drawn in code by `tooling/make_sample_sprites.py`. On 2026-12-24 they replaced five pictures whose origin nobody could name; those remain only in the repository's history | Mesh's own |
| `assets/placeholder.png`, `chest.png`, `door_locked.png`, `switch_off.png`, `assets/sprites/boss_ashen.png`, `boss_hollow.png`, `guard.png`, `merchant.png`, `quest_giver.png` | One green "no picture yet" square under nine names, drawn in code by `tooling/create_placeholder.py` | Mesh's own |
| `assets/sprites/starter_merchant.png` | The starter shopkeeper, drawn in code by `tooling/make_starter_art.py` (`docs/starter_art.md`) | Mesh's own |
| `assets/music/forest_theme.wav` | A loop synthesised by `tooling/generate_music.py forest` | Mesh's own |

**Pictures in `docs/reviews/`:** evidence for the reports beside them: screenshots and renders of Mesh (Studio, the
launcher, its templates and test rooms), and the comparisons, contact sheets and design sheets made for those reports.
Some older ones show the replaced pictures.

The monster template, for developers only, names `sproutling.png` and `shelltide.png`; in a pip install its creatures
show Mesh's placeholder instead. No template's new project uses `animated_player.png`.

**Provenance rule (D6, 2026-11-22; `docs/asset_licensing.md`).** Every bundled file has a row here whose "What and
where from" cell says how it was made. A file made with a generator (PixelLab or any other AI model) must name that
generator there and is never described as made by Mesh's own scripts. Until the distribution requirements in
`docs/asset_licensing.md` are met, no such file may be bundled. `tests/test_distributed_asset_provenance.py` fails
when a bundled file has no row here, when a starter-kit file is not on the allow-list, or when a row here, a row of
the kit's `PROVENANCE.md` or a value in its `catalog.json` names an AI generator. It also fails when any other picture,
model, font, music or sound file in the repository, outside `docs/` and test data, has no row here or in
`tooling/hd2d_assets/PROVENANCE.md`.
