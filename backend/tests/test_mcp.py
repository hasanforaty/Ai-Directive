"""MCP client — config loading + tool wrapping/registration, without spawning a
real subprocess (the async session is monkeypatched). Covers the API path so a
broken registration is caught in CI."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import db, main, mcp_client, tools


@pytest.fixture(autouse=True)
def isolated_mcp_state(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    mcp_client.SERVER_STATUS.clear()
    yield
    mcp_client.SERVER_STATUS.clear()
    for name in [n for n in tools.REGISTRY if n.startswith(mcp_client.MCP_TOOL_PREFIX)]:
        tools.REGISTRY.pop(name, None)


def _write_config(tmp_path, cfg: dict) -> str:
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps(cfg))
    return str(p)


def test_load_servers_filters(tmp_path, monkeypatch):
    cfg = {"mcpServers": {
        "good": {"command": "echo", "args": ["hi"]},
        "off": {"command": "echo", "enabled": False},
        "nocmd": {"args": ["x"]},
    }}
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, cfg))
    assert set(mcp_client.load_configured_servers()) == {"good", "off"}
    assert set(mcp_client.load_servers()) == {"good"}


def test_load_servers_layers_db_override(tmp_path, monkeypatch):
    cfg = {"mcpServers": {
        "good": {"command": "echo"},
        "off": {"command": "echo", "enabled": False},
    }}
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, cfg))

    db.set_setting("mcp_enabled:off", "true")
    assert set(mcp_client.load_servers()) == {"good", "off"}

    db.set_setting("mcp_enabled:good", "false")
    assert set(mcp_client.load_servers()) == {"off"}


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


def test_npx_runtime_env_is_injected_for_existing_configs(monkeypatch):
    monkeypatch.setattr(mcp_client.mcp_catalog, "default_npm_cache_dir", lambda: "/tmp/aidir-npm-cache")
    cfg = mcp_client._with_runtime_env({
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
    })
    assert cfg["env"]["NPM_CONFIG_CACHE"] == "/tmp/aidir-npm-cache"
    assert cfg["env"]["NPM_CONFIG_UPDATE_NOTIFIER"] == "false"


def test_taskgroup_errors_are_unwrapped_with_stderr():
    exc = ExceptionGroup("unhandled errors in a TaskGroup", [RuntimeError("Connection closed")])
    out = mcp_client._server_error(exc, "npm error EACCES: permission denied\nextra\n")
    assert "TaskGroup" not in str(out)
    assert "Connection closed" in str(out)
    assert "npm error EACCES" in str(out)


@pytest.mark.asyncio
async def test_sync_wraps_tools_and_removes_stale_mcp_tools(tmp_path, monkeypatch):
    fake = SimpleNamespace(name="search", description="d",
                           inputSchema={"type": "object", "properties": {}})
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {"mcpServers": {"srv": {"command": "x"}}}))
    tools.register(tools.Tool(name="mcp__old__gone", description="d",
                              input_schema={"type": "object"}, run=lambda p, c: {}, mutates=True))

    async def fake_discover(cfg):
        return [fake]

    monkeypatch.setattr(mcp_client, "_discover", fake_discover)
    result = await mcp_client.sync()
    assert result["total_tools"] == 1
    assert tools.get("mcp__old__gone") is None
    t = tools.get("mcp__srv__search")
    assert t is not None and t.mutates is True
    assert t.input_schema == {"type": "object", "properties": {}}
    assert result["servers"][0]["connected"] is True
    assert result["servers"][0]["tool_count"] == 1


@pytest.mark.asyncio
async def test_sync_skips_broken_server_and_records_status(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {"mcpServers": {"bad": {"command": "x"}}}))

    async def boom(cfg):
        raise RuntimeError("server died")

    monkeypatch.setattr(mcp_client, "_discover", boom)
    result = await mcp_client.sync()
    assert result["total_tools"] == 0  # non-fatal
    assert result["servers"][0]["connected"] is False
    assert result["servers"][0]["tool_count"] == 0
    assert result["servers"][0]["error"] == "server died"


def test_register_all_returns_total_for_compatibility(tmp_path, monkeypatch):
    fake = SimpleNamespace(name="search", description="d",
                           inputSchema={"type": "object", "properties": {}})
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {"mcpServers": {"srv": {"command": "x"}}}))

    async def fake_discover(cfg):
        return [fake]

    monkeypatch.setattr(mcp_client, "_discover", fake_discover)
    import asyncio
    assert asyncio.run(mcp_client.register_all()) == 1


def test_toggle_endpoint_persists_override_and_resyncs(tmp_path, monkeypatch):
    fake = SimpleNamespace(name="search", description="d",
                           inputSchema={"type": "object", "properties": {}})
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {"mcpServers": {"srv": {"command": "x"}}}))

    async def fake_discover(cfg):
        return [fake]

    monkeypatch.setattr(mcp_client, "_discover", fake_discover)

    with TestClient(main.app) as client:
        row = client.put("/api/mcp/servers/srv", json={"enabled": False}).json()
        assert row["enabled"] is False
        assert row["connected"] is False
        assert row["tool_count"] == 0
        assert db.get_setting("mcp_enabled:srv") == "false"
        assert tools.get("mcp__srv__search") is None

        row = client.put("/api/mcp/servers/srv", json={"enabled": True}).json()
        assert row["enabled"] is True
        assert row["connected"] is True
        assert row["tool_count"] == 1
        assert tools.get("mcp__srv__search") is not None

        assert client.put("/api/mcp/servers/missing", json={"enabled": True}).status_code == 404


def test_catalog_install_requires_trust_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(tmp_path / "mcp.json"))

    with TestClient(main.app) as client:
        res = client.post("/api/mcp/install", json={"key": "git"})

    assert res.status_code == 400
    assert "trust confirmation" in res.json()["detail"]
    assert mcp_client.load_configured_servers() == {}


def test_catalog_install_writes_disabled_and_does_not_start_server(tmp_path, monkeypatch):
    cfg_path = tmp_path / "mcp.json"
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(cfg_path))

    async def fail_discover(cfg):
        raise AssertionError("disabled catalog install must not start discovery")

    monkeypatch.setattr(mcp_client, "_discover", fail_discover)

    with TestClient(main.app) as client:
        res = client.post("/api/mcp/install", json={"key": "git", "trust_confirmed": True})
        assert res.status_code == 200
        body = res.json()
        row = next(s for s in body["servers"] if s["name"] == "git")
        assert row["enabled"] is False
        assert row["connected"] is False
        assert row["tool_count"] == 0
        assert body["total_tools"] == 0

        duplicate = client.post("/api/mcp/install", json={"key": "git", "trust_confirmed": True})
        assert duplicate.status_code == 409

    data = json.loads(cfg_path.read_text())
    assert data["mcpServers"]["git"]["enabled"] is False
    assert tools.get("mcp__git__search") is None


def test_catalog_install_still_requires_env_after_trust(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(tmp_path / "mcp.json"))

    with TestClient(main.app) as client:
        res = client.post("/api/mcp/install", json={"key": "github", "trust_confirmed": True})

    assert res.status_code == 400
    assert "GITHUB_PERSONAL_ACCESS_TOKEN" in res.json()["detail"]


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
