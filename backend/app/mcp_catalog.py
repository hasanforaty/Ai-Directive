"""Curated 'recommended MCP servers' — a small vetted starter set for one-click add.

Like `catalog.py` for models, this is a SEED, not the source of truth: the MCP
ecosystem churns, so verify package names/versions against the official registry
(registry.modelcontextprotocol.io) and treat the live registry as the real list.

SECURITY: an MCP server is third-party code that runs **unsandboxed on the host**
(unlike agent code in Docker). Catalog installs require explicit trust and are
written disabled so install does not start host code. Prefer official publishers,
pin versions where you can (set `version`), and add package scanning before
enabling when that gate exists. Mutating MCP tools are already approval-gated in
the agent loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config


NPM_CACHE_ENV = "NPM_CONFIG_CACHE"
CATALOG_REVIEW_KEY = "_aidir_catalog_review"


def default_npm_cache_dir() -> str:
    """App-owned npm cache for npx-launched catalog servers.

    Using ~/.npm makes one-click MCP installs depend on the user's global npm
    cache permissions. A local cache keeps catalog servers self-contained.
    """
    path = config.BACKEND_DIR / "data" / "npm-cache"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def npx_runtime_env(env: dict | None = None) -> dict:
    out = {str(k): str(v) for k, v in (env or {}).items()}
    out.setdefault(NPM_CACHE_ENV, default_npm_cache_dir())
    out.setdefault("NPM_CONFIG_AUDIT", "false")
    out.setdefault("NPM_CONFIG_FUND", "false")
    out.setdefault("NPM_CONFIG_UPDATE_NOTIFIER", "false")
    return out


@dataclass
class CatalogEntry:
    key: str                  # stable id + the server name written into the config
    name: str                 # display name
    description: str
    category: str             # dev | data | reasoning | memory | utility
    command: str              # launcher: 'npx' (node) or 'uvx' (python)
    args: list[str]           # pinned launch args
    env: list[str] = field(default_factory=list)   # required env vars → prompt for these
    version: str | None = None  # optional pin; appended as pkg@version when set
    homepage: str = ""
    note: str = ""            # one-line caveat / what it touches


# Deliberately small + complementary to the built-in tools (we already ship
# sandboxed file/command tools + SSRF-guarded web_fetch/web_search + SearXNG, so
# filesystem / fetch / search MCP servers are intentionally NOT bundled).
CATALOG: list[CatalogEntry] = [
    CatalogEntry(
        key="git", name="Git", category="dev",
        description="Read, search, and operate on a local git repository.",
        command="uvx", args=["mcp-server-git"],
        homepage="https://github.com/modelcontextprotocol/servers/tree/main/src/git",
        note="Acts on the repo in the server's working directory. Pairs with the coding agent.",
    ),
    CatalogEntry(
        key="github", name="GitHub", category="dev",
        description="Browse repos, issues, and pull requests on GitHub.",
        command="npx", args=["-y", "@modelcontextprotocol/server-github"],
        env=["GITHUB_PERSONAL_ACCESS_TOKEN"],
        homepage="https://github.com/modelcontextprotocol/servers/tree/main/src/github",
        note="Needs a personal access token (stored in the local MCP config file).",
    ),
    CatalogEntry(
        key="sequential-thinking", name="Sequential Thinking", category="reasoning",
        description="A step-by-step reasoning scaffold the agent can call.",
        command="npx", args=["-y", "@modelcontextprotocol/server-sequential-thinking"],
        homepage="https://github.com/modelcontextprotocol/servers/tree/main/src/sequentialthinking",
        note="No config; local only.",
    ),
    CatalogEntry(
        key="memory", name="Memory", category="memory",
        description="A lightweight knowledge-graph memory across turns.",
        command="npx", args=["-y", "@modelcontextprotocol/server-memory"],
        homepage="https://github.com/modelcontextprotocol/servers/tree/main/src/memory",
        note="No config; complements the roadmapped RAG memory.",
    ),
    CatalogEntry(
        key="time", name="Time", category="utility",
        description="Current time and timezone conversions.",
        command="uvx", args=["mcp-server-time"],
        homepage="https://github.com/modelcontextprotocol/servers/tree/main/src/time",
        note="No config; local only.",
    ),
    CatalogEntry(
        key="markitdown", name="MarkItDown", category="data",
        description="Convert local files, URLs, and office documents into Markdown.",
        command="uvx", args=["markitdown-mcp"],
        homepage="https://github.com/microsoft/markitdown/tree/main/packages/markitdown-mcp",
        note="Microsoft MarkItDown MCP exposes convert_to_markdown(uri); only enable it for trusted files/URLs.",
    ),
]


def get(key: str) -> CatalogEntry | None:
    return next((e for e in CATALOG if e.key == key), None)


def to_config(entry: CatalogEntry, env_values: dict | None = None, *, enabled: bool | None = None) -> dict:
    """Build the stdio server config (Claude-Desktop shape) for a catalog entry."""
    args = list(entry.args)
    if entry.version and args:
        args[-1] = f"{args[-1]}@{entry.version}"   # pin the package spec
    cfg: dict = {
        "command": entry.command,
        "args": args,
        CATALOG_REVIEW_KEY: {"key": entry.key, "reviewed": True},
    }
    if enabled is not None:
        cfg["enabled"] = enabled
    env: dict[str, str] = {}
    if entry.env:
        env.update({k: (env_values or {}).get(k, "") for k in entry.env})
    if entry.command == "npx":
        env = npx_runtime_env(env)
    if env:
        cfg["env"] = env
    return cfg
