"""FastAPI app — the model hub + unified streaming chat (Phase 1).

Endpoints:
  GET    /api/health
  GET    /api/models                 list local + cloud models
  GET    /api/patterns               available interaction patterns
  GET    /api/agent/skills           installed agent SKILL.md instruction packs
  GET    /api/settings               current ollama host + which keys are set
  PUT    /api/settings               update ollama host
  GET    /api/conversations          list
  POST   /api/conversations          create
  GET    /api/conversations/{id}     one, with messages
  DELETE /api/conversations/{id}     delete
  POST   /api/chat                   SSE stream of a model reply (persists both messages)
"""

import asyncio
import html
import ipaddress
import json
import mimetypes
import re
import secrets
import shutil
import socket
import sqlite3
import tempfile
import time
import uuid
from collections import deque
from pathlib import Path
from typing import AsyncIterator
from urllib.parse import urlparse

import httpx
import psutil
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import catalog, config, context, db, diagnostics, embeds, gateway, grounding, import_review, mcp_catalog, mcp_client, memory, model_runtime, observability, prompt_budget, provider_profiles, provider_smoke, registry, remote_nodes, secret_store, skill_catalog, skills, structured, tools, tts, usage, voice_models, workflow
from .agents import role_catalog, roles as agent_roles
from .patterns import ChatRequest, get_pattern, list_patterns
from .patterns.base import seat_labels
from .providers import huggingface, ollama, ollama_library

# Served MIME per audio extension ComfyUI may produce (SaveAudio → flac default).
_AUDIO_MIME = {"flac": "audio/flac", "wav": "audio/wav", "mp3": "audio/mpeg",
               "ogg": "audio/ogg", "opus": "audio/opus", "m4a": "audio/mp4"}


def _host_ram_gb() -> float:
    return round(psutil.virtual_memory().total / 1024 ** 3, 1)

app = FastAPI(title="AI Directive — backend", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


RESPONSE_PROFILE_KEY = "response_profile"
RESPONSE_PROFILES = {"balanced", "concise"}
GROUNDED_CHAT_PATTERNS = {"single_chat", "council", "group_chat", "solo_performance", "self_refine", "debate", "self_moa"}
MEMBER_JUDGE_PATTERNS = {"council", "debate"}
AGENTIC_CHAT_MAX_STEPS = 6
AGENTIC_CHAT_BUILTIN_TOOLS = {
    "web_search": "use_web",
    "web_fetch": "use_web",
    "rag_search": "use_docs",
    "memory_search": "use_memory",
}
CHAT_RUN_TASKS: set[asyncio.Task] = set()
CHAT_STREAM_DONE = object()
EMBED_RATE_WINDOWS: dict[str, deque[float]] = {}
NODE_SERVING_TOKEN_KEY = "node_serving_token_ciphertext"
CONCISE_SYSTEM_MESSAGE = (
    "Answer in a concise technical style. Remove filler, hedging, and pleasantries. "
    "Keep necessary caveats, code, commands, and exact identifiers. Prefer compact bullets when useful."
)


def _response_profile() -> str:
    profile = db.get_setting(RESPONSE_PROFILE_KEY, "balanced") or "balanced"
    return profile if profile in RESPONSE_PROFILES else "balanced"


def _validate_response_profile(profile: str) -> str:
    if profile not in RESPONSE_PROFILES:
        raise HTTPException(400, "response_profile must be 'balanced' or 'concise'")
    return profile


def _apply_conversation_prompt(messages: list[dict], conv: dict) -> list[dict]:
    """Prepend the conversation's own system prompt (Chat header → Persona)."""
    sp = str(conv.get("system_prompt") or "").strip()
    if not sp:
        return messages
    return [{"role": "system", "content": sp}, *messages]


def _apply_response_profile(messages: list[dict]) -> list[dict]:
    if _response_profile() != "concise":
        return messages
    return [{"role": "system", "content": CONCISE_SYSTEM_MESSAGE}, *messages]


def _apply_system_prompts(messages: list[dict], conv: dict) -> list[dict]:
    """A per-conversation persona REPLACES the global response profile.

    Small local models can't serve two masters: stacking or even merging the
    concise-style instruction with a persona makes them drop the persona
    (reproduced live at temperature 0 against qwen2.5-coder-7b — persona alone
    is followed 100%, persona+concise in any arrangement is ignored). The
    profile is a global default; the user's explicit per-conversation
    instruction outranks it."""
    persona = str(conv.get("system_prompt") or "").strip()
    if not persona:
        return _apply_response_profile(messages)
    return [{"role": "system", "content": persona}, *messages]


def _compact_jsonish(value, limit: int = 600) -> str:
    if value is None:
        return ""
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except TypeError:
        text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit] + "...<truncated>"


def _agentic_chat_tools(body: "ChatBody") -> list[str]:
    enabled = {
        "use_web": body.use_web,
        "use_docs": body.use_docs,
        "use_memory": body.use_memory,
    }
    allowed: list[str] = []
    for name, gate in AGENTIC_CHAT_BUILTIN_TOOLS.items():
        tool = tools.get(name)
        if tool and not tool.mutates and enabled.get(gate):
            allowed.append(name)
    for name, tool in tools.REGISTRY.items():
        if name.startswith("mcp__") and not tool.mutates:
            if body.mcp_tools is None or name in body.mcp_tools:
                allowed.append(name)
    return sorted(set(allowed))


def _agentic_goal_from_history(history: list[dict]) -> str:
    lines: list[str] = []
    for message in history:
        role = message.get("role", "user")
        content = message.get("content", "")
        lines.append(f"{role}: {_compact_jsonish(content, 4000)}")
    return (
        "Answer the latest user message. You may call the enabled read-only tools when they are useful. "
        "When a tool returns evidence, summarize it clearly and cite source titles or URLs when available.\n\n"
        "Conversation:\n" + "\n\n".join(lines)
    )


def _text_len(value) -> int:
    return usage.text_len(value)


def _estimate_tokens_from_chars(chars: int) -> int:
    return usage.estimate_tokens_from_chars(chars)


def _estimate_messages_tokens(messages: list[dict]) -> int:
    return _estimate_tokens_from_chars(sum(_text_len(m.get("content")) for m in messages))


def _provider_usage_totals(provider_by_source: dict[str, dict]) -> dict:
    totals: dict[str, int] = {}
    for usage in provider_by_source.values():
        for src_key, dst_key in (
            ("input_tokens", "input_tokens"),
            ("output_tokens", "output_tokens"),
            ("total_tokens", "total_tokens"),
        ):
            value = usage.get(src_key)
            if isinstance(value, int):
                totals[dst_key] = totals.get(dst_key, 0) + value
    return totals


def _usage_snapshot(
    *,
    req: ChatRequest,
    output_by_source: dict[str, str],
    started_at: float,
    provider_by_source: dict[str, dict] | None = None,
) -> dict:
    provider_by_source = provider_by_source or {}
    input_tokens = _estimate_messages_tokens(req.messages)
    transcript = req.options.get("transcript")
    if transcript:
        input_tokens += _estimate_tokens_from_chars(
            sum(len(f"{m.get('speaker', '')}: {m.get('content', '')}") for m in transcript)
        )
    outputs = {
        source: {
            "output_tokens_est": _estimate_tokens_from_chars(len(text)),
            "chars": len(text),
            **provider_by_source.get(source, {}),
            "estimated": source not in provider_by_source,
        }
        for source, text in output_by_source.items()
        if text
    }
    provider_totals = _provider_usage_totals(provider_by_source)
    usage = {
        "input_tokens_est": input_tokens,
        "output_tokens_est": sum(item["output_tokens_est"] for item in outputs.values()),
        "total_tokens_est": input_tokens + sum(item["output_tokens_est"] for item in outputs.values()),
        "duration_ms": max(0, round((time.perf_counter() - started_at) * 1000)),
        "sources": outputs,
        "estimated": not bool(provider_totals.get("total_tokens")),
        "usage_source": "provider" if provider_totals.get("total_tokens") else "estimate",
    }
    usage.update(provider_totals)
    return usage


def _consume_provider_usage(ev, provider_by_source: dict[str, dict]) -> bool:
    if ev.type != "status" or not isinstance(ev.data, dict):
        return False
    if ev.data.get("phase") != "provider_usage":
        return False
    usage = ev.data.get("usage")
    if isinstance(usage, dict):
        provider_by_source[ev.source] = usage
    return True


def _latest_user_text(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        return content if isinstance(content, str) else json.dumps(content)
    return ""


def _with_grounded_latest_user(messages: list[dict], context_block: str) -> list[dict]:
    out = [dict(message) for message in messages]
    for i in range(len(out) - 1, -1, -1):
        if out[i].get("role") != "user":
            continue
        content = out[i].get("content")
        if isinstance(content, str):
            out[i]["content"] = f"{context_block}\n\n---\n\nQuestion: {content}"
        return out
    return out


def _memory_recall_for_turn(question: str, *, use_memory: bool,
                            memory_scope: str = "app",
                            memory_project_path: str | None = None,
                            memory_tags: list[str] | None = None) -> tuple[str, list[dict]]:
    if not use_memory:
        return "", []
    return memory.recall(
        question,
        scope=memory_scope,
        project_path=memory_project_path,
        tags=memory_tags or [],
    )


@app.on_event("startup")
async def _startup() -> None:
    db.init_db()
    _cleanup_orphaned_chat_attachments()
    db.seed_library(catalog.CATALOG)  # one-time; user removals persist
    observability.init_observability()  # opt-in Langfuse tracing (no-op if unset)
    await mcp_client.sync()  # register MCP-server tools + status (no-op if unconfigured)
    from . import scheduler
    scheduler.start()  # register cron jobs for scheduled workflows


# --- request bodies ---------------------------------------------------------

class ConversationSettingsBody(BaseModel):
    """Per-conversation model behavior. Explicit null/empty clears a field."""
    system_prompt: str | None = None
    temperature: float | None = None


class CreateConversation(BaseModel):
    title: str = "New chat"
    model_id: str | None = None
    kind: str = "chat"  # 'chat' | 'council' — keeps each page's history separate


class UpdateSettings(BaseModel):
    ollama_host: str | None = None
    response_profile: str | None = None
    # RAG models, runtime-configurable ('' clears back to the env default).
    rag_embed_model: str | None = None
    rag_rerank_model: str | None = None
    rag_context_model: str | None = None


class ProviderKeyBody(BaseModel):
    api_key: str


class ProviderProfileBody(BaseModel):
    profile: dict


class RemoteNodeBody(BaseModel):
    name: str
    base_url: str
    token: str
    slug: str | None = None
    enabled: bool = True
    timeout_seconds: float = 120
    max_request_bytes: int = 1_048_576


class RemoteNodePatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    token: str | None = None
    slug: str | None = None
    enabled: bool | None = None
    timeout_seconds: float | None = None
    max_request_bytes: int | None = None


class ModelName(BaseModel):
    name: str


class WorkflowStep(BaseModel):
    type: str                       # 'ai' | 'code' | 'tool'
    label: str | None = None
    config: dict = {}
    input_schema: dict | None = None
    output_schema: dict | None = None


class WorkflowBody(BaseModel):
    name: str = "New workflow"
    schedule: str | None = None
    steps: list[WorkflowStep] = []


class WorkflowRunBody(BaseModel):
    allow_host_generated_code: bool = False
    allow_mutating_tools: bool = False


class ImportBody(BaseModel):
    name: str
    path: str
    projector: str | None = None  # optional mmproj .gguf for vision models


class DownloadBody(BaseModel):
    name: str
    url: str
    projector_url: str | None = None  # optional mmproj .gguf URL for vision models


class LibraryEntry(BaseModel):
    name: str
    label: str | None = None
    params: str | None = None
    size_gb: float | None = None
    min_ram_gb: int | None = None
    family: str | None = None
    tags: list[str] | None = None
    description: str | None = None


class ChatBody(BaseModel):
    conversation_id: int
    model_id: str
    content: str
    pattern_id: str = "single_chat"
    attachments: list[str] | None = None
    # council-only: the panel + the judge. Ignored by single_chat.
    members: list[str] | None = None
    judge: str | None = None
    # council/debate: optional persona per member seat — {"0": "skeptic", ...}
    # (seat index → installed agent-role name). Viewpoint diversity, not an
    # accuracy claim: each member gets the role's system prompt.
    member_roles: dict[str, str] | None = None
    # group-chat only: the AIs in the room.
    participants: list[str] | None = None
    # grounding: retrieve from your docs / the web before answering (single+council+group).
    use_web: bool = False
    use_docs: bool = False
    use_memory: bool = False
    doc_tags: list[str] = []
    memory_tags: list[str] = []
    memory_scope: str = "app"
    memory_project_path: str | None = None
    fetch_urls: list[str] = []
    # context sent to the model: "auto" keeps the rolling summary behavior,
    # "last_n" sends only the last memory_turns messages, and "off" sends only
    # the current user turn.
    memory_mode: str = "auto"
    memory_turns: int = context.DEFAULT_MEMORY_TURNS
    compact_now: bool = False
    compact_model: str | None = None
    allow_paid_compaction: bool = False
    # Regenerate: retry the latest answer. The trailing assistant message is
    # replaced; no new user message is persisted (content = the last user turn).
    regenerate: bool = False
    # Edit the last user message: like regenerate, but the last user row's
    # content is UPDATED to `content` first (no new user row). v1 edits text
    # only — attachments on the edited turn are dropped.
    edit_last: bool = False
    # Agentic chat: opt-in ReAct loop for normal Chat, limited to read-only tools.
    tool_calling: bool = False
    tool_mode: str = "read_only"
    tool_calling_max_steps: int = 4
    # Optional subset of read-only MCP tool names to expose to the agent loop.
    # None (absent) = all registered read-only MCP tools (default, backward
    # compatible). A list narrows to that subset; it can never widen — names
    # that aren't registered, non-MCP, or mutating are simply ignored because
    # _agentic_chat_tools filters the registry first and intersects after.
    mcp_tools: list[str] | None = None


class CompleteBody(BaseModel):
    """Stateless completion for programmatic clients (e.g. the CLI)."""
    messages: list[dict]
    model_id: str
    pattern_id: str = "single_chat"
    members: list[str] | None = None      # council panel
    judge: str | None = None              # council judge
    member_roles: dict[str, str] | None = None  # seat index -> role name
    participants: list[str] | None = None  # group_chat speakers
    use_web: bool = False
    use_docs: bool = False
    use_memory: bool = False
    doc_tags: list[str] = []
    memory_tags: list[str] = []
    memory_scope: str = "app"
    memory_project_path: str | None = None
    fetch_urls: list[str] = []
    compact_now: bool = False
    compact_model: str | None = None
    allow_paid_compaction: bool = False


class ContextPreflightBody(BaseModel):
    """Context budget preview/compaction for CLI and future chat controls."""
    messages: list[dict]
    model_id: str
    compact_now: bool = False
    compact_model: str | None = None
    allow_paid_compaction: bool = False
    memory_turns: int = context.DEFAULT_MEMORY_TURNS


class CoStormScaffoldBody(BaseModel):
    model_id: str
    question: str
    sources: list[str] = []
    perspective_count: int = 4


class NodeCompleteBody(BaseModel):
    """Stateless completion served to another AI Directive controller."""
    messages: list[dict]
    model_id: str


class AnthropicMessageBody(BaseModel):
    """Minimal Anthropic /v1/messages compatibility body."""
    model: str
    messages: list[dict]
    system: str | list[dict] | None = None
    max_tokens: int | None = None
    stream: bool = False
    temperature: float | None = None
    metadata: dict | None = None
    stop_sequences: list[str] | None = None


class AnthropicCountTokensBody(BaseModel):
    """Minimal Anthropic /v1/messages/count_tokens compatibility body."""
    model: str
    messages: list[dict]
    system: str | list[dict] | None = None


class OpenAIChatMessage(BaseModel):
    model_config = {"extra": "forbid"}

    role: str
    content: str | list[dict] | None = None


class OpenAIChatCompletionBody(BaseModel):
    """Minimal OpenAI /v1/chat/completions compatibility body."""
    model_config = {"extra": "forbid"}

    model: str
    messages: list[OpenAIChatMessage]
    stream: bool = False
    temperature: float | None = None
    max_tokens: int | None = None


class OpenAISpeechBody(BaseModel):
    """Minimal OpenAI /v1/audio/speech compatibility body (TTS gateway routes)."""
    model: str                                # the gateway alias
    input: str                                # text to synthesize
    voice: str | None = None                  # a voice id; falls back to route default
    response_format: str | None = None        # mp3 | flac | wav (best-effort)
    speed: float | None = None                # accepted for compatibility; not applied
    seed: int | None = None                   # optional; echoed via X-Voice-Seed


class GatewayConnectionBody(BaseModel):
    name: str
    api_style: str = "openai"
    model_alias: str
    route_type: str = "chat"
    route_config: dict = {}
    limits: dict = {}
    enabled: bool = True


class GatewayConnectionPatch(BaseModel):
    name: str | None = None
    api_style: str | None = None
    model_alias: str | None = None
    route_type: str | None = None
    route_config: dict | None = None
    limits: dict | None = None
    enabled: bool | None = None


class GatewayTestBody(BaseModel):
    prompt: str


class EmbedChatBody(BaseModel):
    name: str
    connection_id: int
    allowed_origins: list[str] = []
    widget_config: dict = {}
    limits: dict = {}
    enabled: bool = True


class EmbedChatPatch(BaseModel):
    name: str | None = None
    connection_id: int | None = None
    allowed_origins: list[str] | None = None
    widget_config: dict | None = None
    limits: dict | None = None
    enabled: bool | None = None


class EmbedChatMessage(BaseModel):
    model_config = {"extra": "forbid"}

    role: str
    content: str


class EmbedChatRequestBody(BaseModel):
    model_config = {"extra": "forbid"}

    key: str
    messages: list[EmbedChatMessage]
    parent_origin: str | None = None
    session_id: str | None = None


class AgentRunBody(BaseModel):
    goal: str
    model_id: str
    mode: str = "auto"                       # 'auto' | 'approve'
    tools: list[str] | None = None           # allowed tool names (default depends on workspace)
    max_steps: int = 12
    workspace: bool = False                  # create a sandboxed build/run workspace
    team: bool = False                       # run the role-pipeline team pattern instead of a single agent
    data_files: list[str] | None = None      # host paths (under browse roots) copied into the workspace
    use_memory: bool = False                 # prepend explicit Second Mind recall to the goal
    memory_tags: list[str] = []
    memory_scope: str = "app"


class TtsRequestBody(BaseModel):
    text: str
    voice: str | None = None                 # voice id: preset:<speaker> | designed:<id>; defaults to first preset
    seed: int | None = None                  # optional; applied + echoed when the node supports it


class DesignedVoiceBody(BaseModel):
    name: str
    instruct: str                            # the voice description (VoiceDesignNode)
    seed: int | None = None                  # optional fixed seed for reproducible renders


class VoiceModelDownloadBody(BaseModel):
    repo: str                                # a Qwen3-TTS repo id from the voice_models catalog


class MemoryNoteBody(BaseModel):
    title: str
    body: str
    scope: str = "app"
    project_path: str | None = None
    tags: list[str] = []
    links: list[str] = []
    pinned: bool = False
    importance: float = 0.0
    source: str | None = "manual"
    source_ref: str | None = None


class MemorySearchBody(BaseModel):
    query: str
    scope: str = "app"
    project_path: str | None = None
    tags: list[str] = []
    k: int | None = None


class MemoryExtractBody(BaseModel):
    text: str
    scope: str = "app"
    project_path: str | None = None
    tags: list[str] = []
    source: str = "manual"
    source_ref: str | None = None
    mode: str = "explicit"
    model_id: str | None = None


class McpToggleBody(BaseModel):
    enabled: bool


class McpInstallBody(BaseModel):
    key: str                          # a catalog entry key
    env: dict[str, str] | None = None  # values for the entry's required env vars
    trust_confirmed: bool = False      # user acknowledged this starts unsandboxed host code when enabled


class RoleInstallBody(BaseModel):
    key: str                          # a curated role catalog entry key


class SkillInstallBody(BaseModel):
    key: str                          # a curated skill catalog entry key


class ImportPreviewBody(BaseModel):
    kind: import_review.ImportKind    # 'role' | 'skill'
    url: str                          # GitHub blob or raw markdown URL


class ImportInstallBody(BaseModel):
    kind: import_review.ImportKind
    candidate_id: str


class CloudModelToggleBody(BaseModel):
    id: str
    enabled: bool


class RagIngestBody(BaseModel):
    """Ingest a document into RAG: provide `text`, or a `url` to fetch first."""
    title: str | None = None
    text: str | None = None
    url: str | None = None
    tags: list[str] = []
    converter: str = "built-in"
    # Contextual retrieval (slower ingest): a short model-generated context is
    # embedded/indexed with each chunk. `context_model` overrides the
    # AIDIR_RAG_CONTEXT_MODEL default.
    contextualize: bool = False
    context_model: str | None = None


def _resolve_rag_context_model(contextualize: bool, context_model: str | None) -> str | None:
    if not contextualize and not context_model:
        return None
    model = (context_model or "").strip() or db.get_setting("rag_context_model") or config.RAG_CONTEXT_MODEL
    if not model:
        raise HTTPException(400, "contextual ingest needs a model — pass context_model "
                                 "or set AIDIR_RAG_CONTEXT_MODEL")
    return model


class RagSearchBody(BaseModel):
    query: str
    k: int | None = None
    tags: list[str] = []
    # Optional per-search LLM reranker override (falls back to the rag_rerank_model setting).
    rerank_model: str | None = None


class RagTagsBody(BaseModel):
    tags: list[str] = []


def _default_rag_title(text: str) -> str:
    for line in text.splitlines():
        clean = " ".join(line.strip().split())
        if clean:
            return clean[:80]
    return "Pasted document"


class ProviderSmokeBody(BaseModel):
    model_id: str
    allow_paid: bool = False
    timeout_seconds: float = 20


class ApprovalBody(BaseModel):
    approved: bool = True


# --- meta -------------------------------------------------------------------

@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "ollama_reachable": await ollama.is_reachable()}


@app.get("/api/diagnostics")
async def get_diagnostics() -> dict:
    """First-run diagnostics: can the user chat, and if not, how to fix it."""
    return await diagnostics.collect()


def _test_commands() -> list[dict]:
    return [
        {"id": "backend", "label": "Backend tests", "command": "cd backend && uv run pytest"},
        {"id": "frontend", "label": "Frontend build", "command": "cd frontend && npm run build"},
        {"id": "cli", "label": "CLI tests", "command": "cd cli && uv run pytest"},
    ]


def _service_row(
    service_id: str,
    name: str,
    level: str,
    status: str,
    detail: str,
    *,
    url: str | None = None,
    page: str | None = None,
) -> dict:
    return {
        "id": service_id,
        "name": name,
        "level": level,
        "status": status,
        "detail": detail,
        "url": url,
        "page": page,
    }


async def _searxng_service_row() -> dict:
    if not config.WEB_ENABLED:
        return _service_row("searxng", "SearXNG", "disabled", "disabled", "Web access is disabled by AIDIR_WEB_ENABLED.")
    if not config.SEARXNG_URL:
        return _service_row(
            "searxng",
            "SearXNG",
            "warn",
            "not configured",
            "Set AIDIR_SEARXNG_URL or run docker compose --profile search up.",
        )
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=max(config.WEB_TIMEOUT, 5.0)) as client:
            resp = await client.get(f"{config.SEARXNG_URL}/search", params={"q": "health", "format": "json"})
            resp.raise_for_status()
            result_count = len((resp.json().get("results") or []))
    except Exception as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        return _service_row("searxng", "SearXNG", "error", "unhealthy", f"Search endpoint failed: {detail}", url=config.SEARXNG_URL)
    elapsed = time.perf_counter() - started
    if elapsed > 3.0:
        return _service_row(
            "searxng",
            "SearXNG",
            "warn",
            "slow",
            f"Search JSON endpoint returned {result_count} result rows in {elapsed:.1f}s.",
            url=config.SEARXNG_URL,
        )
    return _service_row("searxng", "SearXNG", "ok", "reachable", f"Search JSON endpoint returned {result_count} result rows.", url=config.SEARXNG_URL)


async def _dev_service_status(diag: dict, request: Request) -> list[dict]:
    node_info = _node_serving_info(request)
    mcp_rows = mcp_client.list_server_rows()
    mcp_scan = mcp_client.scan_configured_servers()
    enabled_mcp = [row for row in mcp_rows if row.get("enabled")]
    connected_mcp = [row for row in enabled_mcp if row.get("connected")]
    remote_nodes = db.list_remote_nodes()
    enabled_remote_nodes = [row for row in remote_nodes if row.get("enabled")]
    configured_keys = [name for name, row in config.provider_key_status().items() if row.get("present")]
    gateway_connections = db.list_api_connections()
    enabled_gateway = [row for row in gateway_connections if row.get("enabled")]
    gateway_recent_errors = [row for row in db.list_api_connection_events(limit=25) if row.get("status") == "error"]

    services = [
        _service_row("backend", "Backend API", "ok", "ok", "FastAPI is responding.", url=str(request.url_for("health"))),
        _service_row(
            "ollama",
            "Ollama",
            "ok" if diag["ollama"]["reachable"] else "error",
            "reachable" if diag["ollama"]["reachable"] else "offline",
            f"{diag['ollama']['model_count']} local model rows at {diag['ollama']['host']}.",
            url=diag["ollama"]["host"],
        ),
        await _searxng_service_row(),
        _service_row(
            "sqlite",
            "SQLite",
            "ok" if db.DB_PATH.exists() else "warn",
            "ready" if db.DB_PATH.exists() else "not created",
            str(db.DB_PATH),
        ),
        _service_row(
            "sandbox",
            "Docker sandbox",
            "ok" if config.SANDBOX_CODE_STEP else "disabled",
            "enabled" if config.SANDBOX_CODE_STEP else "disabled",
            f"Workflow code sandbox image: {config.SANDBOX_IMAGE}.",
        ),
        _service_row(
            "mcp",
            "MCP servers",
            "error" if not mcp_scan["ok"] else "ok" if enabled_mcp and len(connected_mcp) == len(enabled_mcp) else ("warn" if enabled_mcp else "disabled"),
            "scan failed" if not mcp_scan["ok"] else f"{len(connected_mcp)}/{len(enabled_mcp)} connected",
            f"{len(mcp_rows)} configured server rows; {mcp_scan['error_count']} scan error(s), {mcp_scan.get('warning_count', 0)} warning(s).",
            page="Settings -> MCP servers",
        ),
        _service_row(
            "remote-serving",
            "Remote node serving",
            "ok" if node_info["configured"] else "warn",
            "configured" if node_info["configured"] else "not configured",
            "; ".join(node_info["serving_warnings"]) or "Ready to serve trusted controllers.",
            page="Settings -> Remote nodes",
        ),
        _service_row(
            "remote-nodes",
            "Configured remote nodes",
            "ok" if enabled_remote_nodes else ("warn" if remote_nodes else "disabled"),
            f"{len(enabled_remote_nodes)} enabled",
            f"{len(remote_nodes)} configured remote node rows.",
            page="Settings -> Remote nodes",
        ),
        _service_row(
            "cloud-keys",
            "Cloud provider keys",
            "ok" if configured_keys else "disabled",
            f"{len(configured_keys)} configured",
            ", ".join(configured_keys) if configured_keys else "No cloud provider keys configured.",
            page="Settings -> Models & keys",
        ),
        _service_row(
            "gateway",
            "API gateway routes",
            "error" if gateway_recent_errors else ("ok" if enabled_gateway else ("warn" if gateway_connections else "disabled")),
            f"{len(enabled_gateway)} enabled",
            f"{len(gateway_connections)} configured route rows; {len(gateway_recent_errors)} recent error event(s).",
            page="Settings -> API gateway",
        ),
    ]
    return services


@app.get("/api/dev/status")
async def dev_status(request: Request) -> dict:
    """Developer status dashboard data. No external provider calls here."""
    diag = await diagnostics.collect()
    all_models = await registry.list_models()
    available_chat = [m for m in all_models if m.get("available") and m.get("chat")]
    by_provider: dict[str, int] = {}
    for model in available_chat:
        provider = str(model.get("provider") or "unknown")
        by_provider[provider] = by_provider.get(provider, 0) + 1
    return {
        "health": {"ok": True, "ollama_reachable": diag["ollama"]["reachable"]},
        "diagnostics": diag,
        "providers": config.provider_key_status(),
        "models": {
            "total": len(all_models),
            "available_chat": len(available_chat),
            "by_provider": by_provider,
        },
        "services": await _dev_service_status(diag, request),
        "mcp_tool_calls": db.list_mcp_tool_calls(20),
        "smoke_results": provider_smoke.recent_results(),
        "test_commands": _test_commands(),
    }


@app.post("/api/dev/provider-smoke")
async def dev_provider_smoke(body: ProviderSmokeBody) -> dict:
    """Run one user-selected live completion smoke check."""
    if body.timeout_seconds <= 0 or body.timeout_seconds > 60:
        raise HTTPException(400, "timeout_seconds must be between 0 and 60")
    all_models = await registry.list_models()
    model = next((m for m in all_models if m.get("id") == body.model_id), None)
    if model is None:
        raise HTTPException(404, "model not found")
    if not model.get("available") or not model.get("chat"):
        raise HTTPException(400, "model is not available for chat")
    if model.get("paid") and not body.allow_paid:
        raise HTTPException(400, "paid model smoke checks require allow_paid=true")
    return await provider_smoke.smoke_model(body.model_id, timeout_seconds=body.timeout_seconds)


@app.get("/api/models")
async def models() -> dict:
    return {"models": await registry.list_models()}


def _node_slug() -> str:
    raw = (config.NODE_ID or config.NODE_NAME or "ai-directive-node").strip()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw).strip("-").lower()
    return slug or "ai-directive-node"


def _node_identity() -> dict:
    return {
        "id": _node_slug(),
        "name": config.NODE_NAME or config.NODE_ID or "AI Directive node",
        "version": app.version,
        "protocol_version": config.NODE_PROTOCOL_VERSION,
    }


def _stored_node_token() -> tuple[str | None, str]:
    ciphertext = db.get_setting(NODE_SERVING_TOKEN_KEY)
    if not ciphertext:
        return None, "none"
    try:
        token = secret_store.decrypt_secret(ciphertext)
    except secret_store.SecretKeyMissing:
        return None, "locked"
    except secret_store.SecretDecryptError:
        return None, "invalid"
    return (token.strip() or None), "encrypted"


def _active_node_token() -> tuple[str | None, str]:
    env_token = (config.NODE_TOKEN or "").strip()
    if env_token:
        return env_token, "env"
    return _stored_node_token()


def _require_node_token(request: Request) -> None:
    expected, source = _active_node_token()
    if not expected:
        if source in {"locked", "invalid"}:
            raise HTTPException(503, f"remote node serving token is {source}")
        raise HTTPException(503, "remote node serving is not configured")
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "invalid remote node token")
    if not secrets.compare_digest(token.strip(), expected):
        raise HTTPException(401, "invalid remote node token")


def _require_anthropic_compat_token(request: Request) -> None:
    expected = (config.ANTHROPIC_COMPAT_TOKEN or "").strip()
    if not expected:
        raise HTTPException(503, "Anthropic-compatible endpoint is not configured")
    auth = request.headers.get("authorization") or ""
    scheme, _, bearer = auth.partition(" ")
    api_key = request.headers.get("x-api-key") or ""
    supplied = bearer.strip() if scheme.lower() == "bearer" else api_key.strip()
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(401, "invalid Anthropic-compatible endpoint token")


def _anthropic_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "\n".join(p for p in parts if p)
    return str(content or "")


def _anthropic_messages(body: AnthropicMessageBody) -> list[dict]:
    out: list[dict] = []
    if body.system:
        out.append({"role": "system", "content": _anthropic_text(body.system)})
    for message in body.messages:
        role = message.get("role")
        if role not in {"user", "assistant"}:
            raise HTTPException(400, "messages role must be 'user' or 'assistant'")
        text = _anthropic_text(message.get("content"))
        if not text and role == "user" and _content_has_images(message.get("content")):
            text = " "   # image-only turn: keep it; images are attached later, if allowed
        if text:
            out.append({"role": role, "content": text})
    if not any(m["role"] == "user" for m in out):
        raise HTTPException(400, "at least one user message is required")
    return out


async def _require_anthropic_model_allowed(model_id: str) -> None:
    if not model_id or model_id.startswith("remote/"):
        raise HTTPException(400, "Anthropic-compatible endpoint requires a local model id")
    if config.ANTHROPIC_COMPAT_ALLOW_CLOUD:
        return
    for model in await registry.list_models():
        if model.get("id") != model_id:
            continue
        if model.get("provider") == "ollama" and model.get("type") == "local" and model.get("available", True) and model.get("chat", True):
            return
        raise HTTPException(400, "Anthropic-compatible endpoint serves local Ollama chat models by default")
    if not model_id.startswith("ollama/"):
        raise HTTPException(400, "Anthropic-compatible endpoint requires a local Ollama model id")


def _anthropic_sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _openai_error_response(message: str, status_code: int = 400,
                           error_type: str = "invalid_request_error",
                           code: str | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": error_type, "param": None, "code": code}},
    )


def _openai_bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return token.strip() or None


def _gateway_safe_update_payload(body: GatewayConnectionPatch) -> dict:
    updates = body.model_dump(exclude_unset=True)
    if "api_style" in updates:
        updates["api_style"] = gateway.validate_api_style(updates["api_style"])
    if "route_type" in updates:
        updates["route_type"] = gateway.validate_route_type(updates["route_type"])
    if "model_alias" in updates:
        updates["model_alias"] = gateway.validate_model_alias(updates["model_alias"])
    if "name" in updates:
        updates["name"] = str(updates["name"] or "").strip() or "API connection"
    if "route_config" in updates and not isinstance(updates["route_config"], dict):
        raise ValueError("route_config must be an object")
    if "limits" in updates and not isinstance(updates["limits"], dict):
        raise ValueError("limits must be an object")
    return updates


def _embed_safe_payload(body: EmbedChatBody | EmbedChatPatch) -> dict:
    updates = body.model_dump(exclude_unset=True)
    if "name" in updates:
        updates["name"] = str(updates["name"] or "").strip() or "Embedded chat"
    if "connection_id" in updates and not db.get_api_connection(int(updates["connection_id"])):
        raise ValueError("gateway connection not found")
    if "allowed_origins" in updates:
        updates["allowed_origins"] = embeds.validate_origins(updates["allowed_origins"] or [])
    if "widget_config" in updates and not isinstance(updates["widget_config"], dict):
        raise ValueError("widget_config must be an object")
    if "limits" in updates and not isinstance(updates["limits"], dict):
        raise ValueError("limits must be an object")
    if "widget_config" in updates:
        updates["widget_config"] = _normalize_embed_widget_config(updates["widget_config"])
    if "limits" in updates:
        updates["limits"] = _normalize_embed_limits(updates["limits"])
    return updates


def _normalize_embed_widget_config(value: dict) -> dict:
    out = dict(value or {})
    if "accent_color" in out:
        color = str(out.get("accent_color") or "").strip()
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("widget accent_color must be a hex color like #6d5df6")
        if color:
            out["accent_color"] = color
        else:
            out.pop("accent_color", None)
    if "button_label" in out:
        label = str(out.get("button_label") or "").strip()[:16]
        if label:
            out["button_label"] = label
        else:
            out.pop("button_label", None)
    if "position" in out:
        position = str(out.get("position") or "right").strip()
        if position not in {"left", "right"}:
            raise ValueError("widget position must be left or right")
        out["position"] = position
    return {k: v for k, v in out.items() if v is not None}


def _normalize_embed_limits(value: dict) -> dict:
    out = dict(value or {})
    if "retain_transcripts" in out:
        out["retain_transcripts"] = bool(out.get("retain_transcripts"))
    for key in (
        "max_messages",
        "max_request_bytes",
        "max_prompt_chars",
        "max_calls_per_minute",
        "max_transcript_rows",
        "max_transcript_storage_kb",
    ):
        if key not in out or out[key] in (None, ""):
            out.pop(key, None)
            continue
        try:
            parsed = int(out[key])
        except Exception as exc:
            raise ValueError(f"embed limit {key} must be an integer") from exc
        out[key] = max(1, parsed)
    return out


def _embed_request_origin(request: Request, body: EmbedChatRequestBody) -> str | None:
    supplied = (body.parent_origin or request.headers.get("origin") or "").strip().rstrip("/")
    if supplied:
        parsed = urlparse(supplied)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    referer = request.headers.get("referer") or ""
    parsed = urlparse(referer)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def _enforce_embed_origin(chat: dict, origin: str | None) -> None:
    allowed = [str(item).rstrip("/") for item in chat.get("allowed_origins") or []]
    if not allowed:
        return
    if origin not in allowed:
        raise PermissionError("embedded chat origin is not allowed")


def _embed_limit_int(chat: dict, key: str, default: int) -> int:
    value = (chat.get("limits") or {}).get(key)
    if value in (None, ""):
        return default
    try:
        parsed = int(value)
    except Exception as exc:
        raise ValueError(f"embed limit {key} must be an integer") from exc
    return max(1, parsed)


def _embed_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def _embed_session_id(body: EmbedChatRequestBody) -> str:
    session = str(body.session_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{8,96}", session):
        return session
    return "no-session"


def _enforce_embed_rate_limit(chat: dict, request: Request, body: EmbedChatRequestBody) -> None:
    max_calls = _embed_limit_int(chat, "max_calls_per_minute", 30)
    now = time.time()
    window_start = now - 60
    base = f"embed:{chat.get('id')}:{_embed_client_ip(request)}:{_embed_session_id(body)}"
    bucket = EMBED_RATE_WINDOWS.setdefault(base, deque())
    while bucket and bucket[0] < window_start:
        bucket.popleft()
    if len(bucket) >= max_calls:
        raise ValueError("embedded chat limit exceeded: too many requests")
    bucket.append(now)

    # Opportunistically prune stale buckets so long-running dev servers do not
    # keep abandoned browser sessions forever.
    if len(EMBED_RATE_WINDOWS) > 2000:
        stale = [key for key, values in EMBED_RATE_WINDOWS.items() if not values or values[-1] < window_start]
        for key in stale[:500]:
            EMBED_RATE_WINDOWS.pop(key, None)


def _embed_messages(body: EmbedChatRequestBody) -> list[OpenAIChatMessage]:
    out: list[OpenAIChatMessage] = []
    for message in body.messages:
        role = str(message.role or "").strip()
        if role not in {"user", "assistant", "system"}:
            raise ValueError("messages role must be 'system', 'user', or 'assistant'")
        content = str(message.content or "").strip()
        if content:
            out.append(OpenAIChatMessage(role=role, content=content))
    if not any(m.role == "user" for m in out):
        raise ValueError("at least one user message is required")
    return out


def _enforce_embed_limits(chat: dict, body: EmbedChatRequestBody, messages: list[OpenAIChatMessage]) -> None:
    max_messages = _embed_limit_int(chat, "max_messages", 20)
    if len(messages) > max_messages:
        raise ValueError("embedded chat limit exceeded: too many messages")
    max_request_bytes = _embed_limit_int(chat, "max_request_bytes", 64 * 1024)
    if len(body.model_dump_json().encode("utf-8")) > max_request_bytes:
        raise ValueError("embedded chat limit exceeded: request body is too large")
    max_prompt_chars = _embed_limit_int(chat, "max_prompt_chars", 20_000)
    if sum(len(str(m.content or "")) for m in messages) > max_prompt_chars:
        raise ValueError("embedded chat limit exceeded: prompt is too large")


def _embed_limit_bool(chat: dict, key: str, default: bool = False) -> bool:
    value = (chat.get("limits") or {}).get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _embed_transcript_retention(chat: dict) -> tuple[int, int]:
    max_rows = _embed_limit_int(chat, "max_transcript_rows", 100)
    max_storage_kb = _embed_limit_int(chat, "max_transcript_storage_kb", 512)
    return min(max_rows, 5000), min(max_storage_kb, 1024 * 100) * 1024


def _embed_latest_user_text(messages: list[OpenAIChatMessage]) -> str:
    for message in reversed(messages):
        if message.role == "user":
            return str(message.content or "")
    return ""


def _record_embed_transcript_if_enabled(*, chat: dict, connection: dict | None,
                                        origin: str | None,
                                        body: EmbedChatRequestBody,
                                        messages: list[OpenAIChatMessage],
                                        status: str,
                                        response: str | None = None,
                                        error: str | None = None,
                                        sources: list[dict] | None = None,
                                        usage: dict | None = None) -> None:
    if not _embed_limit_bool(chat, "retain_transcripts"):
        return
    max_rows, max_storage_bytes = _embed_transcript_retention(chat)
    try:
        db.add_embed_chat_transcript(
            chat=chat,
            connection=connection,
            origin=origin,
            session_id=_embed_session_id(body),
            status=status,
            user_message=_embed_latest_user_text(messages),
            assistant_response=response,
            error=error,
            sources=sources or [],
            usage=usage or {},
            max_rows=max_rows,
            max_storage_bytes=max_storage_bytes,
        )
    except Exception:
        # Transcript retention must never break the public widget call.
        return


def _openai_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "\n".join(p for p in parts if p)
    return str(content or "")


def _openai_messages(body: OpenAIChatCompletionBody) -> list[dict]:
    out: list[dict] = []
    for message in body.messages:
        if message.role not in {"system", "user", "assistant"}:
            raise ValueError("messages role must be 'system', 'user', or 'assistant'")
        text = _openai_text(message.content)
        # An image-only user turn has no text; keep it (with a minimal placeholder
        # so grounding has a question) — the images are attached later, if allowed.
        if not text and message.role == "user" and (
            _content_has_images(message.content) or _content_has_files(message.content)
        ):
            text = " "
        if text:
            out.append({"role": message.role, "content": text})
    if not any(m["role"] == "user" for m in out):
        raise ValueError("at least one user message is required")
    return out


# --- gateway multimodal (image input) --------------------------------------
# The gateway forwards image parts to vision models when a route opts in
# (route_config.allow_images) AND the resolved model is vision-capable. Only
# base64 `data:` images are accepted (no remote-URL fetch → no SSRF surface).
# Grounding/budgeting stay text-only; images are attached to the final user turn
# just before the model call. Chat route only (council/group/workflow ignore them).
_GATEWAY_MAX_IMAGES = 10


def _content_has_images(content) -> bool:
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") in {"image_url", "image"} for b in content
    )


def _normalize_image_block(block: dict) -> dict | None:
    """One content block → a normalized OpenAI `image_url` part with a base64
    `data:` URL, or None if it isn't a usable base64 image.

    Accepts OpenAI `image_url` (dict `{url}`) and Anthropic `image`
    (`source.type == "base64"`). Remote-URL images are dropped in v1 (no SSRF surface)."""
    kind = block.get("type")
    if kind == "image_url":
        src = block.get("image_url")
        url = (src.get("url") if isinstance(src, dict) else src) or ""
        if isinstance(url, str) and url.startswith("data:image/"):
            return {"type": "image_url", "image_url": {"url": url}}
    elif kind == "image":
        source = block.get("source") or {}
        if source.get("type") == "base64" and source.get("data"):
            media = source.get("media_type") or "image/png"
            return {"type": "image_url", "image_url": {"url": f"data:{media};base64,{source['data']}"}}
    return None


def _collect_images(content) -> list[dict]:
    if not isinstance(content, list):
        return []
    out: list[dict] = []
    for block in content:
        if isinstance(block, dict):
            norm = _normalize_image_block(block)
            if norm:
                out.append(norm)
                if len(out) >= _GATEWAY_MAX_IMAGES:
                    break
    return out


def _gateway_request_images(body: OpenAIChatCompletionBody) -> list[dict]:
    """Normalized image parts from the LAST user message of the (OpenAI-form) body."""
    for message in reversed(body.messages):
        if message.role == "user":
            return _collect_images(message.content)
    return []


async def _model_is_vision(model_id: str) -> bool:
    for m in await registry.list_models():
        if m.get("id") == model_id:
            return bool(m.get("vision")) or "vision" in (m.get("route_tags") or [])
    return False


def _attach_images_to_last_user(messages: list[dict], images: list[dict]) -> list[dict]:
    """Rewrite the last user message's text content as a multimodal [text, ...images] list."""
    if not images:
        return messages
    out = [dict(m) for m in messages]
    for i in range(len(out) - 1, -1, -1):
        if out[i].get("role") != "user":
            continue
        text = out[i].get("content")
        parts: list[dict] = []
        if isinstance(text, str) and text.strip():
            parts.append({"type": "text", "text": text})
        parts.extend(images)
        out[i]["content"] = parts
        break
    return out


# --- gateway documents (file input) ----------------------------------------
# The gateway extracts TEXT from base64 document parts and injects it into the
# final user turn, so files work for ANY model (not just PDF-native ones) when a
# route opts in (route_config.allow_files). base64 only (no remote fetch → no
# SSRF surface); chat route only; extracted text is capped so a large document
# can't blow the model's context.
_GATEWAY_MAX_FILES = 5
_GATEWAY_MAX_FILE_BYTES = 15_000_000
_GATEWAY_MAX_FILE_CHARS = 20_000
_FILE_MEDIA_EXT = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}


def _content_has_files(content) -> bool:
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") in {"file", "document"} for b in content
    )


def _normalize_file_block(block: dict) -> dict | None:
    """One content block → {filename, media_type, data(base64)} for a base64 file,
    else None. Accepts OpenAI `file` (`file.file_data` data URL) and Anthropic
    `document` (`source.type == "base64"`). Remote/URL/id sources are dropped."""
    kind = block.get("type")
    if kind == "file":
        f = block.get("file") or {}
        raw = f.get("file_data")
        if isinstance(raw, str) and raw.startswith("data:"):
            header, _, b64 = raw.partition(",")
            media = header[len("data:"):].split(";")[0]
            return {"filename": f.get("filename") or "", "media_type": media, "data": b64}
    elif kind == "document":
        src = block.get("source") or {}
        if src.get("type") == "base64" and src.get("data"):
            return {"filename": block.get("title") or "", "media_type": src.get("media_type") or "", "data": src["data"]}
    return None


def _collect_file_blocks(content) -> list[dict]:
    if not isinstance(content, list):
        return []
    out: list[dict] = []
    for block in content:
        if isinstance(block, dict):
            norm = _normalize_file_block(block)
            if norm:
                out.append(norm)
                if len(out) >= _GATEWAY_MAX_FILES:
                    break
    return out


def _file_ext(fileblock: dict) -> str:
    media = (fileblock.get("media_type") or "").lower()
    return _FILE_MEDIA_EXT.get(media) or Path(fileblock.get("filename") or "").suffix.lower()


def _extract_file_text(fileblock: dict) -> str | None:
    """Decode a base64 file block → its text: native for text/*, else pypdf /
    python-docx / openpyxl (via _extract_rich_attachment). None if unusable."""
    import base64
    try:
        data = base64.b64decode(fileblock.get("data") or "", validate=False)
    except Exception:
        return None
    if not data or len(data) > _GATEWAY_MAX_FILE_BYTES:
        return None
    media = (fileblock.get("media_type") or "").lower()
    ext = _file_ext(fileblock)
    if media.startswith("text/") or ext in {".txt", ".md", ".csv", ".json"}:
        return data.decode("utf-8", "replace")
    if ext in EXTRACTABLE_EXTS:
        tmp = Path(tempfile.mkdtemp()) / f"doc{ext}"
        try:
            tmp.write_bytes(data)
            return _extract_rich_attachment(tmp)
        finally:
            shutil.rmtree(tmp.parent, ignore_errors=True)
    return None


async def _gateway_request_files(body: OpenAIChatCompletionBody) -> list[tuple[str, str]]:
    """(filename, extracted-text) for base64 document parts on the LAST user turn,
    total text capped at _GATEWAY_MAX_FILE_CHARS. Extraction runs off the loop."""
    blocks: list[dict] = []
    for message in reversed(body.messages):
        if message.role == "user":
            blocks = _collect_file_blocks(message.content)
            break
    docs: list[tuple[str, str]] = []
    budget = _GATEWAY_MAX_FILE_CHARS
    for b in blocks:
        if budget <= 0:
            break
        text = await asyncio.to_thread(_extract_file_text, b)
        if text and text.strip():
            clipped = text[:budget]
            budget -= len(clipped)
            docs.append((b.get("filename") or "document", clipped))
    return docs


def _attach_files_to_last_user(messages: list[dict], docs: list[tuple[str, str]]) -> list[dict]:
    """Prepend extracted document text to the last user turn (as plain text, so it
    works for any model). Runs before image attachment, which then wraps the text."""
    if not docs:
        return messages
    block = "\n\n".join(f"[Attached document: {name or 'document'}]\n{text}" for name, text in docs)
    out = [dict(m) for m in messages]
    for i in range(len(out) - 1, -1, -1):
        if out[i].get("role") != "user":
            continue
        existing = out[i].get("content")
        existing_text = existing if isinstance(existing, str) else ""
        out[i]["content"] = f"{block}\n\n{existing_text}".strip()
        break
    return out


def _openai_usage(usage_obj: dict) -> dict:
    prompt_tokens = usage_obj.get("input_tokens") or usage_obj.get("input_tokens_est") or 0
    completion_tokens = usage_obj.get("output_tokens") or usage_obj.get("output_tokens_est") or 0
    total_tokens = usage_obj.get("total_tokens") or usage_obj.get("total_tokens_est") or (
        prompt_tokens + completion_tokens
    )
    return {
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "total_tokens": int(total_tokens),
    }


def _openai_completion_payload(*, model: str, text: str, usage_obj: dict) -> dict:
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": usage_obj,
    }


def _openai_sse(data: dict | str) -> str:
    payload = data if isinstance(data, str) else json.dumps(data)
    return f"data: {payload}\n\n"


def _gateway_event_usage(usage_obj: dict, sources: list[dict], verifier: dict | None = None) -> dict:
    out = dict(usage_obj)
    if sources:
        out["sources"] = _gateway_route_sources_summary(sources)
    summary = grounding.verifier_summary(verifier)
    if summary:
        out["grounding_verifier"] = summary
    return out


def _anthropic_request_token(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    scheme, _, bearer = auth.partition(" ")
    api_key = request.headers.get("x-api-key") or ""
    supplied = bearer.strip() if scheme.lower() == "bearer" else api_key.strip()
    return supplied or None


def _anthropic_gateway_connection(request: Request, model_alias: str) -> dict | None:
    token = _anthropic_request_token(request)
    if not token:
        return None
    return gateway.authenticate_token(token, api_style="anthropic", model_alias=model_alias)


def _anthropic_gateway_body(body: AnthropicMessageBody) -> OpenAIChatCompletionBody:
    messages = [OpenAIChatMessage(role=m["role"], content=m["content"]) for m in _anthropic_messages(body)]
    # Preserve multimodal input: carry the last user turn's Anthropic image blocks
    # (as OpenAI `image_url` parts) and `document` blocks (raw) onto the bridged
    # body, so `_gateway_request_images` / `_gateway_request_files` find them.
    last_content = None
    for message in reversed(body.messages):
        if message.get("role") == "user":
            last_content = message.get("content")
            break
    images = _collect_images(last_content)
    docs = [b for b in last_content if isinstance(b, dict) and b.get("type") == "document"] \
        if isinstance(last_content, list) else []
    extras = images + docs
    if extras:
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].role == "user":
                text = messages[i].content if isinstance(messages[i].content, str) else ""
                parts = ([{"type": "text", "text": text}] if text.strip() else []) + extras
                messages[i] = OpenAIChatMessage(role="user", content=parts)
                break
    return OpenAIChatCompletionBody(model=body.model, messages=messages)


def _anthropic_message_body_for_count(body: AnthropicCountTokensBody) -> AnthropicMessageBody:
    return AnthropicMessageBody(model=body.model, messages=body.messages, system=body.system)


def _gateway_route_bool(route_config: dict, key: str) -> bool:
    return bool(route_config.get(key))


def _gateway_route_str_list(route_config: dict, key: str) -> list[str]:
    value = route_config.get(key)
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _gateway_system_instruction(route_config: dict) -> str:
    value = route_config.get("system_instruction") or route_config.get("directive") or ""
    return str(value).strip()


def _gateway_route_sources_summary(sources: list[dict]) -> list[dict]:
    summary: list[dict] = []
    for source in sources[:10]:
        item = {
            "kind": source.get("kind"),
            "n": source.get("n") if isinstance(source.get("n"), int) else None,
            "title": source.get("title"),
            "source": source.get("source"),
            "url": source.get("url"),
            "tags": source.get("tags") or [],
        }
        summary.append({k: v for k, v in item.items() if v not in (None, "", [])})
    return summary


def _gateway_limits(connection: dict) -> dict:
    return connection.get("limits") or {}


def _gateway_limit_int(connection: dict, key: str) -> int | None:
    value = _gateway_limits(connection).get(key)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except Exception as exc:
        raise ValueError(f"gateway limit {key} must be an integer") from exc


def _gateway_limit_float(connection: dict, key: str) -> float | None:
    value = _gateway_limits(connection).get(key)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception as exc:
        raise ValueError(f"gateway limit {key} must be a number") from exc


def _gateway_route_model_ids(connection: dict) -> list[str]:
    route_config = connection.get("route_config") or {}
    ids: list[str] = []
    for key in ("model_id", "judge", "budget_model"):
        value = str(route_config.get(key) or "").strip()
        if value:
            ids.append(value)
    ids.extend(_gateway_route_str_list(route_config, "members"))
    ids.extend(_gateway_route_str_list(route_config, "participants"))
    return sorted(set(ids))


async def _enforce_gateway_limits(connection: dict, body: OpenAIChatCompletionBody) -> None:
    max_request_bytes = _gateway_limit_int(connection, "max_request_bytes")
    if max_request_bytes is not None and len(body.model_dump_json().encode("utf-8")) > max_request_bytes:
        raise ValueError("gateway limit exceeded: request body is too large")

    max_prompt_tokens = _gateway_limit_int(connection, "max_prompt_tokens")
    if max_prompt_tokens is not None and _estimate_messages_tokens(_openai_messages(body)) > max_prompt_tokens:
        raise ValueError("gateway limit exceeded: prompt is too large")

    max_calls = _gateway_limit_int(connection, "max_calls_per_window")
    if max_calls is not None:
        window_seconds = _gateway_limit_int(connection, "window_seconds") or 60
        cutoff = time.time() - window_seconds
        recent = [
            event for event in db.list_api_connection_events(limit=max(max_calls + 5, 50), connection_id=connection.get("id"))
            if event.get("created_at", 0) >= cutoff
        ]
        if len(recent) >= max_calls:
            raise ValueError("gateway limit exceeded: call window exhausted")

    if _gateway_limits(connection).get("allow_paid") is False:
        model_ids = set(_gateway_route_model_ids(connection))
        if model_ids:
            for model in await registry.list_models():
                if model.get("id") in model_ids and model.get("paid"):
                    raise ValueError("gateway limit exceeded: paid model route is disabled")


async def _gateway_grounded_messages(route_config: dict, model_id: str | None,
                                     messages: list[dict]) -> tuple[list[dict], list[dict], dict]:
    memory_mode = context.normalize_memory_mode(route_config.get("memory_mode"))
    memory_turns = context.clamp_memory_turns(route_config.get("memory_turns"))
    if memory_mode != "auto":
        messages = context.select_rows_for_memory(messages, memory_mode, memory_turns)
    question = _latest_user_text(messages)
    if not question:
        raise ValueError("at least one user message is required")

    context_blocks: list[str] = []
    sources: list[dict] = []
    grounding_meta = {
        "question": question,
        "use_docs": False,
        "use_web": False,
        "fetch_urls": [],
    }
    use_docs = _gateway_route_bool(route_config, "use_docs")
    use_web = _gateway_route_bool(route_config, "use_web")
    fetch_urls = _gateway_route_str_list(route_config, "fetch_urls")
    grounding_meta.update({"use_docs": use_docs, "use_web": use_web, "fetch_urls": fetch_urls})
    if use_docs or use_web or fetch_urls:
        block, sources = await grounding.gather(
            question,
            use_web,
            use_docs,
            doc_tags=_gateway_route_str_list(route_config, "doc_tags"),
            fetch_urls=fetch_urls,
        )
        if block:
            context_blocks.append(block)
        if use_web or fetch_urls:
            grounding_error = grounding.web_failure_message(sources)
            if grounding_error:
                raise RuntimeError(grounding_error)

    if _gateway_route_bool(route_config, "use_memory"):
        block, memory_sources = _memory_recall_for_turn(
            question,
            use_memory=True,
            memory_scope=str(route_config.get("memory_scope") or "app"),
            memory_project_path=route_config.get("memory_project_path"),
            memory_tags=_gateway_route_str_list(route_config, "memory_tags"),
        )
        if block:
            context_blocks.append(block)
        sources.extend(memory_sources)

    if context_blocks:
        messages = _with_grounded_latest_user(messages, "\n\n".join(context_blocks))
    system_instruction = _gateway_system_instruction(route_config)
    if system_instruction:
        messages = [{"role": "system", "content": system_instruction}, *messages]
    if not model_id:
        return _apply_response_profile(messages), sources, grounding_meta
    try:
        return prompt_budget.fit_messages(model_id, _apply_response_profile(messages)).messages, sources, grounding_meta
    except prompt_budget.PromptBudgetError as exc:
        raise ValueError(str(exc)) from exc


def _gateway_strict_grounding_enabled(route_config: dict, grounding_meta: dict, sources: list[dict]) -> bool:
    return _gateway_verifier_mode(route_config, grounding_meta, sources) != "off"


def _gateway_verifier_mode(route_config: dict, grounding_meta: dict, sources: list[dict]) -> str:
    """Return off/auto/strict for route answer verification.

    Missing verifier config defaults to off so a RAG route stays a single model
    call unless the owner explicitly enables a verifier model. Legacy
    `strict_grounding` remains supported for routes created before verifier
    modes existed.
    """
    if not grounding_meta.get("use_docs") or not any(source.get("kind") == "doc" for source in sources):
        return "off"
    raw_mode = str(route_config.get("grounding_verifier_mode") or "").strip().lower()
    if raw_mode in {"off", "auto", "strict"}:
        return raw_mode
    if "strict_grounding" in route_config:
        return "strict" if bool(route_config.get("strict_grounding")) else "off"
    return "off"


def _question_likely_needs_source_verification(question: str) -> bool:
    text = " ".join(question.lower().strip().split())
    if not text:
        return False
    casual = {
        "hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "yes", "no",
        "good morning", "good afternoon", "good evening",
    }
    if text in casual:
        return False
    if len(text) <= 24 and not any(mark in text for mark in ("?", "what", "when", "where", "who", "how", "can ", "do ", "does ", "is ", "are ")):
        return False
    return True


async def _verify_gateway_answer(route_config: dict, model_id: str | None, text: str,
                                 sources: list[dict], grounding_meta: dict) -> tuple[str, dict | None]:
    mode = _gateway_verifier_mode(route_config, grounding_meta, sources)
    if mode == "off":
        return text, None
    question = str(grounding_meta.get("question") or "").strip()
    if mode == "auto" and not _question_likely_needs_source_verification(question):
        return text, {
            "support_level": "not_applicable",
            "direct_answer_supported": False,
            "related_info_supported": False,
            "unsupported_claims": [],
            "safe_final_answer": text,
            "reason": "The turn does not look source-dependent, so verifier auto mode skipped the second model call.",
        }
    verifier_model = str(route_config.get("grounding_verifier_model") or "").strip()
    if not verifier_model or not question:
        if mode == "strict":
            raise ValueError("strict grounding verification requires route_config.grounding_verifier_model")
        return text, None
    try:
        result = await grounding.verify_answer(verifier_model, question, text, sources)
    except Exception as exc:
        result = grounding.normalize_verifier_result(
            {
                "support_level": "unsupported",
                "direct_answer_supported": False,
                "related_info_supported": False,
                "unsupported_claims": ["The answer could not be verified against retrieved sources."],
                "safe_final_answer": "I do not have enough source support to answer that.",
                "reason": f"Verifier failed: {exc}",
            },
            fallback_answer=text,
        )
    return result["safe_final_answer"], result


def _gateway_transcript(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for message in messages:
        role = str(message.get("role") or "user")
        speaker = "User" if role == "user" else "Assistant" if role == "assistant" else role.title()
        out.append({"speaker": speaker, "content": message.get("content", "")})
    return out


async def _run_gateway_pattern(pattern_id: str, req: ChatRequest,
                               final_source: str | None = None,
                               join_sources: bool = False) -> tuple[str, dict]:
    pattern = get_pattern(pattern_id)
    if pattern is None:
        raise RuntimeError(f"{pattern_id} pattern is not registered")
    started_at = time.perf_counter()
    by_source: dict[str, str] = {}
    provider_by_source: dict[str, dict] = {}
    async for ev in pattern.stream(req):
        if _consume_provider_usage(ev, provider_by_source):
            continue
        if ev.type == "token":
            by_source[ev.source] = by_source.get(ev.source, "") + ev.text
        elif ev.type == "error":
            raise RuntimeError(ev.text or "model failed")
    if join_sources:
        text = "\n\n".join(f"{source}: {value.strip()}" for source, value in by_source.items() if value.strip())
    elif final_source:
        text = by_source.get(final_source, "")
    else:
        text = next((value for value in by_source.values() if value), "")
    usage_obj = _usage_snapshot(
        req=req,
        output_by_source=by_source,
        started_at=started_at,
        provider_by_source=provider_by_source,
    )
    return text, _openai_usage(usage_obj)


def _gateway_output_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return value["text"]
    return json.dumps(value, ensure_ascii=False, default=str)


def _gateway_value_at_path(value, path: str | None):
    if not path:
        return value
    cur = value
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise ValueError(f"workflow output_path '{path}' was not found")
    return cur


async def _run_gateway_workflow(route_config: dict, messages: list[dict]) -> tuple[str, dict]:
    workflow_id = route_config.get("workflow_id")
    try:
        workflow_id = int(workflow_id)
    except Exception as exc:
        raise ValueError("workflow route requires route_config.workflow_id") from exc
    wf = db.get_workflow(workflow_id)
    if wf is None:
        raise ValueError("workflow route references a missing workflow")
    mutating_issues = workflow.mutating_tool_issues(wf)
    if mutating_issues and not _gateway_route_bool(route_config, "allow_mutating_tools"):
        raise ValueError("workflow route contains mutating tools but allow_mutating_tools is not enabled")
    prompt = _latest_user_text(messages)
    input_key = str(route_config.get("input_key") or "prompt")
    initial_data = dict(route_config.get("input_defaults") or {})
    initial_data[input_key] = prompt
    if _gateway_route_bool(route_config, "include_messages"):
        initial_data["messages"] = messages
    status, log = await workflow.run_workflow(
        wf,
        initial_data=initial_data,
        allow_host_generated_code=_gateway_route_bool(route_config, "allow_host_generated_code"),
        allow_mutating_tools=_gateway_route_bool(route_config, "allow_mutating_tools"),
    )
    if status != "ok":
        error = next((entry.get("error") for entry in log if entry.get("error")), "workflow route failed")
        raise RuntimeError(error)
    final_output = log[-1].get("output") if log else {}
    selected = _gateway_value_at_path(final_output, route_config.get("output_path") or route_config.get("output_field"))
    rolled = usage.rollup([entry.get("usage") for entry in log if isinstance(entry, dict) and entry.get("usage")])
    usage_obj = _openai_usage(rolled or usage.estimated_usage(initial_data, selected))
    return _gateway_output_text(selected), usage_obj


async def _run_gateway_connection_route_unlimited(connection: dict, body: OpenAIChatCompletionBody) -> tuple[str, dict, list[dict], dict | None]:
    route_config = connection.get("route_config") or {}
    route_type = connection.get("route_type")
    messages = _openai_messages(body)
    # Images are attached to the final chat turn below, only when the route opts in
    # AND the model can see. Grounding/budgeting stay on the text messages above.
    images = _gateway_request_images(body) if _gateway_route_bool(route_config, "allow_images") else []
    budget_model = (
        route_config.get("model_id")
        or route_config.get("judge")
        or next(iter(_gateway_route_str_list(route_config, "members")), None)
        or next(iter(_gateway_route_str_list(route_config, "participants")), None)
        or route_config.get("budget_model")
    )
    budget_model_id = str(budget_model).strip() if budget_model else None
    messages, sources, grounding_meta = await _gateway_grounded_messages(route_config, budget_model_id, messages)

    if route_type == "chat":
        model_id = str(route_config.get("model_id") or "").strip()
        if not model_id:
            raise ValueError("gateway route is missing route_config.model_id")
        if _gateway_route_bool(route_config, "allow_files"):
            docs = await _gateway_request_files(body)
            if docs:
                messages = _attach_files_to_last_user(messages, docs)
        if images and await _model_is_vision(model_id):
            messages = _attach_images_to_last_user(messages, images)
        req = ChatRequest(messages=messages, model_id=model_id, options={})
        text, usage_obj = await _run_gateway_pattern("single_chat", req)
        text, verifier = await _verify_gateway_answer(route_config, model_id, text, sources, grounding_meta)
        return text, usage_obj, sources, verifier

    if route_type == "council":
        members = _gateway_route_str_list(route_config, "members")
        judge = str(route_config.get("judge") or (members[0] if members else "")).strip()
        if not members or not judge:
            raise ValueError("council route requires route_config.members and route_config.judge")
        req = ChatRequest(messages=messages, model_id=judge, options={"members": members, "judge": judge})
        text, usage_obj = await _run_gateway_pattern("council", req, final_source="judge")
        text, verifier = await _verify_gateway_answer(route_config, judge, text, sources, grounding_meta)
        return text, usage_obj, sources, verifier

    if route_type == "group":
        participants = _gateway_route_str_list(route_config, "participants")
        if not participants:
            raise ValueError("group route requires route_config.participants")
        req = ChatRequest(
            messages=messages,
            model_id=participants[0],
            options={"participants": participants, "transcript": _gateway_transcript(messages)},
        )
        response_mode = str(route_config.get("response_mode") or "joined")
        final_participant = str(route_config.get("final_participant") or "").strip()
        text, usage_obj = await _run_gateway_pattern(
            "group_chat",
            req,
            final_source=final_participant if response_mode == "participant" else None,
            join_sources=response_mode != "participant",
        )
        text, verifier = await _verify_gateway_answer(route_config, participants[0], text, sources, grounding_meta)
        return text, usage_obj, sources, verifier

    if route_type == "workflow":
        text, usage_obj = await _run_gateway_workflow(route_config, messages)
        text, verifier = await _verify_gateway_answer(route_config, budget_model_id, text, sources, grounding_meta)
        return text, usage_obj, sources, verifier

    raise ValueError(f"alias '{body.model}' is configured as unsupported route type '{route_type}'")


async def _run_gateway_connection_route(connection: dict, body: OpenAIChatCompletionBody) -> tuple[str, dict, list[dict], dict | None]:
    await _enforce_gateway_limits(connection, body)
    timeout = _gateway_limit_float(connection, "max_runtime_seconds")
    if timeout is not None:
        try:
            return await asyncio.wait_for(_run_gateway_connection_route_unlimited(connection, body), timeout=max(0.1, timeout))
        except asyncio.TimeoutError as exc:
            raise RuntimeError("gateway limit exceeded: route timed out") from exc
    return await _run_gateway_connection_route_unlimited(connection, body)


async def _run_openai_chat_connection(connection: dict, body: OpenAIChatCompletionBody) -> tuple[str, dict, list[dict], dict | None]:
    if connection.get("route_type") not in {"chat", "council", "group", "workflow"}:
        raise ValueError(f"alias '{body.model}' is configured as unsupported route type '{connection.get('route_type')}'")
    return await _run_gateway_connection_route(connection, body)


def _node_candidate_urls(request: Request) -> list[str]:
    parsed = urlparse(str(request.base_url))
    scheme = parsed.scheme or "http"
    port = parsed.port or (443 if scheme == "https" else 8000)
    urls: list[str] = []
    seen: set[str] = set()
    for _, addrs in psutil.net_if_addrs().items():
        for addr in addrs:
            if addr.family != socket.AF_INET:
                continue
            try:
                ip = ipaddress.ip_address(addr.address)
            except ValueError:
                continue
            if not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                continue
            url = f"{scheme}://{ip}:{port}"
            if url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def _node_serving_info(request: Request) -> dict:
    token, source = _active_node_token()
    request_url = str(request.base_url).rstrip("/")
    parsed = urlparse(request_url)
    warnings: list[str] = []
    if parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        warnings.append("Current request is loopback; LAN clients need the backend started with --host 0.0.0.0 and an allowed firewall port.")
    if not _node_candidate_urls(request):
        warnings.append("No private IPv4 address was detected for sharing on the LAN.")
    return {
        "configured": bool(token),
        "token_source": source,
        "token_env": "AIDIR_NODE_TOKEN",
        "token_manageable": not bool((config.NODE_TOKEN or "").strip()),
        "secrets_key_configured": secret_store.key_configured(),
        "secrets_key_env": secret_store.SECRETS_KEY_ENV,
        "node": _node_identity(),
        "request_base_url": request_url,
        "suggested_urls": _node_candidate_urls(request),
        "serving_warnings": warnings,
        "token_visible": False,
    }


def _node_model_allowed(model_id: str) -> None:
    if model_id.startswith("remote/"):
        raise HTTPException(400, "node completion requires a node-local model id")


@app.get("/api/node/health")
async def node_health(request: Request) -> dict:
    """Remote-node liveness. Token-protected because it exposes node identity."""
    _require_node_token(request)
    return {"ok": True, "node": _node_identity(), "time": time.time()}


@app.get("/api/node/models")
async def node_models(request: Request) -> dict:
    """Chat-capable local models this node is willing to serve remotely."""
    _require_node_token(request)
    rows = []
    for model in await registry.list_models():
        model_id = str(model.get("id") or "")
        if not model_id or model_id.startswith("remote/"):
            continue
        if model.get("available", True) is False or model.get("chat", True) is False:
            continue
        rows.append(model)
    return {"node": _node_identity(), "models": rows}


@app.post("/api/node/complete")
async def node_complete(request: Request, body: NodeCompleteBody) -> StreamingResponse:
    """Stateless inference endpoint for trusted controllers."""
    _require_node_token(request)
    _node_model_allowed(body.model_id)
    pattern = get_pattern("single_chat")
    if pattern is None:
        raise HTTPException(500, "single_chat pattern is not registered")
    req = ChatRequest(messages=body.messages, model_id=body.model_id, options={})

    async def event_stream() -> AsyncIterator[str]:
        started_at = time.perf_counter()
        by_source: dict[str, str] = {}
        provider_by_source: dict[str, dict] = {}
        try:
            async for ev in pattern.stream(req):
                if _consume_provider_usage(ev, provider_by_source):
                    continue
                if ev.type == "token":
                    by_source[ev.source] = by_source.get(ev.source, "") + ev.text
                yield _sse({"type": ev.type, "source": ev.source, "text": ev.text, "data": ev.data})
            usage = _usage_snapshot(req=req, output_by_source=by_source, started_at=started_at, provider_by_source=provider_by_source)
            db.add_remote_node_event(
                node_id=None,
                node_slug=_node_slug(),
                event="serve_complete",
                status="ok",
                latency_ms=usage["duration_ms"],
            )
            yield _sse({"type": "status", "source": "usage", "text": "", "data": {"phase": "usage", "usage": usage}})
        except Exception as exc:
            db.add_remote_node_event(
                node_id=None,
                node_slug=_node_slug(),
                event="serve_complete",
                status="error",
                error=str(exc),
                latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            )
            raise

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/v1/models")
async def openai_models(request: Request):
    """OpenAI-compatible model list for Connection Control gateway tokens."""
    token = _openai_bearer_token(request)
    if not token:
        return _openai_error_response("Missing bearer token", 401, "authentication_error", "invalid_api_key")
    connection = gateway.authenticate_token(token, api_style="openai")
    if connection is None:
        return _openai_error_response("Invalid API key", 401, "authentication_error", "invalid_api_key")
    alias = connection["model_alias"]
    return {
        "object": "list",
        "data": [
            {
                "id": alias,
                "object": "model",
                "created": 0,
                "owned_by": "ai-directive",
            }
        ],
    }


@app.post("/v1/chat/completions")
async def openai_chat_completions(request: Request, body: OpenAIChatCompletionBody):
    """OpenAI-compatible chat completions backed by a gateway route."""
    token = _openai_bearer_token(request)
    if not token:
        return _openai_error_response("Missing bearer token", 401, "authentication_error", "invalid_api_key")
    connection = gateway.authenticate_token(token, api_style="openai", model_alias=body.model)
    if connection is None:
        return _openai_error_response("Invalid API key or model alias", 401, "authentication_error", "invalid_api_key")
    started_at = time.perf_counter()
    if body.stream:
        async def event_stream() -> AsyncIterator[str]:
            chunk_id = f"chatcmpl-{uuid.uuid4().hex}"
            created = int(time.time())
            try:
                text, usage_obj, sources, verifier = await _run_openai_chat_connection(connection, body)
                gateway.record_event(
                    connection,
                    status="ok",
                    latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                    usage=_gateway_event_usage(usage_obj, sources, verifier),
                )
                if text:
                    yield _openai_sse({
                        "id": chunk_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": body.model,
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}],
                    })
                yield _openai_sse({
                    "id": chunk_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": body.model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": usage_obj,
                })
            except ValueError as exc:
                gateway.record_event(
                    connection,
                    status="error",
                    error=str(exc),
                    latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                    usage={},
                )
                yield _openai_sse({"error": {"message": str(exc), "type": "invalid_request_error", "param": None, "code": None}})
            except Exception as exc:
                gateway.record_event(
                    connection,
                    status="error",
                    error=str(exc),
                    latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                    usage={},
                )
                yield _openai_sse({"error": {"message": str(exc), "type": "api_error", "param": None, "code": "upstream_error"}})
            yield _openai_sse("[DONE]")

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    try:
        text, usage_obj, sources, verifier = await _run_openai_chat_connection(connection, body)
    except ValueError as exc:
        gateway.record_event(
            connection,
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage={},
        )
        return _openai_error_response(str(exc), 400, "invalid_request_error")
    except Exception as exc:
        gateway.record_event(
            connection,
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage={},
        )
        return _openai_error_response(str(exc), 502, "api_error", "upstream_error")
    gateway.record_event(
        connection,
        status="ok",
        latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
        usage=_gateway_event_usage(usage_obj, sources, verifier),
    )
    return _openai_completion_payload(model=body.model, text=text, usage_obj=usage_obj)


# --- /v1/audio/speech (TTS gateway routes) ---------------------------------
# OpenAI-compatible speech synthesis. A gateway connection with route_type "tts"
# maps its alias to voice synthesis; route_config gates which voices it may use.
# response_format picks the ComfyUI save node for formats whose node ships in
# core (mp3/flac); others fall back to the configured default (flac).
_SPEECH_SAVE_NODE = {"mp3": "SaveAudioMP3", "flac": "SaveAudio"}


def _gateway_tts_voice(connection: dict, requested: str | None) -> str:
    """Resolve + authorize a voice id for a tts route: enforce the allow-list and
    the cloned-voice safety rule (cloned voices are never usable unless the route
    explicitly opts in via `allow_cloned`)."""
    route_config = connection.get("route_config") or {}
    allow = _gateway_route_str_list(route_config, "voices")
    default = str(route_config.get("default_voice") or "").strip() or (allow[0] if allow else "")
    voice = (requested or "").strip() or default
    if not voice:
        raise ValueError("no voice specified and the route has no default_voice")
    if voice.startswith("cloned:") and not route_config.get("allow_cloned"):
        raise ValueError("cloned voices are not permitted on this route")
    if allow:
        if voice not in allow:
            raise ValueError(f"voice '{voice}' is not allowed on this route")
    elif not voice.startswith("preset:"):
        # No explicit allow-list → presets only; designed/cloned need one.
        raise ValueError("this route only permits preset voices; add a voices allow-list for designed/cloned voices")
    return voice


def _enforce_tts_gateway_limits(connection: dict, text: str) -> None:
    max_bytes = _gateway_limit_int(connection, "max_request_bytes")
    if max_bytes is not None and len(text.encode("utf-8")) > max_bytes:
        raise ValueError("gateway limit exceeded: input text is too large")
    max_calls = _gateway_limit_int(connection, "max_calls_per_window")
    if max_calls is not None:
        window_seconds = _gateway_limit_int(connection, "window_seconds") or 60
        cutoff = time.time() - window_seconds
        recent = [
            e for e in db.list_api_connection_events(limit=max(max_calls + 5, 50), connection_id=connection.get("id"))
            if e.get("created_at", 0) >= cutoff
        ]
        if len(recent) >= max_calls:
            raise ValueError("gateway limit exceeded: call window exhausted")


@app.post("/v1/audio/speech")
async def openai_audio_speech(request: Request, body: OpenAISpeechBody):
    """OpenAI-compatible text-to-speech backed by a gateway `tts` route."""
    token = _openai_bearer_token(request)
    if not token:
        return _openai_error_response("Missing bearer token", 401, "authentication_error", "invalid_api_key")
    connection = gateway.authenticate_token(token, api_style="openai", model_alias=body.model)
    if connection is None:
        return _openai_error_response("Invalid API key or model alias", 401, "authentication_error", "invalid_api_key")
    if connection.get("route_type") != "tts":
        return _openai_error_response("this route does not serve /v1/audio/speech", 400, "invalid_request_error")
    if not tts.enabled():
        return _openai_error_response("voice is not enabled on this server", 503, "api_error", "voice_disabled")
    started_at = time.perf_counter()
    text = (body.input or "").strip()
    save_node = _SPEECH_SAVE_NODE.get((body.response_format or "").strip().lower())
    try:
        if not text:
            raise ValueError("input text is empty")
        voice = _gateway_tts_voice(connection, body.voice)
        _enforce_tts_gateway_limits(connection, text)
        data, ext, seed = await tts.synthesize(text, voice, body.seed, save_node)
    except (ValueError, tts.TtsError) as exc:
        is_bad_request = isinstance(exc, ValueError)
        gateway.record_event(connection, status="error", error=str(exc),
                             latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)), usage={})
        return _openai_error_response(str(exc), 400 if is_bad_request else 502,
                                      "invalid_request_error" if is_bad_request else "api_error")
    except Exception as exc:
        gateway.record_event(connection, status="error", error=str(exc),
                             latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)), usage={})
        return _openai_error_response(str(exc), 502, "api_error", "upstream_error")
    # Content-free audit: byte count / format / voice id / seed — never the input text.
    gateway.record_event(
        connection, status="ok",
        latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
        usage={"audio_bytes": len(data), "format": ext, "voice": voice, "seed": seed},
    )
    return Response(content=data, media_type=_AUDIO_MIME.get(ext, "application/octet-stream"),
                    headers={"X-Voice-Id": voice, "X-Voice-Seed": "" if seed is None else str(seed)})


@app.get("/api/gateway/connections")
async def gateway_connections() -> dict:
    return {"connections": db.list_api_connections()}


@app.get("/api/gateway/events")
async def gateway_events(connection_id: int | None = None, limit: int = 50) -> dict:
    return {"events": db.list_api_connection_events(limit=limit, connection_id=connection_id)}


@app.post("/api/gateway/connections")
async def create_gateway_connection(body: GatewayConnectionBody) -> dict:
    try:
        created = gateway.create_connection(
            name=body.name,
            api_style=body.api_style,
            model_alias=body.model_alias,
            route_type=body.route_type,
            route_config=body.route_config,
            limits=body.limits,
            enabled=body.enabled,
        )
    except gateway.GatewayConfigError as exc:
        raise HTTPException(400, str(exc)) from exc
    return created


@app.put("/api/gateway/connections/{connection_id}")
async def update_gateway_connection(connection_id: int, body: GatewayConnectionPatch) -> dict:
    try:
        updates = _gateway_safe_update_payload(body)
    except (ValueError, gateway.GatewayConfigError) as exc:
        raise HTTPException(400, str(exc)) from exc
    updated = db.update_api_connection(connection_id, **updates)
    if updated is None:
        raise HTTPException(404, "gateway connection not found")
    return updated


@app.post("/api/gateway/connections/{connection_id}/rotate-token")
async def rotate_gateway_connection(connection_id: int) -> dict:
    try:
        return gateway.rotate_connection_token(connection_id)
    except gateway.GatewayConfigError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/api/gateway/connections/{connection_id}")
async def delete_gateway_connection(connection_id: int) -> dict:
    if not db.delete_api_connection(connection_id):
        raise HTTPException(404, "gateway connection not found")
    return {"ok": True}


@app.post("/api/gateway/connections/{connection_id}/test")
async def test_gateway_connection(connection_id: int, body: GatewayTestBody) -> dict:
    connection = db.get_api_connection(connection_id)
    if connection is None:
        raise HTTPException(404, "gateway connection not found")
    started_at = time.perf_counter()
    request_body = OpenAIChatCompletionBody(
        model=connection["model_alias"],
        messages=[OpenAIChatMessage(role="user", content=body.prompt)],
    )
    try:
        text, usage_obj, sources, verifier = await _run_gateway_connection_route(connection, request_body)
    except ValueError as exc:
        event = gateway.record_event(
            connection,
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage={},
        )
        raise HTTPException(400, {"message": str(exc), "event": event}) from exc
    except Exception as exc:
        event = gateway.record_event(
            connection,
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage={},
        )
        raise HTTPException(502, {"message": str(exc), "event": event}) from exc
    event = gateway.record_event(
        connection,
        status="ok",
        latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
        usage=_gateway_event_usage(usage_obj, sources, verifier),
    )
    return {
        "response": text,
        "usage": usage_obj,
        "sources": _gateway_route_sources_summary(sources),
        "grounding_verifier": grounding.verifier_summary(verifier),
        "event": event,
    }


@app.get("/api/embed/chats")
async def embed_chats() -> dict:
    return {"chats": db.list_embed_chats()}


@app.post("/api/embed/chats")
async def create_embed_chat(body: EmbedChatBody) -> dict:
    try:
        payload = _embed_safe_payload(body)
        return embeds.create_chat(**payload)
    except (ValueError, embeds.EmbedConfigError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/embed/chats/{chat_id}")
async def update_embed_chat(chat_id: int, body: EmbedChatPatch) -> dict:
    try:
        updates = _embed_safe_payload(body)
    except (ValueError, embeds.EmbedConfigError) as exc:
        raise HTTPException(400, str(exc)) from exc
    updated = db.update_embed_chat(chat_id, **updates)
    if updated is None:
        raise HTTPException(404, "embedded chat not found")
    return updated


@app.post("/api/embed/chats/{chat_id}/rotate-key")
async def rotate_embed_chat_key(chat_id: int) -> dict:
    try:
        return embeds.rotate_chat_key(chat_id)
    except embeds.EmbedConfigError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/api/embed/chats/{chat_id}")
async def delete_embed_chat(chat_id: int) -> dict:
    if not db.delete_embed_chat(chat_id):
        raise HTTPException(404, "embedded chat not found")
    return {"ok": True}


@app.get("/api/embed/chats/{chat_id}/transcripts")
async def embed_chat_transcripts(chat_id: int, limit: int = 25) -> dict:
    if db.get_embed_chat(chat_id) is None:
        raise HTTPException(404, "embedded chat not found")
    return {
        "transcripts": db.list_embed_chat_transcripts(chat_id, limit=limit),
        "count": db.count_embed_chat_transcripts(chat_id),
    }


@app.delete("/api/embed/chats/{chat_id}/transcripts")
async def delete_embed_chat_transcripts(chat_id: int) -> dict:
    if db.get_embed_chat(chat_id) is None:
        raise HTTPException(404, "embedded chat not found")
    return {"deleted": db.delete_embed_chat_transcripts(chat_id)}


@app.post("/api/embed/chat")
async def run_embed_chat(request: Request, body: EmbedChatRequestBody) -> dict:
    chat = embeds.authenticate_key(body.key)
    if chat is None:
        raise HTTPException(401, "invalid embedded chat key")
    origin = _embed_request_origin(request, body)
    try:
        _enforce_embed_origin(chat, origin)
        messages = _embed_messages(body)
        _enforce_embed_limits(chat, body, messages)
        _enforce_embed_rate_limit(chat, request, body)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    connection = db.get_api_connection(int(chat["connection_id"]))
    if connection is None or not connection.get("enabled"):
        raise HTTPException(404, "embedded chat route is not available")

    started_at = time.perf_counter()
    widget_config = chat.get("widget_config") or {}
    directive = str(widget_config.get("directive") or "").strip()
    if directive:
        messages = [OpenAIChatMessage(role="system", content=directive), *messages]
    request_body = OpenAIChatCompletionBody(model=connection["model_alias"], messages=messages)
    try:
        text, usage_obj, sources, verifier = await _run_gateway_connection_route(connection, request_body)
    except ValueError as exc:
        event = gateway.record_event(
            connection,
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage={"embed_chat_id": chat.get("id")},
        )
        _record_embed_transcript_if_enabled(
            chat=chat,
            connection=connection,
            origin=origin,
            body=body,
            messages=messages,
            status="error",
            error=str(exc),
            usage={"event_id": event.get("id")},
        )
        raise HTTPException(400, {"message": str(exc), "event": event}) from exc
    except Exception as exc:
        event = gateway.record_event(
            connection,
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage={"embed_chat_id": chat.get("id")},
        )
        _record_embed_transcript_if_enabled(
            chat=chat,
            connection=connection,
            origin=origin,
            body=body,
            messages=messages,
            status="error",
            error=str(exc),
            usage={"event_id": event.get("id")},
        )
        raise HTTPException(502, {"message": str(exc), "event": event}) from exc

    source_summary = _gateway_route_sources_summary(sources)
    event = gateway.record_event(
        connection,
        status="ok",
        latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
        usage={**_gateway_event_usage(usage_obj, sources, verifier), "embed_chat_id": chat.get("id"), "origin": origin},
    )
    _record_embed_transcript_if_enabled(
        chat=chat,
        connection=connection,
        origin=origin,
        body=body,
        messages=messages,
        status="ok",
        response=text,
        sources=source_summary,
        usage={**usage_obj, "event_id": event.get("id"), "grounding_verifier": grounding.verifier_summary(verifier)},
    )
    return {
        "response": text,
        "usage": usage_obj,
        "sources": source_summary,
        "grounding_verifier": grounding.verifier_summary(verifier),
        "event": event,
    }


@app.get("/embed/widget.js")
async def embed_widget_js() -> Response:
    script = r"""
(function () {
  var script = document.currentScript;
  if (!script) return;
  var key = script.getAttribute('data-aidir-key') || '';
  if (!key) return;
  var base = new URL(script.src).origin;
  var title = script.getAttribute('data-title') || 'AI Assistant';
  var welcome = script.getAttribute('data-welcome') || '';
  var position = script.getAttribute('data-position') || 'right';
  var accent = script.getAttribute('data-accent-color') || '#6d5df6';
  var buttonLabel = script.getAttribute('data-button-label') || 'AI';
  if (!/^#[0-9a-fA-F]{6}$/.test(accent)) accent = '#6d5df6';
  if (position !== 'left') position = 'right';
  buttonLabel = buttonLabel.slice(0, 16) || 'AI';
  var button = document.createElement('button');
  button.type = 'button';
  button.setAttribute('aria-label', 'Open AI chat');
  button.textContent = buttonLabel;
  button.style.cssText = 'position:fixed;z-index:2147483646;bottom:22px;' + (position === 'left' ? 'left:22px;' : 'right:22px;') + 'width:54px;height:54px;border-radius:18px;border:1px solid rgba(255,255,255,.16);background:' + accent + ';color:white;font:700 15px system-ui,-apple-system,Segoe UI,sans-serif;box-shadow:0 18px 45px rgba(0,0,0,.28);cursor:pointer;';
  var frame = document.createElement('iframe');
  frame.title = title;
  frame.src = base + '/embed/frame?key=' + encodeURIComponent(key) + '&title=' + encodeURIComponent(title) + '&welcome=' + encodeURIComponent(welcome) + '&accent=' + encodeURIComponent(accent);
  frame.style.cssText = 'position:fixed;z-index:2147483645;bottom:88px;' + (position === 'left' ? 'left:22px;' : 'right:22px;') + 'width:min(380px,calc(100vw - 28px));height:min(620px,calc(100vh - 116px));border:1px solid rgba(148,163,184,.24);border-radius:16px;box-shadow:0 22px 60px rgba(0,0,0,.35);background:#0b0f17;display:none;';
  frame.setAttribute('allow', 'clipboard-write');
  button.addEventListener('click', function () {
    frame.style.display = frame.style.display === 'none' ? 'block' : 'none';
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') frame.style.display = 'none';
  });
  document.body.appendChild(frame);
  document.body.appendChild(button);
})();
"""
    return Response(script.strip() + "\n", media_type="application/javascript")


@app.get("/embed/frame")
async def embed_frame(key: str = "", title: str = "AI Assistant", welcome: str = "", accent: str = "#6d5df6") -> HTMLResponse:
    safe_title = html.escape(title[:80] or "AI Assistant")
    safe_welcome = html.escape(welcome[:240] or "Hi. How can I help?")
    safe_accent = accent if re.fullmatch(r"#[0-9a-fA-F]{6}", accent or "") else "#6d5df6"
    key_json = json.dumps(key)
    title_json = json.dumps(title[:80] or "AI Assistant")
    accent_json = json.dumps(safe_accent)
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{safe_title}</title>
  <style>
    :root {{ color-scheme: dark; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: #0b0f17; color: #e5e7eb; }}
    .shell {{ display: grid; grid-template-rows: auto 1fr auto; height: 100vh; min-height: 0; }}
    header {{ display: flex; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid #202938; background: #111827; }}
    .dot {{ width: 10px; height: 10px; border-radius: 999px; background: var(--accent); box-shadow: 0 0 0 4px rgba(109,93,246,.16); }}
    h1 {{ margin: 0; font-size: 15px; line-height: 1.2; }}
    .messages {{ overflow: auto; padding: 16px; display: flex; flex-direction: column; gap: 12px; }}
    .bubble {{ max-width: 88%; white-space: pre-wrap; overflow-wrap: anywhere; border: 1px solid #273244; padding: 10px 12px; border-radius: 14px; font-size: 14px; line-height: 1.45; }}
    .user {{ align-self: flex-end; background: #2d3f5f; border-color: #334968; }}
    .assistant {{ align-self: flex-start; background: #151c29; }}
    .meta {{ margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }}
    .chip {{ border: 1px solid #334155; border-radius: 999px; padding: 2px 7px; color: #aeb8c8; font-size: 11px; }}
    .sources {{ margin-top: 8px; border-top: 1px solid #273244; padding-top: 6px; color: #aeb8c8; font-size: 11px; }}
    .sources summary {{ cursor: pointer; color: #cbd5e1; }}
    .sources ul {{ margin: 6px 0 0; padding-left: 18px; }}
    .sources li {{ margin: 3px 0; overflow-wrap: anywhere; }}
    .composer {{ display: flex; gap: 8px; padding: 12px; border-top: 1px solid #202938; background: #0f1520; }}
    textarea {{ flex: 1; min-height: 44px; max-height: 120px; resize: vertical; border: 1px solid #263244; border-radius: 12px; padding: 10px; background: #080c13; color: #eef2ff; font: inherit; }}
    button {{ width: 48px; border: 0; border-radius: 12px; background: var(--accent); color: white; font-weight: 700; cursor: pointer; }}
    button:disabled {{ opacity: .55; cursor: not-allowed; }}
    .error {{ color: #fca5a5; }}
  </style>
</head>
<body>
  <div class="shell">
    <header><span class="dot"></span><h1>{safe_title}</h1></header>
    <main class="messages" id="messages">
      <div class="bubble assistant">{safe_welcome}</div>
    </main>
    <form class="composer" id="form">
      <textarea id="input" placeholder="Message..." rows="1"></textarea>
      <button id="send" type="submit">Send</button>
    </form>
  </div>
  <script>
    const EMBED_KEY = {key_json};
    const TITLE = {title_json};
    const ACCENT = {accent_json};
    document.documentElement.style.setProperty('--accent', ACCENT);
    const messages = [];
    const list = document.getElementById('messages');
    const form = document.getElementById('form');
    const input = document.getElementById('input');
    const send = document.getElementById('send');
    function parentOrigin() {{
      try {{ return new URL(document.referrer).origin; }} catch (_) {{ return null; }}
    }}
    function sessionId() {{
      const storageKey = 'aidir_embed_session_' + EMBED_KEY.slice(0, 18);
      try {{
        let value = localStorage.getItem(storageKey);
        if (!value) {{
          value = Math.random().toString(36).slice(2) + Date.now().toString(36);
          localStorage.setItem(storageKey, value);
        }}
        return value;
      }} catch (_) {{
        return 'no-storage';
      }}
    }}
    function sourceLabel(source) {{
      return String(source.title || source.source || source.url || source.kind || 'source');
    }}
    function sourceKey(source) {{
      return [source.kind || '', sourceLabel(source), source.url || ''].join('|').toLowerCase();
    }}
    function renderSources(container, sources) {{
      if (!sources || !sources.length) return;
      const seen = new Set();
      const unique = [];
      sources.forEach(function (source) {{
        const key = sourceKey(source);
        if (seen.has(key)) return;
        seen.add(key);
        unique.push(source);
      }});
      if (!unique.length) return;
      const details = document.createElement('details');
      details.className = 'sources';
      const summary = document.createElement('summary');
      summary.textContent = 'Sources used (' + unique.length + ')';
      details.appendChild(summary);
      const listEl = document.createElement('ul');
      unique.slice(0, 6).forEach(function (source) {{
        const item = document.createElement('li');
        item.textContent = sourceLabel(source);
        listEl.appendChild(item);
      }});
      details.appendChild(listEl);
      container.appendChild(details);
    }}
    function add(role, text, sources) {{
      const bubble = document.createElement('div');
      bubble.className = 'bubble ' + (role === 'user' ? 'user' : 'assistant');
      bubble.textContent = text;
      renderSources(bubble, sources);
      list.appendChild(bubble);
      list.scrollTop = list.scrollHeight;
      return bubble;
    }}
    form.addEventListener('submit', async function (event) {{
      event.preventDefault();
      const text = input.value.trim();
      if (!text || send.disabled) return;
      input.value = '';
      messages.push({{ role: 'user', content: text }});
      add('user', text);
      const pending = add('assistant', 'Thinking...');
      send.disabled = true;
      try {{
        const response = await fetch('/api/embed/chat', {{
          method: 'POST',
          headers: {{ 'content-type': 'application/json' }},
          body: JSON.stringify({{ key: EMBED_KEY, messages, parent_origin: parentOrigin(), session_id: sessionId() }})
        }});
        const payload = await response.json();
        if (!response.ok) throw new Error((payload.detail && payload.detail.message) || payload.detail || 'Chat request failed');
        pending.textContent = payload.response || '';
        renderSources(pending, payload.sources);
        messages.push({{ role: 'assistant', content: payload.response || '' }});
      }} catch (error) {{
        pending.classList.add('error');
        pending.textContent = error.message || String(error);
      }} finally {{
        send.disabled = false;
        input.focus();
      }}
    }});
  </script>
</body>
</html>"""
    return HTMLResponse(page)


@app.get("/api/models/cloud")
async def cloud_models() -> dict:
    """All Ollama Cloud models (incl. deactivated) with `enabled` — for the Models
    page. Empty when no Ollama key is set."""
    return {"models": await registry.list_cloud_catalog()}


@app.put("/api/models/cloud")
async def set_cloud_model(body: CloudModelToggleBody) -> dict:
    """Activate/deactivate a cloud model — deactivated ones drop out of the pickers."""
    catalog = await registry.list_cloud_catalog()
    if not any(m["id"] == body.id for m in catalog):
        raise HTTPException(404, "cloud model not found")
    registry.set_cloud_model_enabled(body.id, body.enabled)
    return {"ok": True}


@app.get("/api/patterns")
async def patterns() -> dict:
    return {"patterns": list_patterns()}


@app.get("/api/tools")
async def list_tools_endpoint() -> dict:
    """All registered tools (builtin + discovered MCP), for the agent-run picker."""
    return {"tools": tools.list_specs()}


@app.post("/api/research/co-storm")
async def co_storm_scaffold_endpoint(body: CoStormScaffoldBody) -> dict:
    """Create a Co-STORM-style research scaffold for the Research page."""
    if not body.model_id.strip():
        raise HTTPException(400, "model_id is required")
    if not body.question.strip():
        raise HTTPException(400, "question is required")
    tool = tools.get("co_storm_scaffold")
    if tool is None:
        raise HTTPException(500, "co_storm_scaffold tool is not registered")
    result = await tools.run_tool(
        tool,
        {
            "model_id": body.model_id.strip(),
            "question": body.question.strip(),
            "sources": [source.strip() for source in body.sources if source.strip()],
            "perspective_count": body.perspective_count,
        },
        tools.ToolContext(),
    )
    return {"result": result}


def _member_role_systems(member_roles: dict[str, str] | None,
                         member_count: int) -> dict[str, str]:
    """Resolve seat-index → role-name into seat-index → system prompt.

    Personas are viewpoint diversity for council/debate seats. Unknown role
    names and out-of-range seats are a 400 — silent fallbacks would misreport
    which persona answered."""
    if not member_roles:
        return {}
    out: dict[str, str] = {}
    for seat, role_name in member_roles.items():
        try:
            index = int(seat)
        except (TypeError, ValueError):
            raise HTTPException(400, f"member_roles keys are seat indexes; got {seat!r}")
        if not (0 <= index < member_count):
            raise HTTPException(400, f"member_roles seat {seat} is out of range")
        role = agent_roles.ROLES.get(role_name)
        if role is None:
            raise HTTPException(400, f"unknown persona role '{role_name}' — see /api/agent/roles")
        out[str(index)] = role.system
    return out


def _role_rows() -> list[dict]:
    return [
        {
            "name": r.name,
            "description": r.description,
            "tools": r.tools,
            "model": r.model,
            "source": r.source,
        }
        for r in agent_roles.ROLES.values()
    ]


@app.get("/api/agent/roles")
def agent_roles_list() -> dict:
    """Installed delegated/team personas plus local role-load errors."""
    return {
        "roles": _role_rows(),
        "errors": agent_roles.ROLE_LOAD_ERRORS,
        "roles_dir": str(config.AGENT_ROLES_DIR),
    }


@app.get("/api/agent/roles/catalog")
def agent_roles_catalog() -> dict:
    """Reviewed starter personas the user can install into AIDIR_AGENT_ROLES_DIR."""
    return {"entries": role_catalog.list_entries()}


@app.post("/api/agent/roles/install")
def agent_role_install(body: RoleInstallBody) -> dict:
    try:
        role_catalog.install(body.key)
    except KeyError:
        raise HTTPException(404, f"unknown role catalog entry: {body.key}") from None
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "roles": _role_rows(),
        "errors": agent_roles.ROLE_LOAD_ERRORS,
        "roles_dir": str(config.AGENT_ROLES_DIR),
    }


@app.get("/api/agent/skills")
def agent_skills_list() -> dict:
    """Installed SKILL.md instruction packs plus local skill-load errors."""
    return {
        "skills": skills.list_specs(),
        "errors": skills.LOAD_ERRORS,
        "skills_dir": str(config.SKILLS_DIR),
    }


@app.post("/api/agent/skills/reload")
def agent_skills_reload() -> dict:
    """Reload local SKILL.md files without restarting the backend."""
    skills.reload()
    return {
        "skills": skills.list_specs(),
        "errors": skills.LOAD_ERRORS,
        "skills_dir": str(config.SKILLS_DIR),
    }


@app.get("/api/agent/skills/catalog")
def agent_skills_catalog() -> dict:
    """Reviewed starter skills the user can install into AIDIR_SKILLS_DIR."""
    return {"entries": skill_catalog.list_entries()}


@app.post("/api/agent/skills/install")
def agent_skill_install(body: SkillInstallBody) -> dict:
    try:
        skill_catalog.install(body.key)
    except KeyError:
        raise HTTPException(404, f"unknown skill catalog entry: {body.key}") from None
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "skills": skills.list_specs(),
        "errors": skills.LOAD_ERRORS,
        "skills_dir": str(config.SKILLS_DIR),
    }


@app.post("/api/agent/imports/preview")
async def agent_import_preview(body: ImportPreviewBody) -> dict:
    """Fetch a GitHub role/skill markdown file into quarantine and return review metadata."""
    try:
        return await import_review.preview(body.kind, body.url)
    except import_review.ImportReviewError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/agent/imports/install")
def agent_import_install(body: ImportInstallBody) -> dict:
    """Install a previously previewed/quarantined role or skill candidate."""
    try:
        result = import_review.install(body.kind, body.candidate_id)
    except import_review.ImportReviewError as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.kind == "role":
        return {**result, "roles": _role_rows(), "errors": agent_roles.ROLE_LOAD_ERRORS, "roles_dir": str(config.AGENT_ROLES_DIR)}
    return {**result, "skills": skills.list_specs(), "errors": skills.LOAD_ERRORS, "skills_dir": str(config.SKILLS_DIR)}


# --- RAG (retrieval over your documents) ------------------------------------

@app.get("/api/rag/documents")
async def rag_documents() -> dict:
    """List ingested documents with chunk counts (ingestion observability)."""
    from . import rag
    return {"documents": db.list_rag_documents(), "stale_documents": rag.stale_document_count()}


@app.post("/api/rag/reindex")
async def rag_reindex() -> dict:
    """Re-embed every document with the current embedding model + prefixes.

    Run after switching AIDIR_RAG_EMBED_MODEL or upgrading to task prefixes;
    documents on a stale scheme rank lexical-only until reindexed."""
    from . import rag, embeddings
    try:
        return await rag.reindex_all()
    except embeddings.EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/rag/tags")
async def rag_tags() -> dict:
    return {"tags": db.list_rag_tags()}


@app.post("/api/rag/documents")
async def rag_ingest(body: RagIngestBody) -> dict:
    """Ingest a document from raw `text` or a fetched `url`. Returns counts."""
    from . import rag, web, embeddings
    title, text, source = body.title, body.text, "text"
    converter_used: str | None = None
    conversion_warning: str | None = None
    if body.url:
        try:
            page, text, converter_used, conversion_warning = await _text_from_rag_url(body.url, converter=body.converter)
        except web.WebError as exc:
            raise HTTPException(400, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        title = title or page.get("title") or body.url
        source = body.url
    if not text or not text.strip():
        raise HTTPException(400, "provide non-empty 'text' or a fetchable 'url'")
    try:
        result = await rag.ingest(title or _default_rag_title(text), text, source, tags=body.tags,
                                  context_model=_resolve_rag_context_model(body.contextualize, body.context_model))
        if converter_used:
            result["converter"] = converter_used
        if conversion_warning:
            result["conversion_warning"] = conversion_warning
        return result
    except embeddings.EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/rag/files")
async def rag_ingest_file(file: UploadFile = File(...), title: str | None = Form(None),
                          tags: str | None = Form(None),
                          converter: str = Form("built-in"),
                          contextualize: bool = Form(False),
                          context_model: str | None = Form(None)) -> dict:
    """Ingest an uploaded local file into the persistent Knowledge/RAG corpus."""
    from . import rag, embeddings

    name = Path(file.filename or "document").name
    data = await file.read(MAX_ATTACHMENT_BYTES + 1)
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(413, "file too large")

    suffix = Path(name).suffix[:16]
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    try:
        text, converter_used, conversion_warning = await _text_from_rag_upload(
            tmp_path,
            content_type=file.content_type or "",
            size=len(data),
            converter=converter,
        )
        if text is None:
            raise HTTPException(400, "file type is not extractable as text")
        if not text.strip():
            raise HTTPException(400, "nothing to ingest (empty extracted text)")
        doc_title = (title or "").strip() or Path(name).stem or _default_rag_title(text)
        tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
        result = await rag.ingest(doc_title, text, source=name, tags=tag_list,
                                  context_model=_resolve_rag_context_model(contextualize, context_model))
        result["converter"] = converter_used
        if conversion_warning:
            result["conversion_warning"] = conversion_warning
        return result
    except embeddings.EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)


@app.post("/api/rag/search")
async def rag_search(body: RagSearchBody) -> dict:
    """Retrieve the most relevant chunks for a query (each with its source)."""
    from . import rag, embeddings
    try:
        return {"results": await rag.retrieve(body.query, body.k, tags=body.tags,
                                               rerank=body.rerank_model)}
    except embeddings.EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.put("/api/rag/documents/{doc_id}/tags")
async def rag_set_tags(doc_id: int, body: RagTagsBody) -> dict:
    try:
        return {"tags": db.set_rag_document_tags(doc_id, body.tags)}
    except KeyError:
        raise HTTPException(404, "document not found") from None


@app.delete("/api/rag/documents/{doc_id}")
async def rag_delete(doc_id: int) -> dict:
    db.delete_rag_document(doc_id)
    return {"ok": True}


# --- Second Mind memory -----------------------------------------------------

@app.get("/api/memory/notes")
async def memory_notes(scope: str | None = "app", project_path: str | None = None,
                       tags: str | None = None) -> dict:
    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    try:
        return {"notes": memory.list_notes(scope=scope, project_path=project_path, tags=tag_list)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/memory/notes")
async def memory_create_note(body: MemoryNoteBody) -> dict:
    try:
        note = memory.write_note(memory.MemoryWrite(
            title=body.title, body=body.body, scope=body.scope,
            project_path=body.project_path, tags=body.tags, links=body.links,
            pinned=body.pinned, importance=body.importance, source=body.source,
            source_ref=body.source_ref,
        ))
        return {"note": note}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.put("/api/memory/notes/{note_id}")
async def memory_update_note(note_id: str, body: MemoryNoteBody) -> dict:
    try:
        note = memory.write_note(memory.MemoryWrite(
            note_id=note_id, title=body.title, body=body.body, scope=body.scope,
            project_path=body.project_path, tags=body.tags, links=body.links,
            pinned=body.pinned, importance=body.importance, source=body.source,
            source_ref=body.source_ref,
        ))
        return {"note": note}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/memory/notes/{note_id}")
async def memory_delete_note(note_id: str) -> dict:
    return {"ok": memory.delete_note(note_id)}


@app.get("/api/memory/notes/{note_id}/links")
async def memory_note_links(note_id: str) -> dict:
    try:
        return memory.note_links(note_id)
    except KeyError:
        raise HTTPException(404, "memory note not found")


@app.get("/api/memory/notes/{note_id}/usage")
async def memory_note_usage(note_id: str, limit: int = 20) -> dict:
    try:
        return {"events": memory.recall_usage(note_id, limit=limit)}
    except KeyError:
        raise HTTPException(404, "memory note not found")


@app.post("/api/memory/search")
async def memory_search(body: MemorySearchBody) -> dict:
    try:
        return {"results": memory.search(
            body.query, scope=body.scope, project_path=body.project_path,
            tags=body.tags, k=body.k,
        )}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/memory/recall")
async def memory_recall(body: MemorySearchBody) -> dict:
    try:
        block, sources = memory.recall(
            body.query, scope=body.scope, project_path=body.project_path,
            tags=body.tags, k=body.k,
        )
        return {"block": block, "sources": sources}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/memory/reindex")
async def memory_reindex(scope: str = "app", project_path: str | None = None) -> dict:
    try:
        return {"notes": memory.sync(scope, project_path)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/memory/proposals")
async def memory_proposals(status: str | None = "pending") -> dict:
    return {"proposals": memory.list_proposals(status)}


@app.post("/api/memory/proposals")
async def memory_create_proposals(body: MemoryExtractBody) -> dict:
    try:
        if body.mode == "assisted":
            if not body.model_id:
                raise HTTPException(400, "model_id is required for assisted memory extraction")
            proposals = await memory.propose_assisted_from_text(
                body.text, model_id=body.model_id, source=body.source,
                source_ref=body.source_ref, scope=body.scope,
                project_path=body.project_path, tags=body.tags,
            )
        elif body.mode == "explicit":
            proposals = memory.propose_from_text(
                body.text, source=body.source, source_ref=body.source_ref,
                scope=body.scope, tags=body.tags,
            )
        else:
            raise HTTPException(400, "mode must be 'explicit' or 'assisted'")
        return {"proposals": proposals}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/memory/proposals/{proposal_id}/apply")
async def memory_apply_proposal(proposal_id: int) -> dict:
    try:
        return memory.apply_proposal(proposal_id)
    except KeyError:
        raise HTTPException(404, "memory proposal not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/memory/proposals/{proposal_id}/reject")
async def memory_reject_proposal(proposal_id: int) -> dict:
    try:
        return {"proposal": memory.reject_proposal(proposal_id)}
    except KeyError:
        raise HTTPException(404, "memory proposal not found")


@app.get("/api/mcp/servers")
async def list_mcp_servers() -> dict:
    """Configured MCP servers with effective enabled state and last sync status."""
    return {"servers": mcp_client.list_server_rows()}


@app.put("/api/mcp/servers/{name}")
async def set_mcp_server(name: str, body: McpToggleBody) -> dict:
    """Persist the per-server enabled override, resync tools, and return the row."""
    try:
        mcp_client.set_enabled(name, body.enabled)
    except KeyError as exc:
        raise HTTPException(404, "MCP server not configured") from exc
    result = await mcp_client.sync()
    for row in result["servers"]:
        if row["name"] == name:
            return row
    raise HTTPException(404, "MCP server not configured")


@app.post("/api/mcp/refresh")
async def refresh_mcp() -> dict:
    """Rediscover enabled MCP servers and rebuild registered MCP tools."""
    return await mcp_client.sync()


@app.get("/api/mcp/catalog")
async def mcp_catalog_list() -> dict:
    """Curated 'recommended' MCP servers for one-click add, with installed state."""
    from dataclasses import asdict
    installed = set(mcp_client.load_configured_servers())
    return {"entries": [
        {**asdict(e), "installed": e.key in installed} for e in mcp_catalog.CATALOG
    ]}


@app.get("/api/mcp/scan")
async def mcp_scan() -> dict:
    """Local safety scan over configured MCP server commands/env."""
    return mcp_client.scan_configured_servers()


@app.post("/api/mcp/install")
async def mcp_install(body: McpInstallBody) -> dict:
    """Add a recommended server from the catalog as disabled, then resync."""
    entry = mcp_catalog.get(body.key)
    if entry is None:
        raise HTTPException(404, f"unknown catalog entry '{body.key}'")
    if entry.key in mcp_client.load_configured_servers():
        raise HTTPException(409, f"MCP server '{entry.key}' is already configured")
    if not body.trust_confirmed:
        raise HTTPException(400, "MCP catalog installs require explicit trust confirmation")
    missing = [k for k in entry.env if not (body.env or {}).get(k)]
    if missing:
        raise HTTPException(400, f"missing required value(s): {', '.join(missing)}")
    # Catalog installs are written disabled so install itself never starts npx/uvx.
    # The user must enable the server after reviewing the configured command.
    mcp_client.add_server(entry.key, mcp_catalog.to_config(entry, body.env, enabled=False))
    return await mcp_client.sync()


@app.delete("/api/mcp/servers/{name}")
async def mcp_remove(name: str) -> dict:
    """Remove a server from the MCP config, then resync."""
    mcp_client.remove_server(name)
    return await mcp_client.sync()


# --- model manager (Add AI page) -------------------------------------------

async def _backfill_meta(name: str, row: dict) -> dict:
    """Learn params/family from Ollama once a model is installed (if missing)."""
    if row.get("params") and row.get("family"):
        return row
    info = await ollama.show(name)
    if not info:
        return row
    details = info.get("details", {}) or {}
    params = row.get("params") or details.get("parameter_size")
    family = row.get("family") or details.get("family")
    if params != row.get("params") or family != row.get("family"):
        db.update_library_meta(name, params=params, family=family)
        row = {**row, "params": params, "family": family}
    return row


def _canon(name: str) -> str:
    """Ollama treats `x` and `x:latest` as the same model — collapse them so a
    list entry matches its installed weights regardless of the implicit tag."""
    return name[: -len(":latest")] if name.endswith(":latest") else name


@app.get("/api/library")
async def library() -> dict:
    """The user's editable model list + install state + fit verdict for this host."""
    host_ram = _host_ram_gb()
    have = await ollama.installed()
    rows = db.list_library()

    # Match install state tolerant of the implicit :latest tag.
    have_by_canon = {_canon(name): (name, info) for name, info in have.items()}

    models = []
    for row in rows:
        match = have_by_canon.get(_canon(row["name"]))
        if match:
            row = await _backfill_meta(match[0], row)
        models.append(
            {
                **row,
                "installed": match is not None,
                "installed_size_gb": round(match[1]["size_bytes"] / 1024 ** 3, 1) if match else None,
                "fit": catalog.fit(row.get("min_ram_gb"), host_ram),
            }
        )

    listed_canon = {_canon(r["name"]) for r in rows}
    extra = [
        {"name": name, "installed_size_gb": round(info["size_bytes"] / 1024 ** 3, 1)}
        for name, info in have.items()
        if _canon(name) not in listed_canon
    ]
    families = sorted({m["family"] for m in models if m.get("family")})
    tags = sorted({t for m in models for t in (m.get("tags") or [])})
    return {
        "host_ram_gb": host_ram,
        "ollama_reachable": bool(have) or await ollama.is_reachable(),
        "models": models,
        "extra_installed": extra,
        "families": families,
        "tags": tags,
    }


@app.post("/api/library/add")
async def library_add(entry: LibraryEntry) -> dict:
    """Add a model to the list WITHOUT downloading it.

    If only a name is given (e.g. typed by hand), enrich the card from the
    official ollama.com library page so it isn't a blank entry.
    """
    data = entry.model_dump(exclude_none=False)
    if not data.get("description") and not data.get("tags"):
        meta = await ollama_library.fetch_model(data["name"])
        if meta:
            data["description"] = data.get("description") or meta.get("description")
            data["tags"] = data.get("tags") or meta.get("tags") or []
            data["family"] = data.get("family") or meta.get("family")
            data["label"] = data.get("label") or meta.get("label")
    return db.add_library(data)


@app.post("/api/library/forget")
async def library_forget(body: ModelName) -> dict:
    """Remove an entry from the list (does not uninstall weights)."""
    db.forget_library(body.name)
    return {"ok": True}


@app.get("/api/library/search")
async def library_search_endpoint(q: str = "") -> dict:
    """Discover models from the official Ollama library to add to the list."""
    return await ollama_library.search(q)


@app.get("/api/library/popular")
async def library_popular_endpoint() -> dict:
    """The currently most-popular models on ollama.com (latest, not hardcoded)."""
    return await ollama_library.popular()


@app.get("/api/models/hf/search")
async def hf_search_endpoint(q: str = "") -> dict:
    """Search Hugging Face for repos that carry downloadable GGUF files."""
    return await huggingface.search_gguf(q)


@app.get("/api/models/hf/files")
async def hf_files_endpoint(repo: str = "") -> dict:
    """List a HF repo's .gguf files (sizes + ready download URLs)."""
    return await huggingface.list_gguf_files(repo)


# --- filesystem browser (for the in-app path picker) -----------------------

def _within_roots(p: Path, roots: list[Path]) -> bool:
    """True if p is one of the roots or nested under one (no escaping)."""
    return any(p == r or r in p.parents for r in roots)


@app.get("/api/fs/roots")
def fs_roots() -> dict:
    """Starting points the picker may browse (the backend's filesystem)."""
    return {"roots": [{"label": r.name or str(r), "path": str(r)} for r in config.browse_roots()]}


@app.get("/api/fs/list")
def fs_list(path: str = "", dirs_only: bool = False, ext: str = "") -> dict:
    """List a directory's entries, confined to the configured browse roots.

    `ext` (e.g. ".gguf", comma-separated for several) filters which files show;
    folders always show so you can navigate. `dirs_only` hides files entirely.
    """
    roots = config.browse_roots()
    if not roots:
        raise HTTPException(400, "No browsable roots are configured.")
    target = Path(path).expanduser().resolve() if path else roots[0]
    if not _within_roots(target, roots):
        raise HTTPException(403, "Path is outside the allowed roots.")
    if not target.is_dir():
        raise HTTPException(400, f"Not a directory: {target}")

    exts = {e.strip().lower() for e in ext.split(",") if e.strip()}
    entries = []
    try:
        for f in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if f.name.startswith("."):  # hide dotfiles
                continue
            is_dir = f.is_dir()
            if not is_dir:
                if dirs_only:
                    continue
                if exts and f.suffix.lower() not in exts:
                    continue
            try:
                size = f.stat().st_size if not is_dir else None
            except OSError:
                size = None
            entries.append({
                "name": f.name, "path": str(f), "is_dir": is_dir,
                "ext": f.suffix.lstrip(".").lower(), "size": size,
            })
    except PermissionError:
        raise HTTPException(403, "Permission denied reading that folder.")

    # Offer a parent only while staying within a root.
    parent = str(target.parent) if _within_roots(target.parent, roots) and target.parent != target else None
    return {"path": str(target), "parent": parent, "entries": entries}


# --- workflows --------------------------------------------------------------

def _save_workflow(wf: dict, body: WorkflowBody) -> dict:
    db.update_workflow(wf["id"], body.name, body.schedule)
    db.set_steps(wf["id"], [s.model_dump() for s in body.steps])
    from . import scheduler
    scheduler.reschedule(wf["id"])
    return db.get_workflow(wf["id"])


@app.get("/api/workflows")
def workflows() -> dict:
    return {"workflows": db.list_workflows()}


@app.post("/api/workflows")
def create_workflow(body: WorkflowBody) -> dict:
    wf = db.create_workflow(body.name, body.schedule)
    return _save_workflow(wf, body)


@app.get("/api/workflows/templates")
async def workflow_templates() -> dict:
    """Curated read-only starter workflows (install copies one for editing)."""
    from . import workflow_templates as templates
    return {"templates": templates.list_templates()}


@app.post("/api/workflows/templates/{template_id}/install")
async def install_workflow_template(template_id: str) -> dict:
    """Copy a template into a normal saved workflow, resolving __AUTO_MODEL__."""
    from . import workflow_templates as templates
    try:
        resolved = await templates.resolve_template(template_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if resolved is None:
        raise HTTPException(404, "unknown template")
    wf = db.create_workflow(resolved["name"])
    body = WorkflowBody(name=resolved["name"],
                        steps=[WorkflowStep(**step) for step in resolved["steps"]])
    return _save_workflow(wf, body)


class PlanBody(BaseModel):
    goal: str
    model_id: str


@app.post("/api/workflows/plan")
async def plan_workflow_ep(body: PlanBody) -> dict:
    """Draft a workflow from a goal (the agent plans; the user reviews & runs).

    Returns a validated {name, steps} draft — it is NOT saved or executed.
    """
    from . import planner
    ids = [m["id"] for m in await registry.list_models()
           if m.get("available") and m.get("chat", True)]
    if not ids:
        raise HTTPException(400, "no models available to plan with")
    try:
        return await planner.plan_workflow(body.goal, body.model_id, ids)
    except Exception as exc:
        raise HTTPException(422, f"could not plan a workflow: {exc}")


@app.get("/api/workflows/safety")
def workflow_safety() -> dict:
    return workflow.code_safety_status()


@app.get("/api/workflows/{wid}")
def one_workflow(wid: int) -> dict:
    wf = db.get_workflow(wid)
    if wf is None:
        raise HTTPException(404, "workflow not found")
    return wf


@app.put("/api/workflows/{wid}")
def edit_workflow(wid: int, body: WorkflowBody) -> dict:
    wf = db.get_workflow(wid)
    if wf is None:
        raise HTTPException(404, "workflow not found")
    return _save_workflow(wf, body)


@app.delete("/api/workflows/{wid}")
def remove_workflow(wid: int) -> dict:
    db.delete_workflow(wid)
    from . import scheduler
    scheduler.reschedule(wid)
    return {"ok": True}


_run_tasks: dict[int, asyncio.Task] = {}  # run_id -> task, for cancellation


@app.post("/api/workflows/{wid}/run")
async def run_workflow_now(wid: int, body: WorkflowRunBody | None = None) -> dict:
    """Start a run in the background and return its record immediately.

    Workflows can take minutes (cold local models), so we don't block the
    request — the UI polls GET /api/runs/{id} and sees per-step progress.
    """
    wf = db.get_workflow(wid)
    if wf is None:
        raise HTTPException(404, "workflow not found")
    run_options = body or WorkflowRunBody()
    mutating_issues = workflow.mutating_tool_issues(wf)
    if mutating_issues and not run_options.allow_mutating_tools:
        preview = "; ".join(mutating_issues[:3])
        more = f" (+{len(mutating_issues) - 3} more)" if len(mutating_issues) > 3 else ""
        raise HTTPException(
            400,
            "workflow contains mutating tool steps; run again with allow_mutating_tools=true "
            f"after review: {preview}{more}",
        )
    run_id = db.start_run(wid)

    async def _go() -> None:
        latest: list[dict] = []

        async def progress(log: list[dict]) -> None:
            latest[:] = log
            db.update_run_log(run_id, log)

        try:
            status, log = await workflow.run_workflow(
                wf,
                progress,
                allow_host_generated_code=run_options.allow_host_generated_code,
                allow_mutating_tools=run_options.allow_mutating_tools,
            )
            error = next((e["error"] for e in log if e.get("error")), None)
            db.finish_run(run_id, status, log, error)
        except asyncio.CancelledError:
            db.finish_run(run_id, "cancelled", latest, "cancelled by user")
            raise
        except Exception as exc:  # never leave a run stuck as 'running'
            db.finish_run(run_id, "error", latest, str(exc))
        finally:
            _run_tasks.pop(run_id, None)

    _run_tasks[run_id] = asyncio.create_task(_go())
    return db.get_run(run_id)


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: int) -> dict:
    """Stop a running workflow (aborts the in-flight model call)."""
    task = _run_tasks.get(run_id)
    if task and not task.done():
        task.cancel()
    return {"ok": True}


@app.get("/api/workflows/{wid}/runs")
def workflow_runs(wid: int) -> dict:
    return {"runs": db.list_runs(wid)}


@app.get("/api/runs/{run_id}")
def one_run(run_id: int) -> dict:
    run = db.get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return run


@app.delete("/api/runs/{run_id}")
def remove_run(run_id: int) -> dict:
    db.delete_run(run_id)
    return {"ok": True}


# --- reusable schemas -------------------------------------------------------

class SchemaBody(BaseModel):
    name: str
    schema_def: dict


@app.get("/api/schemas")
def schemas() -> dict:
    return {"schemas": db.list_schemas()}


@app.post("/api/schemas")
def create_schema(body: SchemaBody) -> dict:
    return db.create_schema(body.name, body.schema_def)


@app.delete("/api/schemas/{sid}")
def remove_schema(sid: int) -> dict:
    db.delete_schema(sid)
    return {"ok": True}


# --- agent (Phase 4b) -------------------------------------------------------

_agent_tasks: dict[int, asyncio.Task] = {}      # session_id -> task, for cancellation
_agent_pending: dict[int, asyncio.Future] = {}  # session_id -> approval future


@app.post("/api/agent/run")
async def agent_run(body: AgentRunBody) -> dict:
    """Start an agent session in the background; the UI polls GET /api/agent/{id}.

    Like workflows, an agent run can take minutes (a chain of cold model calls),
    so we don't block. We consume the pattern's StreamEvents and fold them into a
    persisted step log the UI watches live. In approve mode each mutating tool
    call pauses (status 'await_approval') until POST /api/agent/{id}/approve.
    """
    pattern = get_pattern("team" if body.team else "agent")
    # A team — or any data-file attachment — needs a shared sandboxed workspace.
    if body.team or body.data_files:
        body.workspace = True

    data_sources: list[Path] = []
    if body.data_files:
        roots = config.browse_roots()
        for raw in body.data_files:
            try:
                src = Path(raw).expanduser().resolve(strict=True)
            except OSError:
                raise HTTPException(400, f"data file not allowed or not found: {raw}") from None
            if not (src.is_file() and _within_roots(src, roots)):
                raise HTTPException(400, f"data file not allowed or not found: {raw}")
            data_sources.append(src)

    # A build/run workspace: a sandboxed folder the agent's file/command tools
    # are confined to. Without one, the agent gets read-only tools.
    workspace: Path | None = None
    default_tools = ["read_file", "list_dir", "delegate"]
    sid = db.start_agent_session(body.goal, body.model_id, body.mode)
    if body.workspace:
        try:
            workspace = config.WORKSPACES_DIR / str(sid)
            workspace.mkdir(parents=True, exist_ok=True)
            db.update_agent_session(sid, status="running")
            db.set_agent_workspace(sid, str(workspace))
            default_tools = ["read_file", "list_dir", "write_file", "run_command", "delegate"]
            # Copy attached data files into the workspace so the agent only ever
            # sees them inside the sandbox. Paths were validated before the
            # session was created, so invalid requests cannot leave a running row.
            for src in data_sources:
                shutil.copy2(src, workspace / src.name)
        except Exception as exc:
            db.finish_agent_session(sid, "error", [], error=f"could not prepare workspace: {exc}")
            raise HTTPException(400, f"could not prepare agent workspace: {exc}") from exc

    # When data files are attached, prime a single agent with the data_analyst
    # role's guidance so it inspects + analyses with pandas (a team brings its
    # own roles). The files are already in the workspace by name.
    effective_goal = body.goal
    if body.data_files and not body.team:
        from .agents.roles import ROLES
        names = ", ".join(Path(f).name for f in body.data_files)
        effective_goal = f"{ROLES['data_analyst'].system}\n\nAttached data files: {names}\n\nTask:\n{body.goal}"
    if body.use_memory:
        try:
            block, _sources = _memory_recall_for_turn(
                body.goal, use_memory=True, memory_scope=body.memory_scope,
                memory_tags=body.memory_tags,
            )
        except ValueError as exc:
            db.finish_agent_session(sid, "error", [], error=str(exc))
            raise HTTPException(400, str(exc))
        if block:
            effective_goal = f"{block}\n\n---\n\nTask:\n{effective_goal}"

    async def approver(_decision: dict) -> bool:
        """Block until the user approves the pending action (resolved by the endpoint)."""
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        _agent_pending[sid] = fut
        try:
            return await fut
        finally:
            _agent_pending.pop(sid, None)

    req = ChatRequest(messages=[], model_id=body.model_id, options={
        "goal": effective_goal, "tools": body.tools or default_tools, "mode": body.mode,
        "max_steps": body.max_steps, "workspace": workspace, "approver": approver,
    })

    async def _go() -> None:
        steps: list[dict] = []
        cur: dict | None = None
        model_started_at: float | None = None
        model_usage_input: dict | None = None
        answer_parts: list[str] = []
        try:
            async for ev in pattern.stream(req):
                d = ev.data or {}
                phase = d.get("phase")
                if ev.type == "status" and phase == "thinking":
                    model_started_at = time.perf_counter()
                    model_usage_input = {
                        "goal": effective_goal,
                        "model_id": body.model_id,
                        "previous_steps": steps,
                        "step": d.get("step"),
                    }
                elif ev.type == "status" and phase == "action":
                    # 'finish' carries the answer (handled via token/done), not a tool step.
                    if d.get("action") == "finish":
                        cur = None
                        continue
                    cur = {"step": d.get("step"), "thought": ev.text, "action": d.get("action"),
                           "action_input": d.get("action_input"), "status": "running"}
                    if model_usage_input is not None:
                        cur["usage"] = usage.estimated_usage(
                            model_usage_input,
                            {"thought": ev.text, "action": d.get("action"), "action_input": d.get("action_input")},
                            started_at=model_started_at,
                        )
                    steps.append(cur)
                    db.update_agent_session(sid, status="running", steps=steps)
                elif ev.type == "status" and phase == "await_approval":
                    if cur is not None:
                        cur["status"] = "await_approval"
                    db.update_agent_session(sid, status="await_approval", steps=steps)
                elif ev.type == "status" and phase == "observation":
                    if cur is not None:
                        result = d.get("result") or {}
                        cur["observation"] = result
                        cur["status"] = "error" if isinstance(result, dict) and result.get("error") else "done"
                        if isinstance(result, dict) and isinstance(result.get("steps"), list):
                            nested_usage = usage.rollup([
                                s.get("usage") for s in result["steps"]
                                if isinstance(s, dict) and s.get("usage")
                            ])
                            if nested_usage:
                                cur["usage"] = nested_usage
                    db.update_agent_session(sid, status="running", steps=steps)
                elif ev.type == "token":
                    answer_parts.append(ev.text)
                elif ev.type == "error":
                    db.finish_agent_session(sid, "error", steps, answer="".join(answer_parts).strip() or None, error=ev.text)
                    return
            db.finish_agent_session(sid, "ok", steps, answer="".join(answer_parts))
        except asyncio.CancelledError:
            db.finish_agent_session(sid, "cancelled", steps, error="cancelled by user")
            raise
        except Exception as exc:  # never leave a session stuck as 'running'
            db.finish_agent_session(sid, "error", steps, error=str(exc))
        finally:
            _agent_tasks.pop(sid, None)
            _agent_pending.pop(sid, None)

    _agent_tasks[sid] = asyncio.create_task(_go())
    return db.get_agent_session(sid)


@app.post("/api/agent/{sid}/approve")
async def agent_approve(sid: int, body: ApprovalBody) -> dict:
    """Approve (or reject) the action an approve-mode agent is paused on."""
    fut = _agent_pending.get(sid)
    if fut and not fut.done():
        fut.set_result(body.approved)
    return {"ok": True}


@app.get("/api/agent/sessions")
def agent_sessions() -> dict:
    return {"sessions": db.list_agent_sessions()}


@app.get("/api/agent/{sid}")
def agent_session(sid: int) -> dict:
    s = db.get_agent_session(sid)
    if s is None:
        raise HTTPException(404, "agent session not found")
    return s


@app.get("/api/agent/{sid}/files")
def agent_files(sid: int) -> dict:
    """List the files an agent produced in its workspace (the build/run output)."""
    s = db.get_agent_session(sid)
    if s is None:
        raise HTTPException(404, "agent session not found")
    ws = s.get("workspace")
    if not ws:
        return {"files": []}
    root = Path(ws)
    if not root.is_dir():
        return {"files": []}
    files = []
    for f in sorted(root.rglob("*")):
        if f.is_file():
            files.append({"path": str(f.relative_to(root)), "size": f.stat().st_size})
    return {"files": files}


@app.get("/api/agent/{sid}/file")
def agent_file(sid: int, path: str):
    """Serve one file from an agent's workspace (e.g. a chart PNG for preview).

    Confined to the session's workspace — the path can't escape it.
    """
    s = db.get_agent_session(sid)
    if s is None or not s.get("workspace"):
        raise HTTPException(404, "not found")
    root = Path(s["workspace"]).resolve()
    target = (root / path).resolve()
    if target != root and root not in target.parents or not target.is_file():
        raise HTTPException(404, "not found")
    from fastapi.responses import FileResponse
    return FileResponse(target)


@app.post("/api/agent/{sid}/cancel")
async def agent_cancel(sid: int) -> dict:
    task = _agent_tasks.get(sid)
    if task and not task.done():
        task.cancel()
    fut = _agent_pending.get(sid)        # unblock an approval-waiting agent so it can cancel
    if fut and not fut.done():
        fut.set_result(False)
    return {"ok": True}


@app.delete("/api/agent/{sid}")
def agent_delete(sid: int) -> dict:
    db.delete_agent_session(sid)
    return {"ok": True}


# --- voice (text-to-speech) -------------------------------------------------
# A separate modality: a TTS model returns audio, not tokens, so voice is off
# the SSE token contract. Synthesis runs as a background job (seconds, plus a
# model download on the first call) that the UI polls, then streams the file.
# See app/tts.py + docs/backend/tts.md.

@app.get("/api/tts/status")
async def tts_status() -> dict:
    """Is voice usable? (enabled, sidecar reachable, node installed, voices)."""
    return await tts.status()


@app.get("/api/tts/voices")
async def tts_voices() -> dict:
    """Selectable voices: node presets + saved designed/cloned voices."""
    if not tts.enabled():
        return {"voices": []}
    return {"voices": await tts.list_voices()}


@app.post("/api/tts/voices")
async def tts_create_voice(body: DesignedVoiceBody) -> dict:
    """Save a described ("designed") voice, reusable by its returned id."""
    if not tts.enabled():
        raise HTTPException(404, "voice is not enabled")
    try:
        return tts.create_designed_voice(body.name, body.instruct, body.seed)
    except tts.TtsError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/tts/voices/clone")
async def tts_clone_voice(
    name: str = Form(...),
    ref_text: str = Form(""),
    consent: bool = Form(False),
    seed: int | None = Form(None),
    audio: UploadFile = File(...),
) -> dict:
    """Clone a voice from an uploaded reference clip — consent-gated, sensitive.

    The reference audio is stored first-party and never exported over the API.
    """
    if not tts.enabled():
        raise HTTPException(404, "voice is not enabled")
    data = await audio.read()
    try:
        return tts.create_cloned_voice(name, data, audio.filename or "ref.wav", ref_text, consent, seed)
    except tts.TtsError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/tts/voices/{voice_id}")
def tts_delete_voice(voice_id: str) -> dict:
    """Delete a saved designed/cloned voice (presets are not deletable)."""
    tts.delete_voice(voice_id)
    return {"ok": True}


@app.post("/api/tts")
async def tts_start(body: TtsRequestBody) -> dict:
    """Start synthesising `text`; the UI polls GET /api/tts/jobs/{id}."""
    if not tts.enabled():
        raise HTTPException(404, "voice is not enabled")
    try:
        return tts.start_job(body.text, body.voice or tts.default_voice(), body.seed)
    except tts.TtsError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/tts/jobs/{jid}")
def tts_job(jid: str) -> dict:
    job = tts.get_job(jid)
    if job is None:
        raise HTTPException(404, "tts job not found")
    return job


@app.get("/api/tts/audio/{jid}")
def tts_audio(jid: str) -> FileResponse:
    got = tts.job_audio(jid)
    if got is None:
        raise HTTPException(404, "audio not ready")
    path, ext = got
    return FileResponse(str(path), media_type=_AUDIO_MIME.get(ext, "application/octet-stream"))


# --- voice model management (Phase 3) --------------------------------------
# Download/remove the Qwen3-TTS models the ComfyUI sidecar loads, from the app.
# Works only when ComfyUI's models dir is local (see voice_models.available()).

@app.get("/api/tts/models")
def tts_models() -> dict:
    """Catalog of Qwen3-TTS models + install status (per voice_models)."""
    return voice_models.list_models()


@app.post("/api/tts/models/download")
def tts_model_download(body: VoiceModelDownloadBody) -> dict:
    """Start a background snapshot download; poll GET /api/tts/models/download/{id}."""
    try:
        return voice_models.start_download(body.repo)
    except voice_models.VoiceModelError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/tts/models/download/{jid}")
def tts_model_download_job(jid: str) -> dict:
    job = voice_models.get_job(jid)
    if job is None:
        raise HTTPException(404, "download job not found")
    return job


@app.delete("/api/tts/models/{name}")
def tts_model_remove(name: str) -> dict:
    """Remove an installed model folder (accepts a repo id or its dir name)."""
    try:
        voice_models.remove(name)
    except voice_models.VoiceModelError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


def _pull_error(raw: str, name: str) -> str:
    low = raw.lower()
    if any(k in low for k in ("manifest", "not found", "does not exist", "file does not")):
        return f"Couldn't find '{name}' in the Ollama library. Check the exact name at ollama.com/library."
    return raw


# Accepts plain, namespaced, and registry/HF model names (llama3.1:8b,
# library/qwen2.5-coder:7b, hf.co/user/repo:Q4_K_M) while rejecting whitespace,
# traversal, and embedded URLs/schemes that drive the Probllama (CVE-2024-37032)
# malicious-manifest fetch.
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,200}$")


def _valid_model_name(name: str) -> bool:
    name = (name or "").strip()
    return bool(_MODEL_NAME_RE.match(name)) and ".." not in name and "://" not in name


@app.post("/api/models/pull")
async def pull_model(body: ModelName) -> StreamingResponse:
    """Stream Ollama pull progress to the UI as SSE."""
    if not _valid_model_name(body.name):
        raise HTTPException(400, "Invalid model name. Use names like 'llama3.1:8b' (browse ollama.com/library).")

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for ev in ollama.pull(body.name):
                # Ollama signals failures with an "error" field mid-stream.
                if ev.get("error"):
                    yield _sse({"type": "error", "text": _pull_error(ev["error"], body.name)})
                    return
                yield _sse({"type": "progress", **ev})
            yield _sse({"type": "done"})
        except httpx.HTTPStatusError:
            yield _sse({"type": "error",
                        "text": f"'{body.name}' isn't a valid model name. Browse exact names at ollama.com/library."})
        except Exception as exc:
            yield _sse({"type": "error", "text": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/models/remove")
async def remove_model(body: ModelName) -> dict:
    try:
        await ollama.delete(body.name)
    except Exception as exc:
        raise HTTPException(502, f"could not remove model: {exc}")
    return {"ok": True}


class WarmBody(BaseModel):
    name: str
    keep_alive: str | int = "-1"   # -1 = resident until unloaded; or e.g. "30m"


@app.get("/api/models/loaded")
async def loaded_models() -> dict:
    """Models currently resident in memory (warm), from Ollama's /api/ps."""
    return {"models": await ollama.loaded()}


@app.post("/api/models/load")
async def load_model(body: WarmBody) -> dict:
    """Warm a model into memory (no generation) so the next call skips cold-load."""
    try:
        await ollama.load(body.name, body.keep_alive)
    except Exception as exc:
        raise HTTPException(502, f"could not load model: {exc}")
    return {"ok": True}


@app.post("/api/models/unload")
async def unload_model(body: ModelName) -> dict:
    """Evict a model from memory now, freeing it for others."""
    try:
        await ollama.unload(body.name)
    except Exception as exc:
        raise HTTPException(502, f"could not unload model: {exc}")
    return {"ok": True}


@app.post("/api/models/import")
async def import_model(body: ImportBody) -> StreamingResponse:
    """Register a local .gguf file as a model (instead of downloading)."""
    async def event_stream() -> AsyncIterator[str]:
        try:
            paths = [body.path] + ([body.projector] if body.projector else [])
            async for ev in ollama.import_gguf(body.name, paths):
                if ev.get("error"):
                    yield _sse({"type": "error", "text": ev["error"]})
                    return
                yield _sse({"type": "progress", **ev})
            yield _sse({"type": "done"})
        except Exception as exc:
            yield _sse({"type": "error", "text": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/models/download")
async def download_model(body: DownloadBody) -> StreamingResponse:
    """Download a .gguf (and optional mmproj) from a URL, then import it."""
    async def event_stream() -> AsyncIterator[str]:
        try:
            urls = [body.url] + ([body.projector_url] if body.projector_url else [])
            async for ev in ollama.download_models(body.name, urls, config.MODEL_DOWNLOADS_DIR):
                if ev.get("error"):
                    yield _sse({"type": "error", "text": ev["error"]})
                    return
                yield _sse({"type": "progress", **ev})
            yield _sse({"type": "done"})
        except Exception as exc:
            yield _sse({"type": "error", "text": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/complete")
async def complete(body: CompleteBody, request: Request) -> StreamingResponse:
    """Stateless streaming completion — same pattern engine, no persistence.

    Nothing is persisted, so when the client disconnects the pattern stream is
    closed immediately (cancelling council/group member tasks) instead of
    generating into the void."""
    pattern = get_pattern(body.pattern_id)
    if pattern is None:
        raise HTTPException(400, f"unknown pattern '{body.pattern_id}'")
    messages = list(body.messages)
    ground_sources: list[dict] = []
    grounding_error: str | None = None
    context_blocks: list[str] = []
    if (body.use_web or body.use_docs or body.fetch_urls) and body.pattern_id in GROUNDED_CHAT_PATTERNS:
        question = _latest_user_text(messages)
        if (body.use_web or body.use_docs) and len(messages) > 1:
            question = await grounding.rewrite_query(body.model_id, messages[:-1], question)
        block, ground_sources = await grounding.gather(
            question, body.use_web, body.use_docs, doc_tags=body.doc_tags, fetch_urls=body.fetch_urls
        )
        if body.use_web or body.fetch_urls:
            grounding_error = grounding.web_failure_message(ground_sources)
        if block:
            context_blocks.append(block)
    if body.use_memory and body.pattern_id in GROUNDED_CHAT_PATTERNS:
        try:
            block, memory_sources = _memory_recall_for_turn(
                _latest_user_text(messages), use_memory=body.use_memory,
                memory_scope=body.memory_scope, memory_project_path=body.memory_project_path,
                memory_tags=body.memory_tags,
            )
            if block:
                context_blocks.append(block)
            ground_sources.extend(memory_sources)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    compact_model: str | None = None
    try:
        compact_model = prompt_budget.validate_compact_model(
            body.compact_model,
            allow_paid_compaction=body.allow_paid_compaction,
        )
    except prompt_budget.PromptBudgetError as exc:
        raise HTTPException(400, str(exc))
    compact_report: dict | None = None
    if body.compact_now:
        messages, compact_report = await context.compact_message_list(
            messages,
            body.model_id,
            compact_model=compact_model,
            keep_last=context.DEFAULT_MEMORY_TURNS,
        )
    if context_blocks:
        messages = _with_grounded_latest_user(messages, "\n\n".join(context_blocks))
    try:
        budgeted = prompt_budget.fit_messages(body.model_id, _apply_response_profile(messages))
    except prompt_budget.PromptBudgetError as exc:
        raise HTTPException(400, str(exc))
    budget_report = budgeted.report
    if compact_report:
        budget_report = {**budget_report, "manual_compaction": compact_report, "compacted": True}
    req = ChatRequest(
        messages=budgeted.messages,
        model_id=body.model_id,
        options={"members": body.members, "judge": body.judge,
                 "participants": body.participants,
                 "member_systems": _member_role_systems(body.member_roles, len(body.members or []))},
    )

    async def event_stream() -> AsyncIterator[str]:
        started_at = time.perf_counter()
        if ground_sources:
            yield _sse({"type": "status", "source": "grounding", "text": "",
                        "data": {"phase": "sources", "sources": ground_sources}})
        yield _sse({"type": "status", "source": "context", "text": "",
                    "data": budget_report})
        if grounding_error:
            yield _sse({"type": "error", "source": "grounding", "text": grounding_error, "data": {}})
            return
        by_source: dict[str, str] = {}
        provider_by_source: dict[str, dict] = {}
        client_gone = False
        agen = pattern.stream(req)
        try:
            async for ev in agen:
                if _consume_provider_usage(ev, provider_by_source):
                    continue
                if ev.type == "token":
                    by_source[ev.source] = by_source.get(ev.source, "") + ev.text
                yield _sse({"type": ev.type, "source": ev.source, "text": ev.text, "data": ev.data})
                if await request.is_disconnected():
                    client_gone = True
                    break
        finally:
            await agen.aclose()
        if not client_gone:
            usage = _usage_snapshot(req=req, output_by_source=by_source, started_at=started_at, provider_by_source=provider_by_source)
            yield _sse({"type": "status", "source": "usage", "text": "", "data": {"phase": "usage", "usage": usage}})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/context/preflight")
async def context_preflight(body: ContextPreflightBody) -> dict:
    """Return prompt budget status without calling a model."""
    try:
        compact_model = prompt_budget.validate_compact_model(
            body.compact_model,
            allow_paid_compaction=body.allow_paid_compaction,
        )
        messages = body.messages
        if body.compact_now:
            messages, compact_report = await context.compact_message_list(
                messages, body.model_id, compact_model=compact_model,
                keep_last=body.memory_turns,
            )
        else:
            compact_report = None
        budgeted = prompt_budget.fit_messages(body.model_id, _apply_response_profile(messages))
    except prompt_budget.PromptBudgetError as exc:
        raise HTTPException(400, str(exc))
    report = budgeted.report
    if compact_report:
        report = {**report, "manual_compaction": compact_report, "compacted": True}
    return {"report": report}


@app.post("/api/context/compact")
async def context_compact(body: ContextPreflightBody) -> dict:
    """Compact a stateless message list for the CLI/REPL."""
    try:
        compact_model = prompt_budget.validate_compact_model(
            body.compact_model,
            allow_paid_compaction=body.allow_paid_compaction,
        )
        messages, compact_report = await context.compact_message_list(
            body.messages,
            body.model_id,
            compact_model=compact_model,
            keep_last=body.memory_turns,
        )
        budgeted = prompt_budget.fit_messages(body.model_id, _apply_response_profile(messages))
    except prompt_budget.PromptBudgetError as exc:
        raise HTTPException(400, str(exc))
    return {
        "messages": messages,
        "report": {**budgeted.report, "manual_compaction": compact_report,
                   "compacted": bool(compact_report.get("compacted") or budgeted.report.get("compacted"))},
    }


@app.post("/v1/messages")
async def anthropic_messages(request: Request, body: AnthropicMessageBody):
    """Anthropic-compatible local messages endpoint for external clients.

    This is intentionally minimal: text-only, single-chat, token-protected, and
    local-Ollama-only unless explicitly widened by env.
    """
    gateway_connection = _anthropic_gateway_connection(request, body.model)
    if gateway_connection is not None:
        request_body = _anthropic_gateway_body(body)
        message_id = f"msg_{uuid.uuid4().hex}"
        started_at = time.perf_counter()
        if body.stream:
            async def gateway_event_stream() -> AsyncIterator[str]:
                yield _anthropic_sse("message_start", {
                    "type": "message_start",
                    "message": {
                        "id": message_id,
                        "type": "message",
                        "role": "assistant",
                        "model": body.model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": _estimate_messages_tokens(_anthropic_messages(body)), "output_tokens": 0},
                    },
                })
                yield _anthropic_sse("content_block_start", {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                })
                try:
                    text, usage_obj, sources, verifier = await _run_gateway_connection_route(gateway_connection, request_body)
                    gateway.record_event(
                        gateway_connection,
                        status="ok",
                        latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                        usage=_gateway_event_usage(usage_obj, sources, verifier),
                    )
                    if text:
                        yield _anthropic_sse("content_block_delta", {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": text},
                        })
                    yield _anthropic_sse("content_block_stop", {"type": "content_block_stop", "index": 0})
                    yield _anthropic_sse("message_delta", {
                        "type": "message_delta",
                        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                        "usage": {"output_tokens": usage_obj.get("completion_tokens", 0)},
                    })
                    yield _anthropic_sse("message_stop", {"type": "message_stop"})
                except Exception as exc:
                    gateway.record_event(
                        gateway_connection,
                        status="error",
                        error=str(exc),
                        latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                        usage={},
                    )
                    yield _anthropic_sse("error", {
                        "type": "error",
                        "error": {"type": "api_error", "message": str(exc)},
                    })

            return StreamingResponse(
                gateway_event_stream(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        try:
            text, usage_obj, sources, verifier = await _run_gateway_connection_route(gateway_connection, request_body)
        except ValueError as exc:
            gateway.record_event(
                gateway_connection,
                status="error",
                error=str(exc),
                latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                usage={},
            )
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            gateway.record_event(
                gateway_connection,
                status="error",
                error=str(exc),
                latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
                usage={},
            )
            raise HTTPException(502, str(exc)) from exc
        gateway.record_event(
            gateway_connection,
            status="ok",
            latency_ms=max(0, round((time.perf_counter() - started_at) * 1000)),
            usage=_gateway_event_usage(usage_obj, sources, verifier),
        )
        return {
            "id": message_id,
            "type": "message",
            "role": "assistant",
            "model": body.model,
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {
                "input_tokens": usage_obj.get("prompt_tokens", 0),
                "output_tokens": usage_obj.get("completion_tokens", 0),
            },
        }

    _require_anthropic_compat_token(request)
    await _require_anthropic_model_allowed(body.model)
    pattern = get_pattern("single_chat")
    if pattern is None:
        raise HTTPException(500, "single_chat pattern is not registered")
    messages = _apply_response_profile(_anthropic_messages(body))
    req = ChatRequest(messages=messages, model_id=body.model, options={})
    message_id = f"msg_{uuid.uuid4().hex}"

    if body.stream:
        async def event_stream() -> AsyncIterator[str]:
            by_source: dict[str, str] = {}
            yield _anthropic_sse("message_start", {
                "type": "message_start",
                "message": {
                    "id": message_id,
                    "type": "message",
                    "role": "assistant",
                    "model": body.model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": _estimate_messages_tokens(messages), "output_tokens": 0},
                },
            })
            yield _anthropic_sse("content_block_start", {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            })
            try:
                async for ev in pattern.stream(req):
                    if _consume_provider_usage(ev, {}):
                        continue
                    if ev.type != "token" or not ev.text:
                        continue
                    by_source[ev.source] = by_source.get(ev.source, "") + ev.text
                    yield _anthropic_sse("content_block_delta", {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": ev.text},
                    })
                text = next((value for value in by_source.values() if value), "")
                yield _anthropic_sse("content_block_stop", {"type": "content_block_stop", "index": 0})
                yield _anthropic_sse("message_delta", {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": _estimate_tokens_from_chars(len(text))},
                })
                yield _anthropic_sse("message_stop", {"type": "message_stop"})
            except Exception as exc:
                yield _anthropic_sse("error", {
                    "type": "error",
                    "error": {"type": "api_error", "message": str(exc)},
                })

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    started_at = time.perf_counter()
    by_source: dict[str, str] = {}
    provider_by_source: dict[str, dict] = {}
    try:
        async for ev in pattern.stream(req):
            if _consume_provider_usage(ev, provider_by_source):
                continue
            if ev.type == "token":
                by_source[ev.source] = by_source.get(ev.source, "") + ev.text
            elif ev.type == "error":
                raise HTTPException(502, ev.text or "model failed")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, str(exc)) from exc
    text = next((value for value in by_source.values() if value), "")
    usage_obj = _usage_snapshot(req=req, output_by_source=by_source, started_at=started_at, provider_by_source=provider_by_source)
    return {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": body.model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": usage_obj.get("input_tokens") or usage_obj.get("input_tokens_est"),
            "output_tokens": usage_obj.get("output_tokens") or usage_obj.get("output_tokens_est"),
        },
    }


@app.post("/v1/messages/count_tokens")
async def anthropic_count_tokens(request: Request, body: AnthropicCountTokensBody) -> dict:
    """Anthropic-compatible token counting for Claude Code-style clients."""
    gateway_connection = _anthropic_gateway_connection(request, body.model)
    if gateway_connection is None:
        _require_anthropic_compat_token(request)
        await _require_anthropic_model_allowed(body.model)
    messages = _anthropic_messages(_anthropic_message_body_for_count(body))
    return {"input_tokens": _estimate_messages_tokens(messages)}


@app.get("/api/settings")
async def get_settings() -> dict:
    from . import embeddings, rag
    return {
        "ollama_host": ollama.ollama_host(),
        "ollama_reachable": await ollama.is_reachable(),
        "response_profile": _response_profile(),
        "providers": config.provider_key_status(),
        "secrets_key_configured": secret_store.key_configured(),
        "secrets_key_env": secret_store.SECRETS_KEY_ENV,
        "rag_embed_model": embeddings.current_model(),
        "rag_rerank_model": rag.rerank_model(),
        "rag_context_model": db.get_setting("rag_context_model") or config.RAG_CONTEXT_MODEL,
    }


def _validate_ollama_host(raw: str) -> str:
    """Reject SSRF-prone Ollama hosts. Loopback + LAN/private IPs are the LEGIT
    cases (localhost, your RTX-4060 box), so we allow those — but block non-http
    schemes and link-local/reserved IPs (e.g. the 169.254.169.254 cloud-metadata
    endpoint), which are never a real Ollama daemon."""
    url = (raw or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(400, "Ollama host must be an http(s) URL, e.g. http://localhost:11434")
    try:
        ip = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        ip = None  # a hostname (localhost / a LAN name) — allowed
    if ip is not None and (ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
        raise HTTPException(400, "Ollama host may not be a link-local or reserved address")
    return url


@app.put("/api/settings")
async def update_settings(body: UpdateSettings) -> dict:
    if body.ollama_host is not None:
        db.set_setting("ollama_host", _validate_ollama_host(body.ollama_host))
    if body.response_profile is not None:
        db.set_setting(RESPONSE_PROFILE_KEY, _validate_response_profile(body.response_profile))
    for key, value in (("rag_embed_model", body.rag_embed_model),
                       ("rag_rerank_model", body.rag_rerank_model),
                       ("rag_context_model", body.rag_context_model)):
        if value is None:
            continue
        value = value.strip()
        if value:
            db.set_setting(key, value)
        else:
            db.delete_setting(key)
    return await get_settings()


@app.get("/api/settings/node-serving")
async def get_node_serving(request: Request) -> dict:
    return _node_serving_info(request)


@app.post("/api/settings/node-serving/token")
async def rotate_node_serving_token(request: Request) -> dict:
    if (config.NODE_TOKEN or "").strip():
        raise HTTPException(400, "node serving token is set by AIDIR_NODE_TOKEN and cannot be rotated from Settings")
    token = secrets.token_urlsafe(32)
    try:
        db.set_setting(NODE_SERVING_TOKEN_KEY, secret_store.encrypt_secret(token))
    except secret_store.SecretKeyMissing as exc:
        raise HTTPException(400, f"{secret_store.SECRETS_KEY_ENV} must be set before generating a node token") from exc
    return {"info": _node_serving_info(request), "token": token}


@app.delete("/api/settings/node-serving/token")
async def delete_node_serving_token(request: Request) -> dict:
    if (config.NODE_TOKEN or "").strip():
        raise HTTPException(400, "node serving token is set by AIDIR_NODE_TOKEN and cannot be removed from Settings")
    db.delete_setting(NODE_SERVING_TOKEN_KEY)
    return {"info": _node_serving_info(request)}


def _remote_node_slug(raw: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "").strip()).strip("-").lower()
    if not slug:
        raise HTTPException(400, "remote node slug is required")
    return slug


def _validate_remote_node_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(400, "remote node URL must be an http(s) URL")
    if parsed.username or parsed.password:
        raise HTTPException(400, "remote node URL may not include credentials")
    if parsed.query or parsed.fragment:
        raise HTTPException(400, "remote node URL may not include a query string or fragment")
    try:
        parsed.port
    except ValueError as exc:
        raise HTTPException(400, "remote node URL has an invalid port") from exc
    try:
        ip = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        ip = None
    if ip is not None and (ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
        raise HTTPException(400, "remote node URL may not be a link-local or reserved address")
    return url


def _remote_node_token_ciphertext(token: str) -> str:
    token = token.strip()
    if not token:
        raise HTTPException(400, "remote node token is required")
    try:
        return secret_store.encrypt_secret(token)
    except secret_store.SecretKeyMissing as exc:
        raise HTTPException(400, f"{secret_store.SECRETS_KEY_ENV} must be set before saving remote nodes") from exc


def _remote_node_timeout(value: float) -> float:
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "remote node timeout must be a number") from exc
    if timeout < remote_nodes.MIN_TIMEOUT_SECONDS or timeout > remote_nodes.MAX_TIMEOUT_SECONDS:
        raise HTTPException(400, f"remote node timeout must be between {remote_nodes.MIN_TIMEOUT_SECONDS:g} and {remote_nodes.MAX_TIMEOUT_SECONDS:g} seconds")
    return timeout


def _remote_node_max_request_bytes(value: int) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "remote node request limit must be an integer") from exc
    if limit < remote_nodes.MIN_MAX_REQUEST_BYTES or limit > remote_nodes.MAX_MAX_REQUEST_BYTES:
        raise HTTPException(
            400,
            f"remote node request limit must be between {remote_nodes.MIN_MAX_REQUEST_BYTES} and {remote_nodes.MAX_MAX_REQUEST_BYTES} bytes",
        )
    return limit


def _remote_node_response(row: dict) -> dict:
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "base_url": row["base_url"],
        "enabled": bool(row["enabled"]),
        "token_configured": bool(row.get("token_ciphertext")),
        "timeout_seconds": row.get("timeout_seconds"),
        "max_request_bytes": row.get("max_request_bytes"),
        "last_status": row.get("last_status"),
        "last_error": row.get("last_error"),
        "last_checked_at": row.get("last_checked_at"),
        "last_latency_ms": row.get("last_latency_ms"),
        "last_model_count": row.get("last_model_count"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _remote_node_event_response(row: dict) -> dict:
    return {
        "id": row["id"],
        "node_id": row.get("node_id"),
        "node_slug": row.get("node_slug"),
        "event": row.get("event"),
        "status": row.get("status"),
        "error": row.get("error"),
        "latency_ms": row.get("latency_ms"),
        "model_count": row.get("model_count"),
        "created_at": row.get("created_at"),
    }


def _remote_node_or_404(node_id: int) -> dict:
    row = db.get_remote_node(node_id)
    if row is None:
        raise HTTPException(404, "remote node not found")
    return row


@app.get("/api/remote-nodes")
async def list_remote_nodes() -> dict:
    return {"nodes": [_remote_node_response(row) for row in db.list_remote_nodes()]}


@app.get("/api/remote-nodes/events")
async def list_remote_node_events() -> dict:
    return {"events": [_remote_node_event_response(row) for row in db.list_remote_node_events()]}


@app.post("/api/remote-nodes")
async def create_remote_node(body: RemoteNodeBody) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "remote node name is required")
    try:
        row = db.create_remote_node(
            name=name,
            slug=_remote_node_slug(body.slug or name),
            base_url=_validate_remote_node_url(body.base_url),
            token_ciphertext=_remote_node_token_ciphertext(body.token),
            enabled=body.enabled,
            timeout_seconds=_remote_node_timeout(body.timeout_seconds),
            max_request_bytes=_remote_node_max_request_bytes(body.max_request_bytes),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "remote node slug already exists") from exc
    registry.invalidate_model_cache()
    return {"node": _remote_node_response(row)}


@app.put("/api/remote-nodes/{node_id}")
async def update_remote_node(node_id: int, body: RemoteNodePatch) -> dict:
    _remote_node_or_404(node_id)
    updates: dict[str, object] = {}
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "remote node name is required")
        updates["name"] = name
    if body.slug is not None:
        updates["slug"] = _remote_node_slug(body.slug)
    if body.base_url is not None:
        updates["base_url"] = _validate_remote_node_url(body.base_url)
    if body.token is not None:
        updates["token_ciphertext"] = _remote_node_token_ciphertext(body.token)
    if body.enabled is not None:
        updates["enabled"] = body.enabled
    if body.timeout_seconds is not None:
        updates["timeout_seconds"] = _remote_node_timeout(body.timeout_seconds)
    if body.max_request_bytes is not None:
        updates["max_request_bytes"] = _remote_node_max_request_bytes(body.max_request_bytes)
    try:
        row = db.update_remote_node(node_id, **updates)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "remote node slug already exists") from exc
    if row is None:
        raise HTTPException(404, "remote node not found")
    registry.invalidate_model_cache()
    return {"node": _remote_node_response(row)}


@app.delete("/api/remote-nodes/{node_id}")
async def delete_remote_node(node_id: int) -> dict:
    if not db.delete_remote_node(node_id):
        raise HTTPException(404, "remote node not found")
    registry.invalidate_model_cache()
    return {"ok": True}


@app.post("/api/remote-nodes/{node_id}/check")
async def check_remote_node(node_id: int) -> dict:
    row = _remote_node_or_404(node_id)
    try:
        result = await remote_nodes.check_node(row)
        updated = db.update_remote_node_status(
            node_id,
            status="ok",
            error=None,
            latency_ms=result.get("latency_ms"),
            model_count=result.get("model_count"),
        )
        db.add_remote_node_event(
            node_id=node_id,
            node_slug=row.get("slug"),
            event="check",
            status="ok",
            latency_ms=result.get("latency_ms"),
            model_count=result.get("model_count"),
        )
        return {"ok": True, "node": _remote_node_response(updated), "check": result}
    except Exception as exc:
        updated = db.update_remote_node_status(node_id, status="error", error=str(exc))
        db.add_remote_node_event(
            node_id=node_id,
            node_slug=row.get("slug"),
            event="check",
            status="error",
            error=str(exc),
        )
        return {"ok": False, "node": _remote_node_response(updated), "error": str(exc)}


@app.put("/api/settings/provider-keys/{provider}")
async def set_provider_key(provider: str, body: ProviderKeyBody) -> dict:
    env_name = config.provider_env(provider)
    if env_name is None:
        raise HTTPException(404, "unknown provider")
    key = body.api_key.strip()
    if not key:
        raise HTTPException(400, "API key is required")
    try:
        ciphertext = secret_store.encrypt_secret(key)
    except secret_store.SecretKeyMissing as exc:
        raise HTTPException(400, f"{secret_store.SECRETS_KEY_ENV} must be set before saving API keys") from exc
    db.set_provider_secret(provider, env_name, ciphertext)
    registry.invalidate_model_cache()
    return await get_settings()


@app.delete("/api/settings/provider-keys/{provider}")
async def delete_provider_key(provider: str) -> dict:
    if config.provider_env(provider) is None:
        raise HTTPException(404, "unknown provider")
    db.delete_provider_secret(provider)
    registry.invalidate_model_cache()
    return await get_settings()


@app.post("/api/settings/provider-profiles")
async def install_provider_profile(body: ProviderProfileBody) -> dict:
    try:
        provider_profiles.install_profile(body.profile)
    except provider_profiles.ProviderProfileError as exc:
        raise HTTPException(400, str(exc)) from exc
    registry.invalidate_model_cache()
    return await get_settings()


@app.delete("/api/settings/provider-profiles/{provider}")
async def delete_provider_profile(provider: str) -> dict:
    profile = provider_profiles.get_profile(provider)
    if not profile:
        raise HTTPException(404, "unknown custom provider")
    provider_profiles.delete_profile(provider)
    registry.invalidate_model_cache()
    return await get_settings()


# --- conversations ----------------------------------------------------------

@app.get("/api/conversations")
def conversations(kind: str | None = None) -> dict:
    return {"conversations": db.list_conversations(kind)}


@app.post("/api/conversations")
def new_conversation(body: CreateConversation) -> dict:
    return db.create_conversation(body.title, body.model_id, body.kind)


@app.get("/api/conversations/search")
async def conversations_search(q: str, kind: str | None = None, limit: int = 20) -> dict:
    """Full-text search across message content (FTS5), best matches first."""
    return {"results": db.search_conversations(q, kind=kind, limit=max(1, min(limit, 50)))}


@app.put("/api/conversations/{cid}")
async def update_conversation(cid: int, body: ConversationSettingsBody) -> dict:
    """Set/clear the per-conversation system prompt and temperature."""
    if db.get_conversation(cid) is None:
        raise HTTPException(404, "conversation not found")
    if body.temperature is not None and not (0.0 <= body.temperature <= 2.0):
        raise HTTPException(400, "temperature must be between 0 and 2")
    conv = db.update_conversation_settings(
        cid,
        system_prompt=(body.system_prompt or "").strip() or None,
        temperature=body.temperature,
    )
    conv.pop("messages", None)
    return conv


@app.get("/api/conversations/{cid}")
def one_conversation(cid: int) -> dict:
    conv = db.get_conversation(cid)
    if conv is None:
        raise HTTPException(404, "conversation not found")
    return conv


@app.delete("/api/conversations/{cid}")
def remove_conversation(cid: int) -> dict:
    attachment_ids = db.conversation_attachment_ids(cid)
    db.delete_conversation(cid)
    still_referenced = db.all_attachment_ids()
    for aid in attachment_ids:
        if aid not in still_referenced:
            _delete_attachment_files(aid)
    return {"ok": True}


# --- chat (SSE) -------------------------------------------------------------

def _sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_TEXT_ATTACHMENT_CHARS = 48_000
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
    ".xml", ".html", ".css", ".js", ".jsx", ".ts", ".tsx", ".py", ".sh", ".sql",
    ".log", ".ini", ".toml",
}
EXTRACTABLE_EXTS = {".pdf", ".docx", ".xlsx"}
MARKITDOWN_TOOL_NAME = "mcp__markitdown__convert_to_markdown"


def _attachment_meta_path(aid: str) -> Path:
    return config.CHAT_ATTACHMENTS_DIR / f"{aid}.json"


def _attachment_file_path(aid: str, name: str) -> Path:
    suffix = Path(name).suffix[:16]
    return config.CHAT_ATTACHMENTS_DIR / f"{aid}{suffix}"


def _read_attachment(aid: str) -> dict:
    try:
        meta = json.loads(_attachment_meta_path(aid).read_text())
    except (OSError, json.JSONDecodeError):
        raise HTTPException(400, f"attachment not found: {aid}")
    path = Path(meta.get("path", "")).resolve()
    root = config.CHAT_ATTACHMENTS_DIR.resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(400, f"attachment file missing: {aid}")
    return {**meta, "path": str(path)}


def _delete_attachment_files(aid: str) -> None:
    meta_path = _attachment_meta_path(aid)
    path: Path | None = None
    try:
        meta = json.loads(meta_path.read_text())
        raw = meta.get("path")
        if raw:
            path = Path(raw).resolve()
    except (OSError, json.JSONDecodeError):
        pass

    root = config.CHAT_ATTACHMENTS_DIR.resolve()
    if path and root in path.parents:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        meta_path.unlink(missing_ok=True)
    except OSError:
        pass


def _cleanup_orphaned_chat_attachments(now: float | None = None) -> None:
    root = config.CHAT_ATTACHMENTS_DIR
    if not root.is_dir():
        return
    cutoff = (now if now is not None else time.time()) - (config.CHAT_ATTACHMENT_RETENTION_DAYS * 86400)
    referenced = db.all_attachment_ids()
    for meta_path in root.glob("*.json"):
        aid = meta_path.stem
        if aid in referenced:
            continue
        try:
            if meta_path.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        _delete_attachment_files(aid)


def _text_from_attachment(meta: dict) -> str | None:
    return _text_from_local_file(
        Path(meta["path"]),
        content_type=meta.get("type") or "",
        size=int(meta.get("size") or 0),
    )


async def _text_from_rag_url(url: str, *, converter: str = "built-in") -> tuple[dict, str, str, str | None]:
    """Fetch a URL safely and optionally ask MarkItDown for Markdown conversion.

    The built-in fetch is always run first so URL ingestion keeps the existing
    public-address/redirect/timeout guard before any optional MCP converter sees
    the URL. If MarkItDown is unavailable or fails, use the built-in extracted
    text and return a warning for the UI.
    """
    from . import web

    converter = (converter or "built-in").strip().lower()
    if converter not in {"built-in", "markitdown"}:
        raise ValueError("converter must be 'built-in' or 'markitdown'")

    page = web.fetch(url)
    built_in_text = _truncate_attachment_text(str(page.get("text") or ""))
    if converter != "markitdown":
        return page, built_in_text, "built-in", None

    tool = tools.get(MARKITDOWN_TOOL_NAME)
    if tool is None:
        return page, built_in_text, "built-in", "MarkItDown MCP tool is not enabled; used built-in URL extraction."

    try:
        out = await tools.run_tool(tool, {"uri": url}, tools.ToolContext())
        if out.get("is_error"):
            raise ValueError(str(out.get("text") or "MarkItDown returned an error"))
        text = _markdown_text_from_mcp_output(out)
        if text.strip():
            return page, _truncate_attachment_text(text), "markitdown", None
        raise ValueError("MarkItDown returned empty Markdown")
    except Exception as exc:
        return page, built_in_text, "built-in", f"MarkItDown failed; used built-in URL extraction. {str(exc)[:240]}"


async def _text_from_rag_upload(path: Path, *, content_type: str, size: int,
                                converter: str = "built-in") -> tuple[str | None, str, str | None]:
    """Extract upload text for persistent Knowledge ingestion.

    MarkItDown is opt-in because it runs through an enabled MCP server process on
    the host. If the user asks for it but the server/tool is unavailable or
    fails, keep ingestion usable by falling back to the built-in extractor and
    returning a warning the UI can show.
    """
    converter = (converter or "built-in").strip().lower()
    if converter not in {"built-in", "markitdown"}:
        raise ValueError("converter must be 'built-in' or 'markitdown'")

    if converter == "markitdown":
        tool = tools.get(MARKITDOWN_TOOL_NAME)
        if tool is None:
            return (
                _text_from_local_file(path, content_type=content_type, size=size),
                "built-in",
                "MarkItDown MCP tool is not enabled; used built-in extraction.",
            )
        try:
            out = await tools.run_tool(tool, {"uri": path.resolve().as_uri()}, tools.ToolContext())
            if out.get("is_error"):
                raise ValueError(str(out.get("text") or "MarkItDown returned an error"))
            text = _markdown_text_from_mcp_output(out)
            if text.strip():
                return _truncate_attachment_text(text), "markitdown", None
            raise ValueError("MarkItDown returned empty Markdown")
        except Exception as exc:
            return (
                _text_from_local_file(path, content_type=content_type, size=size),
                "built-in",
                f"MarkItDown failed; used built-in extraction. {str(exc)[:240]}",
            )

    return _text_from_local_file(path, content_type=content_type, size=size), "built-in", None


def _markdown_text_from_mcp_output(out: dict) -> str:
    text = str(out.get("text") or "")
    structured = out.get("structured")
    if isinstance(structured, dict):
        for key in ("markdown", "text", "content"):
            value = structured.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return text


def _text_from_local_file(path: Path, *, content_type: str = "", size: int = 0) -> str | None:
    p = Path(path)
    ctype = content_type.lower()
    extracted = _extract_rich_attachment(p)
    if extracted:
        return _truncate_attachment_text(extracted)
    if not (ctype.startswith("text/") or p.suffix.lower() in TEXT_EXTS or size <= 256 * 1024):
        return None
    raw = p.read_bytes()[: MAX_TEXT_ATTACHMENT_CHARS * 4]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            return None
    printable = sum(ch.isprintable() or ch.isspace() for ch in text)
    if text and printable / max(len(text), 1) < 0.85:
        return None
    return _truncate_attachment_text(text)


def _truncate_attachment_text(text: str) -> str:
    if len(text) > MAX_TEXT_ATTACHMENT_CHARS:
        return text[:MAX_TEXT_ATTACHMENT_CHARS] + "\n\n[truncated]"
    return text


def _extract_rich_attachment(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext not in EXTRACTABLE_EXTS:
        return None
    try:
        if ext == ".pdf":
            return _extract_pdf_text(path)
        if ext == ".docx":
            return _extract_docx_text(path)
        if ext == ".xlsx":
            return _extract_xlsx_text(path)
    except Exception:
        return None
    return None


def _extract_pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = []
    for i, page in enumerate(reader.pages[:30], 1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"--- page {i} ---\n{text}")
    return "\n\n".join(pages)


def _extract_docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_xlsx_text(path: Path) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets[:10]:
        rows = []
        for row in ws.iter_rows(max_row=200, values_only=True):
            vals = ["" if value is None else str(value) for value in row]
            if any(vals):
                rows.append("\t".join(vals).rstrip())
        if rows:
            sheets.append(f"--- sheet: {ws.title} ---\n" + "\n".join(rows))
    wb.close()
    return "\n\n".join(sheets)


def _content_with_attachments(content: str, attachments: list[dict]) -> tuple[str, list[str]]:
    if not attachments:
        return content, []
    blocks = []
    image_paths = []
    for idx, a in enumerate(attachments, 1):
        name = a.get("name") or f"attachment-{idx}"
        ctype = a.get("type") or "application/octet-stream"
        if a.get("kind") == "image" or ctype.startswith("image/"):
            image_paths.append(a["path"])
            blocks.append(f"[Attachment {idx}: image file `{name}` ({ctype}, {a.get('size', 0)} bytes)]")
            continue
        text = _text_from_attachment(a)
        if text is None:
            blocks.append(
                f"[Attachment {idx}: `{name}` ({ctype}, {a.get('size', 0)} bytes). "
                "The app cannot extract this file type as text yet.]"
            )
        else:
            blocks.append(f"Attachment {idx}: `{name}` ({ctype})\n```text\n{text}\n```")
    return f"{content}\n\nAttached files:\n\n" + "\n\n".join(blocks), image_paths


@app.post("/api/chat/attachments")
async def upload_chat_attachment(file: UploadFile = File(...)) -> dict:
    data = await file.read()
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(413, "attachment too large")

    aid = uuid.uuid4().hex
    name = Path(file.filename or "attachment").name
    content_type = file.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    kind = "image" if content_type.startswith("image/") else "file"

    config.CHAT_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    path = _attachment_file_path(aid, name)
    path.write_bytes(data)
    meta = {"id": aid, "name": name, "size": len(data), "type": content_type, "kind": kind, "path": str(path)}
    _attachment_meta_path(aid).write_text(json.dumps(meta))
    return {"attachment": {k: meta[k] for k in ("id", "name", "size", "type", "kind")}}


@app.get("/api/chat/attachments/{aid}/content")
def chat_attachment_content(aid: str):
    meta = _read_attachment(aid)
    return FileResponse(
        meta["path"],
        media_type=meta.get("type") or "application/octet-stream",
        filename=meta.get("name") or "attachment",
        content_disposition_type="inline",
    )


async def _auto_title_conversation(cid: int, model_id: str, question: str,
                                   answer: str, placeholder: str) -> None:
    """Name a conversation from its first exchange (fire-and-forget).

    One short temperature-0 call on the already-warm chat model. Any failure —
    or a title changed meanwhile — quietly keeps the first-message prefix."""
    prompt = (
        "Write a title for this conversation: 3-6 plain words, in the user's "
        "language, no quotes, no trailing punctuation.\n\n"
        f"User: {question[:500]}\nAssistant: {answer[:500]}\n\nTitle:"
    )
    try:
        resp = await asyncio.wait_for(
            model_runtime.acompletion(
                model_id, messages=[{"role": "user", "content": prompt}],
                stream=False, temperature=0, max_tokens=24,
            ),
            timeout=30,
        )
        title = (resp.choices[0].message.content or "").strip().strip('"\'')
        title = title.splitlines()[0].strip().rstrip(".").strip()
        if not (0 < len(title) <= 80):
            return
        conv = db.get_conversation(cid)
        if conv and conv["title"] == placeholder:
            db.rename_conversation(cid, title)
    except Exception:
        pass


@app.post("/api/chat")
async def chat(body: ChatBody, request: Request) -> StreamingResponse:
    conv = db.get_conversation(body.conversation_id)
    if conv is None:
        raise HTTPException(404, "conversation not found")
    # An empty turn with no attachments would still be persisted and sent to
    # the model; reject it before any side effects.
    if not body.content.strip() and not body.attachments:
        raise HTTPException(400, "message is empty")
    if body.regenerate or body.edit_last:
        verb = "edit" if body.edit_last else "regenerate"
        if body.pattern_id == "group_chat":
            raise HTTPException(400, f"{verb} is not available for group chat")
        if body.edit_last and body.attachments:
            raise HTTPException(400, "edit_last does not support attachments")
        msgs = conv["messages"]
        last_user_idx = max((i for i, m in enumerate(msgs) if m["role"] == "user"), default=-1)
        if last_user_idx < 0:
            raise HTTPException(400, f"nothing to {verb} yet")
        if body.edit_last:
            # Replace the last user turn's text in place (update_message keeps
            # messages_fts in sync). v1 edits text only: attachments that were
            # on the original turn are dropped (meta cleared to "{}" — never
            # NULL-out via "null", _attachment_ids_from_meta expects a dict);
            # the orphaned files age out via the retention cleanup.
            db.update_message(msgs[last_user_idx]["id"], content=body.content, meta="{}")
        # Drop the old answer(s); the run below writes the replacement in place.
        for m in msgs[last_user_idx + 1:]:
            db.delete_message(m["id"])
        conv = db.get_conversation(body.conversation_id)

    pattern = get_pattern(body.pattern_id)
    if pattern is None:
        raise HTTPException(400, f"unknown pattern '{body.pattern_id}'")
    stream_pattern = pattern
    if body.tool_calling and body.pattern_id != "single_chat":
        raise HTTPException(400, "tool calling is only available in single chat")
    if body.tool_calling and body.tool_mode != "read_only":
        raise HTTPException(400, "unsupported chat tool mode; only read_only is available")

    attachments = [_read_attachment(aid) for aid in (body.attachments or [])]
    model_content, image_paths = _content_with_attachments(body.content, attachments)
    if body.tool_calling and image_paths:
        raise HTTPException(400, "tool calling does not support image attachments yet")

    # Persist the user's display message and remember the model on the conversation.
    user_meta = None
    if attachments:
        user_meta = json.dumps({
            "attachments": [
                {k: a[k] for k in ("id", "name", "size", "type", "kind")}
                for a in attachments
            ],
        })
    first_exchange = False
    title_placeholder = body.content[:60]
    if not (body.regenerate or body.edit_last):
        db.add_message(body.conversation_id, "user", body.content, body.model_id, meta=user_meta)
        # Placeholder title from the first user message; replaced by a model-
        # written title once the first answer lands (config.AUTO_TITLES).
        if not conv["messages"]:
            db.rename_conversation(body.conversation_id, title_placeholder)
            first_exchange = True
    db.set_conversation_model(body.conversation_id, body.model_id)

    # Grounding (single + council + group): retrieve from docs/web on the question and
    # prepend a cited context block to the MODEL's copy of the latest user turn.
    # The persisted user message stays clean; only this turn's input is augmented.
    grounded_content = model_content
    ground_sources: list[dict] = []
    grounding_error: str | None = None
    context_blocks: list[str] = []
    if (body.use_web or body.use_docs or body.fetch_urls) and body.pattern_id in GROUNDED_CHAT_PATTERNS:
        # Follow-ups ("what about the second one?") retrieve nothing verbatim;
        # rewrite them into standalone queries from the prior turns (fail-open).
        retrieval_query = body.content
        rewrite_history = conv["messages"][:-1] if (body.regenerate or body.edit_last) else conv["messages"]
        if (body.use_web or body.use_docs) and rewrite_history:
            retrieval_query = await grounding.rewrite_query(body.model_id, rewrite_history, body.content)
        block, ground_sources = await grounding.gather(
            retrieval_query, body.use_web, body.use_docs, doc_tags=body.doc_tags, fetch_urls=body.fetch_urls
        )
        if body.use_web or body.fetch_urls:
            grounding_error = grounding.web_failure_message(ground_sources)
        if block:
            context_blocks.append(block)
    if body.use_memory and body.pattern_id in GROUNDED_CHAT_PATTERNS:
        try:
            block, memory_sources = _memory_recall_for_turn(
                body.content, use_memory=body.use_memory,
                memory_scope=body.memory_scope, memory_project_path=body.memory_project_path,
                memory_tags=body.memory_tags,
            )
            if block:
                context_blocks.append(block)
            ground_sources.extend(memory_sources)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if context_blocks:
        combined_context = "\n\n".join(context_blocks)
        grounded_content = f"{combined_context}\n\n---\n\nQuestion: {model_content}"

    try:
        compact_model = prompt_budget.validate_compact_model(
            body.compact_model,
            allow_paid_compaction=body.allow_paid_compaction,
        )
    except prompt_budget.PromptBudgetError as exc:
        raise HTTPException(400, str(exc))
    budget_report: dict | None = None

    # Build the request per pattern.
    if body.pattern_id == "group_chat" and body.participants:
        # A speaker-labeled transcript (incl. the new user message) for the room.
        convo = db.get_conversation(body.conversation_id)
        transcript_rows = context.select_rows_for_memory(
            convo["messages"],
            body.memory_mode,
            body.memory_turns,
        )
        transcript = [
            {
                "speaker": "User" if m["role"] == "user"
                else (m.get("model_id") or "assistant").split("/")[-1].split(":")[0],
                "content": grounded_content if m["role"] == "user" and m["id"] == convo["messages"][-1]["id"] else m["content"],
            }
            for m in transcript_rows
        ]
        req = ChatRequest(
            messages=[],
            model_id=body.model_id,
            options={"participants": body.participants, "transcript": transcript},
        )
        rough_messages = [{"role": "user", "content": "\n".join(f"{t['speaker']}: {t['content']}" for t in transcript)}]
        try:
            budget_report = prompt_budget.fit_messages(body.model_id, rough_messages).report
        except prompt_budget.PromptBudgetError as exc:
            raise HTTPException(400, str(exc))
    elif body.pattern_id in MEMBER_JUDGE_PATTERNS and body.members:
        # Council/debate budget to the most-constrained participant so it fits every model.
        win = min(context.context_window(m) for m in body.members + [body.judge or body.model_id])
        history = await context.build(
            body.conversation_id,
            body.judge or body.model_id,
            window=win,
            memory_mode=body.memory_mode,
            memory_turns=body.memory_turns,
            compact_now=body.compact_now,
            compact_model=compact_model,
        )
        if history and history[-1]["role"] == "user":
            history[-1] = {**history[-1], "content": structured.user_content(grounded_content, image_paths)}
        history = _apply_system_prompts(history, conv)
        try:
            budgeted = prompt_budget.fit_messages(body.judge or body.model_id, history, window=win)
        except prompt_budget.PromptBudgetError as exc:
            raise HTTPException(400, str(exc))
        history = budgeted.messages
        budget_report = budgeted.report
        req = ChatRequest(messages=history, model_id=body.model_id,
                          options={"members": body.members, "judge": body.judge,
                                   "member_systems": _member_role_systems(body.member_roles, len(body.members))})
    else:
        history = await context.build(
            body.conversation_id,
            body.model_id,
            memory_mode=body.memory_mode,
            memory_turns=body.memory_turns,
            compact_now=body.compact_now,
            compact_model=compact_model,
        )
        if history and history[-1]["role"] == "user":
            history[-1] = {**history[-1], "content": structured.user_content(grounded_content, image_paths)}
        history = _apply_system_prompts(history, conv)
        try:
            budgeted = prompt_budget.fit_messages(body.model_id, history)
        except prompt_budget.PromptBudgetError as exc:
            raise HTTPException(400, str(exc))
        history = budgeted.messages
        budget_report = budgeted.report
        if body.tool_calling:
            allowed_tools = _agentic_chat_tools(body)
            if not allowed_tools:
                raise HTTPException(
                    400,
                    "tool calling needs at least one enabled read-only tool: turn on Web search, Documents, Second Mind, or an MCP server",
                )
            agent_pattern = get_pattern("agent")
            if agent_pattern is None:
                raise HTTPException(500, "agent pattern is not registered")
            stream_pattern = agent_pattern
            max_steps = max(1, min(int(body.tool_calling_max_steps or 4), AGENTIC_CHAT_MAX_STEPS))
            req = ChatRequest(
                messages=[{"role": "user", "content": _agentic_goal_from_history(history)}],
                model_id=body.model_id,
                options={
                    "goal": _agentic_goal_from_history(history),
                    "tools": allowed_tools,
                    "mode": "auto",
                    "tool_policy": "optional",
                    "max_steps": max_steps,
                    "max_seconds": 180,
                    "sensitive_tool_allowlist": allowed_tools,
                },
            )
        else:
            options: dict = {}
            if conv.get("temperature") is not None:
                options["temperature"] = conv["temperature"]
            req = ChatRequest(messages=history, model_id=body.model_id, options=options)

    pending_message: dict | None = None
    if body.pattern_id != "group_chat":
        pending_model = body.model_id if body.tool_calling else (body.judge or body.model_id)
        pending_message = db.add_message(
            body.conversation_id,
            "assistant",
            "",
            pending_model,
            meta=json.dumps({"status": "running"}),
        )

    async def run_chat_to_queue(queue: asyncio.Queue) -> None:
        started_at = time.perf_counter()
        by_source: dict[str, str] = {}
        provider_by_source: dict[str, dict] = {}
        tool_calls: list[dict] = []
        tool_by_step: dict[int, dict] = {}
        error_texts: list[str] = []

        async def publish(event: dict) -> None:
            await queue.put(event)

        def persist_pending_error(message: str) -> None:
            if not pending_message:
                return
            meta_obj: dict = {"status": "error"}
            if ground_sources:
                meta_obj["sources"] = ground_sources
            if tool_calls:
                meta_obj["tool_calls"] = tool_calls
            db.update_message(
                pending_message["id"],
                content=f"⚠ {message}",
                model_id="__error__",
                meta=json.dumps(meta_obj),
            )

        try:
            # Tell the UI what we retrieved (so it can show the sources) before tokens.
            if ground_sources:
                await publish({"type": "status", "source": "grounding", "text": "",
                               "data": {"phase": "sources", "sources": ground_sources}})
            if budget_report:
                report = budget_report
                if body.compact_now:
                    report = {**budget_report, "manual_compaction": {"requested": True}, "compacted": True}
                await publish({"type": "status", "source": "context", "text": "",
                               "data": report})
            if grounding_error:
                await publish({"type": "error", "source": "grounding", "text": grounding_error, "data": {}})
                persist_pending_error(grounding_error)
                return

            async for ev in stream_pattern.stream(req):
                if _consume_provider_usage(ev, provider_by_source):
                    continue
                if body.tool_calling and ev.type == "status":
                    phase = (ev.data or {}).get("phase")
                    if phase == "action":
                        action = str((ev.data or {}).get("action") or "")
                        if action != "finish":
                            step = int((ev.data or {}).get("step") or len(tool_calls))
                            trace = {
                                "id": f"step-{step}",
                                "step": step,
                                "tool": action,
                                "status": "running",
                                "input": _compact_jsonish((ev.data or {}).get("action_input"), 500),
                            }
                            tool_by_step[step] = trace
                            tool_calls.append(trace)
                            await publish({"type": "status", "source": "tools", "text": "",
                                           "data": {"phase": "tool_calls", "tool_calls": tool_calls}})
                        continue
                    if phase == "observation":
                        step = int((ev.data or {}).get("step") or 0)
                        result = (ev.data or {}).get("result")
                        trace = tool_by_step.get(step)
                        if trace is None:
                            trace = {
                                "id": f"step-{step}",
                                "step": step,
                                "tool": str((ev.data or {}).get("tool") or "tool"),
                                "status": "running",
                                "input": "",
                            }
                            tool_by_step[step] = trace
                            tool_calls.append(trace)
                        is_error = isinstance(result, dict) and bool(result.get("error"))
                        trace["status"] = "error" if is_error else "done"
                        trace["output"] = _compact_jsonish(result, 700)
                        if is_error:
                            trace["error"] = str(result.get("error"))
                        await publish({"type": "status", "source": "tools", "text": "",
                                       "data": {"phase": "tool_calls", "tool_calls": tool_calls}})
                        continue
                if ev.type == "token":
                    by_source[ev.source] = by_source.get(ev.source, "") + ev.text
                elif ev.type == "error":
                    error_texts.append(ev.text or "model returned an error")
                await publish({"type": ev.type, "source": ev.source, "text": ev.text, "data": ev.data})

            usage = _usage_snapshot(req=req, output_by_source=by_source, started_at=started_at, provider_by_source=provider_by_source)
            await publish({"type": "status", "source": "usage", "text": "", "data": {"phase": "usage", "usage": usage}})

            # Group chat: persist each AI's turn as its own message, in order.
            if body.pattern_id == "group_chat" and body.participants:
                for pid in body.participants:
                    text = by_source.get(pid, "")
                    if text:
                        source_usage = usage["sources"].get(pid, {})
                        per_source_usage = {
                            **usage,
                            "output_tokens_est": source_usage.get("output_tokens_est", usage["output_tokens_est"]),
                            "total_tokens_est": usage["input_tokens_est"] + source_usage.get("output_tokens_est", 0),
                            "sources": {pid: source_usage},
                            "estimated": source_usage.get("estimated", True),
                            "usage_source": "estimate" if source_usage.get("estimated", True) else "provider",
                        }
                        for key in ("input_tokens", "output_tokens", "total_tokens"):
                            if key in source_usage:
                                per_source_usage[key] = source_usage[key]
                        meta_obj = {"usage": per_source_usage}
                        if ground_sources:
                            meta_obj["sources"] = ground_sources
                        db.add_message(body.conversation_id, "assistant", text, pid, meta=json.dumps(meta_obj))
                return

            # Persist the canonical answer: the judge's for council/debate, else the lone source.
            final = by_source.get("judge")
            final_model = body.judge or body.model_id
            if final is None and len(by_source) == 1:
                (only_source, final), = by_source.items()
                final_model = only_source
            if body.tool_calling:
                final_model = body.model_id

            # For council/debate, also store the panel so the turn can be re-expanded later;
            # for any grounded turn, store the sources so they reload with the message.
            meta_obj: dict = {"status": "done"}
            if body.pattern_id in MEMBER_JUDGE_PATTERNS and body.members:
                # Panels stream/persist per SEAT (duplicate member ids get
                # ' #2', ' #3' seats), so key the stored panel by seat too —
                # keying by raw id silently dropped duplicate seats' answers.
                member_seats = seat_labels(body.members)
                meta_obj = {
                    **meta_obj,
                    "pattern": body.pattern_id,
                    "memberOrder": member_seats,
                    "judgeId": body.judge,
                    "members": {seat: by_source.get(seat, "") for seat in member_seats},
                    **({"memberRoles": body.member_roles} if body.member_roles else {}),
                }
            if ground_sources:
                meta_obj["sources"] = ground_sources
            if tool_calls:
                meta_obj["tool_calls"] = tool_calls
            meta_obj["usage"] = usage
            meta = json.dumps(meta_obj)
            if final and pending_message:
                db.update_message(pending_message["id"], content=final, model_id=final_model, meta=meta)
            elif final:
                db.add_message(body.conversation_id, "assistant", final, final_model, meta=meta)
            elif error_texts:
                persist_pending_error("\n".join(error_texts))
            elif pending_message:
                persist_pending_error("No response was produced.")
            if final and first_exchange and config.AUTO_TITLES:
                title_task = asyncio.create_task(_auto_title_conversation(
                    body.conversation_id, body.model_id, body.content, final, title_placeholder))
                CHAT_RUN_TASKS.add(title_task)
                title_task.add_done_callback(CHAT_RUN_TASKS.discard)
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            await publish({"type": "error", "source": "chat", "text": message, "data": {}})
            persist_pending_error(message)
        finally:
            await queue.put(CHAT_STREAM_DONE)

    queue: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(run_chat_to_queue(queue))
    CHAT_RUN_TASKS.add(task)
    task.add_done_callback(CHAT_RUN_TASKS.discard)

    async def event_stream() -> AsyncIterator[str]:
        while True:
            event = await queue.get()
            if event is CHAT_STREAM_DONE:
                break
            yield _sse(event)
            if await request.is_disconnected():
                break

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- serve the built frontend (Docker/prod) ---------------------------------
# In local dev the Vite server handles the UI and this dir doesn't exist, so
# nothing changes. In the Docker image we copy the built frontend here and
# FastAPI serves it on the same origin (no separate frontend service needed).
# Mounted last so it only catches paths the API routes above didn't.
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
if _STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_STATIC_DIR), html=True), name="frontend")
