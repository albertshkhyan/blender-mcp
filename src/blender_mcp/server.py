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
from pydantic import Field

from blender_mcp import __version__
from blender_mcp.client import BlenderClient
from blender_mcp.polyhaven import SOURCE, AssetType, PolyHaven, Resolution
from blender_mcp.protocol import MAX_CODE_CHARS

logger = logging.getLogger(__name__)

Primitive = Literal["CUBE", "SPHERE", "CYLINDER", "CONE", "PLANE"]
# The schema tells the client the shape up front. The add-on checks again.
Vector3 = Annotated[list[float], Field(min_length=3, max_length=3)]
Channel = Annotated[float, Field(ge=0, le=1)]
Color = Annotated[list[Channel], Field(min_length=3, max_length=4)]

mcp = MCPServer(
    "blender",
    instructions=(
        "Control the Blender scene open on this computer. Distances are meters "
        "and rotations are Euler radians in XYZ order. Call get_scene_info "
        "before using object names. Prefer the structured tools, and use "
        "execute_python only when those tools cannot make the edit. "
        "execute_python is refused until the user ticks Allow Python in "
        "Blender's MCP panel; if it is refused, ask the user. Call "
        "get_viewport_screenshot to see the result of an edit."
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


@mcp.tool()
def get_blender_status() -> dict[str, Any]:
    """Check that Blender is reachable.

    Returns the Blender version and python_allowed, which says whether
    execute_python will run.
    """

    return _call("ping")


@mcp.tool()
def get_scene_info() -> dict[str, Any]:
    """List the open Blender scene.

    Returns the scene name, frame, render engine, active object, and up to
    200 objects with name, type, and location. Call this before creating or
    editing objects so names are current.
    """

    return _call("get_scene_info")


@mcp.tool()
def get_object_info(name: str) -> dict[str, Any]:
    """Return the transform, dimensions, materials, and mesh size of one object.

    Args:
        name: Object name in the current scene.
    """

    return _call("get_object_info", name=name)


@mcp.tool()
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


@mcp.tool()
def set_transform(
    name: str,
    location: Vector3 | None = None,
    rotation: Vector3 | None = None,
    scale: Vector3 | None = None,
) -> dict[str, Any]:
    """Replace location, rotation, or scale on an existing object.

    Only the values you pass are changed. Rotation is Euler XYZ in radians.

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


@mcp.tool()
def delete_object(name: str) -> dict[str, Any]:
    """Delete one object from the scene.

    A mesh used only by that object is removed with it. Shared meshes and
    materials used by anything else are kept.

    Args:
        name: Object name in the current scene.
    """

    return _call("delete_object", name=name)


@mcp.tool()
def set_material(name: str, color: Color) -> dict[str, Any]:
    """Give an object a Principled BSDF material of this color.

    Color components are red, green, blue, and optional alpha, each from 0 to 1.
    A mesh shared with other objects is copied first so only this object changes.

    Args:
        name: Object name in the current scene.
        color: Three or four numbers in the range 0 to 1.
    """

    return _call("set_material", name=name, color=color)


@mcp.tool()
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


@mcp.tool()
def get_viewport_screenshot(
    max_size: Annotated[int, Field(ge=64, le=2048)] = 1024,
) -> Image:
    """Capture the 3D Viewport as a JPEG image.

    Use it to check the result of an edit. Needs Blender's window, so it
    fails when Blender runs in background mode.

    Args:
        max_size: Longest side of the image in pixels.
    """

    result = _call("get_viewport_screenshot", max_size=max_size)
    try:
        data = base64.b64decode(result["data"], validate=True)
    except (KeyError, TypeError, binascii.Error) as exc:
        raise RuntimeError("Blender sent an unreadable screenshot") from exc
    return Image(data=data, format="jpeg")


@mcp.tool()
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


@mcp.tool()
def import_polyhaven(
    asset_id: str,
    asset_type: AssetType,
    resolution: Resolution = "1k",
    object_name: str | None = None,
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
    """

    files = _polyhaven.download(asset_id, asset_type, resolution)
    if asset_type == "hdris":
        result = _call("set_world_hdri", path=files["path"], name=asset_id)
    elif asset_type == "models":
        result = _call("import_blend_objects", path=files["path"], name=asset_id)
    else:
        result = _call(
            "create_texture_material",
            name=asset_id,
            maps=files["maps"],
            object_name=object_name,
        )
    return {"source": SOURCE, "asset": asset_id, "resolution": resolution, **result}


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
