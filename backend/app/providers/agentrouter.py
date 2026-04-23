"""AgentRouter provider integration.

AgentRouter is an OpenAI-compatible gateway for several hosted models. Their
public docs do not currently expose an unauthenticated catalog, so we maintain a
small reviewed catalog and route it through the normal cloud-model activation UI.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from .. import config


CURATED_MODELS = [
    {
        "id": "gpt-5",
        "label": "GPT-5",
        "upstream_provider": "openai",
        "tools": True,
    },
    {
        "id": "claude-sonnet-4-5-20250929",
        "label": "Claude Sonnet 4.5",
        "upstream_provider": "anthropic",
        "tools": True,
    },
    {
        "id": "claude-haiku-4-5-20251001",
        "label": "Claude Haiku 4.5",
        "upstream_provider": "anthropic",
        "tools": True,
    },
    {
        "id": "claude-3-5-haiku-20241022",
        "label": "Claude 3.5 Haiku",
        "upstream_provider": "anthropic",
        "tools": True,
    },
]


@dataclass(frozen=True)
class AuthCheck:
    ok: bool
    status_code: int | None
    error_type: str | None = None
    message: str | None = None


async def list_models(api_key: str | None) -> list[dict]:
    if not api_key:
        return []
    return [
        {
            "id": f"agentrouter/{m['id']}",
            "label": f"{m['label']} (AgentRouter)",
            "provider": "agentrouter",
            "type": "cloud",
            "available": True,
            "chat": True,
            "free": False,
            "paid": True,
            "vision": False,
            "tools": bool(m.get("tools")),
            "upstream_provider": m["upstream_provider"],
            "source": "curated",
            "route_tags": ["cloud", "gateway", "paid", *(["tools"] if m.get("tools") else [])],
            # Promotional credits are still a paid gateway policy; keep these out
            # of pickers until the user explicitly activates the route.
            "default_enabled": False,
        }
        for m in CURATED_MODELS
    ]


async def check_auth(api_key: str | None) -> AuthCheck:
    """No-cost AgentRouter preflight.

    AgentRouter can reject a token before any model call with
    `unauthorized_client_error`. Checking `/models` lets diagnostics distinguish
    "key saved but provider rejected this client/token" from a LiteLLM runtime
    problem.
    """
    if not api_key:
        return AuthCheck(ok=False, status_code=None, error_type="missing_key", message="No AgentRouter token is configured.")

    url = f"{config.AGENTROUTER_BASE.rstrip('/')}/models"
    headers = {
        "Authorization": f"Bearer {api_key}",
        # Transparent app identity; do not masquerade as another supported client.
        "HTTP-Referer": "http://localhost:5173",
        "X-Title": "AI Directive",
        "User-Agent": "AI-Directive/0.1",
    }
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            res = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return AuthCheck(ok=False, status_code=None, error_type="network_error", message=str(exc))

    if 200 <= res.status_code < 300:
        return AuthCheck(ok=True, status_code=res.status_code)

    error_type: str | None = None
    message = res.text[:500]
    try:
        body = res.json()
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            error_type = str(error.get("type") or body.get("type") or "")
            message = str(error.get("message") or body.get("message") or message)
        elif isinstance(body, dict):
            error_type = str(body.get("type") or "")
            message = str(body.get("message") or message)
    except ValueError:
        pass

    return AuthCheck(ok=False, status_code=res.status_code, error_type=error_type or None, message=message)
