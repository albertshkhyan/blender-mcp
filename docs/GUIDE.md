# Using blender-mcp

This guide is for people who have installed blender-mcp and want to get good results from it. Installation is in the [README](../README.md).

## Check the setup

1. Open Blender. In the 3D Viewport press `N` and open the **MCP** tab. It should say **Listening on 127.0.0.1:9876**.
2. Start a new chat in your MCP client and ask: *"Is Blender connected?"* The client calls `get_blender_status` and reports the Blender version and whether Python is allowed.
3. Ask: *"What is in the scene?"* You should see the objects you have in Blender.

If either step fails, see [Troubleshooting](#troubleshooting).

## Good habits

- **Delete the default cube first.** It sits at the origin, where imports land.
- **Ask to see the result.** After a big change, ask for a screenshot. The model gets an image of the viewport and can catch misplaced or missing objects. Screenshots use the viewport's current shading. Switch it to Material Preview to see textures, or to Rendered to see the scene's HDRI.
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
- *"Show me the viewport."*

Free assets from Poly Haven:

- *"Find a sunny outdoor HDRI on Poly Haven and use it as the world."*
- *"Search Poly Haven for a brick wall texture and put it on the plane called Wall."*
- *"Import a wooden chair from Poly Haven."*

An HDRI becomes a new world. The old world stays in the file, so you can switch back in the World properties. A texture becomes a material named after the asset. A model arrives in its own collection.

## When to turn on Allow Python

Turn it on for edits the structured tools cannot make yet, such as modifiers, lights, cameras, render settings, or animation. Click **Allow Python** in the MCP panel. It turns itself off when Blender restarts.

While it is on, the client can run any Python inside Blender with your user account's permissions. It can change the open file and anything else your account can reach. Turn it off again when you are done.

## Troubleshooting

| Message | What it means | What to do |
| --- | --- | --- |
| `Could not connect to Blender at 127.0.0.1:9876` | Nothing is listening on that port. | Open Blender and check the MCP panel. If it says **Server stopped**, press **Start Server**. Make sure the client and the panel use the same port. |
| `Blender is listening on port 9876, but there is no token` | Something on that port is not blender-mcp 0.2.0 or later. | Install the add-on zip from this version. If another Blender MCP add-on uses the port, change the port in the MCP panel and in your client config. |
| `Could not listen on 127.0.0.1:9876: Address already in use` | Another program holds the port. MCP for Blender, blenderwright, and the Blender Lab add-on all use 9876 by default. | Pick another port in the MCP panel and pass the same `--port` to the server. |
| `unauthorized: the token is missing or wrong` | Blender's server restarted with a new token. | Ask again. The client reads the new token on its next connection. For a remote Blender, copy the new token into `BLENDER_MCP_TOKEN`. |
| `Python is off` | **Allow Python** is not on. | Turn it on in the MCP panel, or ask for the edit another way. |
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
