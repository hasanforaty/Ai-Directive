"""Grounded chat — retrieve context (your docs and/or the web) before answering.

When a chat turn opts into grounding, we run `rag.retrieve` and/or `web.search`
on the user's question, fold the hits into a context block the model is told to
cite by bracket number, and return the **sources** so the UI can show them. A
provider failure (e.g. no SearXNG, embed model missing) degrades to an `error`
source rather than breaking the chat.
"""

from __future__ import annotations

from . import config


def gather(query: str, use_web: bool, use_docs: bool, k: int | None = None) -> tuple[str, list[dict]]:
    """Return (context_block, sources). `context_block` is "" when nothing was
    retrieved; `sources` lists what was found (and any provider errors)."""
    k = k or config.RAG_TOP_K
    sources: list[dict] = []
    blocks: list[str] = []

    if use_docs:
        from . import rag
        try:
            hits = rag.retrieve(query, k)
            for i, h in enumerate(hits, 1):
                sources.append({"kind": "doc", "n": i, "title": h["title"],
                                "source": h["source"], "score": h["score"], "text": h["text"]})
            if hits:
                blocks.append("From your documents:\n" + "\n\n".join(
                    f"[{i}] {h['title']}: {h['text']}" for i, h in enumerate(hits, 1)))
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
        except Exception as exc:  # no SearXNG configured / unreachable — degrade
            sources.append({"kind": "error", "title": "Web search failed", "text": str(exc)})

    if not blocks:
        return "", sources
    context = (
        "Use the retrieved context below to answer the question. Cite source-backed "
        "claims inline with their [n] number when useful, but do not append a "
        "standalone References or Bibliography section because the UI shows source "
        "chips separately. If the user asks for an exact title, name, URL, or other "
        "verbatim field, copy it exactly from the retrieved source.\n\n"
        + "\n\n".join(blocks)
    )
    return context, sources
