# Shipping a game, and the engine's own player package

**To ship a game you made, run `mesh export build` in the game's folder.** It writes the whole game to `dist/bundle`,
played with `python main.py`: see [packaging.md](packaging.md).

The rest of this page is about `package-player`, a check for people working on Mesh itself. It packs the engine without
its editor, with one small test room from this repository, to prove that a game can run on that much. It isn't a way to
ship a game, and it stops with an error in a game's own project, which doesn't have that room.

The package is deterministic and excludes all editor code. It is validated by `verify-all` via the `player-package-gate` step and includes a runtime smoke artifact.

## Quick start

### 1) Build a player package (local)

```bash
python -m mesh_cli package-player --out artifacts/player_pkg
```

This writes:

- `artifacts/player_pkg/manifest.json`
- `artifacts/player_pkg/package_check.json`
- `artifacts/player_pkg/bundle_manifest.json` (every file with its size and SHA-256: how a later run knows the folder as its own)

### The output folder

The package is built beside the output folder (in `.player_pkg~new`) and swapped in only when it is complete and its checks pass; a failed run leaves the earlier package as it was. `--out` is replaced only when it is absent, empty, or an earlier package exactly as package-player built it. Anything else is refused before anything is touched, with a non-zero exit:

- a folder holding other files, or an earlier package whose files were edited. A package made before this check existed (#749) has no ownership record: the refusal says so; delete it by hand once (for `verify-all`, that is `artifacts/player_pkg` and `artifacts/web_build`)
- a folder that is, or holds, the project or repository, your home folder, or a drive root (so `--out .` is refused)
- a folder inside the packaged sources (`engine/`, `mesh_cli/`)

A link or junction given as `--out` is refused, never followed, and a folder with a link anywhere inside it is never replaced. Each output names the command that made it, so one command never replaces another's output (or a `mesh export build` bundle). `mesh dist --out` and the web build (`tooling/build_web.py --out-dir`) follow the same rules; dist also refuses a folder that is, holds or lies inside `dist/demo_content`; the web build stages in a new folder beside its output (`.<name>~stage-*`), never copied into a stage (so `--out-dir assets/web` works) and removed once it is done.

### 2) Build + run packaged smoke (recommended)

```bash
python -m mesh_cli package-player --out artifacts/player_pkg --smoke
```

This additionally writes:

- `artifacts/player_pkg/runtime_smoke.json`

## What "player-only" means

A player package must:

- include only runtime Python sources and the minimal content needed to boot (that one test room)
- exclude all editor code paths and editor-only UI/actions
- be deterministic (stable file ordering + stable manifest)
- be runnable via runtime-only entry points

## Exclusion rules

Packaging enforces "no editor imports/files" using the same forbidden-prefix boundary list used by runtime-only gates. If forbidden hits are detected, packaging fails.

## Package outputs

### `manifest.json` (deterministic)

Fields (`schema_version` 1):

- `schema_version`
- `created_by`
- `package_root`
- `included_files` (sorted)
- `excluded_prefixes` (sorted)
- `runtime_entry`
- `content_roots_included`
- `checks` (`file_count`, `total_bytes`, `forbidden_hits`)

### `package_check.json`

A deterministic validation payload produced by the packaging gate. It must report:

- `ok: true`
- `forbidden_hits: []`

### `runtime_smoke.json`

Produced when `--smoke` is used (or by CI gate). Confirms:

- runtime launch succeeds
- smoke scene loads
- no forbidden editor imports occurred
- diagnostics are captured deterministically

## CI / verify gate

```bash
python -m mesh_cli verify-all --artifacts artifacts --ci-bundle
```

Includes:

- `player-package-gate`
- `web-smoke`
- builds `artifacts/player_pkg`
- validates cleanliness + manifest determinism
- runs packaged runtime smoke

If this step fails, the engine is not considered shippable.

## Troubleshooting

### Packaging fails with forbidden hits

Check `artifacts/player_pkg/package_check.json` for `forbidden_hits`.

Root cause is usually an unintended import chain from runtime into editor modules.

Fix by moving the import behind an editor-only code path or removing the dependency.

### Smoke fails but package builds

Inspect `artifacts/player_pkg/runtime_smoke.json`:

- `diagnostics` for structured errors/warnings
- `forbidden_imports_found` must be empty

Ensure required smoke scene/content is included in the package.

## Before a release of Mesh

1. Ensure working tree is clean.
2. Run:

```bash
python -m mesh_cli verify-all --artifacts artifacts --ci-bundle
```

3. Build package:

```bash
python -m mesh_cli package-player --out artifacts/player_pkg --smoke
```

4. Check `artifacts/player_pkg/runtime_smoke.json`: `ok` must be `true`.
