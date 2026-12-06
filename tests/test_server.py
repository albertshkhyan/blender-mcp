import asyncio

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
