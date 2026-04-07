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


def _lite_model(model_id: str) -> str:
    if remote_nodes.is_remote_model_id(model_id):
        model_id = remote_nodes.split_remote_model_id(model_id).model_id
    return registry.resolve(model_id).get("model", model_id)


def _count(model_id: str, messages: list[dict]) -> int:
    try:
        return litellm.token_counter(model=_lite_model(model_id), messages=messages)
    except Exception:
        return sum(len(m.get("content") or "") for m in messages) // 4 + 1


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


async def build(cid: int, model_id: str, window: int | None = None) -> list[dict]:
    """The message list to send for this conversation, fit to the model's window.

    `model_id` drives token counting + summarization; pass `window` to override
    (e.g. council budgets to its most-constrained member).
    """
    rows = db.get_messages_with_ids(cid)
    plain = [{"role": r["role"], "content": r["content"]} for r in rows]
    if not plain:
        return plain

    win = window if window is not None else context_window(model_id)
    budget = max(512, win - config.RESPONSE_RESERVE_TOKENS)

    if _count(model_id, plain) <= budget:
        return plain  # whole history fits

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
