"""Checks every tool the server offers, so a new tool cannot skip the basics."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest

import blender_mcp.server as server

TOOLS = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
SNAKE_CASE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")

DESTRUCTIVE = {"delete_object", "execute_python", "apply_transform", "remove_modifier", "apply_modifier"}
OPEN_WORLD = {"execute_python", "search_polyhaven", "import_polyhaven"}
READ_ONLY = {
    "get_blender_status",
    "get_scene_info",
    "get_object_info",
    "get_viewport_screenshot",
    "search_polyhaven",
}


def _documented_args(description: str) -> set[str]:
    _, _, args = description.partition("\n    Args:\n")
    return set(re.findall(r"^        ([a-z_]+): ", args, flags=re.MULTILINE))


def _schemas(node: Any) -> list[dict]:
    """Every nested schema object, including anyOf options and array items."""

    found: list[dict] = []
    if isinstance(node, dict):
        found.append(node)
        for value in node.values():
            found.extend(_schemas(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_schemas(value))
    return found


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_tool_name_and_parameters_are_snake_case(name: str) -> None:
    assert SNAKE_CASE.match(name)
    for parameter in TOOLS[name].input_schema.get("properties", {}):
        assert SNAKE_CASE.match(parameter), f"{name}.{parameter}"


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_description_starts_with_one_sentence(name: str) -> None:
    description = TOOLS[name].description or ""
    first_line = description.splitlines()[0] if description else ""
    assert first_line.endswith("."), f"{name}: {first_line!r}"
    assert len(first_line) <= 100, name


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_parameter_is_documented(name: str) -> None:
    tool = TOOLS[name]
    parameters = set(tool.input_schema.get("properties", {}))
    documented = _documented_args(tool.description or "")
    assert parameters == documented, f"{name}: schema {sorted(parameters)}, Args {sorted(documented)}"


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_tool_says_what_it_does_to_the_scene(name: str) -> None:
    hints = TOOLS[name].annotations
    assert hints is not None, name
    assert hints.title
    assert hints.read_only_hint is (name in READ_ONLY)
    assert hints.destructive_hint is (name in DESTRUCTIVE)
    assert hints.open_world_hint is (name in OPEN_WORLD)
    if hints.read_only_hint:
        assert hints.idempotent_hint is True


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_numbers_and_lists_are_bounded(name: str) -> None:
    for schema in _schemas(TOOLS[name].input_schema):
        if schema.get("type") == "integer":
            assert "minimum" in schema and "maximum" in schema, f"{name}: {schema}"
        if schema.get("type") == "array":
            assert "maxItems" in schema, f"{name}: {schema}"
