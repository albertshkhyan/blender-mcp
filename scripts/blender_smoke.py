"""Scene and socket checks for the add-on. Run inside Blender, not pytest.

blender --background --factory-startup --python-exit-code 1 --python scripts/blender_smoke.py
"""

from __future__ import annotations

import socket
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addon"))

import bpy  # noqa: E402

import blender_mcp  # noqa: E402
import blender_mcp.bridge as bridge  # noqa: E402


FAILURES: list[str] = []


def check(name: str, fn) -> None:
    try:
        fn()
    except Exception:
        FAILURES.append(name)
        print(f"FAIL {name}")
        traceback.print_exc()
        return
    print(f"PASS {name}")


def test_framing() -> None:
    pending = bytearray(b'{"type":"ping"}\n{"type":')
    lines = bridge.extract_lines(pending)
    assert lines == [b'{"type":"ping"}']
    assert bytes(pending) == b'{"type":'
    command = bridge.parse_command(lines[0])
    assert command["type"] == "ping"
    try:
        bridge.parse_command(b"[1]")
    except ValueError as exc:
        assert "JSON object" in str(exc)
    else:
        raise AssertionError("expected a JSON object error")


def test_bind_policy() -> None:
    assert bridge.is_loopback("127.0.0.1")
    assert bridge.is_loopback("127.8.8.8")
    assert bridge.is_loopback("::1")
    assert bridge.is_loopback("localhost")
    assert not bridge.is_loopback("0.0.0.0")
    assert not bridge.is_loopback("192.168.1.9")
    try:
        bridge.ensure_bind_allowed("0.0.0.0", allow_remote=False)
    except ValueError as exc:
        assert "Allow Remote" in str(exc)
    else:
        raise AssertionError("expected remote bind to be refused")
    assert bridge.ensure_bind_allowed("0.0.0.0", allow_remote=True) == "0.0.0.0"


def test_register_and_socket() -> None:
    assert bpy.app.background
    assert not bridge.server_is_running()
    blender_mcp.register()
    assert hasattr(bpy.types, "BLENDERMCP_PT_panel")
    icons = {
        item.identifier
        for item in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items
    }
    assert {"PLAY", "CANCEL", "ERROR"} <= icons
    address = bridge.start_server("127.0.0.1", 0, allow_remote=False)
    try:
        assert bridge.server_is_running()
        host, port_text = address.rsplit(":", 1)
        assert host == "127.0.0.1"
        with socket.create_connection((host, int(port_text)), timeout=2):
            pass
    finally:
        blender_mcp.unregister()
    assert not bridge.server_is_running()


def test_http_request_is_dropped() -> None:
    # A web page can POST to 127.0.0.1. The add-on must drop the connection
    # at the request line, before the body can carry a command.
    address = bridge.start_server("127.0.0.1", 0, allow_remote=False)
    try:
        host, port_text = address.rsplit(":", 1)
        request = (
            b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: text/plain\r\n\r\n"
            b'{"type":"execute_python","params":{"code":"result = 1"}}\n'
        )
        with socket.create_connection((host, int(port_text)), timeout=5) as sock:
            sock.sendall(request)
            received = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                received += chunk
        lines = received.splitlines()
        assert len(lines) == 1, lines
        assert b'"status":"error"' in lines[0], lines
    finally:
        bridge.stop_server()


def test_other_scenes_are_hidden() -> None:
    other = bpy.data.scenes.new("SmokeOtherScene")
    hidden = bpy.data.objects.new("SmokeHidden", None)
    other.collection.objects.link(hidden)
    try:
        scene = bridge.dispatch({"type": "get_scene_info", "params": {}})
        assert scene["status"] == "success"
        names = {item["name"] for item in scene["result"]["objects"]}
        assert "SmokeHidden" not in names
        assert scene["result"]["object_count"] == len(names)
        for command in ("get_object_info", "delete_object"):
            result = bridge.dispatch({"type": command, "params": {"name": "SmokeHidden"}})
            assert result["status"] == "error", result
            assert "not found" in result["message"]
        assert "SmokeHidden" in bpy.data.objects
    finally:
        bpy.data.objects.remove(hidden)
        bpy.data.scenes.remove(other)


def test_commands() -> None:
    original = {obj.name for obj in bpy.data.objects}
    created: list[str] = []
    try:
        status = bridge.dispatch({"type": "ping", "params": {}})
        assert status["status"] == "success"
        assert status["result"]["ok"] is True
        assert "5." in status["result"]["blender_version"] or status["result"]["blender_version"]

        scene = bridge.dispatch({"type": "get_scene_info", "params": {}})
        assert scene["status"] == "success"
        assert scene["result"]["object_count"] >= 3
        assert scene["result"]["truncated"] is False
        names = {item["name"] for item in scene["result"]["objects"]}
        assert {"Camera", "Cube", "Light"} <= names

        for primitive, minimum_vertices in (
            ("CUBE", 8),
            ("SPHERE", 16),
            ("CYLINDER", 16),
            ("CONE", 16),
            ("PLANE", 4),
        ):
            result = bridge.dispatch(
                {
                    "type": "create_object",
                    "params": {"primitive": primitive, "name": f"Smoke{primitive}"},
                }
            )
            assert result["status"] == "success", result
            created.append(result["result"]["name"])
            assert result["result"]["name"] == f"Smoke{primitive}"
            assert result["result"]["primitive"] == primitive
            assert result["result"]["vertices"] >= minimum_vertices

        duplicate = bridge.dispatch(
            {"type": "create_object", "params": {"primitive": "cube", "name": "SmokeCUBE"}}
        )
        assert duplicate["status"] == "error"
        assert "already exists" in duplicate["message"]

        first = bridge.dispatch({"type": "create_object", "params": {"primitive": "CUBE"}})
        second = bridge.dispatch({"type": "create_object", "params": {"primitive": "CUBE"}})
        assert first["status"] == "success"
        assert second["status"] == "success"
        assert first["result"]["name"] != second["result"]["name"]
        created.extend([first["result"]["name"], second["result"]["name"]])

        moved = bridge.dispatch(
            {
                "type": "set_transform",
                "params": {"name": "SmokeCUBE", "location": [1, 2, 3], "scale": [2, 2, 2]},
            }
        )
        assert moved["status"] == "success"
        assert moved["result"]["location"] == [1, 2, 3]
        assert moved["result"]["scale"] == [2, 2, 2]
        assert all(abs(value - 4) < 1e-5 for value in moved["result"]["dimensions"])

        colored = bridge.dispatch(
            {"type": "set_material", "params": {"name": "SmokeCUBE", "color": [1, 0, 0]}}
        )
        assert colored["status"] == "success"
        assert colored["result"]["color"] == [1, 0, 0, 1]
        material = bpy.data.materials["SmokeCUBE_mcp"]
        principled = next(
            node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"
        )
        assert list(principled.inputs["Base Color"].default_value)[:3] == [1, 0, 0]

        info = bridge.dispatch({"type": "get_object_info", "params": {"name": "SmokeCUBE"}})
        assert info["status"] == "success"
        assert info["result"]["vertices"] == 8

        ran = bridge.dispatch(
            {
                "type": "execute_python",
                "params": {"code": "print('hello')\nresult = bpy.data.objects['SmokeCUBE'].location.x"},
            }
        )
        assert ran["status"] == "success", ran
        assert ran["result"]["stdout"] == "hello\n"
        assert ran["result"]["result"] == 1

        broken = bridge.dispatch(
            {"type": "execute_python", "params": {"code": "print("}}
        )
        assert broken["status"] == "error"
        assert "SyntaxError" in broken["message"]
        still = bridge.dispatch({"type": "ping", "params": {}})
        assert still["status"] == "success"

        missing = bridge.dispatch({"type": "get_object_info", "params": {"name": "NotThere"}})
        assert missing["status"] == "error"
        assert "not found" in missing["message"]

        light = bridge.dispatch(
            {"type": "set_material", "params": {"name": "Light", "color": [1, 1, 1]}}
        )
        assert light["status"] == "error"
        assert "cannot have a material" in light["message"]

        removed = bridge.dispatch({"type": "delete_object", "params": {"name": "SmokeCUBE"}})
        assert removed["status"] == "success"
        created.remove("SmokeCUBE")
        gone = bridge.dispatch({"type": "get_object_info", "params": {"name": "SmokeCUBE"}})
        assert gone["status"] == "error"
        assert "SmokeCUBE_mcp" not in bpy.data.materials
    finally:
        for name in created:
            obj = bpy.data.objects.get(name)
            if obj is not None:
                bridge.dispatch({"type": "delete_object", "params": {"name": name}})
        leftover = {obj.name for obj in bpy.data.objects} - original
        if leftover:
            raise AssertionError(f"smoke test left objects behind: {sorted(leftover)}")


def main() -> None:
    check("framing", test_framing)
    check("bind_policy", test_bind_policy)
    check("register_and_socket", test_register_and_socket)
    check("http_request_is_dropped", test_http_request_is_dropped)
    check("other_scenes_are_hidden", test_other_scenes_are_hidden)
    check("commands", test_commands)
    if FAILURES:
        raise RuntimeError(f"smoke test failed: {', '.join(FAILURES)}")
    print("BLENDER_SMOKE_OK")


if __name__ == "__main__":
    main()
