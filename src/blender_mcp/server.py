"""MCP server that forwards tool calls to a running Blender add-on.

Stdout belongs to the MCP transport. Logs go to stderr.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import logging
import os
import sys
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from blender_mcp import __version__
from blender_mcp.client import BlenderClient
from blender_mcp.local_files import StagedModel, default_name, stage_model
from blender_mcp.polyhaven import SOURCE, AssetType, PolyHaven, Resolution
from blender_mcp.protocol import MAX_CODE_CHARS

logger = logging.getLogger(__name__)

Primitive = Literal["CUBE", "SPHERE", "CYLINDER", "CONE", "PLANE"]
# The schema tells the client the shape up front. The add-on checks again.
Vector3 = Annotated[list[float], Field(min_length=3, max_length=3)]
Channel = Annotated[float, Field(ge=0, le=1)]
Color = Annotated[list[Channel], Field(min_length=3, max_length=4)]
Shading = Literal["SOLID", "MATERIAL", "RENDERED", "WIREFRAME"]
ModifierType = Literal["BEVEL", "SUBSURF", "MIRROR", "ARRAY", "SOLIDIFY", "BOOLEAN", "WELD"]
TargetSize = Annotated[float, Field(gt=0, le=1000)]
NameList = Annotated[list[str], Field(min_length=1, max_length=200)]


def _hints(
    title: str,
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
) -> ToolAnnotations:
    """Tell the client what a tool does to the scene, so it can ask the user first."""

    return ToolAnnotations(
        title=title,
        read_only_hint=read_only,
        destructive_hint=destructive,
        idempotent_hint=read_only or idempotent,
        open_world_hint=open_world,
    )


READ_ONLY = {"read_only": True}

mcp = MCPServer(
    "blender",
    instructions=(
        "Control the Blender scene open on this computer. Distances are meters "
        "and rotations are Euler radians in XYZ order. Call get_scene_info "
        "before using object names. Prefer the structured tools, and use "
        "execute_python only when those tools cannot make the edit. "
        "execute_python is refused until the user ticks Allow Python in "
        "Blender's MCP panel; if it is refused, ask the user. Call "
        "get_viewport_screenshot to see the result of an edit; pass "
        "shading=MATERIAL to see textures and HDRI lighting. Each edit is one "
        "undo step in Blender, so the user can press Ctrl+Z to take it back. "
        "If a command times out it may still have finished: check the scene "
        "before trying again."
    ),
    version=__version__,
)

_client: BlenderClient | None = None
_polyhaven = PolyHaven()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="blender-mcp",
        description="MCP server for the Blender scene open on this computer.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("BLENDER_HOST", "127.0.0.1"),
        help="Blender add-on address. Defaults to BLENDER_HOST or 127.0.0.1.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Blender add-on port. Defaults to BLENDER_PORT or 9876.",
    )
    args = parser.parse_args(argv)
    # Only from the environment: a command-line flag would show in ps.
    args.token = os.environ.get("BLENDER_MCP_TOKEN", "").strip() or None
    args.host = str(args.host).strip()
    if not args.host:
        parser.error("host must not be empty")
    if args.port is None:
        raw_port = os.environ.get("BLENDER_PORT", "9876")
        try:
            args.port = int(raw_port)
        except ValueError:
            parser.error(f"BLENDER_PORT must be an integer, got {raw_port!r}")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    return args


def _blender() -> BlenderClient:
    if _client is None:
        raise RuntimeError("Blender client is not configured")
    return _client


def _call(command_type: str, **params: Any) -> Any:
    clean = {key: value for key, value in params.items() if value is not None}
    logger.info("Blender command %s", command_type)
    return _blender().send(command_type, clean)


@mcp.tool(annotations=_hints("Blender status", **READ_ONLY))
def get_blender_status() -> dict[str, Any]:
    """Check that Blender is reachable.

    Returns the Blender version and python_allowed, which says whether
    execute_python will run.
    """

    return _call("ping")


@mcp.tool(annotations=_hints("List scene", **READ_ONLY))
def get_scene_info() -> dict[str, Any]:
    """List the open Blender scene.

    Returns the scene name, frame, render engine, active object, and up to
    200 objects with name, type, and location. Call this before creating or
    editing objects so names are current.
    """

    return _call("get_scene_info")


@mcp.tool(annotations=_hints("Object details", **READ_ONLY))
def get_object_info(name: str) -> dict[str, Any]:
    """Return the transform, dimensions, materials, modifiers, and mesh size of one object.

    An object with a parent also gets world_location, because its location
    is relative to the parent.

    Args:
        name: Object name in the current scene.
    """

    return _call("get_object_info", name=name)


@mcp.tool(annotations=_hints("Add primitive"))
def create_object(
    primitive: Primitive,
    name: str | None = None,
    location: Vector3 | None = None,
    rotation: Vector3 | None = None,
    scale: Vector3 | None = None,
) -> dict[str, Any]:
    """Add a mesh primitive to the current scene.

    Location and scale are in meters. Rotation is Euler XYZ in radians.
    When name is omitted, Blender picks a free name such as Cube.001.
    An explicit name that already exists is rejected.

    Args:
        primitive: CUBE, SPHERE, CYLINDER, CONE, or PLANE.
        name: Exact object name to use.
        location: Three numbers, default [0, 0, 0].
        rotation: Three Euler radians, default [0, 0, 0].
        scale: Three numbers, default [1, 1, 1].
    """

    return _call(
        "create_object",
        primitive=primitive,
        name=name,
        location=location,
        rotation=rotation,
        scale=scale,
    )


@mcp.tool(annotations=_hints("Move, rotate, or scale", idempotent=True))
def set_transform(
    name: str,
    location: Vector3 | None = None,
    rotation: Vector3 | None = None,
    scale: Vector3 | None = None,
) -> dict[str, Any]:
    """Replace location, rotation, or scale on an existing object.

    Only the values you pass are changed. Rotation is Euler XYZ in radians.
    For an object with a parent, the values are relative to the parent, as
    in Blender's own panel; get_object_info also gives its world_location.

    Args:
        name: Object name in the current scene.
        location: Three numbers in meters.
        rotation: Three Euler radians.
        scale: Three numbers.
    """

    return _call(
        "set_transform",
        name=name,
        location=location,
        rotation=rotation,
        scale=scale,
    )


@mcp.tool(annotations=_hints("Delete object", destructive=True))
def delete_object(name: str) -> dict[str, Any]:
    """Delete one object from the scene.

    A mesh used only by that object is removed with it. Shared meshes and
    materials used by anything else are kept.

    Args:
        name: Object name in the current scene.
    """

    return _call("delete_object", name=name)


@mcp.tool(annotations=_hints("Set color"))
def set_material(name: str, color: Color) -> dict[str, Any]:
    """Give an object a Principled BSDF material of this color.

    Color components are red, green, blue, and optional alpha, each from 0 to 1.
    A mesh shared with other objects is copied first so only this object changes.

    Args:
        name: Object name in the current scene.
        color: Three or four numbers in the range 0 to 1.
    """

    return _call("set_material", name=name, color=color)


@mcp.tool(annotations=_hints("Run Python in Blender", destructive=True, open_world=True))
def execute_python(code: str) -> dict[str, Any]:
    """Run Python inside the open Blender process.

    The script can use bpy, math, and mathutils. Assign a JSON-friendly value
    to result to return it. stdout and stderr are captured. This runs with
    Blender's privileges and can change or delete scene data.

    Blender refuses this until the user ticks Allow Python in the MCP panel
    of the 3D Viewport sidebar. If it is refused, ask the user to tick it, or
    use the structured tools.

    Args:
        code: Python source to execute.
    """

    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"code exceeds {MAX_CODE_CHARS} characters")
    return _call("execute_python", code=code)


@mcp.tool(annotations=_hints("Viewport screenshot", **READ_ONLY))
def get_viewport_screenshot(
    max_size: Annotated[int, Field(ge=64, le=2048)] = 1024,
    shading: Shading | None = None,
    camera_view: bool = False,
) -> Image:
    """Capture the 3D Viewport as a JPEG image.

    Use it to check the result of an edit. shading and camera_view apply to
    this screenshot only; the viewport switches back afterwards. Needs
    Blender's window, so it fails when Blender runs in background mode.

    Args:
        max_size: Longest side of the image in pixels.
        shading: SOLID shows shapes. MATERIAL shows textures and the scene's
            HDRI lighting. RENDERED shows the render engine's lighting and is
            slower. WIREFRAME shows edges. Omit to keep the viewport's mode.
        camera_view: Look through the scene's active camera.
    """

    result = _call(
        "get_viewport_screenshot",
        max_size=max_size,
        shading=shading,
        camera_view=camera_view,
    )
    try:
        data = base64.b64decode(result["data"], validate=True)
    except (KeyError, TypeError, binascii.Error) as exc:
        raise RuntimeError("Blender sent an unreadable screenshot") from exc
    return Image(data=data, format="jpeg")


@mcp.tool(annotations=_hints("Search Poly Haven", read_only=True, open_world=True))
def search_polyhaven(
    asset_type: AssetType,
    query: str | None = None,
    category: str | None = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> dict[str, Any]:
    """Search free CC0 assets on Poly Haven (polyhaven.com).

    Without a query, returns the most downloaded assets. Pass an id from the
    results to import_polyhaven.

    Args:
        asset_type: hdris (environment lighting), textures (materials), or models.
        query: Words to search for, such as "wooden chair" or "sunset".
        category: Keep only assets in this category, such as furniture or outdoor.
        limit: Most results to return.
    """

    results = _polyhaven.search(asset_type, query=query, category=category, limit=limit)
    return {"source": SOURCE, "results": results}


@mcp.tool(annotations=_hints("Import from Poly Haven", open_world=True))
def import_polyhaven(
    asset_id: str,
    asset_type: AssetType,
    resolution: Resolution = "1k",
    object_name: str | None = None,
    target_size: TargetSize | None = None,
    location: Vector3 | None = None,
) -> dict[str, Any]:
    """Download a Poly Haven asset and add it to the scene.

    hdris become the scene's world lighting (the old world is kept, unused).
    models are appended into a new collection named after the asset.
    textures become a material, given to object_name when you pass it.
    The MCP server downloads the files, so Blender must run on the same computer.

    Args:
        asset_id: Id from search_polyhaven, such as WoodenChair_01.
        asset_type: hdris, textures, or models.
        resolution: Texture size. 1k is quickest; larger is sharper.
        object_name: For textures, the object to give the material to.
        target_size: For models, scale the model so its largest side is this
            many meters, and stand it on the floor.
        location: For models, where the bottom center of the model goes,
            in meters.
    """

    if asset_type != "models" and (target_size is not None or location is not None):
        raise ValueError("target_size and location are only for models")
    if asset_type != "textures" and object_name is not None:
        raise ValueError("object_name is only for textures")
    files = _polyhaven.download(asset_id, asset_type, resolution)
    if asset_type == "hdris":
        result = _call("set_world_hdri", path=files["path"], name=asset_id)
    elif asset_type == "models":
        result = _call(
            "import_blend_objects",
            path=files["path"],
            name=asset_id,
            target_size=target_size,
            location=location,
        )
    else:
        result = _call(
            "create_texture_material",
            name=asset_id,
            maps=files["maps"],
            object_name=object_name,
        )
    return {"source": SOURCE, "asset": asset_id, "resolution": resolution, **result}


@mcp.tool(annotations=_hints("Import model file"))
def import_file(
    path: str,
    name: str | None = None,
    target_size: TargetSize | None = None,
    location: Vector3 | None = None,
) -> dict[str, Any]:
    """Import a 3D model file from this computer: glTF, GLB, FBX, OBJ, STL, PLY, or USD.

    The objects go into a new collection and stand on the floor. A file with
    one top-level object names that object too. The MCP server first copies
    the file, and the textures and buffers it names next to it, into its
    cache, because Blender only imports from there. Blender must run on the
    same computer. Files are not always in meters, so pass target_size when
    the real size is known. The result gives the model's size in meters.

    Args:
        path: Absolute path of the file, such as /Users/me/Downloads/chair.glb.
            Ends in .glb, .gltf, .fbx, .obj, .stl, .ply, .usd, .usda, .usdc,
            or .usdz.
        name: Name for the new collection, and for the object when the file
            has one top-level object. Defaults to the file name.
        target_size: Scale the model so its largest side is this many meters.
        location: Where the bottom center of the model goes, in meters.
            Without it, the model stays where the file put it, moved up or
            down onto the floor.
    """

    staged = stage_model(path)
    result = _call(
        "import_model_file",
        path=str(staged.path),
        name=name if name is not None else default_name(path),
        target_size=target_size,
        location=location,
    )
    if staged.skipped:
        note = (
            f"Not copied, because they are not files inside the model's folder: "
            f"{', '.join(staged.skipped[:10])}"
        )
        result["warning"] = f"{result['warning']} {note}" if result.get("warning") else note
    return {"file": staged.path.name, **result}


@mcp.tool(annotations=_hints("Rename object", idempotent=True))
def rename_object(name: str, new_name: str) -> dict[str, Any]:
    """Give an object a new name.

    Args:
        name: Current object name in the current scene.
        new_name: New name. It must not belong to another object.
    """

    return _call("rename_object", name=name, new_name=new_name)


@mcp.tool(annotations=_hints("Duplicate object"))
def duplicate_object(
    name: str,
    new_name: str | None = None,
    linked: bool = False,
    location: Vector3 | None = None,
) -> dict[str, Any]:
    """Copy an object into the same collections.

    The copy keeps the original's transform, parent, materials, and modifiers.

    Args:
        name: Object to copy.
        new_name: Name for the copy. When omitted, Blender adds a number.
        linked: Share the original's mesh instead of copying it. Editing the
            mesh then changes every linked copy, and the file stays small.
            Good for many identical objects such as chairs.
        location: Where to put the copy, in meters, relative to the parent
            if the original has one. Default: on top of the original.
    """

    return _call(
        "duplicate_object",
        name=name,
        new_name=new_name,
        linked=linked,
        location=location,
    )


@mcp.tool(annotations=_hints("Set parent", idempotent=True))
def set_parent(name: str, parent: str | None = None) -> dict[str, Any]:
    """Parent an object to another object, or clear its parent.

    The object stays where it is in the world. Afterwards it moves, turns,
    and scales with its parent.

    Args:
        name: The object to parent.
        parent: The new parent. Omit to clear the parent.
    """

    return _call("set_parent", name=name, parent=parent)


@mcp.tool(annotations=_hints("Create collection"))
def create_collection(name: str, parent: str | None = None) -> dict[str, Any]:
    """Add an empty collection to the current scene.

    Args:
        name: Name of the new collection. It must not be in use.
        parent: Collection to put it in. Default: the scene's top level.
    """

    return _call("create_collection", name=name, parent=parent)


@mcp.tool(annotations=_hints("Move to collection", idempotent=True))
def move_to_collection(names: NameList, collection: str) -> dict[str, Any]:
    """Move objects into one collection, out of the scene's other collections.

    Args:
        names: Object names, up to 200.
        collection: Target collection in the current scene.
    """

    return _call("move_to_collection", names=names, collection=collection)


@mcp.tool(annotations=_hints("Smooth or flat shading", idempotent=True))
def set_shading(name: str, smooth: bool) -> dict[str, Any]:
    """Shade a mesh smooth or flat.

    Smooth hides the facets on curved surfaces. Objects that share the mesh
    change too.

    Args:
        name: Mesh object name.
        smooth: True for smooth, false for flat.
    """

    return _call("set_shading", name=name, smooth=smooth)


@mcp.tool(annotations=_hints("Apply transform", destructive=True))
def apply_transform(
    name: str,
    location: bool = False,
    rotation: bool = False,
    scale: bool = True,
) -> dict[str, Any]:
    """Bake an object's location, rotation, or scale into its mesh.

    The object looks the same afterwards, and the applied values reset to
    zero or one. Apply scale before adding bevels, modifiers, or physics, so
    they behave the same on every axis. Refused when the mesh is shared with
    other objects.

    Args:
        name: Object name.
        location: Apply location.
        rotation: Apply rotation.
        scale: Apply scale.
    """

    return _call(
        "apply_transform",
        name=name,
        location=location,
        rotation=rotation,
        scale=scale,
    )


@mcp.tool(annotations=_hints("Add modifier"))
def add_modifier(
    name: str,
    modifier_type: ModifierType,
    modifier_name: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add a modifier to the end of an object's modifier stack.

    Modifiers change the shape without editing the mesh, and can be changed
    or removed later. Settings by type (others need execute_python):

    - BEVEL: width (meters), segments (1-100), limit_method (NONE, ANGLE,
      WEIGHT, VGROUP), angle_limit (radians), affect (EDGES, VERTICES),
      harden_normals, profile (0-1).
    - SUBSURF: levels (0-6, viewport), render_levels (0-6),
      subdivision_type (CATMULL_CLARK, SIMPLE).
    - MIRROR: use_axis ([x, y, z] true/false), use_bisect_axis,
      mirror_object (object name), use_clip, use_mirror_merge, merge_threshold.
    - ARRAY: count (1-1000), fit_type (FIXED_COUNT, FIT_LENGTH, FIT_CURVE),
      use_relative_offset, relative_offset_displace ([x, y, z] in object
      sizes), use_constant_offset, constant_offset_displace ([x, y, z] meters),
      use_object_offset, offset_object (object name).
    - SOLIDIFY: thickness (meters), offset (-1 to 1), use_even_offset.
    - BOOLEAN: operation (DIFFERENCE, UNION, INTERSECT), object (name of the
      cutting mesh), solver (EXACT, FLOAT, MANIFOLD).
    - WELD: merge_threshold (meters), mode (ALL, CONNECTED).

    Args:
        name: Object name.
        modifier_type: BEVEL, SUBSURF, MIRROR, ARRAY, SOLIDIFY, BOOLEAN, or WELD.
        modifier_name: Name for the modifier. Default: the type, such as Bevel.
        settings: Values to set, from the list above, such as {"width": 0.02}.
    """

    return _call(
        "add_modifier",
        name=name,
        modifier_type=modifier_type,
        modifier_name=modifier_name,
        settings=settings,
    )


@mcp.tool(annotations=_hints("Change modifier", idempotent=True))
def set_modifier(name: str, modifier_name: str, settings: dict[str, Any]) -> dict[str, Any]:
    """Change settings on a modifier the object already has.

    get_object_info lists an object's modifiers and their settings. The
    settings each type accepts are listed in add_modifier.

    Args:
        name: Object name.
        modifier_name: Modifier name, such as Bevel.
        settings: Values to change, such as {"segments": 3}.
    """

    return _call("set_modifier", name=name, modifier_name=modifier_name, settings=settings)


@mcp.tool(annotations=_hints("Remove modifier", destructive=True))
def remove_modifier(name: str, modifier_name: str) -> dict[str, Any]:
    """Remove a modifier and its effect. The mesh itself is unchanged.

    Args:
        name: Object name.
        modifier_name: Modifier name, such as Bevel.
    """

    return _call("remove_modifier", name=name, modifier_name=modifier_name)


@mcp.tool(annotations=_hints("Apply modifier", destructive=True))
def apply_modifier(name: str, modifier_name: str) -> dict[str, Any]:
    """Make a modifier's effect permanent in the mesh, and remove the modifier.

    The settings can no longer be changed afterwards. Refused when the mesh is
    shared with other objects.

    Args:
        name: Object name.
        modifier_name: Modifier name, such as Bevel.
    """

    return _call("apply_modifier", name=name, modifier_name=modifier_name)


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(name)s: %(message)s",
        stream=sys.stderr,
    )


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    global _client
    _client = BlenderClient(args.host, args.port, token=args.token)
    _configure_logging()
    logger.info("Blender MCP server targeting %s:%s", args.host, args.port)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
