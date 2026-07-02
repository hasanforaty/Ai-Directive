"""MCP catalog → config conversion + add/remove config writes (no servers run)."""

import json
from pathlib import Path
from types import SimpleNamespace

from app import mcp_catalog, mcp_client


def test_to_config_plain_entry():
    git = mcp_catalog.get("git")
    cfg = mcp_catalog.to_config(git)
    assert cfg == {
        "command": "uvx",
        "args": ["mcp-server-git"],
        "_aidir_catalog_review": {"key": "git", "reviewed": True},
    }
    assert "env" not in cfg


def test_to_config_with_env_and_version(monkeypatch):
    monkeypatch.setattr(mcp_catalog, "default_npm_cache_dir", lambda: "/tmp/aidir-npm-cache")
    gh = mcp_catalog.get("github")
    cfg = mcp_catalog.to_config(gh, {"GITHUB_PERSONAL_ACCESS_TOKEN": "tok123"})
    assert cfg["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "tok123"
    assert cfg["env"]["NPM_CONFIG_CACHE"] == "/tmp/aidir-npm-cache"
    assert cfg["env"]["NPM_CONFIG_AUDIT"] == "false"
    # version pinning appends @version to the package spec
    pinned = mcp_catalog.to_config(mcp_catalog.CatalogEntry(
        key="x", name="X", description="", category="dev",
        command="npx", args=["-y", "pkg"], version="1.2.3"))
    assert pinned["args"][-1] == "pkg@1.2.3"


def test_npx_entry_gets_app_owned_cache(monkeypatch):
    monkeypatch.setattr(mcp_catalog, "default_npm_cache_dir", lambda: "/tmp/aidir-npm-cache")
    cfg = mcp_catalog.to_config(mcp_catalog.get("sequential-thinking"))
    assert cfg["env"]["NPM_CONFIG_CACHE"] == "/tmp/aidir-npm-cache"
    assert cfg["env"]["NPM_CONFIG_FUND"] == "false"


def test_to_config_can_write_disabled_server():
    cfg = mcp_catalog.to_config(mcp_catalog.get("git"), enabled=False)
    assert cfg["enabled"] is False


def test_example_config_uses_reviewed_catalog_entries():
    path = Path(__file__).resolve().parents[1] / "mcp_servers.example.json"
    data = json.loads(path.read_text())
    servers = data["mcpServers"]

    for key in ("git", "sequential-thinking", "time", "markitdown"):
        cfg = servers[key]
        expected = mcp_catalog.to_config(mcp_catalog.get(key), enabled=False)
        assert cfg["command"] == expected["command"]
        assert cfg["args"] == expected["args"]
        assert cfg["enabled"] is False
        assert cfg["_aidir_catalog_review"] == {"key": key, "reviewed": True}
        assert mcp_client._is_catalog_reviewed(key, cfg) is True


def test_markitdown_catalog_entry_is_trust_gated_and_read_only_tool():
    entry = mcp_catalog.get("markitdown")
    assert entry is not None
    cfg = mcp_catalog.to_config(entry, enabled=False)
    assert cfg == {
        "command": "uvx",
        "args": ["markitdown-mcp"],
        "_aidir_catalog_review": {"key": "markitdown", "reviewed": True},
        "enabled": False,
    }
    assert mcp_client._mcp_tool_mutates("markitdown", SimpleNamespace(name="convert_to_markdown", annotations=None)) is False


def test_add_then_remove_server_roundtrip(tmp_path, monkeypatch):
    cfg_path = tmp_path / "mcp_servers.json"
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(cfg_path))

    mcp_client.add_server("git", mcp_catalog.to_config(mcp_catalog.get("git")))
    assert "git" in mcp_client.load_configured_servers()          # discoverable now
    data = json.loads(cfg_path.read_text())
    assert data["mcpServers"]["git"]["command"] == "uvx"
    assert data["mcpServers"]["git"]["_aidir_catalog_review"]["reviewed"] is True

    # a second add doesn't clobber the first
    mcp_client.add_server("time", mcp_catalog.to_config(mcp_catalog.get("time")))
    assert set(mcp_client.load_configured_servers()) == {"git", "time"}

    mcp_client.remove_server("git")
    assert set(mcp_client.load_configured_servers()) == {"time"}


def test_add_respects_existing_servers_key(tmp_path, monkeypatch):
    # If the file already uses the 'servers' key, keep using it (don't fork into mcpServers).
    cfg_path = tmp_path / "mcp_servers.json"
    cfg_path.write_text(json.dumps({"servers": {"existing": {"command": "echo"}}}))
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(cfg_path))
    mcp_client.add_server("time", mcp_catalog.to_config(mcp_catalog.get("time")))
    data = json.loads(cfg_path.read_text())
    assert "mcpServers" not in data and set(data["servers"]) == {"existing", "time"}


def test_mcp_read_only_hint_marks_tool_non_mutating():
    mt = SimpleNamespace(name="anything", annotations=SimpleNamespace(readOnlyHint=True))
    assert mcp_client._mcp_tool_mutates("custom", mt) is False


def test_mcp_common_read_tools_are_not_mutating():
    assert mcp_client._mcp_tool_mutates("git", SimpleNamespace(name="git_status", annotations=None)) is False
    assert mcp_client._mcp_tool_mutates("time", SimpleNamespace(name="get_current_time", annotations=None)) is False
    assert mcp_client._mcp_tool_mutates("sequential-thinking", SimpleNamespace(name="sequentialthinking", annotations=None)) is False
    assert mcp_client._mcp_tool_mutates("git", SimpleNamespace(name="git_commit", annotations=None)) is True
