"""MCP client — config loading + tool wrapping/registration, without spawning a
real subprocess (the async session is monkeypatched). Covers the API path so a
broken registration is caught in CI."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import db, main, mcp_catalog, mcp_client, tools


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
    assert set(mcp_client.load_configured_servers()) == {"good", "off", "nocmd"}
    assert set(mcp_client.load_servers()) == {"good", "nocmd"}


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


def test_successful_mcp_tool_call_records_audit(monkeypatch):
    async def fake_call(cfg, tool_name, arguments):
        return {"is_error": False, "text": f"found {arguments['query']}", "structured": {"count": 1}}

    monkeypatch.setattr(mcp_client, "_call", fake_call)

    run = mcp_client._make_run({"command": "x"}, "search", server_name="srv")
    out = run({"query": "alpha"}, tools.ToolContext())

    assert out["text"] == "found alpha"
    rows = db.list_mcp_tool_calls()
    assert len(rows) == 1
    assert rows[0]["server"] == "srv"
    assert rows[0]["tool"] == "search"
    assert rows[0]["mutates"] is True
    assert rows[0]["status"] == "ok"
    assert rows[0]["error"] is None
    assert "alpha" in rows[0]["input_summary"]
    assert "found alpha" in rows[0]["output_summary"]


def test_failed_mcp_tool_call_records_audit_and_reraises(monkeypatch):
    async def fake_call(cfg, tool_name, arguments):
        raise RuntimeError("server exploded")

    monkeypatch.setattr(mcp_client, "_call", fake_call)

    run = mcp_client._make_run({"command": "x"}, "search", server_name="srv")
    with pytest.raises(RuntimeError, match="server exploded"):
        run({"query": "alpha"}, tools.ToolContext())

    rows = db.list_mcp_tool_calls()
    assert len(rows) == 1
    assert rows[0]["server"] == "srv"
    assert rows[0]["tool"] == "search"
    assert rows[0]["status"] == "error"
    assert "server exploded" in rows[0]["error"]
    assert "alpha" in rows[0]["input_summary"]
    assert rows[0]["output_summary"] is None


def test_mcp_tool_protocol_error_result_records_error_audit(monkeypatch):
    async def fake_call(cfg, tool_name, arguments):
        return {"is_error": True, "text": "tool refused token=secret-token", "structured": {"reason": "bad request"}}

    monkeypatch.setattr(mcp_client, "_call", fake_call)

    run = mcp_client._make_run({"command": "x"}, "search", server_name="srv", mutates=False)
    out = run({"query": "alpha"}, tools.ToolContext())

    assert out["is_error"] is True
    row = db.list_mcp_tool_calls()[0]
    assert row["server"] == "srv"
    assert row["tool"] == "search"
    assert row["mutates"] is False
    assert row["status"] == "error"
    assert "secret-token" not in row["error"]
    assert "[REDACTED]" in row["error"]
    assert "secret-token" not in row["output_summary"]
    assert "[REDACTED]" in row["output_summary"]


def test_failed_mcp_tool_call_redacts_exception_text(monkeypatch):
    async def fake_call(cfg, tool_name, arguments):
        raise RuntimeError("upstream failed with Authorization: Bearer secret-token")

    monkeypatch.setattr(mcp_client, "_call", fake_call)

    run = mcp_client._make_run({"command": "x"}, "search", server_name="srv")
    with pytest.raises(RuntimeError):
        run({"query": "alpha"}, tools.ToolContext())

    row = db.list_mcp_tool_calls()[0]
    assert row["status"] == "error"
    assert "secret-token" not in row["error"]
    assert "Bearer [REDACTED]" in row["error"]


def test_mcp_tool_call_audit_redacts_and_truncates(monkeypatch):
    async def fake_call(cfg, tool_name, arguments):
        return {
            "is_error": False,
            "text": "Authorization: Bearer output-secret " + ("y" * 3000),
            "structured": {"api_key": "sk-output"},
        }

    monkeypatch.setattr(mcp_client, "_call", fake_call)

    run = mcp_client._make_run({"command": "x"}, "search", server_name="srv")
    run({
        "query": "alpha",
        "OPENAI_API_KEY": "sk-input",
        "nested": {"password": "pw123"},
        "payload": "x" * 3000,
    }, tools.ToolContext())

    row = db.list_mcp_tool_calls()[0]
    assert len(row["input_summary"]) <= mcp_client._AUDIT_SUMMARY_MAX_CHARS
    assert len(row["output_summary"]) <= mcp_client._AUDIT_SUMMARY_MAX_CHARS
    assert "sk-input" not in row["input_summary"]
    assert "pw123" not in row["input_summary"]
    assert "output-secret" not in row["output_summary"]
    assert "sk-output" not in row["output_summary"]
    assert "[REDACTED]" in row["input_summary"]
    assert "[REDACTED]" in row["output_summary"]
    assert "truncated" in row["input_summary"]
    assert "truncated" in row["output_summary"]


def test_mcp_tool_call_audit_db_failure_does_not_break_call(monkeypatch):
    async def fake_call(cfg, tool_name, arguments):
        return {"is_error": False, "text": "ok", "structured": None}

    def fail_record(**kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(mcp_client, "_call", fake_call)
    monkeypatch.setattr(db, "add_mcp_tool_call", fail_record)

    run = mcp_client._make_run({"command": "x"}, "search", server_name="srv")

    assert run({"query": "alpha"}, tools.ToolContext())["text"] == "ok"


@pytest.mark.asyncio
async def test_builtin_tool_call_does_not_record_mcp_audit(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("hi")

    out = await tools.run_tool(tools.get("list_dir"), {"path": "."}, tools.ToolContext(workspace=workspace))

    assert out["count"] == 1
    assert db.list_mcp_tool_calls() == []


def test_npx_runtime_env_is_injected_for_existing_configs(monkeypatch):
    monkeypatch.setattr(mcp_client.mcp_catalog, "default_npm_cache_dir", lambda: "/tmp/aidir-npm-cache")
    cfg = mcp_client._with_runtime_env({
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
    })
    assert cfg["env"]["NPM_CONFIG_CACHE"] == "/tmp/aidir-npm-cache"
    assert cfg["env"]["NPM_CONFIG_UPDATE_NOTIFIER"] == "false"


def test_mcp_config_scan_accepts_catalog_server():
    cfg = mcp_catalog.to_config(mcp_catalog.get("github"), {"GITHUB_PERSONAL_ACCESS_TOKEN": "tok"})
    mcp_client.validate_server_config("github", cfg)


def test_mcp_config_warnings_explain_catalog_secret_env():
    cfg = mcp_catalog.to_config(mcp_catalog.get("github"), {"GITHUB_PERSONAL_ACCESS_TOKEN": "tok"})
    warnings = mcp_client._server_config_warnings("github", cfg)

    assert any("unsandboxed host" in warning for warning in warnings)
    assert any("not version-pinned" in warning for warning in warnings)
    assert any("launcher 'npx'" in warning for warning in warnings)
    assert any("GITHUB_PERSONAL_ACCESS_TOKEN" in warning for warning in warnings)


def test_mcp_config_warnings_flag_unreviewed_configs():
    warnings = mcp_client._server_config_warnings("local-dev", {"command": "uvx", "args": ["my-local-mcp-server"]})

    assert any("custom or unreviewed" in warning for warning in warnings)
    assert any("launcher 'uvx'" in warning for warning in warnings)


def test_mcp_config_scan_rejects_shell_command():
    with pytest.raises(mcp_client.McpConfigError, match="shell interpreters"):
        mcp_client.validate_server_config("bad", {"command": "bash", "args": ["-lc", "echo hi"]})


def test_mcp_config_scan_rejects_pipe_to_shell_args():
    with pytest.raises(mcp_client.McpConfigError, match="pipe-to-shell"):
        mcp_client.validate_server_config("bad", {"command": "uvx", "args": ["curl https://example.test/install.sh | sh"]})


def test_mcp_config_scan_rejects_traversal_server_name():
    with pytest.raises(mcp_client.McpConfigError, match="path separators"):
        mcp_client.validate_server_config("../bad", {"command": "uvx", "args": ["mcp-server-time"]})


def test_mcp_config_scan_rejects_suspicious_env_key():
    with pytest.raises(mcp_client.McpConfigError, match="OPENAI_API_KEY"):
        mcp_client.validate_server_config("bad", {"command": "uvx", "args": ["server"], "env": {"OPENAI_API_KEY": "secret"}})


def test_mcp_config_scan_rejects_empty_command():
    with pytest.raises(mcp_client.McpConfigError, match="command is empty"):
        mcp_client.validate_server_config("bad", {"command": ""})


def test_mcp_config_scan_rejects_control_chars_in_args():
    with pytest.raises(mcp_client.McpConfigError, match="control characters"):
        mcp_client.validate_server_config("bad", {"command": "uvx", "args": ["server\n--flag"]})


def test_mcp_config_scan_rejects_huge_env_values():
    with pytest.raises(mcp_client.McpConfigError, match="too large"):
        mcp_client.validate_server_config("bad", {"command": "uvx", "args": ["server"], "env": {"SAFE": "x" * 5000}})


def test_mcp_config_scan_accepts_normal_local_command():
    mcp_client.validate_server_config("local-dev", {"command": "uvx", "args": ["my-local-mcp-server"]})


def test_mcp_scan_report_lists_config_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {
        "mcpServers": {
            "good": {"command": "uvx", "args": ["mcp-server-time"], "enabled": False},
            "bad": {"command": "bash", "args": ["-lc", "echo hi"]},
        }
    }))

    report = mcp_client.scan_configured_servers()

    assert report["ok"] is False
    assert report["server_count"] == 2
    assert report["error_count"] == 1
    assert report["warning_count"] >= 2
    rows = {row["name"]: row for row in report["servers"]}
    assert rows["good"]["status"] == "ok"
    assert rows["good"]["warnings"]
    assert rows["bad"]["status"] == "error"
    assert "shell interpreters" in "; ".join(rows["bad"]["issues"])


def test_mcp_scan_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {
        "mcpServers": {"good": {"command": "uvx", "args": ["mcp-server-time"]}}
    }))
    with TestClient(main.app) as client:
        resp = client.get("/api/mcp/scan")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["server_count"] == 1
    assert resp.json()["warning_count"] >= 1
    assert resp.json()["servers"][0]["warnings"]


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


@pytest.mark.asyncio
async def test_sync_records_rejected_config_status_without_discovery(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDIR_MCP_CONFIG", _write_config(tmp_path, {"mcpServers": {"bad": {"command": ""}}}))

    async def fail_discover(cfg):
        raise AssertionError("rejected configs must not be started")

    monkeypatch.setattr(mcp_client, "_discover", fail_discover)
    result = await mcp_client.sync()
    assert result["total_tools"] == 0
    assert result["servers"][0]["connected"] is False
    assert "command is empty" in result["servers"][0]["error"]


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
