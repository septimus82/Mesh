# Release Bundle — Reproducible Packaging

Package all release artifacts into a single deterministic ZIP.

## Quick Start

```bash
python -m mesh_cli release bundle --out artifacts/release_bundle.zip --seed 123
```

## What's Included

| ZIP Path | Source |
|----------|--------|
| `package_manifest.json` | Top-level manifest with SHA-256 hashes, sizes, versions |
| `package_manifest.txt` | Human-readable summary |
| `release_notes.json` | Deterministic release notes (machine-readable) |
| `release_notes.txt` | Deterministic release notes (human-readable) |
| `VERSION.json` | Engine version, git hash, Python version, platform |
| `release/` | Release check outputs (verify-all, asset audit, reports) |
| `demo/` | Demo pipeline outputs (new-game, replay traces, debug bundle, reports) |
| `bundle/` | Export build (shippable files + bundle manifest) |
| `audits/` | Collected audit reports (asset, brush, encounter, etc.) |

## Pipeline

The command runs these steps sequentially (fail-fast):

| # | Step | Description |
|---|------|-------------|
| 1 | `release-check` | Full release check (verify-all + asset audit + export + debug bundle) |
| 2 | `demo-run` | Demo pipeline (release check + new-game + replay + debug + export) |
| 3 | `export-build` | Standalone export build for the bundle directory |
| 4 | `collect-audits` | Gather audit files from release outputs + repo artifacts |

## Options

| Flag | Default | Description |
|------|---------|-------------|
| `--out PATH` | *(required)* | Output ZIP file path |
| `--seed N` | `42` | RNG seed for deterministic runs |
| `--campaign ID` | `mini_campaign_01` | Campaign identifier |
| `--deterministic-timestamp TS` | `1980-01-01T00:00:00Z` when `--seed` is set | Override manifest/provenance timestamp string |
| `--format json\|text` | `text` | Output format for final summary |
| `--quiet` | off | Suppress step output |
| `--reuse-verify-all DIR` | off | CI: reuse the verify-all that wrote `DIR` with `--reuse-evidence`, only on proof (below) |

## Reusing CI's verify-all (`--reuse-verify-all`, F13-B)

CI's verify job runs an enforced `verify-all --reuse-evidence` just before the bundle, on the same checkout; the
bundle's release check used to run a whole second verify-all. With `--reuse-verify-all artifacts` it takes that run's
reports instead, but only when `artifacts/verify_all_evidence.json` (written last by `--reuse-evidence`) proves:

- it exited 0, every step ran and passed (a step skipped after a failure is not a pass), and its own summary agrees;
- it covered everything (no pytest arguments, no `--skip-web-smoke`);
- it ran on this commit, with a clean tree before and after, and the tree is still clean;
- the same tool version, Python and platform, and the same `MESH_*` environment (step-budget enforcement at least as strict);
- it lists only the files it produced (new or rewritten during the run; whatever was already in the folder and
  left untouched, such as an older report or an archive, is never copied), each unchanged (SHA-256), and so is
  each copy;
- each produced file is a verification output, and every required one is there. `RELEASE_REPORTS` in
  `mesh_cli/verify_reuse.py` names the reports a fresh release check's verify-all leaves in `release/` (all
  required). The player package's files are the ones its own `player_pkg/manifest.json` lists (all required),
  with the bytecode Python wrote for its listed `.py` files when the gate ran the package.
  verify-demo's pytest folders must match `verify_demo_pytest/pid<N>-run<N>/basetemp|cache/`. A produced file
  that is none of these (nor a known non-release output) refuses the reuse, even with a correct hash, as does a
  missing required report. A new verify-all report must be added to `RELEASE_REPORTS`; until it is, CI's bundle
  runs its own verify-all and says why.

Otherwise the release check says why and runs verify-all itself, as without the option. A copy that fails or is
left partial is undone (its files and folders) and verify-all runs; if it can't be undone, the release check
fails rather than package stray files. The asset audit, export build
and debug bundle always run. `release/verify_all_reuse.json` records which happened and what was checked.

**Documented differences from a bundle that ran its own verify-all:** `release/verify_all_reuse.json` exists;
`release/release_report.json` notes `verify_all_reused_from`; the reports are that run's (paths in its summary name
`artifacts/`), with the same deterministic normalisation. Not copied, because a release check's own verify-all
doesn't leave them in `release/`: CI's extras (`index.json`, `verify_report.json`, `overlay_perf.json`,
`release_notes.*`), and the files verify-all writes to the repository's `artifacts/` whatever `--artifacts` says
(`pytest_fast.log`, `pytest_full.log`). Also not copied: `swallow_scan.json`, which a fresh release check's verify-all
does write into `release/` (its `--artifacts`) but a reused bundle leaves out. The policy is in `mesh_cli/verify_reuse.py`.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success — ZIP produced |
| 1 | Pipeline step failed — ZIP not produced |
| 2 | Invalid arguments |

## Reproducibility Guarantees

The ZIP is **byte-identical** for the same repo state + seed + campaign:

- **Stable ordering**: Files sorted lexicographically by archive path
- **Fixed timestamps**: All `ZipInfo.date_time` set to `1980-01-01 00:00:00`
- **Consistent permissions**: `0o644` for all entries
- **Forward-slash paths**: No backslashes in archive names
- **No absolute paths**: All paths relative to the ZIP root
- **Deterministic JSON**: Sorted keys, stable formatting
- **Pinned metadata timestamp**: when `--seed` is set and no override is provided, timestamp defaults to `1980-01-01T00:00:00Z`

## Verifying Hashes

The `package_manifest.json` contains SHA-256 hashes for every file:

```python
import hashlib, json, zipfile

with zipfile.ZipFile("release_bundle.zip") as zf:
    manifest = json.loads(zf.read("package_manifest.json"))
    for path, entry in manifest["files"].items():
        content = zf.read(path)
        actual = hashlib.sha256(content).hexdigest()
        assert actual == entry["sha256"], f"Mismatch: {path}"
        assert len(content) == entry["size"], f"Size mismatch: {path}"
    print(f"All {manifest['file_count']} files verified.")
```

## Example Workflow

```bash
# 1. Build the release bundle
python -m mesh_cli release bundle --out dist/v0.4.0.zip --seed 42

# 2. Verify contents
python -c "
import zipfile
with zipfile.ZipFile('dist/v0.4.0.zip') as zf:
    zf.printdir()
"

# 3. Check reproducibility
python -m mesh_cli release bundle --out dist/v0.4.0_verify.zip --seed 42
# Compare: both ZIPs should be byte-identical
```

## CI Integration

```yaml
- name: Release Bundle
  run: |
    python -m mesh_cli release bundle \
      --out artifacts/release_bundle.zip \
      --seed 42 \
      --quiet \
      --format json
```

## Architecture

```
mesh_cli release bundle --out X.zip
        │
        ├─ 1. release check  ──→  release/
        ├─ 2. demo pipeline  ──→  demo/
        ├─ 3. export build   ──→  bundle/
        ├─ 4. collect audits ──→  audits/
        │
        ├─ package_manifest.json  (hashes + metadata)
        ├─ package_manifest.txt   (human-readable)
        ├─ release_notes.json     (deterministic notes)
        ├─ release_notes.txt      (deterministic notes)
        ├─ VERSION.json           (version + git hash)
        │
        └─ deterministic ZIP ──→  X.zip
```

The command creates a temporary work directory, runs all steps into it,
generates the manifest, writes the deterministic ZIP, then cleans up
the work directory.
