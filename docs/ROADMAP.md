# Roadmap

This is the plan for blender-mcp after 0.3.0. It comes from a look at other Blender MCP servers, Blender's own extension and asset-library work, free asset sites, and common Blender best practices. Sources are listed at the end. Versions are ordered by value; any of them can change. An audit of awesome-blender, with a plan for an add-on catalog the model can search and install from, is in [AWESOME-BLENDER-AUDIT.md](AWESOME-BLENDER-AUDIT.md).

## Where 0.3.0 stands

What it already does well:

- Every command carries a token that only your user account can read.
- `execute_python` is off until the user turns on **Allow Python** in Blender. The official Blender Lab server and MCP for Blender both run model-written Python with no such switch.
- HTTP requests from web pages are dropped before their body is read.
- Poly Haven assets are checked against their checksums, and Blender imports only from the download folder.
- Each MCP edit is one undo step.
- The model can see its work: screenshots switch to Material Preview, Rendered, or the camera view, and wait for new shaders to compile.
- Structured tools organize objects and add, change, and apply seven common modifiers, with limits that keep one request from hanging Blender.
- Imported models take a size in meters and stand on the floor.
- Every tool says through MCP annotations whether it only reads, destroys data, or reaches the internet, and a test checks every tool's schema.

What is missing:

- No structured tools for lights, cameras, rendering, or animation. Those need `execute_python`.
- One asset source.
- Not published on extensions.blender.org or PyPI, and CI does not run Blender.

## Design rules

New tools follow these rules.

1. **One call does one complete thing.** No select-then-act chains: tools take object or collection names. (From seehiong's blender-mcp-bridge: "avoid selection-based workflows".)
2. **Every edit can be undone.** Each command that changes the scene pushes one undo step named `MCP: <tool>`.
3. **Return the new state.** Edits return what changed. A list that was cut short says so, with a count.
4. **Real-world size.** Imports take a `target_size` in meters and a `location`, and land on the floor.
5. **Long work is a job.** Renders and downloads return a job id and report progress. Asking again resumes the job instead of starting a second one. A timed-out command may have finished, so check the scene before retrying.
6. **Say what a tool does to the scene.** Every tool has MCP annotations: read-only, destructive, or reaching the internet.
7. **Look after editing.** Screenshots can switch shading and use the camera view, so the model can check its work.
8. **No surprise costs or leaked keys.** A tool that spends money says so and asks first. API keys come from the environment or the add-on's preferences, never from chat.
9. **Test the tool list.** A test walks every tool's schema: names, descriptions, documented parameters, bounds.

## 0.3: edit safely, see clearly (done in 0.3.0)

- An undo step after every edit.
- Screenshot options: `shading` (Solid, Material Preview, Rendered, Wireframe) and `camera_view`. Material Preview uses the scene's world, so imported HDRIs show.
- Organize: rename, duplicate (with a linked option, so copies share one mesh), set parent, create a collection, move objects to a collection, smooth or flat shading, apply transforms. Applying scale is the most common beginner fix.
- Modifiers: add, change, remove, and apply Bevel, Subdivision Surface, Mirror, Array, Solidify, Boolean, and Weld.
- Model imports take `target_size` and `location` and land on the floor.
- Annotations on every tool, and the schema test.

Found while testing in Blender 5.2, and fixed in 0.3.0:

- The first Material Preview screenshot after an import showed blank objects, because the new shaders had not compiled. Screenshots now redraw until Blender's shader compile job ends.
- Primitives had no UV map, so a Poly Haven texture showed as one flat color. They have one now, and a texture import warns about a mesh without one.
- For an object with a parent, `location` is relative to the parent. `get_object_info` now also gives `world_location`.

## 0.3.1: your own model files (done in 0.3.1)

- `import_file` imports a glTF, GLB, FBX, OBJ, STL, PLY, or USD file from this computer into its own collection. It takes `target_size` and `location`, and the model stands on the floor. The MCP server copies the file into `~/.cache/blender-mcp/imports/` first, with the buffers and textures a .gltf names and the .mtl files and textures an .obj names, so Blender still imports only from the cache.
- The import returns the model's size and polygon count, and warns about textures Blender could not find.

Found while testing a Meshy GLB in Blender 5.2, and fixed in 0.3.1:

- `set_transform` reported a new rotation but did not turn glTF imports. The glTF importer stores rotation as a quaternion, and the tools wrote Euler angles, which Blender ignores then. Rotation now works in every rotation mode, and `get_object_info` reports it as XYZ Euler.
- A `camera_view` screenshot left the viewport turned to the camera's angle. The view now goes back to where it was.
- Blender's USD importer rewrites the scene's world background from a dome light. `import_file` turns that off.

## 0.4: light, camera, render

- Lights: add and set type, power, color, and size.
- Camera: add, set lens, point at an object, make active, frame objects.
- World: HDRI strength and rotation.
- Render settings: engine, resolution, samples, denoising, view transform.
- `render_image` as a background job that returns the picture, so Blender's window does not freeze.
- MCP prompts for common setups: three-point lighting, product shot, turntable.

## 0.5: scene doctor

A read-only `check_scene` that reports common mistakes, each with the tool that fixes it:

- Scale not applied on meshes with modifiers, or before export.
- Default names such as `Cube.001`.
- Objects outside a named collection.
- N-gons and triangles on meshes with subdivision or displacement.
- Flipped normals, and non-manifold meshes (for 3D printing).
- Separate identical meshes that could be linked duplicates.
- Textured materials on meshes with no UV map.
- Missing texture files, and unused data.
- Very heavy meshes, and a scene with no camera.

A `fix_scene` tool applies only the safe fixes (apply scale, recalculate normals, merge by distance), each as its own undo step.

## 0.6: animation basics

- Insert and delete keyframes on transforms and custom properties. Set interpolation and easing, frame range, and frame rate.
- List and name actions, protect them from being dropped on save, and push them to NLA strips.
- Constraints: Track To, Follow Path, Copy Location. Shape key values.
- Rigify: add a human meta-rig and generate the rig.
- Render an animation as a background job.

## 0.7: more free assets

- **ambientCG**: CC0 materials and HDRIs, with a public API and no key.
- **Blender's remote asset libraries**: Blender 5.2 added online asset libraries. [extensions.blender.org](https://extensions.blender.org/asset-libraries/) lists eight as of December 2026, including Poly Haven Lite, ambientCG Lite, and Blender Studio's Charge open movie library. Blender's Python API has `remote_url` on asset libraries and an asset download operator. Going through Blender's own libraries could replace per-site downloaders, so this starts with a short spike.

Not planned, and why:

| Source | Why not |
| --- | --- |
| ShareTextures | Its license forbids automated downloads in third-party apps such as Blender add-ons. |
| BlendKit | No public download API. Use the BlendKit add-on. |
| Mixamo | No public API. |
| Sketchfab | Each user must log in with OAuth, and every model needs author credit shown. Possible later. |

## 0.8: optional AI generation

Plug-ins for paid 3D generation services such as Meshy, Tripo, or Hyper3D. Off unless configured. Keys come from the environment, the price is shown before anything is spent, and a repeated request resumes the same job.

## Any time: distribution and quality

- A unique PyPI name, because `blender-mcp` now installs MCP for Blender. Then `uvx <name>` installs, plus a `setup` command that writes client configs, and a `.mcpb` bundle for Claude Desktop.
- Publish the add-on on extensions.blender.org.
- A CI job that runs the smoke test in headless Blender on Linux.
- A clear message in the MCP panel when port 9876 is taken. MCP for Blender, blenderwright, and the Blender Lab server all use it by default.
- Restrict the token file on Windows with an access list, as file modes do on macOS and Linux.

## Free asset sources

| Source | Public API | Key needed | License of free assets | Credit needed |
| --- | --- | --- | --- | --- |
| Poly Haven (since 0.2.0) | Yes | No | CC0 | No, but apps using the API must say where content comes from |
| ambientCG | Yes | No | CC0 | No |
| Blender remote asset libraries | Through Blender | Some libraries | Per library (extensions.blender.org takes CC0 libraries) | Per library |
| BlendKit | No public download API | Account | Royalty Free or CC0 | No |
| Sketchfab | Yes | User login (OAuth) | Creative Commons, per model | Yes |
| ShareTextures | No | No | CC0-based, but no automated downloads | No |
| Mixamo | No | Not checked | Not checked | Not checked |

## Sources

Read directly:

- seehiong/blender-mcp-bridge: [README](https://github.com/seehiong/blender-mcp-bridge) and [design rules](https://github.com/seehiong/blender-mcp-bridge/blob/main/docs/design-rules.md)
- [Meshy: How to use Blender MCP with Meshy](https://www.meshy.ai/tutorials/blender-mcp-guide)
- [GitHub topic: blender-addon](https://github.com/topics/blender-addon)
- [iMeshh: 100 tips for Blender](https://imeshh.com/blog/100-tips-for-blender-to-become-pro-in-2024)
- [Yellowbrick: top Blender animation techniques](https://www.yellowbrick.co/blog/animation/top-blender-animation-techniques)
- [Poly Haven API](https://github.com/Poly-Haven/Public-API) and its [terms](https://github.com/Poly-Haven/Public-API/blob/master/ToS.md)
- [ambientCG license](https://docs.ambientcg.com/license/) and [API v3](https://docs.ambientcg.com/api/v3/)
- [BlendKit licenses](https://www.blendkit.com/docs/licenses/)
- [Sketchfab Download API](https://sketchfab.com/developers/download-api) and [guidelines](https://sketchfab.com/developers/download-api/guidelines)
- [ShareTextures license](https://www.sharetextures.com/p/license)
- [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) and [blenderwright](https://github.com/HoldMyBeer-gg/blenderwright)

- [extensions.blender.org asset libraries](https://extensions.blender.org/asset-libraries/), with remote asset libraries described in the [Blender manual](https://docs.blender.org/manual/en/latest/files/asset_libraries/remote_asset_libraries.html), the [5.3 release notes](https://developer.blender.org/docs/release_notes/5.3/assets/), and the [developer blog](https://code.blender.org/2026/07/remote-asset-libraries/)

Secondhand. These pages refused automated reading, so the points above that depend on them come from search results and other write-ups:

- [Blender Lab MCP server](https://www.blender.org/lab/mcp-server/). Summarized from [StraySpark's comparison](https://www.strayspark.studio/blog/official-blender-mcp-server-comparison-2026) and [mcpplaygroundonline](https://mcpplaygroundonline.com/blog/blender-mcp-server).
- [r/blender: best practices for people new at Blender](https://www.reddit.com/r/blender/comments/1dmbdcz/best_practices_for_people_new_at_blender/) and [Blender Stack Exchange: animation best practices](https://blender.stackexchange.com/questions/249438/animation-best-practices). Practices above come from [BlenderKit on applying scale](https://www.blenderkit.com/docs/tutorials/most-common-upload-problems/why-applying-scale-matters), [Blender Artists on scale](https://blenderartists.org/t/be-aware-of-scale-in-blender/1511044), and the [Blender manual on the NLA editor](https://docs.blender.org/manual/en/dev/editors/nla/introduction.html).
