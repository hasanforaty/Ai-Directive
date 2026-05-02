"""Opt-in live provider smoke checks.

These checks intentionally run only when called by the user/API. They may hit a
real provider route, so callers must choose the model and explicitly allow paid
models before invoking them.
"""

from __future__ import annotations

import asyncio
import time

from . import model_runtime

RECENT_RESULTS: list[dict] = []
MAX_RECENT_RESULTS = 20


def provider_for_model_id(model_id: str) -> str:
    if model_id.startswith("ollama/"):
        return "ollama"
    if model_id.startswith("ollamacloud/"):
        return "ollama"
    if model_id.startswith("openrouter/"):
        return "openrouter"
    if model_id.startswith("custom/"):
        parts = model_id.split("/", 2)
        return parts[1] if len(parts) >= 2 else "custom"
    if model_id.startswith("remote/"):
        return "remote"
    if model_id.startswith("anthropic/"):
        return "anthropic"
    if model_id.startswith("gemini/"):
        return "gemini"
    if model_id.startswith("gpt-") or model_id.startswith("openai/"):
        return "openai"
    return model_id.split("/", 1)[0] if "/" in model_id else "unknown"


def classify_error(exc: Exception) -> dict:
    raw = str(exc)
    lowered = raw.lower()
    category = "unknown"
    if "unauthorized_client" in lowered:
        category = "client_rejected"
    elif "rate limit" in lowered or "ratelimit" in lowered or "429" in lowered:
        category = "rate_limit"
    elif any(token in lowered for token in ("insufficient_quota", "quota", "credit", "billing")):
        category = "quota"
    elif any(token in lowered for token in ("authentication", "unauthorized", "invalid api key", "401", "403")):
        category = "auth"
    elif "not found" in lowered or "404" in lowered or "unsupported" in lowered:
        category = "unsupported_model"
    elif any(token in lowered for token in ("timeout", "connection", "network", "connect")):
        category = "network"
    elif "provider returned error" in lowered or "upstream" in lowered or "5xx" in lowered:
        category = "upstream"
    return {"category": category, "message": raw[:1000]}


def _record(result: dict) -> dict:
    RECENT_RESULTS.insert(0, result)
    del RECENT_RESULTS[MAX_RECENT_RESULTS:]
    return result


def recent_results() -> list[dict]:
    return list(RECENT_RESULTS)


async def smoke_model(model_id: str, *, timeout_seconds: float = 20) -> dict:
    started = time.time()
    base = {
        "model_id": model_id,
        "provider": provider_for_model_id(model_id),
        "checked_at": started,
    }
    messages = [{"role": "user", "content": "Reply with exactly: OK"}]
    try:
        response = await asyncio.wait_for(
            model_runtime.acompletion(
                model_id,
                messages=messages,
                stream=False,
                max_tokens=4,
                temperature=0,
            ),
            timeout=timeout_seconds,
        )
        text = response.choices[0].message.content if response.choices else ""
        return _record({
            **base,
            "ok": True,
            "category": "ok",
            "message": (text or "completed").strip()[:1000],
            "duration_ms": int((time.time() - started) * 1000),
        })
    except Exception as exc:
        classified = classify_error(exc)
        return _record({
            **base,
            "ok": False,
            **classified,
            "duration_ms": int((time.time() - started) * 1000),
        })
