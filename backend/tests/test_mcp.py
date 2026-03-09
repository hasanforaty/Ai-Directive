"""MCP client — config loading + tool wrapping/registration, without spawning a
real subprocess (the async session is monkeypatched). Covers the API path so a
broken registration is caught in CI."""

import asyncio
import json
from types import SimpleNamespace

from app import mcp_client, tools


def test_load_servers_filters(tmp_path, monkeypatch):
    cfg = {"mcpServers": {
        "good": {"command": "echo", "args": ["hi"]},
        "off": {"command": "echo", "enabled": False},
        "nocmd": {"args": ["x"]},
    }}
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps(cfg))
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(p))
    assert set(mcp_client.load_servers()) == {"good"}


def test_load_servers_empty_when_unconfigured(monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", "/nope/does-not-exist.json")
    assert mcp_client.load_servers() == {}


def test_tool_run_routes_to_mcp_call(monkeypatch):
    seen = {}

    async def fake_call(cfg, tool_name, arguments):
        seen["call"] = (tool_name, arguments)
        return {"is_error": False, "text": "ok", "structured": None}

    monkeypatch.setattr(mcp_client, "_call", fake_call)
    run = mcp_client._make_run({"command": "x"}, "search")
    out = run({"q": 1}, None)  # sync, no running loop → asyncio.run inside is fine
    assert out["text"] == "ok"
    assert seen["call"] == ("search", {"q": 1})


def test_register_all_wraps_tools(monkeypatch):
    fake = SimpleNamespace(name="search", description="d",
                           inputSchema={"type": "object", "properties": {}})
    monkeypatch.setattr(mcp_client, "load_servers", lambda: {"srv": {"command": "x"}})

    async def fake_discover(cfg):
        return [fake]

    monkeypatch.setattr(mcp_client, "_discover", fake_discover)
    try:
        n = asyncio.run(mcp_client.register_all())
        assert n == 1
        t = tools.get("mcp__srv__search")
        assert t is not None and t.mutates is True
        assert t.input_schema == {"type": "object", "properties": {}}
    finally:
        tools.REGISTRY.pop("mcp__srv__search", None)  # keep the global registry clean


def test_register_all_skips_broken_server(monkeypatch):
    monkeypatch.setattr(mcp_client, "load_servers", lambda: {"bad": {"command": "x"}})

    async def boom(cfg):
        raise RuntimeError("server died")

    monkeypatch.setattr(mcp_client, "_discover", boom)
    assert asyncio.run(mcp_client.register_all()) == 0  # non-fatal


def test_list_specs_marks_builtin_and_mcp():
    specs = {s["name"]: s for s in tools.list_specs()}
    # a builtin is present and tagged builtin
    assert specs["read_file"]["source"] == "builtin"
    # register a fake mcp tool and confirm it's tagged with its server
    tools.register(tools.Tool(name="mcp__srv__do", description="d",
                              input_schema={"type": "object"}, run=lambda p, c: {}, mutates=True))
    try:
        spec = {s["name"]: s for s in tools.list_specs()}["mcp__srv__do"]
        assert spec["source"] == "mcp" and spec["server"] == "srv" and spec["mutates"] is True
    finally:
        tools.REGISTRY.pop("mcp__srv__do", None)
