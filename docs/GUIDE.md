# Using blender-mcp

This guide is for people who have installed blender-mcp and want to get good results from it. Installation is in the [README](../README.md).

## Check the setup

1. Open Blender. In the 3D Viewport press `N` and open the **MCP** tab. It should say **Listening on 127.0.0.1:9876**.
2. Start a new chat in your MCP client and ask: *"Is Blender connected?"* The client calls `get_blender_status` and reports the Blender version and whether Python is allowed.
3. Ask: *"What is in the scene?"* You should see the objects you have in Blender.

If either step fails, see [Troubleshooting](#troubleshooting).

## Good habits

- **Delete the default cube first.** It sits at the origin, where imports land.
- **Ask to see the result.** After a big change, ask for a screenshot. The model gets an image of the viewport and can catch misplaced or missing objects. Ask for Material Preview to see textures and the HDRI, or for the camera view to see the final framing. The viewport switches back afterwards.
- **Undo with Ctrl+Z.** Each MCP edit is one step in Blender's undo history, so Ctrl+Z takes back the last one. **Edit → Undo History** lists them as `MCP: create_object` and so on.
- **Give imports a size.** Ask for *"a chair 1 meter tall"*. Models come in at their file's size otherwise, and files are not always in meters. This goes for your own files and for models from AI generators too.
- **Apply scale before bevels and modifiers.** A scaled cube bevels unevenly. Ask to apply its scale first.
- **Name things as you go.** Ask for names when you create objects (*"add a cube called Table"*). Later requests can then refer to them by name.
- **Start Poly Haven at 1k.** It downloads fastest. Ask for 2k or 4k once you like the asset.
- **Keep Allow Python off** unless a task needs it. The structured tools cover most edits, and they cannot do more than they say.
- **Save often, or work on a copy.** A command that times out may still have finished in Blender. Look at the scene before asking again.
- **Give long jobs time.** Some clients stop a tool call after a minute. If downloads get cut off, raise your client's tool timeout. Meshy's guide, for example, sets `tool_timeout_sec = 600` for the Blender server in Codex's config.

## Things to ask

Scene and objects:

- *"List the objects in the scene with their positions."*
- *"Add a sphere called Ball at 0, 0, 1 with a radius of 0.5."* (Scale is a factor of the default 1-meter radius, so the model uses a scale of 0.5.)
- *"Move Ball 2 meters along X and color it red."*
- *"Delete every cone."*
- *"Show me the viewport in Material Preview."*
- *"Show me the scene through the camera."*

Organizing:

- *"Rename Cube.001 to Table."*
- *"Make 5 linked copies of Chair in a row, 1 meter apart."* Linked copies share one mesh, so the file stays small and an edit to the mesh changes them all.
- *"Put the table and the chairs in a collection called Furniture."*
- *"Parent the legs to Table."* The legs then move with the table.
- *"Shade Ball smooth."*
- *"Apply the scale on Table."*

Modifiers:

- *"Bevel the edges of Table by 2 cm with 3 segments."*
- *"Add a subdivision surface at level 2 to Ball."*
- *"Mirror Wing across X."*
- *"Make 10 copies of Plank in a row with an array."*
- *"Cut Window out of Wall with a boolean."*
- *"Apply the bevel on Table."* After that the bevel is part of the mesh and its settings are gone.

Free assets from Poly Haven:

- *"Find a sunny outdoor HDRI on Poly Haven and use it as the world."*
- *"Search Poly Haven for a brick wall texture and put it on the plane called Wall."*
- *"Import a wooden chair from Poly Haven, 1 meter tall, next to the table."*

An HDRI becomes a new world. The old world stays in the file, so you can switch back in the World properties. A texture becomes a material named after the asset. A model arrives in its own collection. Given a size, it is scaled to that size and stands on the floor.

Your own model files:

- *"Import /Users/me/Downloads/chair.glb, 1 meter tall."*
- *"Import ~/Downloads/card.glb as Card, 9 cm across, at 0, 0, 1."*

`import_file` reads glTF, GLB, FBX, OBJ, STL, PLY, and USD files. Give the file's full path. The model arrives in its own collection, named after the file, and stands on the floor. A .glb holds its textures, so it is the safest choice. A .gltf or .obj brings textures that sit in its folder. For other formats, embed the textures in the file.

## When to turn on Allow Python

Turn it on for edits the structured tools cannot make yet, such as lights, cameras, render settings, animation, or modifiers other than the seven built in. Click **Allow Python** in the MCP panel. It turns itself off when Blender restarts.

While it is on, the client can run any Python inside Blender with your user account's permissions. It can change the open file and anything else your account can reach. Turn it off again when you are done.

## Troubleshooting

| Message | What it means | What to do |
| --- | --- | --- |
| `Could not connect to Blender at 127.0.0.1:9876` | Nothing is listening on that port. | Open Blender and check the MCP panel. If it says **Server stopped**, press **Start Server**. Make sure the client and the panel use the same port. |
| `Blender is listening on port 9876, but there is no token` | Something on that port is not blender-mcp 0.2.0 or later. | Install the add-on zip from this version. If another Blender MCP add-on uses the port, change the port in the MCP panel and in your client config. |
| `Could not listen on 127.0.0.1:9876: Address already in use` | Another program holds the port. MCP for Blender, blenderwright, and the Blender Lab add-on all use 9876 by default. | Pick another port in the MCP panel and pass the same `--port` to the server. |
| `unauthorized: the token is missing or wrong` | Blender's server restarted with a new token. | Ask again. The client reads the new token on its next connection. For a remote Blender, copy the new token into `BLENDER_MCP_TOKEN`. |
| `Python is off` | **Allow Python** is not on. | Turn it on in the MCP panel, or ask for the edit another way. |
| `unknown command: rename_object` (or another new tool) | The add-on is older than the MCP server. | Install the add-on zip from the same version as the server. |
| `shares its mesh with 1 other object(s)` | The object is a linked copy. Applying would change the other copies too. | Ask for a copy without `linked` and apply on that, or in Blender use **Object → Relations → Make Single User → Object & Data** first. |
| A texture shows as one flat color | The mesh has no UV map. `import_polyhaven` says so in a `warning`. | In Blender, select the object, press Tab, then **UV → Smart UV Project**. Primitives from `create_object` already have a UV map. |
| `path must be absolute` | `import_file` got a bare file name, so the server cannot tell where it is. | Give the full path, such as `/Users/me/Downloads/chair.glb` or `~/Downloads/chair.glb`. |
| `cannot import notes.txt. Supported files: ...` | The file is not a model type `import_file` reads. | Export it as glTF (.glb) from the app that made it. |
| `Blender could not find 1 texture(s)` | A texture the model names is not in the model's folder. | Keep the textures in the model's folder, or export a .glb, which holds them. |
| A screenshot still says *Compiling shaders* | Shaders took longer than the 20 seconds the add-on waits. | Ask for the screenshot again. |
| An object moved somewhere unexpected after `set_transform` | It has a parent, so its location is relative to the parent. | Ask the model to check `world_location` in `get_object_info`, or clear the parent first. |
| `a screenshot needs Blender's window` | Blender is running in background mode. | Open Blender with its window. |
| `file not found ... must run on the same computer` | The MCP server downloaded the asset, but Blender runs on another computer. | Run the MCP server on the computer that runs Blender. |
| The panel says **Server stopped** after Blender opens | **Start With Blender** is off. | Turn it on in the MCP panel, or press **Start Server**. |

## Security in short

- The add-on listens only on this computer unless you turn on **Allow Remote**.
- Every command needs the token from `~/.blender-mcp/token-<port>`. On macOS and Linux only your user account can read it.
- Python is off until you turn it on, and it turns off again when Blender restarts.
- Web pages cannot send commands: the add-on closes any connection that starts with an HTTP request.
- With **Allow Remote** on, the token and commands cross the network unencrypted. Use it only on a network you trust.

## Free assets and their licenses

| Source | License | Use with blender-mcp |
| --- | --- | --- |
| [Poly Haven](https://polyhaven.com) | CC0 | Built in: `search_polyhaven` and `import_polyhaven` |
| [ambientCG](https://ambientcg.com) | CC0 | Download by hand for now; planned for a later version |
| [BlendKit](https://www.blendkit.com) | Royalty Free or CC0 | Use the BlendKit add-on |
| [Sketchfab](https://sketchfab.com) | Creative Commons, varies per model; credit the author | Download by hand, check each model's license |

See the [roadmap](ROADMAP.md) for what comes next.
