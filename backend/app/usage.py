"""Small token-usage helpers shared by chat, agent, and workflow surfaces."""

from __future__ import annotations

import json
import time
from typing import Any


def text_len(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(text_len(item.get("text") or item.get("content") or "") for item in value if isinstance(item, dict))
    if isinstance(value, dict):
        return len(json.dumps(value, default=str, sort_keys=True))
    return len(str(value or ""))


def estimate_tokens_from_chars(chars: int) -> int:
    return max(1, chars // 4 + (1 if chars % 4 else 0))


def estimate_payload_tokens(value: Any) -> int:
    return estimate_tokens_from_chars(text_len(value))


def estimated_usage(input_payload: Any, output_payload: Any, *, started_at: float | None = None,
                    duration_ms: int | None = None) -> dict:
    input_tokens = estimate_payload_tokens(input_payload)
    output_tokens = estimate_payload_tokens(output_payload)
    if duration_ms is None:
        duration_ms = max(0, round((time.perf_counter() - started_at) * 1000)) if started_at is not None else 0
    return {
        "input_tokens_est": input_tokens,
        "output_tokens_est": output_tokens,
        "total_tokens_est": input_tokens + output_tokens,
        "duration_ms": duration_ms,
        "estimated": True,
        "usage_source": "estimate",
    }


def rollup(usages: list[dict]) -> dict | None:
    clean = [u for u in usages if isinstance(u, dict)]
    if not clean:
        return None
    exact = [u for u in clean if u.get("estimated") is False and isinstance(u.get("total_tokens"), int)]
    provider = {
        "input_tokens": sum(int(u.get("input_tokens") or 0) for u in clean if isinstance(u.get("input_tokens"), int)),
        "output_tokens": sum(int(u.get("output_tokens") or 0) for u in clean if isinstance(u.get("output_tokens"), int)),
        "total_tokens": sum(int(u.get("total_tokens") or 0) for u in clean if isinstance(u.get("total_tokens"), int)),
    }
    out = {
        "input_tokens_est": sum(int(u.get("input_tokens_est") or 0) for u in clean),
        "output_tokens_est": sum(int(u.get("output_tokens_est") or 0) for u in clean),
        "total_tokens_est": sum(int(u.get("total_tokens_est") or 0) for u in clean),
        "duration_ms": sum(int(u.get("duration_ms") or 0) for u in clean),
        "estimated": len(exact) != len(clean),
        "usage_source": "provider" if len(exact) == len(clean) else "mixed" if exact else "estimate",
    }
    if provider["total_tokens"]:
        out.update({k: v for k, v in provider.items() if v})
    return out

