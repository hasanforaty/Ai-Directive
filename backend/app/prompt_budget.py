"""Final prompt budgeting across history, grounding, memory, and CLI context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import config, context, registry, usage


class PromptBudgetError(ValueError):
    """Raised when a prompt cannot be made to fit without dropping the task."""


@dataclass
class BudgetResult:
    messages: list[dict]
    report: dict[str, Any]


def _message_text_len(message: dict) -> int:
    return usage.text_len(message.get("content"))


def _is_paid_route(model_id: str) -> bool:
    if model_id.startswith("ollama/"):
        return False
    try:
        resolved = registry.resolve(model_id)
    except Exception:
        return not model_id.startswith("ollama/")
    # Direct/custom/cloud routes have API keys or non-Ollama backends. Treat them
    # as paid-risk unless callers explicitly allow paid compaction.
    return bool(resolved.get("api_key") or not str(resolved.get("model", "")).startswith("ollama"))


def validate_compact_model(compact_model: str | None, *, allow_paid_compaction: bool) -> str | None:
    compact_model = (compact_model or "").strip()
    if not compact_model or compact_model == "auto":
        return None
    if _is_paid_route(compact_model) and not allow_paid_compaction:
        raise PromptBudgetError("paid compacting model requires allow_paid_compaction=true")
    return compact_model


def _trim_grounded_content(content: str, target_chars: int) -> tuple[str, int]:
    marker = "\n\n---\n\nQuestion:"
    if marker not in content:
        raise PromptBudgetError("current user turn exceeds the model context window")
    context_block, question = content.split(marker, 1)
    min_context_chars = 100
    if target_chars <= len(marker) + len(question) + min_context_chars:
        raise PromptBudgetError("current question plus required context exceeds the model context window")
    keep_context = max(min_context_chars, target_chars - len(marker) - len(question))
    if len(context_block) <= keep_context:
        return content, 0
    trimmed = context_block[:keep_context].rstrip()
    trimmed += "\n\n[context trimmed to fit the selected model window]"
    return trimmed + marker + question, len(context_block) - keep_context


def _replace_last_user(messages: list[dict], content: Any) -> list[dict]:
    out = [dict(m) for m in messages]
    for idx in range(len(out) - 1, -1, -1):
        if out[idx].get("role") == "user":
            out[idx] = {**out[idx], "content": content}
            return out
    raise PromptBudgetError("prompt has no user message to budget")


def fit_messages(
    model_id: str,
    messages: list[dict],
    *,
    window: int | None = None,
    response_reserve: int | None = None,
) -> BudgetResult:
    """Fit messages to a model window and return a visible budget report."""
    win = window if window is not None else context.context_window(model_id)
    reserve = response_reserve if response_reserve is not None else config.RESPONSE_RESERVE_TOKENS
    budget = max(512, win - reserve)
    before = context.count_messages(model_id, messages)
    report: dict[str, Any] = {
        "phase": "context_budget",
        "model_id": model_id,
        "window_tokens": win,
        "response_reserve_tokens": reserve,
        "budget_tokens": budget,
        "input_tokens_before": before,
        "input_tokens_after": before,
        "compacted": False,
        "trimmed_messages": 0,
        "trimmed_context_chars": 0,
        "warnings": [],
    }
    if before <= budget:
        return BudgetResult(messages, report)

    fitted = [dict(m) for m in messages]
    system = [m for m in fitted if m.get("role") == "system"]
    non_system = [m for m in fitted if m.get("role") != "system"]
    if not non_system:
        raise PromptBudgetError("system prompt exceeds the model context window")

    last = non_system[-1]
    middle = non_system[:-1]
    while middle and context.count_messages(model_id, system + middle + [last]) > budget:
        dropped = middle.pop(0)
        report["trimmed_messages"] += 1
        report["warnings"].append(f"trimmed older {dropped.get('role', 'message')} message")
    fitted = system + middle + [last]
    after = context.count_messages(model_id, fitted)
    if after > budget:
        content = last.get("content")
        if isinstance(content, str):
            # Character targets are approximate across tokenizers; shrink until
            # the selected model's counter agrees the prompt fits.
            available_chars = max(1000, (budget - context.count_messages(model_id, system + middle)) * 4)
            source_content = content
            total_trimmed = 0
            for _ in range(6):
                new_content, trimmed_chars = _trim_grounded_content(source_content, available_chars)
                fitted = _replace_last_user(system + middle + [last], new_content)
                after = context.count_messages(model_id, fitted)
                total_trimmed = max(total_trimmed, trimmed_chars)
                if after <= budget:
                    break
                available_chars = max(200, int(available_chars * 0.55))
            report["trimmed_context_chars"] += total_trimmed
            report["warnings"].append("trimmed retrieved context inside latest user turn")
    if after > budget:
        raise PromptBudgetError("prompt exceeds the selected model context window after compaction")
    report["input_tokens_after"] = after
    report["compacted"] = bool(report["trimmed_messages"] or report["trimmed_context_chars"])
    return BudgetResult(fitted, report)


def paid_preflight_report(model_id: str, messages: list[dict], *, threshold_tokens: int) -> dict[str, Any]:
    tokens = context.count_messages(model_id, messages)
    paid = _is_paid_route(model_id)
    return {
        "phase": "context_budget",
        "model_id": model_id,
        "paid_route": paid,
        "input_tokens_est": tokens,
        "paid_threshold_tokens": threshold_tokens,
        "requires_confirmation": bool(paid and tokens >= threshold_tokens),
    }
