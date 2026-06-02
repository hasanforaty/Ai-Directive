"""Per-model context builder.

Give each model the right amount of history for ITS window, and never let a
local model silently drop old turns:

- Ollama (local): small windows; we set num_ctx (registry.resolve) and budget to it.
- Cloud (paid): large windows, but you pay per token; budget to the model's window.

On overflow we keep recent turns verbatim and fold older turns into a rolling
summary, updated incrementally — we only summarize turns that *newly* rolled out
of the window, so it stays cheap.
"""

import litellm

from . import config, db, model_runtime, registry, remote_nodes

SUMMARY_SYSTEM = (
    "You compress conversation history. Given an existing running summary and new "
    "older messages, produce an updated, concise summary that preserves facts, "
    "decisions, names, code identifiers, and anything needed to keep the "
    "conversation coherent. Be terse, omit pleasantries, output only the summary."
)
SUMMARY_RESERVE = 400  # tokens kept for the summary block when trimming
MEMORY_MODES = {"auto", "last_n", "off"}
DEFAULT_MEMORY_TURNS = 24
MIN_MEMORY_TURNS = 1
MAX_MEMORY_TURNS = 200


def normalize_memory_mode(mode: str | None) -> str:
    mode = (mode or "auto").strip().lower()
    return mode if mode in MEMORY_MODES else "auto"


def clamp_memory_turns(turns: int | None) -> int:
    try:
        value = int(turns if turns is not None else DEFAULT_MEMORY_TURNS)
    except Exception:
        value = DEFAULT_MEMORY_TURNS
    return min(MAX_MEMORY_TURNS, max(MIN_MEMORY_TURNS, value))


def select_rows_for_memory(rows: list[dict], memory_mode: str | None, memory_turns: int | None) -> list[dict]:
    """Apply user-facing memory controls to raw stored message rows."""
    mode = normalize_memory_mode(memory_mode)
    if mode == "off":
        return rows[-1:] if rows else []
    if mode == "last_n":
        return rows[-clamp_memory_turns(memory_turns):]
    return rows


def _lite_model(model_id: str) -> str:
    if remote_nodes.is_remote_model_id(model_id):
        model_id = remote_nodes.split_remote_model_id(model_id).model_id
    return registry.resolve(model_id).get("model", model_id)


def _count(model_id: str, messages: list[dict]) -> int:
    try:
        return litellm.token_counter(model=_lite_model(model_id), messages=messages)
    except Exception:
        return sum(_content_len(m.get("content")) for m in messages) // 4 + 1


def _content_len(content) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        total = 0
        for item in content:
            if isinstance(item, dict):
                total += len(str(item.get("text") or item.get("content") or ""))
        return total
    return len(str(content or ""))


def count_messages(model_id: str, messages: list[dict]) -> int:
    """Best-effort token count for a model/message payload."""
    return _count(model_id, messages)


def context_window(model_id: str) -> int:
    """Effective input-token window for a model id."""
    if remote_nodes.is_remote_model_id(model_id):
        model_id = remote_nodes.split_remote_model_id(model_id).model_id
    if model_id.startswith("ollama/"):
        return config.OLLAMA_NUM_CTX
    try:
        info = litellm.get_model_info(_lite_model(model_id))
        return int(info.get("max_input_tokens") or info.get("max_tokens") or 8192)
    except Exception:
        return 128_000  # modern cloud models are large; safe default


async def _summarize(model_id: str, prev_summary: str | None, new_msgs: list[dict]) -> str:
    convo = "\n".join(f"{m['role']}: {m['content']}" for m in new_msgs)
    user = (
        f"Existing summary:\n{prev_summary or '(none)'}\n\n"
        f"New older messages to fold in:\n{convo}\n\nUpdated summary:"
    )
    try:
        resp = await model_runtime.acompletion(
            model_id,
            messages=[
                {"role": "system", "content": SUMMARY_SYSTEM},
                {"role": "user", "content": user},
            ],
            stream=False,
        )
        return (resp.choices[0].message.content or "").strip() or (prev_summary or "")
    except Exception:
        return prev_summary or ""  # keep the old summary rather than lose context


async def compact_message_list(
    messages: list[dict],
    model_id: str,
    *,
    compact_model: str | None = None,
    keep_last: int = DEFAULT_MEMORY_TURNS,
) -> tuple[list[dict], dict]:
    """Manual stateless compaction for CLI/complete-style sessions.

    It summarizes older turns into a system message and keeps the newest turns
    verbatim. This does not mutate DB summaries; persisted chat history uses
    `build(..., compact_now=True)` instead.
    """
    keep_last = clamp_memory_turns(keep_last)
    if len(messages) <= keep_last:
        return messages, {
            "phase": "context_budget",
            "compacted": False,
            "compact_model": compact_model or model_id,
            "summarized_messages": 0,
            "kept_messages": len(messages),
        }
    older = messages[:-keep_last]
    keep = messages[-keep_last:]
    summary = await _summarize(compact_model or model_id, None, older)
    compacted = ([{"role": "system", "content": f"Summary of earlier conversation:\n{summary}"}]
                 if summary else []) + keep
    return compacted, {
        "phase": "context_budget",
        "compacted": True,
        "compact_model": compact_model or model_id,
        "summarized_messages": len(older),
        "kept_messages": len(keep),
    }


async def build(
    cid: int,
    model_id: str,
    window: int | None = None,
    memory_mode: str | None = "auto",
    memory_turns: int | None = DEFAULT_MEMORY_TURNS,
    compact_now: bool = False,
    compact_model: str | None = None,
) -> list[dict]:
    """The message list to send for this conversation, fit to the model's window.

    `model_id` drives token counting + summarization; pass `window` to override
    (e.g. council budgets to its most-constrained member).
    """
    rows = db.get_messages_with_ids(cid)
    mode = normalize_memory_mode(memory_mode)
    if mode != "auto":
        rows = select_rows_for_memory(rows, mode, memory_turns)
    plain = [{"role": r["role"], "content": r["content"]} for r in rows]
    if not plain:
        return plain
    compacted_plain = False

    if compact_now and mode == "auto":
        keep_n = clamp_memory_turns(memory_turns)
        if len(rows) > keep_n:
            older_rows = rows[:-keep_n]
            keep_rows = rows[-keep_n:]
            summary, through = db.get_summary(cid)
            newly = [r for r in older_rows if r["id"] > through]
            if newly:
                summary = await _summarize(
                    compact_model or model_id,
                    summary,
                    [{"role": r["role"], "content": r["content"]} for r in newly],
                )
                db.set_summary(cid, summary, newly[-1]["id"])
            out: list[dict] = []
            if summary:
                out.append({"role": "system", "content": f"Summary of earlier conversation:\n{summary}"})
            out.extend({"role": r["role"], "content": r["content"]} for r in keep_rows)
            plain = out
            compacted_plain = True

    win = window if window is not None else context_window(model_id)
    budget = max(512, win - config.RESPONSE_RESERVE_TOKENS)

    if _count(model_id, plain) <= budget:
        return plain  # whole history fits

    if compacted_plain:
        keep: list[dict] = []
        used = 0
        for msg in reversed(plain):
            t = _count(model_id, [msg])
            if keep and used + t > budget:
                break
            keep.insert(0, msg)
            used += t
        return keep

    if mode != "auto":
        keep: list[dict] = []
        used = 0
        for msg in reversed(plain):
            t = _count(model_id, [msg])
            if keep and used + t > budget:
                break
            keep.insert(0, msg)
            used += t
        return keep

    # Keep the newest messages that fit (leaving room for a summary block).
    keep: list[dict] = []
    used = 0
    recent_start = len(rows)
    for i in range(len(rows) - 1, -1, -1):
        t = _count(model_id, [plain[i]])
        if keep and used + t > budget - SUMMARY_RESERVE:
            break
        keep.insert(0, plain[i])
        used += t
        recent_start = i

    # Fold any older-than-window messages not yet summarized into the summary.
    summary, through = db.get_summary(cid)
    newly = [rows[i] for i in range(recent_start) if rows[i]["id"] > through]
    if newly:
        summary = await _summarize(
            model_id, summary,
            [{"role": r["role"], "content": r["content"]} for r in newly],
        )
        db.set_summary(cid, summary, newly[-1]["id"])

    out: list[dict] = []
    if summary:
        out.append({"role": "system", "content": f"Summary of earlier conversation:\n{summary}"})
    out.extend(keep)
    return out
