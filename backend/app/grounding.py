"""Grounded chat — retrieve context (your docs and/or the web) before answering.

When a chat turn opts into grounding, we run `rag.retrieve` and/or `web.search`
on the user's question, fold the hits into a context block the model is told to
cite by bracket number, and return the **sources** so the UI can show them. A
provider failure (e.g. no SearXNG, embed model missing) degrades to an `error`
source rather than breaking the chat.
"""

from __future__ import annotations

import asyncio

from . import config


async def rewrite_query(model_id: str, history: list[dict], question: str) -> str:
    """Rewrite a follow-up into a standalone retrieval query using recent history.

    "what about the second one?" retrieves nothing useful verbatim — the model
    resolves pronouns/references into a self-contained query. One short
    temperature-0 call on the already-selected (warm) chat model. **Fails open**:
    no history, disabled knob, timeout, or any error returns the raw question.
    """
    if not config.RAG_QUERY_REWRITE:
        return question
    turns = [m for m in history
             if m.get("role") in ("user", "assistant") and str(m.get("content") or "").strip()]
    if not turns:
        return question
    convo = "\n".join(f"{m['role']}: {str(m['content'])[:500]}" for m in turns[-6:])
    prompt = (
        "Rewrite the user's latest message as ONE standalone search query that "
        "makes sense without the conversation. Resolve pronouns and references "
        "(it, that, the second one, …) using the conversation. Keep exact names, "
        "ids, and quoted phrases verbatim. If the message is already standalone, "
        "return it unchanged. Output ONLY the query — no explanation, no quotes.\n\n"
        f"Conversation:\n{convo}\n\nLatest message: {question}"
    )
    from . import model_runtime
    try:
        resp = await asyncio.wait_for(
            model_runtime.acompletion(
                model_id, messages=[{"role": "user", "content": prompt}],
                stream=False, temperature=0, max_tokens=80,
            ),
            timeout=20,
        )
        text = (resp.choices[0].message.content or "").strip().strip('"').strip()
        first_line = text.splitlines()[0].strip() if text else ""
        if 0 < len(first_line) <= 300:
            return first_line
    except Exception:
        pass
    return question


def web_failure_message(sources: list[dict]) -> str | None:
    """Return a user-facing error when requested web grounding has no web hits."""
    if any(s.get("kind") == "web" for s in sources):
        return None
    for source in sources:
        if source.get("kind") == "error" and str(source.get("title", "")).lower().startswith("web"):
            detail = str(source.get("text") or "").strip()
            return f"{source.get('title')}: {detail}" if detail else str(source.get("title"))
    return "Web search returned no usable results."


async def gather(query: str, use_web: bool, use_docs: bool, k: int | None = None,
           doc_tags: list[str] | None = None, fetch_urls: list[str] | None = None) -> tuple[str, list[dict]]:
    """Return (context_block, sources). `context_block` is "" when nothing was
    retrieved; `sources` lists what was found (and any provider errors)."""
    k = k or config.RAG_TOP_K
    sources: list[dict] = []
    blocks: list[str] = []

    if use_docs:
        from . import rag
        try:
            hits = await rag.retrieve(query, k, tags=doc_tags)
            for i, h in enumerate(hits, 1):
                sources.append({"kind": "doc", "n": i, "title": h["title"],
                                "source": h["source"], "score": h["score"], "text": h["text"],
                                "tags": doc_tags or [], "source_label": h.get("source_label"),
                                "citation": h.get("citation"), "rerank_score": h.get("rerank_score")})
            if hits:
                label = "From your documents"
                if doc_tags:
                    label += f" tagged {', '.join(doc_tags)}"
                blocks.append(label + ":\n" + "\n\n".join(
                    f"[{i}] {h.get('source_label') or h['title']}: {h['text']}" for i, h in enumerate(hits, 1)))
        except Exception as exc:  # embed model missing / daemon down — degrade
            sources.append({"kind": "error", "title": "Document search failed", "text": str(exc)})

    if use_web:
        from . import web
        try:
            results = web.search(query, k)
            base = len(sources) + 1
            for i, r in enumerate(results):
                sources.append({"kind": "web", "n": base + i, "title": r["title"],
                                "url": r["url"], "snippet": r["snippet"]})
            if results:
                start = base
                blocks.append("From the web:\n" + "\n\n".join(
                    f"[{start + i}] {r['title']} ({r['url']}): {r['snippet']}"
                    for i, r in enumerate(results)))
            else:
                sources.append({"kind": "error", "title": "Web search returned no results",
                                "text": "The configured search service returned an empty result set."})
        except Exception as exc:  # no SearXNG configured / unreachable — degrade
            sources.append({"kind": "error", "title": "Web search failed", "text": str(exc)})

    urls = [url.strip() for url in (fetch_urls or []) if url.strip()]
    if urls:
        from . import web
        fetched: list[dict] = []
        for url in urls[:5]:
            try:
                page = web.fetch(url)
                number = len(sources) + 1
                title = page.get("title") or page.get("url") or url
                text = str(page.get("text") or "")
                sources.append({
                    "kind": "web", "n": number, "title": title, "url": page.get("url") or url,
                    "snippet": text[:300], "text": text[:1000], "fetched": True,
                })
                fetched.append({"n": number, "title": title, "url": page.get("url") or url, "text": text[:5000]})
            except Exception as exc:
                sources.append({"kind": "error", "title": "Web fetch failed", "text": f"{url}: {exc}"})
        if fetched:
            blocks.append("Fetched web pages:\n" + "\n\n".join(
                f"[{item['n']}] {item['title']} ({item['url']}): {item['text']}" for item in fetched
            ))

    if not blocks:
        return "", sources
    context = (
        "Use only the retrieved context below to answer the question. If the "
        "retrieved context does not contain enough information to answer the "
        "specific question, say you do not have access to that information. Do not "
        "infer unstated policies from adjacent or related facts. Answer the exact "
        "question first; do not replace it with a related policy, workaround, or "
        "alternative. If you mention related information, clearly label it as "
        "related information and not a direct answer. Cite source-backed "
        "claims inline with their [n] number when useful, but do not append a "
        "standalone References or Bibliography section because the UI shows source "
        "chips separately. If the user asks for an exact title, name, URL, or other "
        "verbatim field, copy it exactly from the retrieved source.\n\n"
        + "\n\n".join(blocks)
    )
    return context, sources


SUPPORT_LEVELS = {"direct", "partial", "unsupported", "not_applicable"}

ANSWER_VERIFIER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "support_level",
        "direct_answer_supported",
        "related_info_supported",
        "unsupported_claims",
        "safe_final_answer",
        "reason",
    ],
    "properties": {
        "support_level": {"type": "string", "enum": ["direct", "partial", "unsupported", "not_applicable"]},
        "direct_answer_supported": {"type": "boolean"},
        "related_info_supported": {"type": "boolean"},
        "unsupported_claims": {"type": "array", "items": {"type": "string"}},
        "safe_final_answer": {"type": "string", "minLength": 1},
        "reason": {"type": "string"},
    },
}


def _source_excerpt(source: dict, max_chars: int = 1200) -> dict:
    text = str(source.get("text") or source.get("snippet") or "").strip()
    return {
        "n": source.get("n"),
        "kind": source.get("kind"),
        "title": source.get("title") or source.get("source_label") or source.get("source"),
        "text": text[:max_chars],
    }


def verifier_input(question: str, draft_answer: str, sources: list[dict]) -> dict:
    """Build a compact, non-secret verifier payload from retrieved sources."""
    usable = [
        _source_excerpt(source)
        for source in sources
        if source.get("kind") in {"doc", "web"} and str(source.get("text") or source.get("snippet") or "").strip()
    ]
    return {
        "question": question,
        "draft_answer": draft_answer,
        "sources": usable[:8],
    }


def normalize_verifier_result(value: dict | None, *, fallback_answer: str) -> dict:
    data = dict(value or {})
    support_level = str(data.get("support_level") or "").strip().lower()
    if support_level not in SUPPORT_LEVELS:
        support_level = "unsupported"
    safe_final = str(data.get("safe_final_answer") or "").strip()
    if not safe_final:
        safe_final = fallback_answer.strip() or "I do not have enough source support to answer that."
    unsupported = data.get("unsupported_claims")
    if not isinstance(unsupported, list):
        unsupported = []
    return {
        "support_level": support_level,
        "direct_answer_supported": bool(data.get("direct_answer_supported")),
        "related_info_supported": bool(data.get("related_info_supported")),
        "unsupported_claims": [str(item)[:240] for item in unsupported[:8]],
        "safe_final_answer": safe_final,
        "reason": str(data.get("reason") or "").strip()[:500],
    }


def verifier_summary(result: dict | None) -> dict | None:
    """Return bounded verifier metadata suitable for audit usage payloads."""
    if not result:
        return None
    out = {
        "support_level": result.get("support_level"),
        "direct_answer_supported": bool(result.get("direct_answer_supported")),
        "related_info_supported": bool(result.get("related_info_supported")),
    }
    unsupported = result.get("unsupported_claims")
    if isinstance(unsupported, list) and unsupported:
        out["unsupported_claims"] = [str(item)[:160] for item in unsupported[:5]]
    reason = str(result.get("reason") or "").strip()
    if reason:
        out["reason"] = reason[:240]
    return out


async def verify_answer(model_id: str, question: str, draft_answer: str, sources: list[dict]) -> dict:
    """Classify whether a RAG answer is direct, partial, or unsupported.

    The verifier is deliberately generic. It may preserve related source-backed
    facts, but if the retrieved sources do not directly answer the exact user
    question, `safe_final_answer` must make that limitation explicit.
    """
    payload = verifier_input(question, draft_answer, sources)
    if not payload["sources"]:
        return normalize_verifier_result(
            {
                "support_level": "unsupported",
                "direct_answer_supported": False,
                "related_info_supported": False,
                "unsupported_claims": ["No usable retrieved source text was available."],
                "safe_final_answer": "I do not have access to that information in the available sources.",
                "reason": "No source text was available to verify the answer.",
            },
            fallback_answer=draft_answer,
        )

    from . import structured

    instruction = (
        "You are verifying a retrieval-grounded assistant answer.\n"
        "Classify source support for the exact user question:\n"
        "- direct: the retrieved sources directly answer the exact question.\n"
        "- partial: the sources do not directly answer it, but contain related useful facts.\n"
        "- unsupported: the sources do not contain enough useful information.\n"
        "- not_applicable: the user is not asking a source-dependent question "
        "(for example a greeting, thanks, small talk, or an instruction about how to respond).\n\n"
        "Rules:\n"
        "- Use only the supplied sources, not outside knowledge.\n"
        "- If support_level is not_applicable, keep or lightly clean up the draft answer; do not say information is unavailable in sources.\n"
        "- Do not infer unstated policies, availability, capabilities, prices, dates, or guarantees.\n"
        "- If the draft answers a different nearby question, rewrite it.\n"
        "- For partial support, start the final answer by saying the direct information is not available, then label related facts as related.\n"
        "- For unsupported support, the final answer must say the information is not available in the sources.\n"
        "- Keep source citation markers such as [1] only when they support the specific sentence.\n\n"
        "Return JSON only."
    )
    result = await structured.complete_json(
        model_id,
        instruction,
        payload,
        ANSWER_VERIFIER_SCHEMA,
        max_retries=1,
    )
    return normalize_verifier_result(result, fallback_answer=draft_answer)
