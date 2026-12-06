# Blender MCP

[![CI](https://github.com/albertshkhyan/blender-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/albertshkhyan/blender-mcp/actions/workflows/ci.yml)

A local bridge between an MCP client (Cursor, Claude, or anything that speaks the Model Context Protocol) and a Blender scene that is already open.

```
MCP client  --stdio-->  blender-mcp  --TCP JSON lines-->  Blender add-on
```

The add-on listens on `127.0.0.1:9876` and runs commands on Blender's main thread. The MCP server is a separate process. It does not run inside Blender, and it does not import `bpy`.

It can inspect the scene, add primitives, move, color, and delete them, take a screenshot of the viewport, bring in free assets from [Poly Haven](https://polyhaven.com), and, if you allow it, run a Python script.

This is not the community [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) project (formerly `blender-mcp`; the `blender-mcp` package on PyPI now installs it), and it is not the official Blender Lab MCP server. Run this one from a checkout with `uv`, as below, not with `uvx blender-mcp`.

## Requirements

- Blender 4.2 or later. Checked with Blender 5.2.
- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for the server if you do not have it.

## Run it

1. Get the code.

   ```bash
   git clone https://github.com/albertshkhyan/blender-mcp.git
   cd blender-mcp
   ```

2. Build and install the add-on. Quit Blender first if it is already open.

   ```bash
   blender --command extension build \
     --source-dir addon/blender_mcp \
     --output-filepath blender_mcp-0.2.0.zip
   blender --command extension install-file -r user_default -e blender_mcp-0.2.0.zip
   ```

   You can also use **Edit → Preferences → Extensions → Install from Disk** and choose that zip.

3. Open a scene. In the 3D Viewport press `N` and open the **MCP** tab. The server starts with Blender and listens on `127.0.0.1:9876`. Each time it starts, it writes a new token to `~/.blender-mcp/token-9876`, and the MCP server reads it from there.

4. Connect an MCP client. Then ask it what is in the Blender scene.

Blender has to be open before a tool call. The MCP process itself can start earlier; it connects on the first call.

**Upgrading from 0.1.0:** install the new add-on zip and restart your MCP client. The two halves have to be the same version, because 0.2.0 adds the token.

### Cursor

This repo includes [`.cursor/mcp.json`](.cursor/mcp.json). Open the folder in Cursor and start a new chat.

### Claude Code

From the repo folder:

```bash
claude mcp add blender -- uv --directory "$PWD" run blender-mcp
```

### Claude Desktop and other clients

Add this to the client's MCP config, with the absolute path to your checkout:

```json
{
  "mcpServers": {
    "blender": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/blender-mcp", "run", "blender-mcp"]
    }
  }
}
```

### Another port

If port `9876` is already taken (MCP for Blender and blenderwright use it too), change the port in the MCP tab and pass the same port to the server:

```json
"args": ["--directory", "/absolute/path/to/blender-mcp", "run", "blender-mcp", "--port", "9877"]
```

`BLENDER_HOST` and `BLENDER_PORT` do the same job as `--host` and `--port`.

For everyday use, prompt ideas, and troubleshooting, see the [user guide](docs/GUIDE.md). What comes next is in the [roadmap](docs/ROADMAP.md).

## Tools

| Tool | What it does |
| --- | --- |
| `get_blender_status` | Check that Blender is reachable |
| `get_scene_info` | List the scene, frame, and objects |
| `get_object_info` | Transform, dimensions, materials, vertex count |
| `create_object` | Cube, sphere, cylinder, cone, or plane |
| `set_transform` | Replace location, rotation, or scale |
| `set_material` | Principled BSDF color, components from 0 to 1 |
| `delete_object` | Remove one object |
| `execute_python` | Run Python in Blender, if you allow it. Assign `result` to return a value |
| `get_viewport_screenshot` | JPEG of the 3D Viewport, so the model can see its work |
| `search_polyhaven` | Search free CC0 HDRIs, textures, and models on Poly Haven |
| `import_polyhaven` | Download one and add it: HDRI as world lighting, texture as a material, model in its own collection |

Distances are meters. Rotation is Euler XYZ in radians. The tools see the current scene only: objects that live only in another scene of the file are not listed and cannot be edited by name. `get_scene_info` lists at most 200 objects and says when the list is truncated.

`get_viewport_screenshot` captures the largest 3D Viewport as it is on screen, including anything drawn over it. It needs Blender's window, so it does not work when Blender runs in background mode.

### Poly Haven

Asset search and downloads are powered by [Poly Haven](https://polyhaven.com). Its assets are CC0. The MCP server downloads them to `~/.cache/blender-mcp/polyhaven/`, checks each file's checksum, and reuses files it already has. Blender then imports them from there. The add-on only imports files under `~/.cache/blender-mcp/`.

Because the files are downloaded on the computer that runs the MCP server, importing only works when Blender runs on the same computer.

An HDRI becomes a new world (the old one is kept in the file). A texture becomes a Principled BSDF material with color, roughness, normal, and metallic maps where Poly Haven has them. A model's collections are appended to the scene.

## Security

The default bind address is loopback, so only programs on this computer can connect. Every command must carry the token the add-on wrote when its server started. On macOS and Linux the token file can be read only by your user account (mode 600), so other users on the computer cannot send commands. A connection with a missing or wrong token gets an error and is closed.

**Allow Python** in the MCP panel is off each time Blender starts. Until you turn it on, `execute_python` is refused and the other tools can only make the edits they describe. When it is on, the client can run any Python with Blender's privileges, which can change or delete the open file's data and anything else your account can reach.

A web page can send an HTTP request to `127.0.0.1`. The add-on closes any connection whose line is not a JSON object, so the request line of an HTTP request ends it before its body is read.

**Allow Remote** lets the add-on listen on another address. A client on another computer needs the token: press **Copy Token** in the MCP panel and set it as `BLENDER_MCP_TOKEN` in that client's MCP config. The token and commands travel unencrypted, so anyone who can watch that network can read the token. Use it only on a network you trust, and do not expose the port to the internet.

A command that times out is not rolled back if Blender had already started it.

## Project layout

```
addon/blender_mcp/     Blender extension (install this)
src/blender_mcp/       MCP server and TCP client
scripts/blender_smoke.py
tests/
```

The wire format is one UTF-8 JSON object per line:

```json
{"type": "get_scene_info", "params": {}}
{"status": "success", "result": {}}
```

## Development

The server needs Python 3.12. The add-on uses Blender's own Python.

```bash
uv sync
uv run pytest
blender --background --factory-startup --python-exit-code 1 --python scripts/blender_smoke.py
```

CI runs `pytest` and `uv build` on pushes to `main` and on pull requests. The Blender smoke test needs a local Blender, so run it before you change the add-on.

`uv run blender-mcp` speaks MCP on stdin and stdout. Logs go to stderr.

## License

[MIT](LICENSE)
