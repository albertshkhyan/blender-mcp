"""Newline-delimited JSON messages shared by the MCP server and the add-on.

A message is one JSON object encoded as UTF-8, followed by a single newline.
JSON escaping keeps any newline inside a string inside that one line.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Keep these equal to addon/blender_mcp/bridge.py.
MAX_MESSAGE_BYTES = 8_000_000
MAX_CODE_CHARS = 100_000


def token_path(port: int) -> Path:
    """File where the add-on writes the token for a server on this port."""
    return Path.home() / ".blender-mcp" / f"token-{port}"


def cache_root() -> Path:
    """Folder for downloaded assets. The add-on only imports files under it."""
    return Path.home() / ".cache" / "blender-mcp"


class ProtocolError(ValueError):
    """A message could not be encoded or decoded."""


def encode_message(payload: dict[str, Any]) -> bytes:
    if not isinstance(payload, dict):
        raise ProtocolError("payload must be a JSON object")
    try:
        text = json.dumps(
            payload,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ProtocolError("payload is not JSON serializable") from exc
    data = text.encode("utf-8") + b"\n"
    if len(data) > MAX_MESSAGE_BYTES:
        raise ProtocolError("payload exceeds the message size limit")
    return data


def decode_message(line: bytes) -> dict[str, Any]:
    if len(line) > MAX_MESSAGE_BYTES:
        raise ProtocolError("message exceeds the size limit")
    if line.endswith(b"\n"):
        line = line[:-1]
    if b"\n" in line:
        raise ProtocolError("message contains an extra line")
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError("message is not valid UTF-8") from exc
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError("message is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ProtocolError("message must be a JSON object")
    return value
