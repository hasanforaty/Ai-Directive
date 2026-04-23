"""OpenRouter provider integration.

OpenRouter exposes a very large OpenAI-compatible model catalog. We normalize it
into the same cloud-model row shape as the rest of the app, with enough metadata
for the UI to keep free/paid and text/vision/tool-capable models understandable.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from .. import config

_CACHE_TTL_SECONDS = 300
_cached_at = 0.0
_cached_rows: list[dict] | None = None


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def is_free_model(raw: dict) -> bool:
    pricing = raw.get("pricing") or {}
    prompt = _float(pricing.get("prompt"))
    completion = _float(pricing.get("completion"))
    return prompt == 0 and completion == 0


def _is_high_context(raw: dict) -> bool:
    try:
        return int(raw.get("context_length") or 0) >= 100_000
    except (TypeError, ValueError):
        return False


def normalize_model(raw: dict) -> dict | None:
    model_id = raw.get("id")
    if not isinstance(model_id, str) or not model_id.strip():
        return None
    architecture = raw.get("architecture") or {}
    input_modalities = architecture.get("input_modalities") or []
    output_modalities = architecture.get("output_modalities") or []
    supported = raw.get("supported_parameters") or []
    if "text" not in input_modalities or "text" not in output_modalities:
        return None

    free = is_free_model(raw)
    vision = "image" in input_modalities
    tools = "tools" in supported or "tool_choice" in supported
    name = raw.get("name") if isinstance(raw.get("name"), str) else model_id
    upstream_provider = model_id.split("/", 1)[0] if "/" in model_id else None
    return {
        "id": f"openrouter/{model_id}",
        "label": name,
        "provider": "openrouter",
        "type": "cloud",
        "available": True,
        "chat": True,
        "free": free,
        "paid": not free,
        "vision": vision,
        "tools": tools,
        "context_length": raw.get("context_length"),
        "input_modalities": input_modalities,
        "output_modalities": output_modalities,
        "pricing": raw.get("pricing") or {},
        "upstream_provider": upstream_provider,
        "route_tags": [
            "cloud",
            "gateway",
            "free" if free else "paid",
            *(["tools"] if tools else []),
            *(["vision"] if vision else []),
            *(["high-context"] if _is_high_context(raw) else []),
        ],
        # Free text models are a good default. Paid and non-text-first models must
        # be activated explicitly from the Cloud tab.
        "default_enabled": free and not vision,
    }


async def list_models(api_key: str | None, *, force: bool = False) -> list[dict]:
    """Return normalized OpenRouter chat models.

    The public model catalog is readable without a key, but the app only surfaces
    OpenRouter when a key is configured because generation requires one.
    """
    global _cached_at, _cached_rows
    if not api_key:
        return []
    now = time.monotonic()
    if not force and _cached_rows is not None and now - _cached_at < _CACHE_TTL_SECONDS:
        return _cached_rows

    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.get(f"{config.OPENROUTER_BASE.rstrip('/')}/models", headers=headers)
        res.raise_for_status()
        payload = res.json()
    rows = [row for item in payload.get("data", []) if (row := normalize_model(item))]
    rows.sort(key=lambda m: (m["paid"], not m["default_enabled"], m["label"].lower()))
    _cached_rows = rows
    _cached_at = now
    return rows
