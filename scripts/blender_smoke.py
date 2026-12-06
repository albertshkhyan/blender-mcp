"""Scene and socket checks for the add-on. Run inside Blender, not pytest.

blender --background --factory-startup --python-exit-code 1 --python scripts/blender_smoke.py
"""

from __future__ import annotations

import json
import os
import socket
import stat
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addon"))

# The token file lives under the home folder. Keep the real one untouched.
SCRATCH = Path(tempfile.mkdtemp(prefix="blender-mcp-smoke-"))
os.environ["HOME"] = str(SCRATCH / "home")

import bpy  # noqa: E402
from mathutils import Euler  # noqa: E402

import blender_mcp  # noqa: E402
import blender_mcp.bridge as bridge  # noqa: E402

bridge.CACHE_ROOT = SCRATCH / "cache"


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
    assert {"PLAY", "CANCEL", "ERROR", "LOCKED", "UNLOCKED", "COPYDOWN"} <= icons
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


def _exchange(port: int, payload: bytes) -> list[bytes]:
    """Send payload, then read until Blender closes the connection."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(payload)
        received = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            received += chunk
    return received.splitlines()


def test_token_is_required() -> None:
    address = bridge.start_server("127.0.0.1", 0, allow_remote=False)
    port = int(address.rsplit(":", 1)[1])
    token_file = bridge.token_path(port)
    try:
        assert token_file.is_relative_to(SCRATCH)
        token = token_file.read_text(encoding="utf-8")
        assert token == bridge.server_token()
        assert len(token) >= 32
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(token_file.parent.stat().st_mode) == 0o700
        for command in (
            {"type": "ping", "params": {}},
            {"type": "ping", "params": {}, "token": "wrong"},
            {"type": "ping", "params": {}, "token": 7},
        ):
            lines = _exchange(port, (json.dumps(command) + "\n").encode())
            assert len(lines) == 1, lines
            assert b"unauthorized" in lines[0], lines
        assert bridge.token_matches(token, token)
        assert not bridge.token_matches(token[:-1], token)
        assert not bridge.token_matches(None, token)
        assert not bridge.token_matches("", "")
    finally:
        bridge.stop_server()
    assert not token_file.exists()
    assert bridge.server_token() == ""


def test_python_is_off_by_default() -> None:
    blender_mcp.register()
    try:
        assert not bridge.python_allowed()
        status = bridge.dispatch({"type": "ping", "params": {}})
        assert status["result"]["python_allowed"] is False
        refused = bridge.dispatch(
            {"type": "execute_python", "params": {"code": "result = 1"}}
        )
        assert refused["status"] == "error"
        assert "Allow Python" in refused["message"]
        bridge.set_python_allowed(True)
        ran = bridge.dispatch({"type": "execute_python", "params": {"code": "result = 1"}})
        assert ran["status"] == "success", ran
        assert bridge.dispatch({"type": "ping", "params": {}})["result"]["python_allowed"] is True
    finally:
        blender_mcp.unregister()
    assert not bridge.python_allowed()


def test_screenshot_needs_a_window() -> None:
    shot = bridge.dispatch({"type": "get_viewport_screenshot", "params": {}})
    assert shot["status"] == "error"
    assert "background mode" in shot["message"]
    bad = bridge.dispatch({"type": "get_viewport_screenshot", "params": {"max_size": 9999}})
    assert bad["status"] == "error"
    assert "max_size" in bad["message"]
    shading = bridge.dispatch({"type": "get_viewport_screenshot", "params": {"shading": "SHINY"}})
    assert shading["status"] == "error"
    assert "shading" in shading["message"]


def _ok(command: str, **params) -> dict:
    reply = bridge.dispatch({"type": command, "params": params})
    assert reply["status"] == "success", (command, params, reply)
    return reply["result"]


def _refused(command: str, needle: str, **params) -> str:
    reply = bridge.dispatch({"type": command, "params": params})
    assert reply["status"] == "error", (command, params, reply)
    assert needle in reply["message"], (needle, reply["message"])
    return reply["message"]


def _close(a, b, tolerance: float = 1e-4) -> bool:
    return all(abs(x - y) <= tolerance for x, y in zip(a, b, strict=True))


class Leftovers:
    """Remove whatever a check added, even when it fails halfway."""

    KINDS = ("objects", "collections", "meshes", "materials", "images")

    def __enter__(self) -> "Leftovers":
        self.before = {kind: set(getattr(bpy.data, kind).keys()) for kind in self.KINDS}
        return self

    def __exit__(self, *exc) -> bool:
        for kind in self.KINDS:
            data = getattr(bpy.data, kind)
            for name in set(data.keys()) - self.before[kind]:
                if name in data:
                    data.remove(data[name])
        return False


def test_undo_is_skipped_in_background() -> None:
    assert bridge._push_undo("MCP: smoke") is False
    assert "create_object" in bridge.MUTATING
    assert "apply_modifier" in bridge.MUTATING
    assert not {"ping", "get_scene_info", "get_object_info", "get_viewport_screenshot"} & bridge.MUTATING
    assert bridge.MUTATING <= set(bridge.HANDLERS)


def test_organize() -> None:
    with Leftovers():
        _ok("create_object", primitive="CUBE", name="SmokeOrg")
        renamed = _ok("rename_object", name="SmokeOrg", new_name="SmokeBox")
        assert renamed["name"] == "SmokeBox" and renamed["previous_name"] == "SmokeOrg"
        _refused("rename_object", "already exists", name="SmokeBox", new_name="Camera")
        _refused("rename_object", "not found", name="SmokeOrg", new_name="Other")

        linked = _ok("duplicate_object", name="SmokeBox", new_name="SmokeTwin", linked=True)
        assert linked["linked"] is True and linked["mesh_users"] == 2
        assert bpy.data.objects["SmokeTwin"].data == bpy.data.objects["SmokeBox"].data
        copy = _ok("duplicate_object", name="SmokeBox", new_name="SmokeCopy", location=[0, 4, 0])
        assert copy["location"] == [0, 4, 0]
        assert bpy.data.objects["SmokeCopy"].data != bpy.data.objects["SmokeBox"].data
        _refused("duplicate_object", "already exists", name="SmokeBox", new_name="SmokeCopy")
        assert set(bpy.data.objects["SmokeCopy"].users_collection) == set(
            bpy.data.objects["SmokeBox"].users_collection
        )

        _ok("set_transform", name="SmokeBox", location=[1, 2, 3], rotation=[0.3, 0, 0.5])
        _ok("create_object", primitive="CUBE", name="SmokeParent", location=[5, 0, 0], scale=[2, 2, 2])
        _ok("set_transform", name="SmokeParent", rotation=[0, 0, 1.2])
        bpy.context.view_layer.update()
        world = bpy.data.objects["SmokeBox"].matrix_world.copy()
        parented = _ok("set_parent", name="SmokeBox", parent="SmokeParent")
        assert parented["parent"] == "SmokeParent"
        assert _close(parented["world_location"], world.translation)
        assert not _close(parented["location"], world.translation)
        bpy.context.view_layer.update()
        assert _close(
            [v for row in bpy.data.objects["SmokeBox"].matrix_world for v in row],
            [v for row in world for v in row],
        )
        _refused("set_parent", "one of its children", name="SmokeParent", parent="SmokeBox")
        _refused("set_parent", "one of its children", name="SmokeBox", parent="SmokeBox")
        cleared = _ok("set_parent", name="SmokeBox")
        assert cleared["parent"] is None
        bpy.context.view_layer.update()
        assert _close(bpy.data.objects["SmokeBox"].matrix_world.translation, world.translation)

        made = _ok("create_collection", name="SmokeProps")
        assert made == {"collection": "SmokeProps", "parent": bpy.context.scene.collection.name}
        _ok("create_collection", name="SmokeSub", parent="SmokeProps")
        _refused("create_collection", "already exists", name="SmokeProps")
        _refused("create_collection", "not found", name="SmokeX", parent="Nowhere")
        moved = _ok("move_to_collection", names=["SmokeBox", "SmokeTwin"], collection="SmokeSub")
        assert moved["objects"] == ["SmokeBox", "SmokeTwin"]
        for name in ("SmokeBox", "SmokeTwin"):
            assert [c.name for c in bpy.data.objects[name].users_collection] == ["SmokeSub"]
        _ok("move_to_collection", names=["SmokeTwin"], collection=bpy.context.scene.collection.name)
        assert bpy.data.objects["SmokeTwin"].users_collection[0] == bpy.context.scene.collection
        _refused("move_to_collection", "names must be", names=[], collection="SmokeSub")
        _refused("move_to_collection", "not found", names=["SmokeBox"], collection="Nowhere")

        smooth = _ok("set_shading", name="SmokeCopy", smooth=True)
        assert smooth["smooth"] is True
        assert all(face.use_smooth for face in bpy.data.objects["SmokeCopy"].data.polygons)
        _ok("set_shading", name="SmokeCopy", smooth=False)
        assert not any(face.use_smooth for face in bpy.data.objects["SmokeCopy"].data.polygons)
        _refused("set_shading", "not a mesh", name="Light", smooth=True)
        _refused("set_shading", "true or false", name="SmokeCopy", smooth="yes")

        _ok("set_transform", name="SmokeCopy", scale=[2, 3, 4], rotation=[0, 0, 0.4])
        before = _ok("get_object_info", name="SmokeCopy")
        applied = _ok("apply_transform", name="SmokeCopy")
        assert applied["scale"] == [1, 1, 1]
        assert _close(applied["dimensions"], before["dimensions"])
        assert _close(applied["rotation"], before["rotation"])
        applied = _ok("apply_transform", name="SmokeCopy", rotation=True, scale=False)
        assert applied["rotation"] == [0, 0, 0]
        _refused("apply_transform", "shares its data", name="SmokeBox")
        _refused("apply_transform", "at least one", name="SmokeCopy", scale=False)


def test_modifiers() -> None:
    with Leftovers():
        _ok("create_object", primitive="CUBE", name="SmokeMod")
        bevel = _ok(
            "add_modifier",
            name="SmokeMod",
            modifier_type="bevel",
            settings={"width": 0.1, "segments": 3, "limit_method": "none"},
        )["modifier"]
        assert bevel["name"] == "Bevel" and bevel["type"] == "BEVEL"
        assert bevel["segments"] == 3 and abs(bevel["width"] - 0.1) < 1e-6
        assert bevel["limit_method"] == "NONE"
        listed = _ok("get_object_info", name="SmokeMod")["modifiers"]
        assert [item["name"] for item in listed] == ["Bevel"]

        changed = _ok("set_modifier", name="SmokeMod", modifier_name="Bevel", settings={"segments": 2})
        assert changed["modifier"]["segments"] == 2
        message = _refused("set_modifier", "no setting", name="SmokeMod", modifier_name="Bevel", settings={"nope": 1})
        assert "segments" in message
        _refused("set_modifier", "limit_method", name="SmokeMod", modifier_name="Bevel", settings={"limit_method": "WRONG"})
        _refused("set_modifier", "from 1 to 100", name="SmokeMod", modifier_name="Bevel", settings={"segments": 0})
        _refused("set_modifier", "at least one", name="SmokeMod", modifier_name="Bevel", settings={})
        _refused("set_modifier", "It has: Bevel", name="SmokeMod", modifier_name="Gone", settings={"segments": 2})

        _refused("add_modifier", "modifier_type must be", name="SmokeMod", modifier_type="DECIMATE")
        _refused("add_modifier", "cannot have modifiers", name="Light", modifier_type="BEVEL")
        _refused("add_modifier", "from 0 to 6", name="SmokeMod", modifier_type="SUBSURF", settings={"levels": 7})
        assert [m.name for m in bpy.data.objects["SmokeMod"].modifiers] == ["Bevel"]

        applied = _ok("apply_modifier", name="SmokeMod", modifier_name="Bevel")
        assert applied["applied"] == "Bevel"
        assert applied["vertices"] > 8
        assert "modifiers" not in applied
        vertices = applied["vertices"]

        _ok("add_modifier", name="SmokeMod", modifier_type="SUBSURF", modifier_name="Smooth", settings={"levels": 1})
        removed = _ok("remove_modifier", name="SmokeMod", modifier_name="Smooth")
        assert removed == {"name": "SmokeMod", "removed": "Smooth"}
        assert _ok("get_object_info", name="SmokeMod")["vertices"] == vertices

        _ok("create_object", primitive="SPHERE", name="SmokeCutter", location=[1, 0, 0])
        cut = _ok(
            "add_modifier",
            name="SmokeMod",
            modifier_type="BOOLEAN",
            settings={"object": "SmokeCutter", "operation": "difference", "solver": "EXACT"},
        )["modifier"]
        assert cut["object"] == "SmokeCutter" and cut["operation"] == "DIFFERENCE"
        mirror = _ok(
            "add_modifier",
            name="SmokeMod",
            modifier_type="MIRROR",
            settings={"use_axis": [True, True, False], "mirror_object": "SmokeCutter"},
        )["modifier"]
        assert mirror["use_axis"] == [True, True, False] and mirror["mirror_object"] == "SmokeCutter"
        array = _ok(
            "add_modifier",
            name="SmokeMod",
            modifier_type="ARRAY",
            settings={"count": 3, "relative_offset_displace": [1.5, 0, 0]},
        )["modifier"]
        assert array["count"] == 3 and array["relative_offset_displace"] == [1.5, 0, 0]
        _refused("add_modifier", "3 true/false", name="SmokeMod", modifier_type="MIRROR", settings={"use_axis": [1, 0, 0]})
        _ok("add_modifier", name="SmokeMod", modifier_type="SOLIDIFY", settings={"thickness": 0.05})
        _ok("add_modifier", name="SmokeMod", modifier_type="WELD", settings={"mode": "CONNECTED"})
        names = [item["name"] for item in _ok("get_object_info", name="SmokeMod")["modifiers"]]
        assert names == ["Boolean", "Mirror", "Array", "Solidify", "Weld"]

        _ok("duplicate_object", name="SmokeMod", new_name="SmokeModTwin", linked=True)
        _refused("apply_modifier", "shares its mesh", name="SmokeMod", modifier_name="Weld")


def _write_model(path: Path) -> None:
    """A model whose box runs from (-1, -1, 2) to (1, 1, 6), with an empty child."""

    path.parent.mkdir(parents=True, exist_ok=True)
    corners = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (2, 6)]
    mesh = bpy.data.meshes.new("SmokeSizedMesh")
    mesh.from_pydata(corners, [], [])
    body = bpy.data.objects.new("SmokeSizedBody", mesh)
    marker = bpy.data.objects.new("SmokeSizedMarker", None)
    marker.parent = body
    marker.location = (0, 0, 10)
    source = bpy.data.collections.new("smoke_sized")
    source.objects.link(body)
    source.objects.link(marker)
    bpy.data.libraries.write(str(path), {source}, path_remap="RELATIVE")
    bpy.data.objects.remove(marker)
    bpy.data.objects.remove(body)
    bpy.data.collections.remove(source)
    bpy.data.meshes.remove(mesh)


def _imported_bounds(result: dict):
    objects = [bpy.data.objects[name] for name in result["objects"]]
    low, high = bridge._world_bounds(objects)
    return low, high


def test_import_sizing() -> None:
    path = bridge.CACHE_ROOT / "polyhaven" / "models" / "smoke_sized" / "1k" / "smoke_sized_1k.blend"
    _write_model(path)
    with Leftovers():
        sized = _ok("import_blend_objects", path=str(path), name="smoke_sized", target_size=1.0, location=[3, 1, 0])
        low, high = _imported_bounds(sized)
        assert _close(high - low, (0.5, 0.5, 1.0)), (low, high)
        assert _close(((low.x + high.x) / 2, (low.y + high.y) / 2, low.z), (3, 1, 0)), (low, high)
        marker = next(name for name in sized["objects"] if name.startswith("SmokeSizedMarker"))
        assert tuple(bpy.data.objects[marker].location) == (0, 0, 10)

    with Leftovers():
        floor = _ok("import_blend_objects", path=str(path), name="smoke_sized", target_size=2.0)
        low, high = _imported_bounds(floor)
        assert _close(high - low, (1, 1, 2)) and _close((low.x, low.y, low.z), (-0.5, -0.5, 0)), (low, high)

    with Leftovers():
        moved = _ok("import_blend_objects", path=str(path), name="smoke_sized", location=[0, 0, 1])
        low, high = _imported_bounds(moved)
        assert _close(high - low, (2, 2, 4)) and abs(low.z - 1) < 1e-4, (low, high)

    with Leftovers():
        objects_before = set(bpy.data.objects.keys())
        _refused("import_blend_objects", "target_size", path=str(path), name="smoke_sized", target_size=0)
        _refused("import_blend_objects", "location", path=str(path), name="smoke_sized", location=[1, 2])
        assert set(bpy.data.objects.keys()) == objects_before


def test_rotation_modes() -> None:
    """Rotation reads and writes XYZ Euler whatever mode the object stores.

    glTF imports store quaternions; Blender ignores rotation_euler then.
    """

    wanted = (0.3, -0.2, 1.1)
    expected = Euler(wanted, "XYZ").to_matrix()
    with Leftovers():
        for mode in ("QUATERNION", "AXIS_ANGLE", "ZXY", "XYZ"):
            obj = bpy.data.objects[_ok("create_object", primitive="CUBE", name=f"SmokeRot{mode}")["name"]]
            obj.rotation_mode = mode
            moved = _ok("set_transform", name=obj.name, rotation=list(wanted))
            bpy.context.view_layer.update()
            actual = obj.matrix_world.to_3x3().normalized()
            assert all(_close(row, want) for row, want in zip(actual, expected, strict=True)), (mode, actual)
            assert moved["rotation_mode"] == mode, moved
            assert _close(moved["rotation"], wanted), (mode, moved["rotation"])
            assert _close(_ok("get_object_info", name=obj.name)["rotation"], wanted), mode


def _export_sample(folder: Path) -> dict[str, Path]:
    """A 2 x 4 x 1 m textured box written in every format import_model_file reads."""

    folder.mkdir(parents=True, exist_ok=True)
    texture = folder / "smoke_tex.png"
    _save_image(texture, "SmokeTex", "PNG")
    box = bpy.data.objects[_ok("create_object", primitive="CUBE", name="SmokeExport", location=[5, 5, 3], scale=[1, 2, 0.5])["name"]]
    _ok("create_texture_material", name="smoke_tex", maps={"base_color": str(texture)}, object_name=box.name)
    bridge._activate(box)
    files = {suffix: folder / f"sample{suffix}" for suffix in (".glb", ".fbx", ".obj", ".stl", ".ply", ".usdc", ".usda", ".usdz")}
    files[".gltf"] = folder / "separate" / "sample.gltf"
    files[".gltf"].parent.mkdir()
    bpy.ops.export_scene.gltf(filepath=str(files[".glb"]), export_format="GLB", use_selection=True)
    bpy.ops.export_scene.gltf(filepath=str(files[".gltf"]), export_format="GLTF_SEPARATE", use_selection=True)
    bpy.ops.export_scene.fbx(filepath=str(files[".fbx"]), use_selection=True)
    bpy.ops.wm.obj_export(filepath=str(files[".obj"]), export_selected_objects=True)
    bpy.ops.wm.stl_export(filepath=str(files[".stl"]), export_selected_objects=True)
    bpy.ops.wm.ply_export(filepath=str(files[".ply"]), export_selected_objects=True)
    for suffix in (".usdc", ".usda", ".usdz"):
        bpy.ops.wm.usd_export(filepath=str(files[suffix]), selected_objects_only=True)
    # A .usd file holds either encoding.
    files[".usd"] = files[".usdc"].with_suffix(".usd")
    files[".usd"].write_bytes(files[".usdc"].read_bytes())
    for path in files.values():
        assert path.is_file(), path
    assert (files[".gltf"].parent / "sample.bin").is_file()
    return files


def test_model_files() -> None:
    folder = bridge.CACHE_ROOT / "imports" / "smoke"
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    with Leftovers():
        files = _export_sample(folder)
        active_before = view_layer.active_layer_collection.collection
        for suffix, path in sorted(files.items()):
            name = f"smoke{suffix}"
            made = _ok("import_model_file", path=str(path), name=name, target_size=2.0, location=[1, 2, 0])
            collection = bpy.data.collections[made["collection"]]
            assert collection.name in scene.collection.children, (suffix, made)
            objects = [bpy.data.objects[item] for item in made["objects"]]
            assert objects and all(obj in collection.all_objects[:] for obj in objects), (suffix, made)
            assert all(obj not in scene.collection.objects[:] for obj in objects), suffix
            assert name in made["objects"] and bpy.data.objects[name].type == "MESH", (suffix, made)
            low, high = bridge._world_bounds(objects)
            assert _close(high - low, (1, 2, 0.5), 1e-3), (suffix, low, high)
            assert _close(made["size"], (1, 2, 0.5), 1e-3), (suffix, made)
            assert _close(((low.x + high.x) / 2, (low.y + high.y) / 2, low.z), (1, 2, 0), 1e-3), (suffix, low)
            assert made["polygons"] >= 6, (suffix, made)
            assert view_layer.active_layer_collection.collection == active_before, suffix
            if suffix not in {".stl", ".ply"}:
                assert bpy.data.objects[name].active_material is not None, suffix
                assert "warning" not in made, (suffix, made)

        # Without a location the model keeps its place and stands on the floor.
        kept = _ok("import_model_file", path=str(files[".glb"]), name="smoke_floor")
        low, high = bridge._world_bounds([bpy.data.objects[item] for item in kept["objects"]])
        assert _close(high - low, (2, 4, 1), 1e-3) and _close((low.x, low.y, low.z), (4, 3, 0), 1e-3), (low, high)

        # glTF stores a quaternion. Rotation still works through set_transform.
        imported = bpy.data.objects["smoke_floor"]
        assert imported.rotation_mode == "QUATERNION"
        _ok("set_transform", name="smoke_floor", rotation=[0, 0, 1.5708])
        bpy.context.view_layer.update()
        assert abs(imported.dimensions.x - 2) < 1e-3 and abs(high.y - low.y - 4) < 1e-3
        turned = bridge._world_bounds([imported])
        assert _close(turned[1] - turned[0], (4, 2, 1), 1e-3), turned

        # A texture that cannot be found is reported.
        lonely = folder / "lonely"
        lonely.mkdir()
        (lonely / "sample.obj").write_bytes((folder / "sample.obj").read_bytes())
        lines = (folder / "sample.mtl").read_text().splitlines()
        assert any(line.startswith("map_Kd ") for line in lines), lines
        lines = ["map_Kd smoke_missing.png" if line.startswith("map_Kd ") else line for line in lines]
        (lonely / "sample.mtl").write_text("\n".join(lines) + "\n")
        warned = _ok("import_model_file", path=str(lonely / "sample.obj"), name="smoke_lonely")
        assert "smoke_missing.png" in warned.get("warning", ""), warned

        # A USD dome light leaves the scene's world alone.
        dome = folder / "dome.usda"
        dome.write_text(
            '#usda 1.0\n(\n    upAxis = "Z"\n)\n\n'
            'def Xform "root"\n{\n'
            '    def Mesh "tri"\n    {\n'
            "        int[] faceVertexCounts = [3]\n"
            "        int[] faceVertexIndices = [0, 1, 2]\n"
            "        point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]\n    }\n"
            '    def DomeLight "sky"\n    {\n'
            "        float inputs:intensity = 2\n"
            "        color3f inputs:color = (1, 0.5, 0.2)\n    }\n}\n"
        )
        world = scene.world
        background = next(node for node in bridge._node_tree(world).nodes if node.type == "BACKGROUND")
        world_before = (tuple(background.inputs["Color"].default_value), background.inputs["Strength"].default_value)
        _ok("import_model_file", path=str(dome), name="smoke_dome")
        assert scene.world == world
        assert (tuple(background.inputs["Color"].default_value), background.inputs["Strength"].default_value) == world_before

        # Refusals leave nothing behind.
        broken = folder / "broken.glb"
        broken.write_bytes(b"not a model")
        outside = SCRATCH / "outside.glb"
        outside.write_bytes(files[".glb"].read_bytes())
        objects_before = set(bpy.data.objects.keys())
        collections_before = set(bpy.data.collections.keys())
        _refused("import_model_file", "could not import broken.glb", path=str(broken), name="x")
        _refused("import_model_file", "only files under", path=str(outside), name="x")
        _refused("import_model_file", "expected a", path=str(folder / "smoke_tex.png"), name="x")
        _refused("import_model_file", "target_size", path=str(files[".glb"]), name="x", target_size=0)
        _refused("import_model_file", "location", path=str(files[".glb"]), name="x", location=[1, 2])
        _refused("import_model_file", "name", path=str(files[".glb"]))
        assert set(bpy.data.objects.keys()) == objects_before
        assert set(bpy.data.collections.keys()) == collections_before
        assert view_layer.active_layer_collection.collection == active_before


def _save_image(path: Path, name: str, file_format: str, float_buffer: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = bpy.data.images.new(name, 8, 4, float_buffer=float_buffer)
    image.pixels = [0.5] * (8 * 4 * 4)
    image.filepath_raw = str(path)
    image.file_format = file_format
    image.save()
    bpy.data.images.remove(image)


def test_asset_imports() -> None:
    cache = bridge.CACHE_ROOT / "polyhaven"
    scene = bpy.context.scene
    original_world = scene.world
    before = {
        "objects": set(bpy.data.objects.keys()),
        "collections": set(bpy.data.collections.keys()),
        "materials": set(bpy.data.materials.keys()),
        "worlds": set(bpy.data.worlds.keys()),
        "images": set(bpy.data.images.keys()),
        "meshes": set(bpy.data.meshes.keys()),
    }
    try:
        # HDRI
        hdr = cache / "hdris" / "smoke_sky" / "1k" / "smoke_sky_1k.hdr"
        _save_image(hdr, "SmokeSky", "HDR", float_buffer=True)
        world = bridge.dispatch(
            {"type": "set_world_hdri", "params": {"path": str(hdr), "name": "smoke_sky"}}
        )
        assert world["status"] == "success", world
        assert scene.world.name == world["result"]["world"] == "smoke_sky_mcp"
        assert world["result"]["previous_world"] == original_world.name
        assert original_world.use_fake_user
        environment = next(
            node for node in scene.world.node_tree.nodes if node.type == "TEX_ENVIRONMENT"
        )
        assert Path(bpy.path.abspath(environment.image.filepath)).resolve() == hdr.resolve()
        output = next(node for node in scene.world.node_tree.nodes if node.type == "OUTPUT_WORLD")
        assert output.inputs["Surface"].is_linked

        # Model: a .blend with a textured mesh and a camera, like a Poly Haven model.
        model_dir = cache / "models" / "smoke_model" / "1k"
        texture = model_dir / "textures" / "smoke_model_diff_1k.png"
        _save_image(texture, "SmokeModelDiff", "PNG")
        mesh = bpy.data.meshes.new("SmokeModelMesh")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        material = bpy.data.materials.new("SmokeModelMaterial")
        tree = bridge._node_tree(material)
        image_node = tree.nodes.new("ShaderNodeTexImage")
        image_node.image = bpy.data.images.load(str(texture))
        mesh.materials.append(material)
        part = bpy.data.objects.new("SmokeModelPart", mesh)
        camera = bpy.data.objects.new("SmokeModelCamera", bpy.data.cameras.new("SmokeCam"))
        # Poly Haven files can hold stray objects that are in no collection.
        orphan = bpy.data.objects.new("SmokeModelOrphan", mesh)
        source = bpy.data.collections.new("smoke_model")
        source.objects.link(part)
        source.objects.link(camera)
        blend = model_dir / "smoke_model_1k.blend"
        bpy.data.libraries.write(str(blend), {source, orphan}, path_remap="RELATIVE")
        loose_part = bpy.data.objects.new("SmokeLoosePart", mesh)
        loose_blend = model_dir / "smoke_loose_1k.blend"
        bpy.data.libraries.write(str(loose_blend), {loose_part}, path_remap="RELATIVE")
        source_image = image_node.image
        for item in (part, camera, orphan, loose_part):
            bpy.data.objects.remove(item)
        bpy.data.collections.remove(source)
        bpy.data.meshes.remove(mesh)
        bpy.data.materials.remove(material)
        bpy.data.images.remove(source_image)
        imported = bridge.dispatch(
            {"type": "import_blend_objects", "params": {"path": str(blend), "name": "smoke_model"}}
        )
        assert imported["status"] == "success", imported
        assert imported["result"]["objects"] == ["SmokeModelPart"]
        assert imported["result"]["collections"] == ["smoke_model"]
        assert "smoke_model" in scene.collection.children
        assert "SmokeModelCamera" not in bpy.data.objects
        assert "SmokeModelOrphan" not in bpy.data.objects
        loose = bridge.dispatch(
            {"type": "import_blend_objects", "params": {"path": str(loose_blend), "name": "smoke_loose"}}
        )
        assert loose["status"] == "success", loose
        assert loose["result"] == {
            "collections": ["smoke_loose"],
            "objects": ["SmokeLoosePart"],
            "object_count": 1,
        }
        appended = bpy.data.objects["SmokeModelPart"].material_slots[0].material
        appended_image = next(
            node.image for node in appended.node_tree.nodes if node.type == "TEX_IMAGE"
        )
        assert Path(bpy.path.abspath(appended_image.filepath)).resolve() == texture.resolve()

        # Texture material on an object.
        maps = {}
        for role, stem in (("base_color", "diff"), ("roughness", "rough"), ("normal", "nor_gl")):
            path = cache / "textures" / "smoke_rock" / "1k" / f"smoke_rock_{stem}_1k.png"
            _save_image(path, f"SmokeRock{stem}", "PNG")
            maps[role] = str(path)
        target = bridge.dispatch(
            {"type": "create_object", "params": {"primitive": "PLANE", "name": "SmokeRockPlane"}}
        )
        assert target["status"] == "success", target
        made = bridge.dispatch(
            {
                "type": "create_texture_material",
                "params": {"name": "smoke_rock", "maps": maps, "object_name": "SmokeRockPlane"},
            }
        )
        assert made["status"] == "success", made
        rock = bpy.data.materials[made["result"]["material"]]
        assert bpy.data.objects["SmokeRockPlane"].data.materials[0] == rock
        principled = next(node for node in rock.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        for socket_name in ("Base Color", "Roughness", "Normal"):
            assert principled.inputs[socket_name].is_linked, socket_name
        colorspaces = {
            node.image.name: node.image.colorspace_settings.name
            for node in rock.node_tree.nodes
            if node.type == "TEX_IMAGE"
        }
        assert colorspaces["smoke_rock_rough_1k.png"] == "Non-Color"
        assert colorspaces["smoke_rock_diff_1k.png"] != "Non-Color"
        assert "warning" not in made["result"]

        bare = bpy.data.objects.new("SmokeNoUV", bpy.data.meshes.new("SmokeNoUV"))
        bare.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        scene.collection.objects.link(bare)
        warned = bridge.dispatch(
            {
                "type": "create_texture_material",
                "params": {"name": "smoke_rock", "maps": maps, "object_name": "SmokeNoUV"},
            }
        )
        assert warned["status"] == "success", warned
        assert "no UV map" in warned["result"]["warning"]

        # Refusals.
        outside = SCRATCH / "outside.hdr"
        _save_image(outside, "SmokeOutside", "HDR", float_buffer=True)
        for command, params in (
            ("set_world_hdri", {"path": str(outside), "name": "x"}),
            ("set_world_hdri", {"path": str(cache / ".." / ".." / "outside.hdr"), "name": "x"}),
            ("import_blend_objects", {"path": str(hdr), "name": "x"}),
            ("create_texture_material", {"name": "x", "maps": {"base_color": maps["base_color"], "bump": "x"}}),
            ("set_world_hdri", {"path": str(cache / "missing.hdr"), "name": "x"}),
        ):
            refused = bridge.dispatch({"type": command, "params": params})
            assert refused["status"] == "error", (command, params, refused)
    finally:
        scene.world = original_world
        original_world.use_fake_user = False
        for name in set(bpy.data.objects.keys()) - before["objects"]:
            bpy.data.objects.remove(bpy.data.objects[name])
        for kind in ("collections", "materials", "worlds", "images", "meshes"):
            data = getattr(bpy.data, kind)
            for name in set(data.keys()) - before[kind]:
                data.remove(data[name])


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
    bridge.set_python_allowed(True)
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
            uvs = bpy.data.objects[f"Smoke{primitive}"].data.uv_layers.active
            assert uvs is not None, primitive
            spread = {tuple(round(value, 3) for value in loop.uv) for loop in uvs.data}
            assert len(spread) >= 4, (primitive, spread)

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
        bridge.set_python_allowed(False)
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
    check("token_is_required", test_token_is_required)
    check("http_request_is_dropped", test_http_request_is_dropped)
    check("python_is_off_by_default", test_python_is_off_by_default)
    check("screenshot_needs_a_window", test_screenshot_needs_a_window)
    check("other_scenes_are_hidden", test_other_scenes_are_hidden)
    check("asset_imports", test_asset_imports)
    check("undo_is_skipped_in_background", test_undo_is_skipped_in_background)
    check("organize", test_organize)
    check("modifiers", test_modifiers)
    check("import_sizing", test_import_sizing)
    check("rotation_modes", test_rotation_modes)
    check("model_files", test_model_files)
    check("commands", test_commands)
    if FAILURES:
        raise RuntimeError(f"smoke test failed: {', '.join(FAILURES)}")
    print("BLENDER_SMOKE_OK")


if __name__ == "__main__":
    main()
