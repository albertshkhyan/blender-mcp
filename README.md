<p align="center">
  <img src="docs/assets/logo.svg" alt="Blender MCP logo" width="128" height="128">
</p>

<h1 align="center">Blender MCP</h1>

<p align="center">
  <strong>Let your AI assistant build in Blender.</strong><br>
  Every edit can be undone. The assistant can look at its work. Python stays off until you allow it.
</p>

<p align="center">
  <a href="https://github.com/albertshkhyan/blender-mcp/actions/workflows/ci.yml"><img src="https://github.com/albertshkhyan/blender-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/Blender-4.2%2B-e87d0d" alt="Blender 4.2 or later">
  <img src="https://img.shields.io/badge/Python-3.12-3776ab" alt="Python 3.12">
  <img src="https://img.shields.io/badge/MCP-22%20tools-4fb8ff" alt="22 MCP tools">
</p>

<p align="center">
  <img src="docs/assets/hero.jpg" alt="Blender's viewport in Rendered mode, looking through the camera at a reading corner: an armchair, a potted plant, a side table, a footstool, a rug, and three picture frames on a wooden floor" width="900">
</p>
<p align="center"><sub>Built through blender-mcp in Blender 5.2. The HDRI, the floor and wall textures, and the furniture come from <a href="https://polyhaven.com">Poly Haven</a> at real-world sizes. The footstool, rug, and frames are primitives with Bevel, Solidify, and Array modifiers.</sub></p>

Blender MCP connects an MCP client, such as Claude, Cursor, or any other client that speaks the [Model Context Protocol](https://modelcontextprotocol.io), to a Blender scene that is already open. You ask in plain words. The assistant inspects the scene, adds and arranges objects, adds modifiers, brings in free assets, and takes screenshots to check its work.

## Why this one

- **Safe by default.** Every command needs a token that Blender writes when it starts. The add-on listens only on this computer unless you turn on **Allow Remote**. `execute_python` is refused until you turn on **Allow Python**.
- **Undo works.** Each edit is one step in Blender's undo history, named `MCP: <command>`. Ctrl+Z takes back the assistant's last change.
- **The assistant can see.** It takes viewport screenshots in Solid, Material Preview, Rendered, or Wireframe, or through the scene camera.
- **Free assets at real sizes.** Search Poly Haven's CC0 HDRIs, textures, and models. Downloads are checked against their checksums. Ask for a size, and a model is scaled to it and stands on the floor.
- **Your own model files.** Import glTF, GLB, FBX, OBJ, STL, PLY, or USD files from your computer, such as a model from an AI generator, at the size you ask for.
- **Tools that do one thing each.** 23 tools cover the scene, objects, collections, modifiers, materials, and assets, so most work needs no Python.
- **Clients know what each tool does.** Every tool says whether it only reads, deletes data, or reaches the internet, so your client can decide when to ask you first.

## Try asking

- *"What is in the scene?"*
- *"Find a sunny outdoor HDRI on Poly Haven and use it as the world."*
- *"Import a wooden chair from Poly Haven, 1 meter tall, next to the table."*
- *"Import ~/Downloads/card.glb, 9 cm across."*
- *"Bevel the edges of Table by 2 cm with 3 segments."*
- *"Make 5 linked copies of Chair in a row, 1 meter apart, and put them in a collection called Furniture."*
- *"Show me the scene through the camera in Material Preview."*

More prompts and good habits are in the [user guide](docs/GUIDE.md).

## How it works

```
MCP client  --stdio-->  blender-mcp  --TCP JSON lines-->  Blender add-on
```

The add-on listens on `127.0.0.1:9876` and runs commands on Blender's main thread. The MCP server is a separate process. It does not run inside Blender, and it does not import `bpy`.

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
     --output-filepath blender_mcp-0.3.1.zip
   blender --command extension install-file -r user_default -e blender_mcp-0.3.1.zip
   ```

   You can also use **Edit → Preferences → Extensions → Install from Disk** and choose that zip.

3. Open a scene. In the 3D Viewport press `N` and open the **MCP** tab. The server starts with Blender and listens on `127.0.0.1:9876`. Each time it starts, it writes a new token to `~/.blender-mcp/token-9876`, and the MCP server reads it from there.

4. Connect an MCP client. Then ask it what is in the Blender scene.

Blender has to be open before a tool call. The MCP process itself can start earlier; it connects on the first call.

**Upgrading:** install the new add-on zip and restart your MCP client. Use the add-on and the server from the same version: 0.2.0 added the token, and 0.3.0 and 0.3.1 add commands an older add-on does not know.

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
| `get_object_info` | Transform, dimensions, materials, modifiers, vertex count |
| `get_viewport_screenshot` | JPEG of the 3D Viewport in any shading mode, or through the camera |
| `create_object` | Cube, sphere, cylinder, cone, or plane, with a UV map |
| `set_transform` | Replace location, rotation, or scale |
| `set_material` | Principled BSDF color, components from 0 to 1 |
| `delete_object` | Remove one object |
| `rename_object` | Give an object a new name |
| `duplicate_object` | Copy an object, or make a linked copy that shares its mesh |
| `set_parent` | Parent an object to another, or clear its parent, without moving it |
| `create_collection` | Add a collection |
| `move_to_collection` | Move objects into a collection |
| `set_shading` | Smooth or flat shading |
| `apply_transform` | Bake location, rotation, or scale into the mesh |
| `add_modifier` | Bevel, Subdivision Surface, Mirror, Array, Solidify, Boolean, or Weld |
| `set_modifier` | Change a modifier's settings |
| `remove_modifier` | Remove a modifier |
| `apply_modifier` | Make a modifier's effect permanent |
| `search_polyhaven` | Search free CC0 HDRIs, textures, and models on Poly Haven |
| `import_polyhaven` | Download one and add it: HDRI as world lighting, texture as a material, model at the size you ask for |
| `import_file` | Import a glTF, GLB, FBX, OBJ, STL, PLY, or USD file from this computer, at the size you ask for |
| `execute_python` | Run Python in Blender, if you allow it. Assign `result` to return a value |

Distances are meters. Rotation is Euler XYZ in radians, also for objects that store a quaternion, such as glTF imports. For an object with a parent, location, rotation, and scale are relative to the parent, as in Blender's own panel, and `get_object_info` also gives its `world_location`. The tools see the current scene only: objects that live only in another scene of the file are not listed and cannot be edited by name. `get_scene_info` lists at most 200 objects and says when the list is truncated.

Each command that changes the scene adds one step to Blender's undo history, named `MCP: <command>`. Ctrl+Z takes back the last MCP edit.

Every tool carries MCP annotations that say whether it only reads, deletes or overwrites data, or reaches the internet. Clients can use them to decide when to ask you first.

### Modifiers

`add_modifier` and `set_modifier` accept a fixed list of settings for each type, given in the tool's description. Anything else needs `execute_python`. Subdivision levels stop at 6, Array count at 1000, and Bevel segments at 100, so one request cannot hang Blender. `apply_modifier` and `apply_transform` refuse a mesh that other objects share, because applying would change those objects too.

### Screenshots

`get_viewport_screenshot` captures the largest 3D Viewport as it is on screen, including anything drawn over it. `shading` switches it to Solid, Material Preview, Rendered, or Wireframe for that one screenshot, and `camera_view` looks through the scene camera. Material Preview uses the scene's own world, so an imported HDRI shows. New materials need their shaders compiled first, so the add-on redraws until they are ready, for up to 20 seconds. Afterwards the viewport goes back to its own shading and view.

It needs Blender's window, so it does not work when Blender runs in background mode.

### Poly Haven

Asset search and downloads are powered by [Poly Haven](https://polyhaven.com). Its assets are CC0. The MCP server downloads them to `~/.cache/blender-mcp/polyhaven/`, checks each file's checksum, and reuses files it already has. Blender then imports them from there. The add-on only imports files under `~/.cache/blender-mcp/`.

Because the files are downloaded on the computer that runs the MCP server, importing only works when Blender runs on the same computer.

An HDRI becomes a new world (the old one is kept in the file). A texture becomes a Principled BSDF material with color, roughness, normal, and metallic maps where Poly Haven has them. A mesh needs a UV map to show a texture; the import warns when it has none. A model's collections are appended to the scene. With `target_size`, the model is scaled so its largest side is that many meters and stands on the floor. With `location`, its bottom center goes to that point.

### Model files

`import_file` takes the absolute path of a model on this computer. The MCP server copies it to `~/.cache/blender-mcp/imports/`, and Blender imports the copy. A .gltf brings the buffers and textures it names, and an .obj brings its .mtl files and their textures, when they sit in the model's folder or below it. For other formats only the file itself is copied, so embed their textures. Importing the same file again reuses its copy. Delete the folder to free space.

The objects go into a new collection named after the file, or after the `name` you give. When the file has one top-level object with geometry, that object takes the name too. The model stands on the floor. With `target_size`, it is scaled so its largest side is that many meters. With `location`, its bottom center goes to that point. The result gives the model's size in meters and its polygon count, and a `warning` names any texture Blender could not find. A USD file's dome light does not change the scene's world.

## Security

The default bind address is loopback, so only programs on this computer can connect. Every command must carry the token the add-on wrote when its server started. On macOS and Linux the token file can be read only by your user account (mode 600), so other users on the computer cannot send commands. A connection with a missing or wrong token gets an error and is closed.

**Allow Python** in the MCP panel is off each time Blender starts. Until you turn it on, `execute_python` is refused and the other tools can only make the edits they describe. When it is on, the client can run any Python with Blender's privileges, which can change or delete the open file's data and anything else your account can reach.

A web page can send an HTTP request to `127.0.0.1`. The add-on closes any connection whose line is not a JSON object, so the request line of an HTTP request ends it before its body is read.

**Allow Remote** lets the add-on listen on another address. A client on another computer needs the token: press **Copy Token** in the MCP panel and set it as `BLENDER_MCP_TOKEN` in that client's MCP config. The token and commands travel unencrypted, so anyone who can watch that network can read the token. Use it only on a network you trust, and do not expose the port to the internet.

`import_file` reads a model file the client names, if your account can read it. It takes only the model types listed above, and it copies the files a model names only from inside the model's folder. Blender's importers can still load a texture that a model names by its absolute path, as they do when you open the file in Blender yourself.

A command that times out is not rolled back if Blender had already started it. Check the scene, and press Ctrl+Z in Blender if you do not want the edit.

## What's next

- **0.4:** lights, camera, and render settings, with renders that run as background jobs.
- **0.5:** a scene doctor that finds common mistakes, such as unapplied scale or a textured mesh with no UV map, and fixes the safe ones.
- **0.6:** keyframes, actions, and constraints.
- **0.7:** more free assets, from ambientCG and Blender's online asset libraries.

The full plan is in the [roadmap](docs/ROADMAP.md). Ideas and bug reports are welcome in [issues](https://github.com/albertshkhyan/blender-mcp/issues).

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

[MIT](LICENSE). If blender-mcp is useful to you, a star on GitHub helps other people find it.
