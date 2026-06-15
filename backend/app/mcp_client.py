"""MCP (Model Context Protocol) client — expose external MCP-server tools through
the shared `tools.py` registry, so the agent AND the workflow engine can call them.

Local-first: zero-config unless an MCP config file is present (`AIDIR_MCP_CONFIG`,
default `backend/mcp_servers.json`). Servers are stdio subprocesses, configured
like Claude Desktop's `mcpServers` block. Each discovered tool is registered as
`mcp__<server>__<tool>`. MCP read-only annotations and a small reviewed allowlist
keep obvious read tools out of workflow mutation gates; unknown tools remain
`mutates=True` so the agent approval gate covers possible side effects.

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
import re
import tempfile
from contextlib import asynccontextmanager
from os.path import basename
from pathlib import Path

from . import config, db, mcp_catalog, tools

log = logging.getLogger("aidir.mcp")

MCP_TOOL_PREFIX = "mcp__"
MCP_ENABLED_PREFIX = "mcp_enabled:"
_READ_ONLY_TOOL_NAMES = {
    "get_current_time",
    "git_status",
    "git_log",
    "git_diff",
    "git_show",
    "git_branch",
    "git_tag",
    "convert_to_markdown",
    "sequentialthinking",
}

SERVER_STATUS: dict[str, dict] = {}

_SHELL_COMMANDS = {"sh", "bash", "zsh", "fish", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}
_NETWORK_LAUNCHERS = {"npx", "npm", "pnpm", "yarn", "bun", "uvx", "pipx"}
_COMMAND_META_RE = re.compile(r"[|&;<>()`$\n\r]")
_PIPE_TO_SHELL_RE = re.compile(
    r"\b(curl|wget)\b(?=[^\n\r|;&]*https?://)[^\n\r|;&]*(\|\s*(?:sudo\s+)?(?:sh|bash|zsh|fish|cmd|powershell|pwsh)\b)",
    re.IGNORECASE,
)
_SUSPICIOUS_ENV_KEY_RE = re.compile(r"(TOKEN|SECRET|PASSWORD|PASS|API[_-]?KEY|CREDENTIAL|AUTH)", re.IGNORECASE)
_AUDIT_SECRET_KEY_RE = re.compile(r"(TOKEN|SECRET|PASSWORD|PASS|API[_-]?KEY|CREDENTIAL|AUTH|BEARER)", re.IGNORECASE)
_AUDIT_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(bearer\s+)[a-z0-9._~+/=-]+|"
    r"\b(api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;]+"
)
_AUDIT_SUMMARY_MAX_CHARS = 1200
_AUDIT_ERROR_MAX_CHARS = 500


class McpConfigError(ValueError):
    """An MCP server config was rejected by the local safety scanner."""


def _config_path() -> Path | None:
    raw = os.getenv("AIDIR_MCP_CONFIG", "").strip()
    p = Path(raw).expanduser() if raw else config.BACKEND_DIR / "mcp_servers.json"
    return p if p.is_file() else None


def load_configured_servers() -> dict[str, dict]:
    """Return `{name: server_cfg}` for configured stdio servers. Empty when unconfigured.

    Accepts either a top-level `servers` or `mcpServers` map (Claude-Desktop style).
    A server needs a `command`; enablement is layered separately.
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
        if isinstance(name, str) and isinstance(cfg, dict)
    }


def _writable_config_path() -> Path:
    """The config file path for writes (unlike `_config_path`, returns it even when
    the file doesn't exist yet, so a first add can create it)."""
    raw = os.getenv("AIDIR_MCP_CONFIG", "").strip()
    return Path(raw).expanduser() if raw else config.BACKEND_DIR / "mcp_servers.json"


def _read_config_raw() -> dict:
    path = _writable_config_path()
    if path.is_file():
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def add_server(name: str, cfg: dict) -> None:
    """Write a stdio server entry into the MCP config (create the file if needed)."""
    validate_server_config(name, cfg)
    data = _read_config_raw()
    key = "servers" if "servers" in data and "mcpServers" not in data else "mcpServers"
    data.setdefault(key, {})[name] = cfg
    path = _writable_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def remove_server(name: str) -> None:
    """Remove a server from the MCP config (both possible map keys)."""
    data = _read_config_raw()
    changed = False
    for key in ("mcpServers", "servers"):
        if key in data and name in data[key]:
            del data[key][name]
            changed = True
    if changed:
        _writable_config_path().write_text(json.dumps(data, indent=2))


def _setting_key(name: str) -> str:
    return f"{MCP_ENABLED_PREFIX}{name}"


def _parse_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _enabled_override(name: str) -> bool | None:
    try:
        return _parse_bool(db.get_setting(_setting_key(name)))
    except Exception as e:  # DB may not be initialized during narrow imports/tests.
        log.debug("mcp: could not read enabled override for '%s': %s", name, e)
        return None


def effective_enabled(name: str, cfg: dict) -> bool:
    override = _enabled_override(name)
    if override is not None:
        return override
    return bool(cfg.get("enabled", True))


def load_servers() -> dict[str, dict]:
    """Return `{name: server_cfg}` for effectively enabled stdio servers."""
    return {
        name: cfg for name, cfg in load_configured_servers().items()
        if effective_enabled(name, cfg)
    }


def set_enabled(name: str, enabled: bool) -> None:
    if name not in load_configured_servers():
        raise KeyError(name)
    db.set_setting(_setting_key(name), "true" if enabled else "false")


def server_row(name: str, cfg: dict) -> dict:
    status = SERVER_STATUS.get(name, {})
    enabled = effective_enabled(name, cfg)
    return {
        "name": name,
        "command": cfg.get("command"),
        "args": cfg.get("args") or [],
        "enabled": enabled,
        "connected": bool(enabled and status.get("connected")),
        "tool_count": int(status.get("tool_count") or 0) if enabled else 0,
        "error": status.get("error") if enabled else None,
    }


def _catalog_expected_args(entry: mcp_catalog.CatalogEntry) -> list[str]:
    args = list(entry.args)
    if entry.version and args:
        args[-1] = f"{args[-1]}@{entry.version}"
    return args


def _is_catalog_reviewed(name: str, cfg: dict) -> bool:
    marker = cfg.get(mcp_catalog.CATALOG_REVIEW_KEY)
    if not isinstance(marker, dict) or marker.get("reviewed") is not True or marker.get("key") != name:
        return False
    entry = mcp_catalog.get(name)
    if entry is None:
        return False
    return cfg.get("command") == entry.command and (cfg.get("args") or []) == _catalog_expected_args(entry)


def _allowed_catalog_env_keys(name: str, cfg: dict) -> set[str]:
    if not _is_catalog_reviewed(name, cfg):
        return set()
    entry = mcp_catalog.get(name)
    allowed = set(entry.env if entry else [])
    allowed.update(k for k in (cfg.get("env") or {}) if str(k).startswith("NPM_CONFIG_"))
    return allowed


def _command_basename(command: str) -> str:
    return Path(command.strip().split()[0]).name.lower()


def _server_config_issues(name: str, cfg: dict) -> list[str]:
    issues: list[str] = []

    if not isinstance(name, str) or not name.strip():
        issues.append("server name is empty")
    elif ".." in name or "/" in name or "\\" in name:
        issues.append("server name must not contain path separators or '..'")

    command = cfg.get("command") if isinstance(cfg, dict) else None
    if not isinstance(command, str) or not command.strip():
        issues.append("command is empty; set a direct executable such as 'uvx' or 'npx'")
        command_text = ""
    else:
        command_text = command.strip()
        if _COMMAND_META_RE.search(command_text):
            issues.append("command contains shell metacharacters; put plain arguments in args instead")
        if _command_basename(command_text) in _SHELL_COMMANDS and not _is_catalog_reviewed(name, cfg):
            issues.append("shell interpreters are blocked for non-catalog MCP servers; use a direct executable")

    args = cfg.get("args") or []
    if not isinstance(args, list):
        issues.append("args must be a JSON array of strings")
        arg_texts: list[str] = []
    else:
        arg_texts = [str(a) for a in args]
        combined = " ".join([command_text, *arg_texts])
        for arg in arg_texts:
            if "\x00" in arg or "\n" in arg or "\r" in arg:
                issues.append("args must not contain control characters")
        if _PIPE_TO_SHELL_RE.search(combined):
            issues.append("remote curl/wget pipe-to-shell launch pattern is blocked")

    env = cfg.get("env") or {}
    if not isinstance(env, dict):
        issues.append("env must be a JSON object")
    else:
        allowed_catalog_env = _allowed_catalog_env_keys(name, cfg)
        for key in env:
            key_text = str(key)
            if _SUSPICIOUS_ENV_KEY_RE.search(key_text) and key_text not in allowed_catalog_env:
                issues.append(f"env key '{key_text}' looks like a secret; use a reviewed catalog entry or avoid passing host secrets")
        for key, value in env.items():
            value_text = str(value)
            if "\x00" in value_text:
                issues.append(f"env value for '{key}' contains a NUL byte")
            if len(value_text) > 4000:
                issues.append(f"env value for '{key}' is too large")

    return list(dict.fromkeys(issues))


def _server_config_warnings(name: str, cfg: dict) -> list[str]:
    """Non-blocking risk notes for UI/dev reports.

    `validate_server_config` remains fail-closed on concrete local risks. These
    warnings explain residual trust decisions that cannot be proven locally, such
    as package provenance, network-capable launchers, and env values passed to a
    host process.
    """
    warnings: list[str] = ["MCP servers run as unsandboxed host processes"]
    reviewed = _is_catalog_reviewed(name, cfg)
    command = str(cfg.get("command") or "").strip()
    command_base = _command_basename(command) if command else ""
    args = cfg.get("args") or []
    arg_texts = [str(a) for a in args] if isinstance(args, list) else []
    env = cfg.get("env") or {}

    if reviewed:
        entry = mcp_catalog.get(name)
        if entry and not entry.version:
            warnings.append("reviewed catalog package is not version-pinned; verify publisher/source before enabling")
    else:
        warnings.append("custom or unreviewed MCP config; verify command, package publisher, and requested access")

    if command_base in _NETWORK_LAUNCHERS:
        warnings.append(f"launcher '{command_base}' may resolve or download packages from the network")
    if any(re.search(r"https?://", arg, re.IGNORECASE) for arg in arg_texts):
        warnings.append("arguments include a URL; verify the remote source before enabling")

    if isinstance(env, dict) and env:
        warnings.append(f"passes {len(env)} environment variable(s) only to this MCP process")
        for key in env:
            key_text = str(key)
            if _SUSPICIOUS_ENV_KEY_RE.search(key_text):
                warnings.append(f"passes secret-like env key '{key_text}' to the MCP process")

    return list(dict.fromkeys(warnings))


def validate_server_config(name: str, cfg: dict) -> None:
    """Reject risky local MCP stdio configs before they are written or started."""
    issues = _server_config_issues(name, cfg)

    if issues:
        detail = "; ".join(issues)
        raise McpConfigError(f"MCP server '{name}' rejected by local config scan: {detail}")


def scan_configured_servers() -> dict:
    """Return a safe local scan report for every configured MCP server."""
    rows = []
    for name, cfg in load_configured_servers().items():
        issues = _server_config_issues(name, cfg)
        warnings = _server_config_warnings(name, cfg)
        rows.append({
            "name": name,
            "enabled": effective_enabled(name, cfg),
            "command": cfg.get("command"),
            "args_count": len(cfg.get("args") or []) if isinstance(cfg.get("args") or [], list) else 0,
            "catalog_reviewed": _is_catalog_reviewed(name, cfg),
            "status": "error" if issues else "ok",
            "issues": issues,
            "warnings": warnings,
        })
    ok = all(row["status"] == "ok" for row in rows)
    return {
        "ok": ok,
        "server_count": len(rows),
        "error_count": sum(1 for row in rows if row["status"] == "error"),
        "warning_count": sum(len(row["warnings"]) for row in rows),
        "servers": rows,
    }


def list_server_rows() -> list[dict]:
    return [
        server_row(name, cfg)
        for name, cfg in sorted(load_configured_servers().items())
    ]


def _clear_registered_mcp_tools() -> None:
    for name in [n for n in tools.REGISTRY if n.startswith(MCP_TOOL_PREFIX)]:
        tools.REGISTRY.pop(name, None)


def _with_runtime_env(cfg: dict) -> dict:
    """Add app-owned runtime env defaults without mutating the saved config."""
    out = dict(cfg)
    env = {str(k): str(v) for k, v in (cfg.get("env") or {}).items()}
    if basename(str(cfg.get("command") or "")) == "npx":
        env = mcp_catalog.npx_runtime_env(env)
    if env:
        out["env"] = env
    return out


def _flatten_exception_messages(exc: BaseException) -> list[str]:
    if isinstance(exc, BaseExceptionGroup):
        messages: list[str] = []
        for sub in exc.exceptions:
            messages.extend(_flatten_exception_messages(sub))
        return messages
    text = str(exc).strip()
    return [text] if text else [exc.__class__.__name__]


def _server_error(exc: Exception, stderr: str) -> RuntimeError:
    parts = [p for p in _flatten_exception_messages(exc) if p and not p.startswith("unhandled errors in a TaskGroup")]
    detail = "; ".join(dict.fromkeys(parts)) or str(exc) or exc.__class__.__name__
    stderr = "\n".join(line.strip() for line in stderr.splitlines() if line.strip())
    if stderr:
        tail = "\n".join(stderr.splitlines()[-8:])
        detail = f"{detail}\n{tail}"
    return RuntimeError(detail)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = f"...<truncated {len(text) - limit} chars>"
    return text[:max(0, limit - len(marker))] + marker


def _redact_string(value: str) -> str:
    return _AUDIT_SECRET_VALUE_RE.sub(
        lambda m: f"{m.group(1)}[REDACTED]" if m.group(1) and m.group(1).lower().startswith("bearer") else "[REDACTED]",
        value,
    )


def _audit_safe(value, *, depth: int = 0):
    if depth >= 5:
        return "<max-depth>"
    if isinstance(value, dict):
        out = {}
        for i, (key, val) in enumerate(value.items()):
            if i >= 30:
                out["<truncated_keys>"] = len(value) - i
                break
            key_text = str(key)
            out[key_text] = "[REDACTED]" if _AUDIT_SECRET_KEY_RE.search(key_text) else _audit_safe(val, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        out = [_audit_safe(v, depth=depth + 1) for v in list(value)[:30]]
        if len(value) > 30:
            out.append(f"<truncated {len(value) - 30} items>")
        return out
    if isinstance(value, str):
        return _redact_string(_truncate(value, _AUDIT_SUMMARY_MAX_CHARS))
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _truncate(str(value), _AUDIT_SUMMARY_MAX_CHARS)


def _summary(value) -> str:
    try:
        text = json.dumps(_audit_safe(value), ensure_ascii=False, sort_keys=True, default=str)
    except Exception:
        text = json.dumps(_truncate(str(value), _AUDIT_SUMMARY_MAX_CHARS))
    return _truncate(text, _AUDIT_SUMMARY_MAX_CHARS)


def _short_error(error: object) -> str:
    return _truncate(_redact_string(str(error)), _AUDIT_ERROR_MAX_CHARS)


def _record_tool_call_best_effort(*, server: str, tool_name: str, mutates: bool,
                                  status: str, arguments: dict, output=None,
                                  error: object | None = None) -> None:
    try:
        db.add_mcp_tool_call(
            server=server,
            tool=tool_name,
            mutates=mutates,
            status=status,
            error=_short_error(error) if error else None,
            input_summary=_summary(arguments or {}),
            output_summary=_summary(output) if output is not None else None,
        )
    except Exception as audit_exc:
        log.warning("mcp: failed to record tool-call audit for %s/%s: %s", server, tool_name, audit_exc)


@asynccontextmanager
async def _session(cfg: dict):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    cfg = _with_runtime_env(cfg)
    params = StdioServerParameters(
        command=cfg["command"],
        args=cfg.get("args") or [],
        # Pass ONLY the server's declared env — never the app's whole environment
        # (would leak cloud keys / the secrets key into the subprocess).
        env=cfg.get("env") or None,
        cwd=cfg.get("cwd"),
    )
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
        try:
            async with stdio_client(params, errlog=stderr) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session
        except Exception as exc:
            stderr.seek(0)
            raise _server_error(exc, stderr.read()) from exc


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


def _make_run(cfg: dict, tool_name: str, server_name: str = "unknown", mutates: bool = True):
    def run(params: dict, ctx) -> dict:
        # Called inside asyncio.to_thread (no running loop) → asyncio.run is safe.
        arguments = params or {}
        try:
            out = asyncio.run(_call(cfg, tool_name, arguments))
        except Exception as exc:
            _record_tool_call_best_effort(
                server=server_name,
                tool_name=tool_name,
                mutates=mutates,
                status="error",
                arguments=arguments,
                error=exc,
            )
            raise
        status = "error" if out.get("is_error") else "ok"
        _record_tool_call_best_effort(
            server=server_name,
            tool_name=tool_name,
            mutates=mutates,
            status=status,
            arguments=arguments,
            output=out,
            error=out.get("text") if out.get("is_error") else None,
        )
        return out
    return run


def _mcp_tool_mutates(server_name: str, mt) -> bool:
    annotations = getattr(mt, "annotations", None)
    read_only = getattr(annotations, "readOnlyHint", None) if annotations is not None else None
    if read_only is True:
        return False
    if f"{server_name}/{mt.name}" in _READ_ONLY_TOOL_NAMES or mt.name in _READ_ONLY_TOOL_NAMES:
        return False
    return True


async def sync() -> dict:
    """Rebuild registered MCP tools and status from config + DB overrides.

    Non-fatal: a server that fails to start is kept disconnected with its error.
    """
    _clear_registered_mcp_tools()
    SERVER_STATUS.clear()
    total = 0
    configured = load_configured_servers()
    for name, cfg in configured.items():
        if not effective_enabled(name, cfg):
            SERVER_STATUS[name] = {"connected": False, "tool_count": 0, "error": None}
            continue
        try:
            validate_server_config(name, cfg)
            mcp_tools = await _discover(cfg)
        except Exception as e:  # a broken server must never break startup
            log.warning("mcp: server '%s' failed to start / list tools: %s", name, e)
            SERVER_STATUS[name] = {"connected": False, "tool_count": 0, "error": str(e)}
            continue
        for mt in mcp_tools:
            mutates = _mcp_tool_mutates(name, mt)
            tools.register(tools.Tool(
                name=f"{MCP_TOOL_PREFIX}{name}__{mt.name}",
                description=(mt.description or f"{name}: {mt.name}")[:1000],
                input_schema=mt.inputSchema or {"type": "object", "properties": {}},
                run=_make_run(cfg, mt.name, server_name=name, mutates=mutates),
                mutates=mutates,
            ))
            total += 1
        SERVER_STATUS[name] = {"connected": True, "tool_count": len(mcp_tools), "error": None}
        log.info("mcp: registered %d tool(s) from '%s'", len(mcp_tools), name)
    return {"servers": list_server_rows(), "total_tools": total}


async def register_all() -> int:
    """Backward-compatible wrapper for older callers/tests."""
    result = await sync()
    return int(result["total_tools"])
