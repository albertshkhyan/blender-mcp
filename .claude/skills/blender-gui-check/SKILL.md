---
name: blender-gui-check
description: Test blender-mcp in a real Blender window, isolated from the user's own Blender setup, by driving it through the real MCP server code. Use for anything the headless smoke test cannot see - viewport screenshots, shading, camera view, undo steps, shader compilation - or to confirm a feature end to end before a release.
---

# Check blender-mcp in a real Blender window

This opens a Blender window on the user's screen. Say so before starting, and close it when done.

## Rules

- Everything lives in one scratch folder `S`: Blender's user resources, the home folder (token files and the Poly Haven cache), and the test scene. Never run against the user's real Blender setup or home folder.
- Use port 9879, so a Blender the user has open on 9876 is not affected.
- Build with `--factory-startup`. Install and launch with `HOME` and `BLENDER_USER_RESOURCES` set to the scratch folder.

## 1. Set up (once per scratch folder)

Use the session's scratchpad for `S`.

```bash
S=<scratchpad>/gui; mkdir -p "$S/home" "$S/bluser"
blender --factory-startup --command extension build --source-dir addon/blender_mcp --output-filepath "$S/blender_mcp.zip"
HOME=$S/home BLENDER_USER_RESOURCES=$S/bluser blender --command extension install-file -r user_default -e "$S/blender_mcp.zip"
blender --background --factory-startup --python-expr "import bpy; bpy.ops.wm.save_as_mainfile(filepath='$S/start.blend')"
```

Opening `start.blend` skips the splash screen, which would otherwise cover the viewport in screenshots. The scene holds the default Cube, Camera, and Light.

After changing the add-on, rebuild and run the install command again, then restart Blender.

## 2. Launch

Run this in the background, because it blocks until Blender quits:

```bash
cd "$S" && rm -f home/.blender-mcp/token-9879 && HOME=$S/home BLENDER_USER_RESOURCES=$S/bluser blender "$S/start.blend" --python-expr "
import bpy
addon = bpy.context.preferences.addons.get('bl_ext.user_default.blender_mcp')
addon.preferences.port = 9879
import bl_ext.user_default.blender_mcp.bridge as bridge
bridge.set_python_allowed(True)   # only when the check needs execute_python
" > "$S/blender.log" 2>&1
```

## 3. Drive it through the server code

Write the check script in `S`, and run it with the same `HOME` so the client finds the token:

```python
import base64, sys, time
from pathlib import Path
import blender_mcp.server as server
from blender_mcp.client import BlenderClient, BlenderConnectionError

OUT = Path(sys.argv[1])
client = BlenderClient("127.0.0.1", 9879)
server._client = client

deadline = time.monotonic() + 90          # wait for Blender to start
while True:
    try:
        print(server.get_blender_status()); break
    except BlenderConnectionError:
        if time.monotonic() > deadline: raise SystemExit("Blender never came up")
        time.sleep(1)

server.delete_object("Cube")              # it sits where imports land
# ... the calls under test ...
raw = client.send("get_viewport_screenshot", {"max_size": 1000, "shading": "MATERIAL", "camera_view": False})
(OUT / "shot.jpg").write_bytes(base64.b64decode(raw["data"]))
print("shaders_ready:", raw["shaders_ready"])
client.close()
```

```bash
HOME=$S/home uv run --frozen python "$S/check.py" "$S" 2>&1 | grep -v "Blender command"
```

Then open every screenshot with the Read tool and look at it. A command's return value is not enough evidence for a visual feature.

- To test undo, run `bpy.ops.ed.undo()` through `execute_python` under `bpy.context.temp_override(window=bpy.context.window_manager.windows[0])`. Then confirm only the last edit went away.
- Poly Haven downloads are cached in `$S/home/.cache/blender-mcp`, so later runs are fast.

## 4. Close Blender

```bash
for pid in $(pgrep -f "$S/start.blend"); do kill "$pid"; done
```

The background launch then reports exit code 143, which is expected.
