# Typing Safety Island

The **typing safety island** is a two-tier mypy approach:

1. **Baseline ratchet** (`mypy-gate`): Prevents new errors project-wide, but allows existing known errors in legacy monoliths via `tooling/mypy_baseline.txt`.

2. **Strict island** (`mypy-island`): No type errors, under stricter flags, in curated, stable modules.

## Island Modules

The list is `TYPED_ISLAND_MODULES` in `tooling/mypy_island.py`; `python -m tooling.mypy_island --list` prints it. Today it
holds the input routing models, the save schema, the physics models, one editor model (the project explorer's ranking),
the navigation grid and A*, the services in `engine/services`, and small shared modules such as the log helpers, the
diagnostics and the combat model. A listed module that is moved or deleted fails the check.

## Expanding the Island

To add a module to the strict island:

1. **Check current typing status**:
   ```bash
   python -m mypy --ignore-missing-imports --follow-imports=skip --warn-return-any --warn-unused-ignores --no-implicit-optional path/to/module.py
   ```

2. **Fix any type errors.** Those are the island's own flags. An error that must stay goes in `ALLOWED_ISLAND_ERRORS`, with
   its reason.

3. **Add its path to the group it belongs to** in `tooling/mypy_island.py` (`ISLAND_PHYSICS`, `ISLAND_SERVICES`, ...), or to a
   new group that `TYPED_ISLAND_MODULES` then adds.

4. **Verify**:
   ```bash
   python -m tooling.mypy_island
   ```

## Running the Checks

```bash
# Run just the island check
python -m tooling.mypy_island

# List island modules
python -m tooling.mypy_island --list

# Full verify-all (includes island check)
python -m mesh_cli verify-all --out-dir artifacts
```

## Design Rationale

- **`--follow-imports=skip`**: Only checks the island modules themselves, not their dependencies. This allows the island to grow incrementally without requiring perfect typing across the entire import graph.

- **Separate from baseline**: The island is additive protection. The baseline prevents new errors anywhere; the island prevents any errors in curated modules.

- **Model files first**: The island focuses on pure data models and algorithms (routers, schemas, physics models, pathfinding) which are easiest to type strictly and benefit most from type safety.
