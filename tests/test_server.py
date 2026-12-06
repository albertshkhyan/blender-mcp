import asyncio
import base64

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import blender_mcp.server as server
from blender_mcp.protocol import MAX_CODE_CHARS


def test_defaults_to_localhost_and_standard_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BLENDER_HOST", raising=False)
    monkeypatch.delenv("BLENDER_PORT", raising=False)
    args = server.parse_args([])
    assert args.host == "127.0.0.1"
    assert args.port == 9876


def test_flags_override_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLENDER_HOST", "localhost")
    monkeypatch.setenv("BLENDER_PORT", "9999")
    args = server.parse_args(["--host", "127.0.0.1", "--port", "9776"])
    assert args.host == "127.0.0.1"
    assert args.port == 9776


def test_environment_is_used_when_flags_are_omitted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLENDER_HOST", "localhost")
    monkeypatch.setenv("BLENDER_PORT", "9999")
    args = server.parse_args([])
    assert args.host == "localhost"
    assert args.port == 9999


def test_token_comes_only_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BLENDER_MCP_TOKEN", raising=False)
    assert server.parse_args([]).token is None
    monkeypatch.setenv("BLENDER_MCP_TOKEN", "  abc  ")
    assert server.parse_args([]).token == "abc"
    with pytest.raises(SystemExit):
        server.parse_args(["--token", "abc"])


def test_invalid_port_is_rejected() -> None:
    with pytest.raises(SystemExit):
        server.parse_args(["--port", "0"])


def test_invalid_environment_port_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLENDER_PORT", "nope")
    with pytest.raises(SystemExit):
        server.parse_args([])


def test_help_exits_cleanly() -> None:
    with pytest.raises(SystemExit) as caught:
        server.parse_args(["--help"])
    assert caught.value.code == 0


def test_tools_are_registered() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    assert {tool.name for tool in tools} == {
        "get_blender_status",
        "get_scene_info",
        "get_object_info",
        "create_object",
        "set_transform",
        "delete_object",
        "set_material",
        "execute_python",
        "get_viewport_screenshot",
        "search_polyhaven",
        "import_polyhaven",
        "import_file",
        "rename_object",
        "duplicate_object",
        "set_parent",
        "create_collection",
        "move_to_collection",
        "set_shading",
        "apply_transform",
        "add_modifier",
        "set_modifier",
        "remove_modifier",
        "apply_modifier",
    }


def test_create_object_omits_unset_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, object] = {}

    class FakeClient:
        def send(self, command_type: str, params: dict[str, object] | None = None) -> dict[str, str]:
            sent["command"] = command_type
            sent["params"] = params or {}
            return {"name": "Box"}

    monkeypatch.setattr(server, "_client", FakeClient())
    assert server.create_object("CUBE", name="Box") == {"name": "Box"}
    assert sent == {"command": "create_object", "params": {"primitive": "CUBE", "name": "Box"}}


def test_execute_python_rejects_oversized_source() -> None:
    with pytest.raises(ValueError, match="characters"):
        server.execute_python("x" * (MAX_CODE_CHARS + 1))


def _schema(tool_name: str) -> dict:
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    return tools[tool_name].input_schema


def test_vector_schema_asks_for_three_numbers() -> None:
    location = _schema("create_object")["properties"]["location"]
    array = next(option for option in location["anyOf"] if option.get("type") == "array")
    assert array["minItems"] == 3
    assert array["maxItems"] == 3


def test_color_schema_bounds_each_channel() -> None:
    color = _schema("set_material")["properties"]["color"]
    assert (color["minItems"], color["maxItems"]) == (3, 4)
    assert (color["items"]["minimum"], color["items"]["maximum"]) == (0, 1)


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("set_transform", {"name": "Cube", "location": [1, 2]}),
        ("create_object", {"primitive": "CUBE", "scale": [1, 1, 1, 1]}),
        ("set_material", {"name": "Cube", "color": [2, 0, 0]}),
        ("move_to_collection", {"names": [], "collection": "Props"}),
        ("move_to_collection", {"names": ["A"] * 201, "collection": "Props"}),
        ("add_modifier", {"name": "Cube", "modifier_type": "DECIMATE"}),
        ("get_viewport_screenshot", {"shading": "SHINY"}),
        ("import_polyhaven", {"asset_id": "chair", "asset_type": "models", "target_size": 0}),
        ("import_polyhaven", {"asset_id": "chair", "asset_type": "models", "location": [0, 0]}),
        ("import_file", {"path": "/m/chair.glb", "target_size": 0}),
        ("import_file", {"path": "/m/chair.glb", "location": [0, 0]}),
        ("import_file", {"path": "/m/notes.txt"}),
        ("import_file", {"path": "chair.glb"}),
    ],
)
def test_bad_arguments_never_reach_blender(
    monkeypatch: pytest.MonkeyPatch, tool_name: str, arguments: dict
) -> None:
    class FailingClient:
        def send(self, command_type: str, params: dict | None = None) -> None:
            raise AssertionError(f"{command_type} should not have been sent")

    monkeypatch.setattr(server, "_client", FailingClient())
    with pytest.raises(ToolError):
        asyncio.run(server.mcp.call_tool(tool_name, arguments))


class RecordingClient:
    def __init__(self, result: object) -> None:
        self.result = result
        self.sent: list[tuple[str, dict]] = []

    def send(self, command_type: str, params: dict | None = None) -> object:
        self.sent.append((command_type, params or {}))
        return self.result


def test_screenshot_returns_jpeg_image_content(monkeypatch: pytest.MonkeyPatch) -> None:
    jpeg = b"\xff\xd8\xff\xe0fake-jpeg"
    client = RecordingClient(
        {"format": "jpeg", "width": 4, "height": 2, "data": base64.b64encode(jpeg).decode()}
    )
    monkeypatch.setattr(server, "_client", client)
    result = asyncio.run(server.mcp.call_tool("get_viewport_screenshot", {"max_size": 512}))
    image = result.content[0]
    assert image.type == "image"
    assert image.mime_type == "image/jpeg"
    assert base64.b64decode(image.data) == jpeg
    assert client.sent == [("get_viewport_screenshot", {"max_size": 512, "camera_view": False})]


def test_screenshot_passes_shading_and_camera_view(monkeypatch: pytest.MonkeyPatch) -> None:
    client = RecordingClient({"data": base64.b64encode(b"\xff\xd8\xff").decode()})
    monkeypatch.setattr(server, "_client", client)
    server.get_viewport_screenshot(shading="MATERIAL", camera_view=True)
    assert client.sent == [
        ("get_viewport_screenshot", {"max_size": 1024, "shading": "MATERIAL", "camera_view": True})
    ]


def test_screenshot_rejects_out_of_range_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_client", RecordingClient({}))
    with pytest.raises(ToolError):
        asyncio.run(server.mcp.call_tool("get_viewport_screenshot", {"max_size": 10_000}))


class FakePolyHaven:
    def __init__(self, files: dict) -> None:
        self.files = files
        self.calls: list[tuple] = []

    def download(self, asset_id: str, asset_type: str, resolution: str) -> dict:
        self.calls.append((asset_id, asset_type, resolution))
        return self.files


@pytest.mark.parametrize(
    ("asset_type", "options", "files", "command", "params"),
    [
        (
            "hdris",
            {},
            {"path": "/c/sky.hdr"},
            "set_world_hdri",
            {"path": "/c/sky.hdr", "name": "sky"},
        ),
        (
            "models",
            {},
            {"path": "/c/m.blend"},
            "import_blend_objects",
            {"path": "/c/m.blend", "name": "sky"},
        ),
        (
            "models",
            {"target_size": 1.5, "location": [1, 2, 0]},
            {"path": "/c/m.blend"},
            "import_blend_objects",
            {"path": "/c/m.blend", "name": "sky", "target_size": 1.5, "location": [1, 2, 0]},
        ),
        (
            "textures",
            {"object_name": "Cube"},
            {"maps": {"base_color": "/c/d.jpg"}},
            "create_texture_material",
            {"name": "sky", "maps": {"base_color": "/c/d.jpg"}, "object_name": "Cube"},
        ),
    ],
)
def test_import_polyhaven_sends_the_matching_command(
    monkeypatch: pytest.MonkeyPatch,
    asset_type: str,
    options: dict,
    files: dict,
    command: str,
    params: dict,
) -> None:
    client = RecordingClient({"done": True})
    fake = FakePolyHaven(files)
    monkeypatch.setattr(server, "_client", client)
    monkeypatch.setattr(server, "_polyhaven", fake)
    result = server.import_polyhaven("sky", asset_type, "2k", **options)
    assert fake.calls == [("sky", asset_type, "2k")]
    assert client.sent == [(command, params)]
    assert result["done"] is True
    assert "Poly Haven" in result["source"]


@pytest.mark.parametrize(
    ("asset_type", "options"),
    [
        ("hdris", {"target_size": 2.0}),
        ("textures", {"location": [0, 0, 0]}),
        ("hdris", {"object_name": "Cube"}),
        ("models", {"object_name": "Cube"}),
    ],
)
def test_import_polyhaven_refuses_options_for_other_types(
    monkeypatch: pytest.MonkeyPatch, asset_type: str, options: dict
) -> None:
    fake = FakePolyHaven({})
    monkeypatch.setattr(server, "_client", RecordingClient({}))
    monkeypatch.setattr(server, "_polyhaven", fake)
    with pytest.raises(ValueError, match="only for"):
        server.import_polyhaven("sky", asset_type, "1k", **options)
    assert fake.calls == []


@pytest.mark.parametrize(
    ("tool_name", "arguments", "command", "params"),
    [
        ("rename_object", {"name": "A", "new_name": "B"}, "rename_object", {"name": "A", "new_name": "B"}),
        ("duplicate_object", {"name": "A"}, "duplicate_object", {"name": "A", "linked": False}),
        (
            "duplicate_object",
            {"name": "A", "new_name": "B", "linked": True, "location": [1, 0, 0]},
            "duplicate_object",
            {"name": "A", "new_name": "B", "linked": True, "location": [1, 0, 0]},
        ),
        ("set_parent", {"name": "A", "parent": "B"}, "set_parent", {"name": "A", "parent": "B"}),
        ("set_parent", {"name": "A"}, "set_parent", {"name": "A"}),
        ("create_collection", {"name": "Props"}, "create_collection", {"name": "Props"}),
        (
            "move_to_collection",
            {"names": ["A", "B"], "collection": "Props"},
            "move_to_collection",
            {"names": ["A", "B"], "collection": "Props"},
        ),
        ("set_shading", {"name": "A", "smooth": True}, "set_shading", {"name": "A", "smooth": True}),
        (
            "apply_transform",
            {"name": "A"},
            "apply_transform",
            {"name": "A", "location": False, "rotation": False, "scale": True},
        ),
        (
            "add_modifier",
            {"name": "A", "modifier_type": "BEVEL", "settings": {"width": 0.02}},
            "add_modifier",
            {"name": "A", "modifier_type": "BEVEL", "settings": {"width": 0.02}},
        ),
        (
            "set_modifier",
            {"name": "A", "modifier_name": "Bevel", "settings": {"segments": 3}},
            "set_modifier",
            {"name": "A", "modifier_name": "Bevel", "settings": {"segments": 3}},
        ),
        (
            "remove_modifier",
            {"name": "A", "modifier_name": "Bevel"},
            "remove_modifier",
            {"name": "A", "modifier_name": "Bevel"},
        ),
        (
            "apply_modifier",
            {"name": "A", "modifier_name": "Bevel"},
            "apply_modifier",
            {"name": "A", "modifier_name": "Bevel"},
        ),
    ],
)
def test_edit_tools_send_their_command(
    monkeypatch: pytest.MonkeyPatch, tool_name: str, arguments: dict, command: str, params: dict
) -> None:
    client = RecordingClient({"name": "A"})
    monkeypatch.setattr(server, "_client", client)
    asyncio.run(server.mcp.call_tool(tool_name, arguments))
    assert client.sent == [(command, params)]


@pytest.mark.parametrize(
    ("arguments", "params"),
    [
        (
            {"path": "/m/Meshy_Card.glb"},
            {"name": "Meshy_Card"},
        ),
        (
            {"path": "/m/Meshy_Card.glb", "name": "Card", "target_size": 0.1, "location": [1, 2, 0]},
            {"name": "Card", "target_size": 0.1, "location": [1, 2, 0]},
        ),
    ],
)
def test_import_file_sends_the_cached_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path, arguments: dict, params: dict
) -> None:
    staged_path = tmp_path / "imports" / "abc" / "Meshy_Card.glb"
    calls: list[object] = []

    def fake_stage(value: object) -> server.StagedModel:
        calls.append(value)
        return server.StagedModel(staged_path, skipped=["../far.png"])

    client = RecordingClient({"collection": "Card", "warning": "Blender could not find 1 texture(s): a.png."})
    monkeypatch.setattr(server, "_client", client)
    monkeypatch.setattr(server, "stage_model", fake_stage)
    result = asyncio.run(server.mcp.call_tool("import_file", arguments))
    assert calls == [arguments["path"]]
    assert client.sent == [("import_model_file", {"path": str(staged_path), **params})]
    assert result.structured_content["file"] == "Meshy_Card.glb"
    assert "could not find 1 texture" in result.structured_content["warning"]
    assert "../far.png" in result.structured_content["warning"]
