"""MCP server that forwards tool calls to a running Blender add-on.

Stdout belongs to the MCP transport. Logs go to stderr.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from blender_mcp import __version__
from blender_mcp.client import BlenderClient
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
        "execute_python only when those tools cannot make the edit."
    ),
    version=__version__,
)

_client: BlenderClient | None = None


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
    """Check that Blender is reachable and return its version."""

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

    Args:
        code: Python source to execute.
    """

    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"code exceeds {MAX_CODE_CHARS} characters")
    return _call("execute_python", code=code)


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(name)s: %(message)s",
        stream=sys.stderr,
    )


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    global _client
    _client = BlenderClient(args.host, args.port)
    _configure_logging()
    logger.info("Blender MCP server targeting %s:%s", args.host, args.port)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
