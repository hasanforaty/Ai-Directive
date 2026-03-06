"""MCP (Model Context Protocol) client — expose external MCP-server tools through
the shared `tools.py` registry, so the agent AND the workflow engine can call them.

Local-first: zero-config unless an MCP config file is present (`AIDIR_MCP_CONFIG`,
default `backend/mcp_servers.json`). Servers are stdio subprocesses, configured
like Claude Desktop's `mcpServers` block. Each discovered tool is registered as
`mcp__<server>__<tool>` and marked `mutates=True` so the agent's approval gate
covers it (we can't know an external tool's side effects — confirm before run).

Session model: a fresh, short-lived stdio session per discovery/call. Simpler and
more robust than holding long-lived subprocess sessions across the app lifetime —
and `Tool.run` already executes in a worker thread (no running loop), so the sync
wrapper can drive the async MCP call with `asyncio.run`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from . import config, tools

log = logging.getLogger("aidir.mcp")

MCP_TOOL_PREFIX = "mcp__"


def _config_path() -> Path | None:
    raw = os.getenv("AIDIR_MCP_CONFIG", "").strip()
    p = Path(raw).expanduser() if raw else config.BACKEND_DIR / "mcp_servers.json"
    return p if p.is_file() else None


def load_servers() -> dict[str, dict]:
    """Return `{name: server_cfg}` for enabled stdio servers. Empty when unconfigured.

    Accepts either a top-level `servers` or `mcpServers` map (Claude-Desktop style).
    A server needs a `command`; `enabled: false` skips it.
    """
    path = _config_path()
    if not path:
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        log.warning("mcp: could not read %s: %s", path, e)
        return {}
    raw = data.get("servers") or data.get("mcpServers") or {}
    return {
        name: cfg for name, cfg in raw.items()
        if isinstance(cfg, dict) and cfg.get("command") and cfg.get("enabled", True)
    }


@asynccontextmanager
async def _session(cfg: dict):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=cfg["command"],
        args=cfg.get("args") or [],
        # Pass ONLY the server's declared env — never the app's whole environment
        # (would leak cloud keys / the secrets key into the subprocess).
        env=cfg.get("env") or None,
        cwd=cfg.get("cwd"),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def _discover(cfg: dict) -> list:
    async with _session(cfg) as session:
        return list((await session.list_tools()).tools)


async def _call(cfg: dict, tool_name: str, arguments: dict) -> dict:
    async with _session(cfg) as session:
        result = await session.call_tool(tool_name, arguments or {})
        text = "\n".join(
            getattr(c, "text", "")
            for c in (result.content or [])
            if getattr(c, "type", "") == "text"
        )
        return {"is_error": bool(result.isError), "text": text,
                "structured": result.structuredContent}


def _make_run(cfg: dict, tool_name: str):
    def run(params: dict, ctx) -> dict:
        # Called inside asyncio.to_thread (no running loop) → asyncio.run is safe.
        return asyncio.run(_call(cfg, tool_name, params or {}))
    return run


async def register_all() -> int:
    """Discover + register tools from every configured MCP server. Returns the
    count registered. Non-fatal: a server that fails to start is logged + skipped."""
    total = 0
    for name, cfg in load_servers().items():
        try:
            mcp_tools = await _discover(cfg)
        except Exception as e:  # a broken server must never break startup
            log.warning("mcp: server '%s' failed to start / list tools: %s", name, e)
            continue
        for mt in mcp_tools:
            tools.register(tools.Tool(
                name=f"{MCP_TOOL_PREFIX}{name}__{mt.name}",
                description=(mt.description or f"{name}: {mt.name}")[:1000],
                input_schema=mt.inputSchema or {"type": "object", "properties": {}},
                run=_make_run(cfg, mt.name),
                mutates=True,  # unknown external side effects → gate behind approval
            ))
            total += 1
        log.info("mcp: registered %d tool(s) from '%s'", len(mcp_tools), name)
    return total
