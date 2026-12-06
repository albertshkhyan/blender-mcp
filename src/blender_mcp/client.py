"""TCP client for the Blender add-on."""

from __future__ import annotations

import logging
import socket
import threading
from typing import Any

from blender_mcp.protocol import MAX_MESSAGE_BYTES, ProtocolError, decode_message, encode_message

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 5
RESPONSE_TIMEOUT_SECONDS = 130


class BlenderConnectionError(ConnectionError):
    """The MCP server could not talk to the Blender add-on."""


class BlenderCommandError(RuntimeError):
    """Blender ran the command and reported a failure."""

    def __init__(self, command_type: str, message: str) -> None:
        super().__init__(f"{command_type} failed: {message}")
        self.command_type = command_type
        self.blender_message = message


class BlenderClient:
    """One connection to a Blender add-on, reused across tool calls.

    Commands are serialized. A dropped connection is opened again on the
    next call, before the new command is written, so a retry never sends
    the same command twice.
    """

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._buffer = bytearray()

    def close(self) -> None:
        with self._lock:
            self._reset()

    def send(self, command_type: str, params: dict[str, Any] | None = None) -> Any:
        payload = encode_message({"type": command_type, "params": params or {}})
        with self._lock:
            self._ensure_connected()
            try:
                assert self._sock is not None
                self._sock.sendall(payload)
                raw = self._readline()
            except TimeoutError as exc:
                self._reset()
                raise BlenderConnectionError(
                    f"Blender did not respond to {command_type} within "
                    f"{RESPONSE_TIMEOUT_SECONDS} seconds."
                ) from exc
            except OSError as exc:
                self._reset()
                raise BlenderConnectionError(
                    f"Lost the connection to Blender while running {command_type}."
                ) from exc
            try:
                response = decode_message(raw)
            except ProtocolError as exc:
                self._reset()
                raise BlenderConnectionError(
                    f"Blender sent an unreadable response to {command_type}: {exc}"
                ) from exc

        if response.get("status") != "success":
            message = response.get("message", "unknown error")
            raise BlenderCommandError(command_type, str(message))
        return response.get("result")

    def _ensure_connected(self) -> None:
        if self._sock is not None and self._remote_closed():
            logger.info("Blender connection closed; connecting again")
            self._reset()
        if self._sock is None:
            self._connect()

    def _connect(self) -> None:
        sock = _open_socket(self.host)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(CONNECT_TIMEOUT_SECONDS)
        try:
            sock.connect((self.host, self.port))
        except OSError as exc:
            sock.close()
            raise BlenderConnectionError(
                f"Could not connect to Blender at {self.host}:{self.port}. "
                "Open Blender, enable the Blender MCP add-on, and start the "
                "server in the 3D Viewport sidebar (press N, then MCP)."
            ) from exc
        sock.settimeout(RESPONSE_TIMEOUT_SECONDS)
        self._sock = sock
        self._buffer.clear()
        logger.info("Connected to Blender at %s:%s", self.host, self.port)

    def _readline(self) -> bytes:
        if self._sock is None:
            raise ConnectionError("not connected to Blender")
        while b"\n" not in self._buffer:
            self._sock.settimeout(RESPONSE_TIMEOUT_SECONDS)
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("Blender closed the connection")
            self._buffer.extend(chunk)
            if len(self._buffer) > MAX_MESSAGE_BYTES:
                raise ConnectionError("response from Blender exceeded the size limit")
        index = self._buffer.find(b"\n")
        line = bytes(self._buffer[: index + 1])
        del self._buffer[: index + 1]
        return line

    def _remote_closed(self) -> bool:
        sock = self._sock
        if sock is None:
            return True
        timeout = sock.gettimeout()
        sock.setblocking(False)
        try:
            sock.recv(1, socket.MSG_PEEK)
        except BlockingIOError:
            return False
        except OSError:
            return True
        finally:
            sock.settimeout(timeout)
        # A successful peek means the peer closed or left unread bytes.
        # Either way this socket is no longer safe to reuse.
        return True

    def _reset(self) -> None:
        sock = self._sock
        self._sock = None
        self._buffer.clear()
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _open_socket(host: str) -> socket.socket:
    if ":" in host:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        return sock
    return socket.socket(socket.AF_INET, socket.SOCK_STREAM)
