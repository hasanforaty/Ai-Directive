"""AgentRouter provider integration.

AgentRouter is an OpenAI-compatible gateway for several hosted models. Their
public docs do not currently expose an unauthenticated catalog, so we maintain a
small reviewed catalog and route it through the normal cloud-model activation UI.
"""

from __future__ import annotations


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
            # Promotional credits are still a paid gateway policy; keep these out
            # of pickers until the user explicitly activates the route.
            "default_enabled": False,
        }
        for m in CURATED_MODELS
    ]
