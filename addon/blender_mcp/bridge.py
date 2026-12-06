"""Socket server and scene commands that run inside Blender.

The wire format matches ``src/blender_mcp/protocol.py``: one UTF-8 JSON
object per line. bpy is not thread-safe, so every command is scheduled onto
Blender's main thread with a timer.
"""

from __future__ import annotations

import base64
import hmac
import io
import ipaddress
import json
import math
import os
import secrets
import shutil
import socket
import tempfile
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Callable

import bmesh
import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9876
COMMAND_TIMEOUT_SECONDS = 120
# Keep these limits, token_path, and CACHE_ROOT equal to src/blender_mcp/protocol.py.
MAX_MESSAGE_BYTES = 8_000_000
MAX_CODE_CHARS = 100_000
CACHE_ROOT = Path.home() / ".cache" / "blender-mcp"
MAX_OUTPUT_CHARS = 50_000
MAX_ERROR_CHARS = 20_000
OBJECT_LIST_LIMIT = 200
JSON_DEPTH_LIMIT = 8

PRIMITIVES = ("CUBE", "SPHERE", "CYLINDER", "CONE", "PLANE")

_server: BlenderMCPServer | None = None
_server_lock = threading.Lock()
# Off at every Blender start. Only the user can turn it on, in the MCP panel.
_python_allowed = False


def token_path(port: int) -> Path:
    return Path.home() / ".blender-mcp" / f"token-{port}"


def python_allowed() -> bool:
    return _python_allowed


def set_python_allowed(allowed: bool) -> None:
    global _python_allowed
    _python_allowed = bool(allowed)


def server_token() -> str:
    if _server is None or not _server.running:
        return ""
    return _server.token


def token_matches(supplied: Any, expected: str) -> bool:
    if not expected or not isinstance(supplied, str):
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _write_token(path: Path, token: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    handle = os.open(path, flags, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(token)
    # O_CREAT keeps the mode of a file that already existed.
    os.chmod(path, 0o600)


def _remove_token(path: Path, token: str) -> None:
    # Another Blender may have taken the port since; leave its token alone.
    try:
        if path.read_text(encoding="utf-8").strip() == token:
            path.unlink()
    except OSError:
        pass


def is_loopback(host: str) -> bool:
    cleaned = host.strip().lower()
    if cleaned in {"localhost", "::1"}:
        return True
    try:
        address = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return address.is_loopback


def ensure_bind_allowed(host: str, allow_remote: bool) -> str:
    cleaned = host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if not cleaned:
        raise ValueError("host must not be empty")
    if not is_loopback(cleaned) and not allow_remote:
        raise ValueError(
            f"Refusing to listen on {cleaned}. Enable Allow Remote only on a "
            "trusted network. Anyone who can open that address can run Python "
            "inside Blender."
        )
    return cleaned


def server_is_running() -> bool:
    return _server is not None and _server.running


def server_address() -> str:
    if _server is None:
        return ""
    return _server.address


def start_server(host: str, port: int, *, allow_remote: bool) -> str:
    global _server
    with _server_lock:
        if _server is not None and _server.running:
            return _server.address
        server = BlenderMCPServer(host, port, allow_remote=allow_remote)
        server.start()
        _server = server
        print(f"Blender MCP: listening on {server.address}")
        return server.address


def stop_server() -> None:
    global _server
    with _server_lock:
        server = _server
        _server = None
    if server is not None:
        server.stop()
        print("Blender MCP: stopped")


def extract_lines(pending: bytearray) -> list[bytes]:
    lines: list[bytes] = []
    while True:
        index = pending.find(b"\n")
        if index < 0:
            return lines
        lines.append(bytes(pending[:index]))
        del pending[: index + 1]


def parse_command(raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("command must be UTF-8 JSON") from exc
    try:
        command = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("command must be one JSON object") from exc
    if not isinstance(command, dict):
        raise ValueError("command must be a JSON object")
    return command


def _push_undo(message: str) -> bool:
    """Make the edit its own Ctrl+Z step. Blender only pushes steps for operators."""

    if bpy.app.background:
        return False
    window_manager = bpy.context.window_manager
    windows = list(window_manager.windows) if window_manager is not None else []
    if not windows:
        return False
    try:
        with bpy.context.temp_override(window=windows[0]):
            bpy.ops.ed.undo_push(message=message)
    except Exception as exc:
        print(f"Blender MCP: could not add an undo step: {exc}")
        return False
    return True


def dispatch(command: dict[str, Any]) -> dict[str, Any]:
    try:
        command_type = command.get("type")
        if not isinstance(command_type, str) or not command_type:
            return _error("command type must be a string")
        params = command.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error("params must be a JSON object")
        handler = HANDLERS.get(command_type)
        if handler is None:
            return _error(f"unknown command: {command_type}")
        result = handler(params)
        if command_type in MUTATING:
            _push_undo(f"MCP: {command_type}")
        return {"status": "success", "result": result}
    except Exception as exc:
        message = str(exc).strip() or exc.__class__.__name__
        if len(message) > MAX_ERROR_CHARS:
            message = message[:MAX_ERROR_CHARS] + "\n...[truncated]"
        return {"status": "error", "message": message}


class BlenderMCPServer:
    def __init__(self, host: str, port: int, *, allow_remote: bool) -> None:
        if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
            raise ValueError("port must be an integer from 0 to 65535")
        self.host = ensure_bind_allowed(host, allow_remote)
        self.port = port
        self.running = False
        self.bound_host = self.host
        self.bound_port = port
        self.token = ""
        self._token_file: Path | None = None
        self._socket: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._clients: set[socket.socket] = set()
        self._clients_lock = threading.Lock()

    @property
    def address(self) -> str:
        if ":" in self.bound_host:
            return f"[{self.bound_host}]:{self.bound_port}"
        return f"{self.bound_host}:{self.bound_port}"

    def start(self) -> None:
        if self.running:
            return
        sock = _open_socket(self.host)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            sock.listen(5)
            sock.settimeout(1.0)
        except OSError as exc:
            sock.close()
            reason = exc.strerror or str(exc)
            raise OSError(f"Could not listen on {self.host}:{self.port}: {reason}") from exc
        bound = sock.getsockname()
        self.bound_host = bound[0]
        self.bound_port = bound[1]
        token = secrets.token_urlsafe(32)
        token_file = token_path(self.bound_port)
        try:
            _write_token(token_file, token)
        except OSError as exc:
            sock.close()
            raise OSError(f"Could not write the token file {token_file}: {exc}") from exc
        self.token = token
        self._token_file = token_file
        self._socket = sock
        self.running = True
        self._thread = threading.Thread(target=self._serve, name="blender-mcp", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.running = False
        server_socket = self._socket
        self._socket = None
        if self._token_file is not None:
            _remove_token(self._token_file, self.token)
            self._token_file = None
        if server_socket is not None:
            try:
                server_socket.close()
            except OSError:
                pass
        with self._clients_lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
            if thread.is_alive():
                print("Blender MCP: server thread did not stop cleanly")
        self._thread = None

    def _serve(self) -> None:
        while self.running:
            # stop() clears and closes the socket from another thread.
            server_socket = self._socket
            if server_socket is None:
                break
            try:
                client, _address = server_socket.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with self._clients_lock:
                self._clients.add(client)
            worker = threading.Thread(
                target=self._handle_client,
                args=(client,),
                name="blender-mcp-client",
                daemon=True,
            )
            worker.start()

    def _handle_client(self, client: socket.socket) -> None:
        pending = bytearray()
        try:
            try:
                client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                client.settimeout(1.0)
            except OSError:
                # stop() closed the socket before this thread started.
                return
            while self.running:
                try:
                    chunk = client.recv(8192)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                pending.extend(chunk)
                for raw in extract_lines(pending):
                    if not raw.strip():
                        continue
                    if len(raw) > MAX_MESSAGE_BYTES:
                        self._send(client, _error("message exceeds the size limit"))
                        return
                    if not self._handle_line(client, raw):
                        return
                if len(pending) > MAX_MESSAGE_BYTES:
                    self._send(client, _error("message exceeds the size limit"))
                    return
        finally:
            with self._clients_lock:
                self._clients.discard(client)
            try:
                client.close()
            except OSError:
                pass

    def _handle_line(self, client: socket.socket, raw: bytes) -> bool:
        """Run one command. Return False to close the connection."""
        try:
            command = parse_command(raw)
        except ValueError as exc:
            # A real client only sends JSON lines. Anything else, such as an
            # HTTP request from a web page, is dropped before a later line in
            # the same request (its body) can be read as a command.
            self._send(client, _error(str(exc)))
            return False
        if not token_matches(command.get("token"), self.token):
            self._send(
                client,
                _error(
                    "unauthorized: the token is missing or wrong. Blender writes a "
                    f"new token to {self._token_file} each time its server starts."
                ),
            )
            return False
        command.pop("token", None)
        response = self._run_on_main(lambda command=command: dispatch(command))
        return self._send(client, response)

    def _run_on_main(self, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        done = threading.Event()
        box: dict[str, Any] = {}
        state_lock = threading.Lock()
        state = {"cancelled": False}

        def timer() -> None:
            with state_lock:
                if state["cancelled"]:
                    done.set()
                    return None
            try:
                box["value"] = fn()
            except Exception as exc:
                box["error"] = exc
            finally:
                done.set()
            return None

        bpy.app.timers.register(timer, first_interval=0.0)
        if not done.wait(COMMAND_TIMEOUT_SECONDS):
            with state_lock:
                state["cancelled"] = True
            return _error(
                f"Blender did not finish the command within {COMMAND_TIMEOUT_SECONDS} seconds. "
                "If the command had already started, it was not rolled back."
            )
        if "error" in box:
            return _error(str(box["error"]))
        value = box.get("value")
        if not isinstance(value, dict):
            return _error("command did not return a response")
        return value

    def _send(self, client: socket.socket, payload: dict[str, Any]) -> bool:
        try:
            data = _encode(payload)
        except (TypeError, ValueError):
            data = _encode(_error("response was not JSON serializable"))
        try:
            client.sendall(data)
            return True
        except OSError:
            return False


def _encode(payload: dict[str, Any]) -> bytes:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8") + b"\n"


def _error(message: str) -> dict[str, str]:
    return {"status": "error", "message": message}


def _open_socket(host: str) -> socket.socket:
    if ":" in host:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        return sock
    return socket.socket(socket.AF_INET, socket.SOCK_STREAM)


def _scene() -> bpy.types.Scene:
    try:
        scene = bpy.context.scene
    except Exception:
        scene = None
    if scene is None:
        scene = bpy.data.scenes[0]
    return scene


def _refresh() -> None:
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    try:
        window_manager = bpy.context.window_manager
        if window_manager is None:
            return
        for window in window_manager.windows:
            screen = window.screen
            if screen is None:
                continue
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


def _vec(values: Any) -> list[float]:
    return [round(float(item), 6) for item in values]


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _vec3(value: Any, label: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must be a list of 3 numbers")
    return (
        _number(value[0], label),
        _number(value[1], label),
        _number(value[2], label),
    )


def _color(value: Any) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
        raise ValueError("color must be 3 or 4 numbers from 0 to 1")
    channels = [_number(item, "color") for item in value]
    if any(channel < 0 or channel > 1 for channel in channels):
        raise ValueError("color components must be between 0 and 1")
    if len(channels) == 3:
        channels.append(1.0)
    return (channels[0], channels[1], channels[2], channels[3])


def _require_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("name must be a string")
    name = value.strip()
    if not name:
        raise ValueError("name must not be empty")
    if len(name) > 128:
        raise ValueError("name must be 128 characters or fewer")
    if any(ord(character) < 32 for character in name):
        raise ValueError("name contains a control character")
    return name


def _object(name: str) -> bpy.types.Object:
    # Only objects in the current scene, the same ones get_scene_info lists.
    # A file can hold other scenes whose objects the client never saw.
    scene = _scene()
    obj = scene.objects.get(name)
    if obj is None:
        raise ValueError(f"object not found in scene {scene.name}: {name}")
    return obj


def _active_name() -> str | None:
    try:
        active = bpy.context.view_layer.objects.active
    except Exception:
        return None
    if active is None:
        return None
    return active.name


def _selected_names(scene: bpy.types.Scene) -> list[str]:
    names: list[str] = []
    for obj in scene.objects:
        try:
            selected = obj.select_get()
        except RuntimeError:
            continue
        if selected:
            names.append(obj.name)
    return names


def _activate(obj: bpy.types.Object) -> None:
    try:
        for other in bpy.data.objects:
            if other.select_get():
                other.select_set(False)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
    except RuntimeError:
        return


def _object_summary(obj: bpy.types.Object) -> dict[str, Any]:
    return {
        "name": obj.name,
        "type": obj.type,
        "location": _vec(obj.location),
    }


def _object_info(obj: bpy.types.Object) -> dict[str, Any]:
    materials: list[str] = []
    try:
        materials = [slot.name for slot in obj.material_slots if slot.material]
    except Exception:
        materials = []
    info: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "location": _vec(obj.location),
        "rotation": _vec(_rotation_xyz(obj)),
        "rotation_mode": obj.rotation_mode,
        "scale": _vec(obj.scale),
        "dimensions": _vec(obj.dimensions),
        "parent": obj.parent.name if obj.parent else None,
        "materials": materials,
    }
    if obj.parent is not None:
        # location, rotation, and scale are relative to the parent.
        info["world_location"] = _vec(obj.matrix_world.translation)
    primitive = obj.get("mcp_primitive")
    if isinstance(primitive, str):
        info["primitive"] = primitive
    if obj.type == "MESH" and obj.data is not None:
        info["vertices"] = len(obj.data.vertices)
        info["polygons"] = len(obj.data.polygons)
        if obj.data.users > 1:
            info["mesh_users"] = obj.data.users
    modifiers = getattr(obj, "modifiers", None)
    if modifiers:
        info["modifiers"] = [_modifier_info(modifier) for modifier in modifiers]
    try:
        info["visible"] = bool(obj.visible_get())
    except RuntimeError:
        pass
    return info


def _rotation_xyz(obj: bpy.types.Object) -> Euler:
    """The object's rotation as XYZ Euler, whatever mode it stores it in.

    glTF imports store a quaternion. Blender ignores rotation_euler then.
    """

    mode = obj.rotation_mode
    if mode == "XYZ":
        return obj.rotation_euler
    if mode == "QUATERNION":
        return obj.rotation_quaternion.normalized().to_euler("XYZ")
    if mode == "AXIS_ANGLE":
        angle, *axis = obj.rotation_axis_angle
        return Quaternion(axis, angle).to_euler("XYZ")
    return obj.rotation_euler.to_matrix().to_euler("XYZ")


def _set_rotation_xyz(obj: bpy.types.Object, rotation: tuple[float, float, float]) -> None:
    """Set an XYZ Euler rotation in the mode the object already uses."""

    euler = Euler(rotation, "XYZ")
    mode = obj.rotation_mode
    if mode == "XYZ":
        obj.rotation_euler = euler
    elif mode == "QUATERNION":
        obj.rotation_quaternion = euler.to_quaternion()
    elif mode == "AXIS_ANGLE":
        axis, angle = euler.to_quaternion().to_axis_angle()
        obj.rotation_axis_angle = (angle, *axis)
    else:
        obj.rotation_euler = euler.to_matrix().to_euler(mode)


def _unique_name(base: str) -> str:
    if base not in bpy.data.objects:
        return base
    for index in range(1, 10001):
        candidate = f"{base}.{index:03d}"
        if candidate not in bpy.data.objects:
            return candidate
    raise ValueError(f"could not find a free name based on {base}")


def _build_cube(bm: bmesh.types.BMesh) -> None:
    bmesh.ops.create_cube(bm, size=2.0, calc_uvs=True)


def _build_sphere(bm: bmesh.types.BMesh) -> None:
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0, calc_uvs=True)


def _build_cylinder(bm: bmesh.types.BMesh) -> None:
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=32,
        radius1=1.0,
        radius2=1.0,
        depth=2.0,
        calc_uvs=True,
    )


def _build_cone(bm: bmesh.types.BMesh) -> None:
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=32,
        radius1=1.0,
        radius2=0.0,
        depth=2.0,
        calc_uvs=True,
    )


_BMESH_BUILDERS: dict[str, Callable[[bmesh.types.BMesh], None]] = {
    "CUBE": _build_cube,
    "SPHERE": _build_sphere,
    "CYLINDER": _build_cylinder,
    "CONE": _build_cone,
}


def _create_mesh(primitive: str, name: str) -> bpy.types.Mesh:
    mesh = bpy.data.meshes.new(name)
    if primitive == "PLANE":
        mesh.from_pydata(
            [(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)],
            [],
            [(0, 1, 2, 3)],
        )
        uv_layer = mesh.uv_layers.new(name="UVMap")
        for loop, uv in zip(uv_layer.data, ((0, 0), (1, 0), (1, 1), (0, 1)), strict=True):
            loop.uv = uv
        mesh.update()
        return mesh

    bm = bmesh.new()
    try:
        # Without a UV map, an image texture shows as one flat color.
        bm.loops.layers.uv.new("UVMap")
        _BMESH_BUILDERS[primitive](bm)
        bm.normal_update()
        bm.to_mesh(mesh)
    except Exception:
        bm.free()
        bpy.data.meshes.remove(mesh)
        raise
    bm.free()
    mesh.update()
    if primitive in {"SPHERE", "CYLINDER", "CONE"} and hasattr(mesh, "shade_smooth"):
        try:
            mesh.shade_smooth()
        except Exception:
            pass
    return mesh


def _remove_object(obj: bpy.types.Object) -> None:
    mesh = obj.data if obj.type == "MESH" else None
    materials = []
    try:
        materials = [slot.material for slot in obj.material_slots if slot.material]
    except Exception:
        materials = []
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh is not None and mesh.users == 0:
        bpy.data.meshes.remove(mesh)
    for material in materials:
        if material.users == 0:
            bpy.data.materials.remove(material)


def ping(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "blender_version": bpy.app.version_string,
        "python_allowed": _python_allowed,
    }


def get_scene_info(_params: dict[str, Any]) -> dict[str, Any]:
    scene = _scene()
    objects = list(scene.objects)
    listed = objects[:OBJECT_LIST_LIMIT]
    return {
        "blender_version": bpy.app.version_string,
        "filepath": bpy.data.filepath or None,
        "scene": scene.name,
        "frame": scene.frame_current,
        "render_engine": scene.render.engine,
        "active": _active_name(),
        "selected": _selected_names(scene),
        "object_count": len(objects),
        "truncated": len(objects) > OBJECT_LIST_LIMIT,
        "objects": [_object_summary(obj) for obj in listed],
    }


def get_object_info(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    _refresh()
    return _object_info(obj)


def create_object(params: dict[str, Any]) -> dict[str, Any]:
    primitive = str(params.get("primitive", "")).strip().upper()
    if primitive not in PRIMITIVES:
        raise ValueError("primitive must be one of CUBE, SPHERE, CYLINDER, CONE, PLANE")
    requested = params.get("name")
    if requested is None:
        name = _unique_name(primitive.capitalize())
    else:
        name = _require_name(requested)
        if name in bpy.data.objects:
            raise ValueError(f"object already exists: {name}")

    location = _vec3(params.get("location", [0, 0, 0]), "location")
    rotation = _vec3(params.get("rotation", [0, 0, 0]), "rotation")
    scale = _vec3(params.get("scale", [1, 1, 1]), "scale")

    mesh: bpy.types.Mesh | None = None
    obj: bpy.types.Object | None = None
    try:
        mesh = _create_mesh(primitive, name)
        obj = bpy.data.objects.new(name, mesh)
        obj["mcp_primitive"] = primitive
        _scene().collection.objects.link(obj)
        obj.location = location
        obj.rotation_euler = rotation
        obj.scale = scale
        _refresh()
        _activate(obj)
    except Exception:
        if obj is not None:
            _remove_object(obj)
        elif mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise
    return _object_info(obj)


def set_transform(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    has_change = False
    if "location" in params:
        obj.location = _vec3(params["location"], "location")
        has_change = True
    if "rotation" in params:
        _set_rotation_xyz(obj, _vec3(params["rotation"], "rotation"))
        has_change = True
    if "scale" in params:
        obj.scale = _vec3(params["scale"], "scale")
        has_change = True
    if not has_change:
        raise ValueError("set at least one of location, rotation, or scale")
    _refresh()
    return _object_info(obj)


def delete_object(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    name = obj.name
    _remove_object(obj)
    _refresh()
    return {"deleted": name}


def _check_material_slot(obj: bpy.types.Object) -> None:
    data = obj.data
    if data is None or not hasattr(data, "materials"):
        raise ValueError(f"{obj.name} cannot have a material")


def _assign_material(obj: bpy.types.Object, material: bpy.types.Material) -> None:
    """Make material the object's only material, without touching other users of its mesh."""

    _check_material_slot(obj)
    data = obj.data
    if getattr(data, "users", 1) > 1:
        data = data.copy()
        obj.data = data
    data.materials.clear()
    data.materials.append(material)


def _node_tree(owner: Any) -> bpy.types.NodeTree:
    if owner.node_tree is None:
        owner.use_nodes = True
    if owner.node_tree is None:
        raise RuntimeError(f"{owner.name} has no node tree")
    return owner.node_tree


def _find_node(tree: bpy.types.NodeTree, node_type: str, new_type: str) -> bpy.types.Node:
    node = next((item for item in tree.nodes if item.type == node_type), None)
    if node is None:
        node = tree.nodes.new(new_type)
    return node


def set_material(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    color = _color(params.get("color"))
    _check_material_slot(obj)

    material_name = f"{obj.name}_mcp"
    material = bpy.data.materials.get(material_name)
    if material is None:
        material = bpy.data.materials.new(material_name)
    node_tree = material.node_tree
    if node_tree is None:
        material.use_nodes = True
        node_tree = material.node_tree
    principled = None
    if node_tree is not None:
        principled = next(
            (node for node in node_tree.nodes if node.type == "BSDF_PRINCIPLED"),
            None,
        )
    if principled is not None and "Base Color" in principled.inputs:
        principled.inputs["Base Color"].default_value = color
    else:
        material.diffuse_color = color

    _assign_material(obj, material)
    _refresh()
    return {"name": obj.name, "material": material.name, "color": list(color)}


def _cache_file(value: Any, suffixes: set[str]) -> Path:
    """Resolve a path the client sent, refusing anything outside CACHE_ROOT."""

    if not isinstance(value, str) or not value.strip():
        raise ValueError("path must be a non-empty string")
    root = CACHE_ROOT.resolve()
    path = Path(value).expanduser().resolve()
    if not path.is_relative_to(root):
        raise PermissionError(f"only files under {root} can be imported")
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"expected a {', '.join(sorted(suffixes))} file, got {path.name}")
    if not path.is_file():
        raise FileNotFoundError(
            f"file not found: {path}. The MCP server and Blender must run on the same computer."
        )
    return path


def set_world_hdri(params: dict[str, Any]) -> dict[str, Any]:
    path = _cache_file(params.get("path"), {".hdr", ".exr"})
    name = _require_name(params.get("name"))
    strength = _number(params.get("strength", 1.0), "strength")
    if not 0 <= strength <= 100:
        raise ValueError("strength must be between 0 and 100")

    image = bpy.data.images.load(str(path), check_existing=True)
    world = bpy.data.worlds.new(f"{name}_mcp")
    tree = _node_tree(world)
    tree.nodes.clear()
    environment = tree.nodes.new("ShaderNodeTexEnvironment")
    environment.image = image
    environment.location = (-300, 0)
    background = tree.nodes.new("ShaderNodeBackground")
    background.inputs["Strength"].default_value = strength
    output = tree.nodes.new("ShaderNodeOutputWorld")
    output.location = (200, 0)
    tree.links.new(environment.outputs["Color"], background.inputs["Color"])
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])

    scene = _scene()
    previous = scene.world
    if previous is not None and previous.users <= 1:
        # Saving the file would drop a world nothing uses. Keep the user's.
        previous.use_fake_user = True
    scene.world = world
    _refresh()
    return {
        "world": world.name,
        "image": image.name,
        "previous_world": previous.name if previous is not None else None,
    }


def import_blend_objects(params: dict[str, Any]) -> dict[str, Any]:
    """Append a .blend file's collections, or its objects when it has none.

    Collections carry what the file's scene shows. Appending every object
    would also bring stray objects that are in no collection.
    """

    path = _cache_file(params.get("path"), {".blend"})
    name = _require_name(params.get("name"))
    target_size = _target_size(params.get("target_size"))
    location = _vec3(params["location"], "location") if params.get("location") is not None else None
    with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
        data_to.collections = list(data_from.collections)
    appended = [item for item in data_to.collections if item is not None]
    nested = {child.name for item in appended for child in item.children_recursive}
    roots = [item for item in appended if item.name not in nested]
    if not any(item.all_objects for item in roots):
        for item in appended:
            bpy.data.collections.remove(item)
        with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)
        loose = bpy.data.collections.new(name)
        for obj in data_to.objects:
            if obj is not None:
                loose.objects.link(obj)
        roots = [loose]

    scene_collection = _scene().collection
    for item in roots:
        scene_collection.children.link(item)
    kept: list[bpy.types.Object] = []
    for item in roots:
        for obj in list(item.all_objects):
            if obj.type in {"CAMERA", "LIGHT"}:
                bpy.data.objects.remove(obj, do_unlink=True)
            elif obj not in kept:
                kept.append(obj)
    if not kept:
        for item in roots:
            bpy.data.collections.remove(item)
        raise ValueError(f"{path.name} has no objects to import")
    if target_size is not None or location is not None:
        _place(kept, target_size, location)
    _refresh()
    return {
        "collections": [item.name for item in roots],
        "objects": [obj.name for obj in kept[:OBJECT_LIST_LIMIT]],
        "object_count": len(kept),
    }


GEOMETRY_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def _world_bounds(objects: list[bpy.types.Object]) -> tuple[Vector, Vector]:
    """World-space box around the objects' geometry. Empties and other
    objects without geometry count only when nothing else has any."""

    _refresh()
    points = [
        obj.matrix_world @ Vector(corner)
        for obj in objects
        if obj.type in GEOMETRY_TYPES
        for corner in obj.bound_box
    ]
    if not points:
        points = [obj.matrix_world.translation.copy() for obj in objects]
    low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    return low, high


def _target_size(value: Any) -> float | None:
    if value is None:
        return None
    size = _number(value, "target_size")
    if not 0 < size <= 1000:
        raise ValueError("target_size must be more than 0 and at most 1000 meters")
    return size


def _place(
    objects: list[bpy.types.Object],
    target_size: float | None,
    location: tuple[float, float, float] | None,
) -> None:
    """Scale the group so its largest side is target_size, and stand its bottom
    center on location. Without a location it lands on the floor where it is."""

    factor = 1.0
    low, high = _world_bounds(objects)
    if target_size is not None:
        largest = max(high - low)
        if largest > 0:
            factor = target_size / largest
    pivot = Vector(((low.x + high.x) / 2, (low.y + high.y) / 2, low.z))
    target = Vector(location) if location is not None else Vector((pivot.x, pivot.y, 0.0))
    move = Matrix.Translation(target) @ Matrix.Scale(factor, 4) @ Matrix.Translation(-pivot)
    for obj in objects:
        if obj.parent is None or obj.parent not in objects:
            obj.matrix_world = move @ obj.matrix_world


# File suffix -> importer operator, and options that keep the import to the model.
MODEL_IMPORTERS: dict[str, tuple[str, str, dict[str, Any]]] = {
    ".glb": ("import_scene", "gltf", {}),
    ".gltf": ("import_scene", "gltf", {}),
    ".fbx": ("import_scene", "fbx", {}),
    ".obj": ("wm", "obj_import", {}),
    ".stl": ("wm", "stl_import", {}),
    ".ply": ("wm", "ply_import", {}),
    # Otherwise a USD dome light rewrites the scene's world background.
    ".usd": ("wm", "usd_import", {"create_world_material": False}),
    ".usda": ("wm", "usd_import", {"create_world_material": False}),
    ".usdc": ("wm", "usd_import", {"create_world_material": False}),
    ".usdz": ("wm", "usd_import", {"create_world_material": False}),
}


def _pointers(data: Any) -> set[int]:
    return {item.as_pointer() for item in data}


def _layer_collection(view_layer: Any, collection: bpy.types.Collection) -> Any:
    def find(layer: Any) -> Any:
        if layer.collection == collection:
            return layer
        for child in layer.children:
            found = find(child)
            if found is not None:
                return found
        return None

    return find(view_layer.layer_collection)


def _run_importer(path: Path) -> None:
    group, name, wanted = MODEL_IMPORTERS[path.suffix.lower()]
    operator = getattr(getattr(bpy.ops, group), name)
    # Options a future or older Blender lacks are left out, not an error.
    known = {prop.identifier for prop in operator.get_rna_type().properties}
    options = {key: value for key, value in wanted.items() if key in known}
    window_manager = bpy.context.window_manager
    windows = list(window_manager.windows) if window_manager is not None else []
    override = {"window": windows[0]} if windows else {}
    try:
        with bpy.context.temp_override(**override):
            result = operator(filepath=str(path), **options)
    except RuntimeError as exc:
        reason = str(exc).replace("Error: ", "").strip() or "the importer failed"
        raise ValueError(f"Blender could not import {path.name}: {reason}") from None
    if "FINISHED" not in result:
        raise ValueError(f"Blender could not import {path.name}")


def import_model_file(params: dict[str, Any]) -> dict[str, Any]:
    """Import a glTF, FBX, OBJ, STL, PLY, or USD file into a new collection.

    The model stands on the floor: at location when given, otherwise where the
    file put it, raised or lowered so its bottom is at zero.
    """

    path = _cache_file(params.get("path"), set(MODEL_IMPORTERS))
    name = _require_name(params.get("name"))
    target_size = _target_size(params.get("target_size"))
    location = _vec3(params["location"], "location") if params.get("location") is not None else None

    scene = _scene()
    view_layer = bpy.context.view_layer
    before_objects = _pointers(bpy.data.objects)
    before_collections = _pointers(bpy.data.collections)
    before_images = _pointers(bpy.data.images)
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    previous_active = view_layer.active_layer_collection.collection
    try:
        # Importers add objects to the active collection.
        view_layer.active_layer_collection = _layer_collection(view_layer, collection)
        _run_importer(path)
        added = [obj for obj in bpy.data.objects if obj.as_pointer() not in before_objects]
        if not added:
            raise ValueError(f"{path.name} has no objects to import")
    except Exception:
        for obj in [obj for obj in bpy.data.objects if obj.as_pointer() not in before_objects]:
            bpy.data.objects.remove(obj, do_unlink=True)
        for item in [item for item in bpy.data.collections if item.as_pointer() not in before_collections]:
            bpy.data.collections.remove(item)
        raise
    finally:
        restored = _layer_collection(view_layer, previous_active)
        if restored is not None:
            view_layer.active_layer_collection = restored

    # Anything an importer put elsewhere in the scene moves into the new collection.
    in_scene = _scene_collections()
    added_collections = [
        item
        for item in bpy.data.collections
        if item.as_pointer() not in before_collections and item != collection
    ]
    for item in added_collections:
        for parent in in_scene:
            if parent.as_pointer() in before_collections and item.name in parent.children:
                parent.children.unlink(item)
                if item.name not in collection.children and item not in collection.children_recursive:
                    collection.children.link(item)
    for obj in added:
        if obj not in collection.all_objects[:]:
            for owner in list(obj.users_collection):
                if owner in in_scene:
                    owner.objects.unlink(obj)
            collection.objects.link(obj)

    # The one top-level object that holds geometry takes the name. USD files
    # also bring an empty for their materials.
    roots = [obj for obj in added if obj.parent is None or obj.parent not in added]
    holders = [
        obj
        for obj in roots
        if obj.type in GEOMETRY_TYPES or any(child.type in GEOMETRY_TYPES for child in obj.children_recursive)
    ]
    if len(holders or roots) == 1:
        (holders or roots)[0].name = name
    _place(added, target_size, location)
    low, high = _world_bounds(added)
    _refresh()

    result: dict[str, Any] = {
        "collection": collection.name,
        "objects": [obj.name for obj in added[:OBJECT_LIST_LIMIT]],
        "object_count": len(added),
        "size": _vec(high - low),
        "polygons": sum(len(obj.data.polygons) for obj in added if obj.type == "MESH" and obj.data),
    }
    missing = sorted(
        image.name
        for image in bpy.data.images
        if image.as_pointer() not in before_images
        and image.source == "FILE"
        and image.packed_file is None
        and not Path(bpy.path.abspath(image.filepath)).is_file()
    )
    if missing:
        result["warning"] = (
            f"Blender could not find {len(missing)} texture(s): {', '.join(missing[:10])}. "
            "Keep textures in the model's folder, or embed them in the file."
        )
    return result


TEXTURE_ROLES = ("base_color", "roughness", "metallic", "normal")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".exr", ".tif", ".tiff"}


def create_texture_material(params: dict[str, Any]) -> dict[str, Any]:
    name = _require_name(params.get("name"))
    maps = params.get("maps")
    if not isinstance(maps, dict) or "base_color" not in maps:
        raise ValueError("maps must be an object with at least base_color")
    unknown = set(maps) - set(TEXTURE_ROLES)
    if unknown:
        raise ValueError(f"unknown texture maps: {', '.join(sorted(unknown))}")
    paths = {role: _cache_file(maps[role], IMAGE_SUFFIXES) for role in TEXTURE_ROLES if role in maps}
    obj = None
    if params.get("object_name") is not None:
        obj = _object(_require_name(params.get("object_name")))
        _check_material_slot(obj)

    material = bpy.data.materials.new(f"{name}_mcp")
    tree = _node_tree(material)
    principled = _find_node(tree, "BSDF_PRINCIPLED", "ShaderNodeBsdfPrincipled")
    output = _find_node(tree, "OUTPUT_MATERIAL", "ShaderNodeOutputMaterial")
    if not output.inputs["Surface"].is_linked:
        tree.links.new(principled.outputs["BSDF"], output.inputs["Surface"])
    targets = {"base_color": "Base Color", "roughness": "Roughness", "metallic": "Metallic"}
    for row, (role, path) in enumerate(paths.items()):
        image = bpy.data.images.load(str(path), check_existing=True)
        if role != "base_color":
            image.colorspace_settings.name = "Non-Color"
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.location = (-700, 300 - row * 300)
        if role == "normal":
            normal_map = tree.nodes.new("ShaderNodeNormalMap")
            normal_map.location = (-300, 300 - row * 300)
            tree.links.new(texture.outputs["Color"], normal_map.inputs["Color"])
            tree.links.new(normal_map.outputs["Normal"], principled.inputs["Normal"])
        else:
            tree.links.new(texture.outputs["Color"], principled.inputs[targets[role]])

    if obj is not None:
        _assign_material(obj, material)
    _refresh()
    result: dict[str, Any] = {
        "material": material.name,
        "maps": list(paths),
        "object": obj.name if obj is not None else None,
    }
    if obj is not None and obj.type == "MESH" and not obj.data.uv_layers:
        result["warning"] = (
            f"{obj.name} has no UV map, so the texture shows as one flat color. "
            "Unwrap it in Blender (UV > Smart UV Project), or use a primitive "
            "from create_object, which has one."
        )
    return result


def _find_view3d() -> tuple[Any, Any, Any]:
    best = None
    window_manager = bpy.context.window_manager
    for window in window_manager.windows if window_manager is not None else []:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            region = next((item for item in area.regions if item.type == "WINDOW"), None)
            if region is None:
                continue
            size = area.width * area.height
            if best is None or size > best[0]:
                best = (size, window, area, region)
    if best is None:
        raise RuntimeError("no 3D Viewport is open in Blender")
    return best[1], best[2], best[3]


SHADING_TYPES = ("WIREFRAME", "SOLID", "MATERIAL", "RENDERED")
SHADER_WAIT_SECONDS = 20.0


def _draw_until_ready(window: Any, area: Any, region: Any) -> bool:
    """Redraw until Blender has compiled the shaders it needs for this view.

    New materials and HDRIs compile on their first draw in Material Preview or
    Rendered. Until then the viewport shows them blank. Returns False if they
    were still compiling after SHADER_WAIT_SECONDS.
    """

    deadline = time.monotonic() + SHADER_WAIT_SECONDS
    with bpy.context.temp_override(window=window, area=area, region=region):
        # The first draws start the compile job; it is not running before them.
        for _ in range(3):
            bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
        while bpy.app.is_job_running("SHADER_COMPILATION"):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
            bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
    return True


def get_viewport_screenshot(params: dict[str, Any]) -> dict[str, Any]:
    max_size = params.get("max_size", 1024)
    if isinstance(max_size, bool) or not isinstance(max_size, int) or not 64 <= max_size <= 2048:
        raise ValueError("max_size must be a whole number from 64 to 2048")
    shading = params.get("shading")
    if shading is not None and shading not in SHADING_TYPES:
        raise ValueError(f"shading must be one of {', '.join(SHADING_TYPES)}")
    camera_view = params.get("camera_view", False)
    if not isinstance(camera_view, bool):
        raise ValueError("camera_view must be true or false")
    if bpy.app.background:
        raise RuntimeError(
            "a screenshot needs Blender's window, and Blender is running in background mode"
        )
    if camera_view and _scene().camera is None:
        raise ValueError("the scene has no active camera")
    window, area, region = _find_view3d()
    space = area.spaces.active
    view = space.region_3d
    saved = {
        "type": space.shading.type,
        "use_scene_world": space.shading.use_scene_world,
        "use_scene_lights": space.shading.use_scene_lights,
        "view_perspective": view.view_perspective,
        "view_rotation": view.view_rotation.copy(),
        "view_location": view.view_location.copy(),
        "view_distance": view.view_distance,
    }
    folder = tempfile.mkdtemp(prefix="blender-mcp-")
    image = None
    try:
        if shading is not None:
            space.shading.type = shading
            if shading == "MATERIAL":
                # Show the scene's own world and lights, such as an imported HDRI.
                space.shading.use_scene_world = True
                space.shading.use_scene_lights = True
        if camera_view:
            view.view_perspective = "CAMERA"
        shaders_ready = _draw_until_ready(window, area, region)
        png_path = os.path.join(folder, "viewport.png")
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.screen.screenshot_area(filepath=png_path)
        image = bpy.data.images.load(png_path)
        width, height = image.size
        if width == 0 or height == 0:
            raise RuntimeError("the screenshot was empty")
        scale = min(1.0, max_size / max(width, height))
        if scale < 1.0:
            image.scale(max(1, round(width * scale)), max(1, round(height * scale)))
        image.file_format = "JPEG"
        jpg_path = os.path.join(folder, "viewport.jpg")
        image.save(filepath=jpg_path, quality=85)
        data = Path(jpg_path).read_bytes()
        width, height = image.size
    finally:
        if image is not None:
            bpy.data.images.remove(image)
        shutil.rmtree(folder, ignore_errors=True)
        space.shading.type = saved["type"]
        space.shading.use_scene_world = saved["use_scene_world"]
        space.shading.use_scene_lights = saved["use_scene_lights"]
        # Leaving camera view turns the view to the camera's angle; turn it back.
        view.view_perspective = saved["view_perspective"]
        view.view_rotation = saved["view_rotation"]
        view.view_location = saved["view_location"]
        view.view_distance = saved["view_distance"]
        area.tag_redraw()
    return {
        "format": "jpeg",
        "width": width,
        "height": height,
        "shaders_ready": shaders_ready,
        "data": base64.b64encode(data).decode("ascii"),
    }


def execute_python(params: dict[str, Any]) -> dict[str, Any]:
    if not _python_allowed:
        raise PermissionError(
            "Python is off. Ask the user to tick Allow Python in Blender's MCP "
            "panel (3D Viewport sidebar, N key), or use the structured tools."
        )
    code = params.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")
    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"code exceeds {MAX_CODE_CHARS} characters")

    import mathutils

    namespace: dict[str, Any] = {
        "bpy": bpy,
        "math": math,
        "mathutils": mathutils,
        "result": None,
    }
    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        compiled = compile(code, "<blender-mcp>", "exec")
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exec(compiled, namespace, namespace)
    except SystemExit as exc:
        raise RuntimeError(f"script tried to exit Blender: {exc}") from None
    except Exception:
        details = traceback.format_exc()
        printed = _clip(stdout.getvalue(), MAX_OUTPUT_CHARS)
        if printed:
            details = f"{details}\nstdout:\n{printed}"
        raise RuntimeError(_clip(details, MAX_ERROR_CHARS)) from None

    _refresh()
    return {
        "stdout": _clip(stdout.getvalue(), MAX_OUTPUT_CHARS),
        "stderr": _clip(stderr.getvalue(), MAX_OUTPUT_CHARS),
        "result": _jsonable(namespace.get("result")),
    }


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"


def _jsonable(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    if depth >= JSON_DEPTH_LIMIT:
        return str(value)
    if isinstance(value, dict):
        items = list(value.items())[:500]
        return {str(key): _jsonable(item, depth + 1) for key, item in items}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item, depth + 1) for item in list(value)[:500]]
    to_tuple = getattr(value, "to_tuple", None)
    if callable(to_tuple):
        try:
            return [_jsonable(item, depth + 1) for item in to_tuple()]
        except Exception:
            return str(value)
    return str(value)


def _bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be true or false")
    return value


def _scene_collection(name: Any) -> bpy.types.Collection:
    """A collection in the current scene. None means the scene's own root collection."""

    scene = _scene()
    if name is None:
        return scene.collection
    wanted = _require_name(name)
    if wanted == scene.collection.name:
        return scene.collection
    for collection in scene.collection.children_recursive:
        if collection.name == wanted:
            return collection
    raise ValueError(f"collection not found in scene {scene.name}: {wanted}")


def _scene_collections() -> set[bpy.types.Collection]:
    scene = _scene()
    return {scene.collection, *scene.collection.children_recursive}


def rename_object(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    new_name = _require_name(params.get("new_name"))
    if new_name != obj.name and new_name in bpy.data.objects:
        raise ValueError(f"object already exists: {new_name}")
    old_name = obj.name
    obj.name = new_name
    info = _object_info(obj)
    info["previous_name"] = old_name
    return info


def duplicate_object(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    linked = _bool(params.get("linked", False), "linked")
    new_name = params.get("new_name")
    if new_name is not None:
        new_name = _require_name(new_name)
        if new_name in bpy.data.objects:
            raise ValueError(f"object already exists: {new_name}")
    location = _vec3(params["location"], "location") if params.get("location") is not None else None
    copy = obj.copy()
    if not linked and obj.data is not None:
        copy.data = obj.data.copy()
    if new_name is not None:
        copy.name = new_name
    collections = [item for item in obj.users_collection if item in _scene_collections()]
    for collection in collections or [_scene().collection]:
        collection.objects.link(copy)
    if location is not None:
        copy.location = location
    _refresh()
    info = _object_info(copy)
    info["linked"] = linked
    return info


def set_parent(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    parent_name = params.get("parent")
    _refresh()
    world = obj.matrix_world.copy()
    if parent_name is None:
        obj.parent = None
    else:
        parent = _object(_require_name(parent_name))
        ancestor = parent
        while ancestor is not None:
            if ancestor == obj:
                raise ValueError(f"{parent.name} is {obj.name} or one of its children")
            ancestor = ancestor.parent
        obj.parent = parent
        obj.matrix_parent_inverse = Matrix.Identity(4)
    # Keep the object where it is on screen.
    obj.matrix_world = world
    _refresh()
    return _object_info(obj)


def create_collection(params: dict[str, Any]) -> dict[str, Any]:
    name = _require_name(params.get("name"))
    if name in bpy.data.collections:
        raise ValueError(f"collection already exists: {name}")
    parent = _scene_collection(params.get("parent"))
    collection = bpy.data.collections.new(name)
    parent.children.link(collection)
    return {"collection": collection.name, "parent": parent.name}


def move_to_collection(params: dict[str, Any]) -> dict[str, Any]:
    names = params.get("names")
    if not isinstance(names, list) or not 1 <= len(names) <= OBJECT_LIST_LIMIT:
        raise ValueError(f"names must be a list of 1 to {OBJECT_LIST_LIMIT} object names")
    objects = [_object(_require_name(name)) for name in names]
    target = _scene_collection(params.get("collection"))
    in_scene = _scene_collections()
    for obj in objects:
        for collection in list(obj.users_collection):
            if collection in in_scene and collection != target:
                collection.objects.unlink(obj)
        if target not in obj.users_collection:
            target.objects.link(obj)
    _refresh()
    return {"collection": target.name, "objects": [obj.name for obj in objects]}


def set_shading(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    smooth = _bool(params.get("smooth"), "smooth")
    if obj.type != "MESH" or obj.data is None:
        raise ValueError(f"{obj.name} is not a mesh")
    if smooth:
        obj.data.shade_smooth()
    else:
        obj.data.shade_flat()
    _refresh()
    return {"name": obj.name, "smooth": smooth, "mesh_users": obj.data.users}


def _run_object_operator(obj: bpy.types.Object, operator: Callable[..., Any], **kwargs: Any) -> None:
    override = {
        "object": obj,
        "active_object": obj,
        "selected_objects": [obj],
        "selected_editable_objects": [obj],
    }
    try:
        with bpy.context.temp_override(**override):
            result = operator(**kwargs)
    except RuntimeError as exc:
        raise ValueError(str(exc).replace("Error: ", "").strip()) from None
    if "FINISHED" not in result:
        raise ValueError(f"Blender could not run this on {obj.name}")


def apply_transform(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    location = _bool(params.get("location", False), "location")
    rotation = _bool(params.get("rotation", False), "rotation")
    scale = _bool(params.get("scale", True), "scale")
    if not (location or rotation or scale):
        raise ValueError("apply at least one of location, rotation, or scale")
    data = obj.data
    if data is not None and getattr(data, "users", 1) > 1:
        raise ValueError(
            f"{obj.name} shares its data with {data.users - 1} other object(s). "
            "Duplicate it without linked first, or apply on the original."
        )
    _run_object_operator(
        obj,
        bpy.ops.object.transform_apply,
        location=location,
        rotation=rotation,
        scale=scale,
    )
    _refresh()
    return _object_info(obj)


# What add_modifier and set_modifier may change, per type. Anything else needs Python.
MODIFIER_SETTINGS: dict[str, dict[str, str]] = {
    "BEVEL": {
        "width": "float",
        "segments": "int",
        "limit_method": "enum",
        "angle_limit": "float",
        "affect": "enum",
        "harden_normals": "bool",
        "profile": "float",
    },
    "SUBSURF": {"levels": "int", "render_levels": "int", "subdivision_type": "enum"},
    "MIRROR": {
        "use_axis": "bool3",
        "use_bisect_axis": "bool3",
        "mirror_object": "object",
        "use_clip": "bool",
        "use_mirror_merge": "bool",
        "merge_threshold": "float",
    },
    "ARRAY": {
        "count": "int",
        "fit_type": "enum",
        "use_relative_offset": "bool",
        "relative_offset_displace": "vec3",
        "use_constant_offset": "bool",
        "constant_offset_displace": "vec3",
        "use_object_offset": "bool",
        "offset_object": "object",
    },
    "SOLIDIFY": {"thickness": "float", "offset": "float", "use_even_offset": "bool"},
    "BOOLEAN": {"operation": "enum", "object": "object", "solver": "enum"},
    "WELD": {"merge_threshold": "float", "mode": "enum"},
}
MODIFIER_OWNERS = {"MESH", "CURVE", "SURFACE", "FONT"}
# Each subdivision level makes four times the faces. Higher values can hang Blender.
MODIFIER_INT_LIMITS: dict[tuple[str, str], tuple[int, int]] = {
    ("SUBSURF", "levels"): (0, 6),
    ("SUBSURF", "render_levels"): (0, 6),
    ("BEVEL", "segments"): (1, 100),
    ("ARRAY", "count"): (1, 1000),
}


def _modifier_value(modifier_type: str, value: Any, kind: str, key: str) -> Any:
    if kind == "float":
        return _number(value, key)
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{key} must be a whole number")
        low, high = MODIFIER_INT_LIMITS.get((modifier_type, key), (-(2**31), 2**31 - 1))
        if not low <= value <= high:
            raise ValueError(f"{key} must be from {low} to {high}")
        return value
    if kind == "bool":
        return _bool(value, key)
    if kind == "enum":
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
        return value.upper()
    if kind == "vec3":
        return _vec3(value, key)
    if kind == "bool3":
        if not isinstance(value, list) or len(value) != 3 or not all(isinstance(v, bool) for v in value):
            raise ValueError(f"{key} must be a list of 3 true/false values")
        return tuple(value)
    if value is None:
        return None
    return _object(_require_name(value))


def _apply_modifier_settings(modifier: bpy.types.Modifier, settings: Any) -> None:
    if settings is None:
        return
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    allowed = MODIFIER_SETTINGS.get(modifier.type)
    if allowed is None:
        raise ValueError(f"{modifier.type} modifiers can only be changed with Python")
    for key, value in settings.items():
        kind = allowed.get(key)
        if kind is None:
            raise ValueError(
                f"{modifier.type} has no setting {key!r}. Allowed: {', '.join(sorted(allowed))}"
            )
        try:
            setattr(modifier, key, _modifier_value(modifier.type, value, kind, key))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key}: {exc}") from None


def _modifier_info(modifier: bpy.types.Modifier) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": modifier.name,
        "type": modifier.type,
        "show_viewport": modifier.show_viewport,
    }
    for key, kind in MODIFIER_SETTINGS.get(modifier.type, {}).items():
        value = getattr(modifier, key, None)
        if kind == "object":
            info[key] = value.name if value is not None else None
        elif kind in {"vec3", "bool3"}:
            info[key] = [round(item, 6) if isinstance(item, float) else item for item in value]
        elif isinstance(value, float):
            info[key] = round(value, 6)
        else:
            info[key] = value
    return info


def _modifier(obj: bpy.types.Object, name: Any) -> bpy.types.Modifier:
    wanted = _require_name(name)
    modifier = obj.modifiers.get(wanted)
    if modifier is None:
        present = ", ".join(item.name for item in obj.modifiers) or "none"
        raise ValueError(f"{obj.name} has no modifier {wanted}. It has: {present}")
    return modifier


def add_modifier(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    if obj.type not in MODIFIER_OWNERS:
        raise ValueError(f"{obj.name} is a {obj.type} and cannot have modifiers")
    modifier_type = str(params.get("modifier_type", "")).strip().upper()
    if modifier_type not in MODIFIER_SETTINGS:
        raise ValueError(f"modifier_type must be one of {', '.join(MODIFIER_SETTINGS)}")
    label = params.get("modifier_name")
    label = _require_name(label) if label is not None else modifier_type.title()
    modifier = obj.modifiers.new(name=label, type=modifier_type)
    if modifier is None:
        raise ValueError(f"Blender would not add a {modifier_type} modifier to {obj.name}")
    try:
        _apply_modifier_settings(modifier, params.get("settings"))
    except Exception:
        obj.modifiers.remove(modifier)
        raise
    _refresh()
    return {"name": obj.name, "modifier": _modifier_info(modifier)}


def set_modifier(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    modifier = _modifier(obj, params.get("modifier_name"))
    settings = params.get("settings")
    if not isinstance(settings, dict) or not settings:
        raise ValueError("settings must be an object with at least one setting")
    _apply_modifier_settings(modifier, settings)
    _refresh()
    return {"name": obj.name, "modifier": _modifier_info(modifier)}


def remove_modifier(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    modifier = _modifier(obj, params.get("modifier_name"))
    removed = modifier.name
    obj.modifiers.remove(modifier)
    _refresh()
    return {"name": obj.name, "removed": removed}


def apply_modifier(params: dict[str, Any]) -> dict[str, Any]:
    obj = _object(_require_name(params.get("name")))
    modifier = _modifier(obj, params.get("modifier_name"))
    if obj.data is not None and obj.data.users > 1:
        raise ValueError(
            f"{obj.name} shares its mesh with {obj.data.users - 1} other object(s), "
            "so applying would change them too. Duplicate it without linked first."
        )
    applied = modifier.name
    _run_object_operator(obj, bpy.ops.object.modifier_apply, modifier=applied)
    _refresh()
    info = _object_info(obj)
    info["applied"] = applied
    return info


HANDLERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "ping": ping,
    "get_scene_info": get_scene_info,
    "get_object_info": get_object_info,
    "create_object": create_object,
    "set_transform": set_transform,
    "delete_object": delete_object,
    "set_material": set_material,
    "execute_python": execute_python,
    "get_viewport_screenshot": get_viewport_screenshot,
    "set_world_hdri": set_world_hdri,
    "import_blend_objects": import_blend_objects,
    "import_model_file": import_model_file,
    "create_texture_material": create_texture_material,
    "rename_object": rename_object,
    "duplicate_object": duplicate_object,
    "set_parent": set_parent,
    "create_collection": create_collection,
    "move_to_collection": move_to_collection,
    "set_shading": set_shading,
    "apply_transform": apply_transform,
    "add_modifier": add_modifier,
    "set_modifier": set_modifier,
    "remove_modifier": remove_modifier,
    "apply_modifier": apply_modifier,
}

# Commands that change the scene. Each success becomes one Ctrl+Z step.
MUTATING = frozenset(HANDLERS) - {
    "ping",
    "get_scene_info",
    "get_object_info",
    "get_viewport_screenshot",
}
