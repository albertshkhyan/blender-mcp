---
name: blender-smoke
description: Run blender-mcp's full local check (pytest, the headless Blender smoke test, extension validate, uv build) and add a smoke check for a new or fixed add-on command. Use after changing anything in addon/ or src/, before committing, or when asked to test the add-on.
---

# Check blender-mcp

Run all four, from the repository root. Each must pass before a commit.

```bash
uv run --frozen pytest -q
blender --background --factory-startup --python-exit-code 1 --python scripts/blender_smoke.py 2>&1 | grep -E "^(PASS|FAIL)|BLENDER_SMOKE_OK|Error"
blender --factory-startup --command extension validate addon/blender_mcp
uv build
```

- The smoke test prints `PASS <check>` or `FAIL <check>` with a traceback, then `BLENDER_SMOKE_OK` when everything passed.
- `--factory-startup` keeps the user's own add-ons and preferences out of the run. Never leave it off.
- The smoke script sets `HOME` to a temporary folder before importing the add-on, so token files and the download cache never touch the real home folder.

## Adding a smoke check

`scripts/blender_smoke.py` runs inside Blender, not pytest. It drives commands through `bridge.dispatch`, exactly as the socket would.

- `_ok(command, **params)` asserts success and returns the result.
- `_refused(command, needle, **params)` asserts an error whose message contains `needle`.
- `with Leftovers():` removes every object, collection, mesh, and material the check added, even when it fails halfway.
- Register the check in `main()` with `check("name", test_name)`.

Check behavior, not only success. Examples from existing checks:
- Compare `matrix_world` before and after `set_parent`.
- Compare dimensions before and after `apply_transform`.
- Measure world bounds after an import.

Files the add-on must import go under `bridge.CACHE_ROOT`, which the script points at a scratch folder.

## Prove a check can fail

For a fix, or a check that passed on the first run, break the code on purpose in a copy and confirm the check fails:

```bash
M=<scratchpad>/mutant && rm -rf "$M" && mkdir -p "$M" && cp -R addon scripts "$M"/
# edit "$M/addon/blender_mcp/bridge.py" to reintroduce the bug
blender --background --factory-startup --python-exit-code 1 --python "$M/scripts/blender_smoke.py" 2>&1 | grep -E "^FAIL|BLENDER_SMOKE_OK"
rm -rf "$M"
```

The smoke script finds the add-on relative to its own path, so the copy tests the copy.

## Not covered here

Screenshots, undo steps, and anything else that needs Blender's window. Use the `blender-gui-check` skill.
