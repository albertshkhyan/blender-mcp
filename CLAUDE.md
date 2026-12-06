# blender-mcp

Two halves that talk newline-delimited JSON over TCP, with a token on every command:

- `src/blender_mcp/`: the MCP server. Python 3.12, MCP Python SDK v2 (`mcp.server.mcpserver.MCPServer`, not the v1 `fastmcp` module). It never imports `bpy`.
- `addon/blender_mcp/`: the Blender extension. Runs inside Blender 4.2 or later; tested on 5.2. `bridge.py` holds the socket server and every command handler.

Ship both halves at the same version. An older add-on answers new tools with `unknown command`.

## Commands

```bash
uv run --frozen pytest                                   # server, client, schema tests
blender --background --factory-startup --python-exit-code 1 --python scripts/blender_smoke.py   # must print BLENDER_SMOKE_OK
blender --factory-startup --command extension validate addon/blender_mcp
uv build
```

Project skills: `blender-smoke` (the checks above, and how to add one) and `blender-gui-check` (a real Blender window, isolated from the user's own Blender).

## Rules

**Never touch the user's own Blender setup.**
- Every `blender --command ...` gets `--factory-startup`. Without it, Blender loads the user's add-ons.
- GUI checks run only with `HOME` and `BLENDER_USER_RESOURCES` pointing at a scratch folder. See the `blender-gui-check` skill.

**Check facts in Blender, not from memory.** Before writing code or docs that rely on a `bpy` API, an operator, an enum value, or a menu path, confirm it with `blender --background --factory-startup --python-expr ...`. For the MCP SDK, use Context7 or the installed package.

**Adding a tool** touches five places:
1. Handler in `bridge.py`, registered in `HANDLERS`. Validate every parameter with the bridge helpers (`_require_name`, `_object`, `_vec3`, `_number`, `_bool`). The add-on is the security boundary; the server's schema is only a first check.
2. Commands that change the scene get an undo step automatically. Read-only commands must be added to the set subtracted when `MUTATING` is built.
3. Server tool in `server.py`: calls `_call`, has `annotations=_hints(...)` (read-only, destructive, open-world), and an `Args:` line for every parameter. `tests/test_schema.py` fails otherwise.
4. A passthrough test in `tests/test_server.py`, and bad arguments in `test_bad_arguments_never_reach_blender`.
5. A smoke check in `scripts/blender_smoke.py`. For a fix, make sure the check fails without it.

**Keep these security properties:**
- A token on every command.
- `execute_python` refused until the user turns on Allow Python.
- Loopback only unless Allow Remote is on.
- Close the connection on any line that is not JSON.
- Blender imports files only from `~/.cache/blender-mcp/`.
- Downloads happen in the server, not the add-on.

**Version bump:** `pyproject.toml`, `src/blender_mcp/__init__.py`, `addon/blender_mcp/blender_manifest.toml`, and `bl_info` in `addon/blender_mcp/__init__.py`. Then run `uv lock` and update the zip name in the README.

**Docs:** short, plain sentences. Update the README tool table, `docs/GUIDE.md`, and `docs/ROADMAP.md` with each feature, and state only what was checked.

**Git:**
- One branch per release (`vX.Y.Z`) with a pull request. If the previous release is not merged yet, base the PR on its branch.
- Never merge a pull request; the maintainer does.
- Commit with the identity already set in this repository's git config.
- Never commit `dist/`, `*.zip`, or `*.blend`.
