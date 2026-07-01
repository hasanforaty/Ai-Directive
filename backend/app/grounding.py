"""Grounded chat — retrieve context (your docs and/or the web) before answering.

When a chat turn opts into grounding, we run `rag.retrieve` and/or `web.search`
on the user's question, fold the hits into a context block the model is told to
cite by bracket number, and return the **sources** so the UI can show them. A
provider failure (e.g. no SearXNG, embed model missing) degrades to an `error`
source rather than breaking the chat.
"""

from __future__ import annotations

from . import config


def web_failure_message(sources: list[dict]) -> str | None:
    """Return a user-facing error when requested web grounding has no web hits."""
    if any(s.get("kind") == "web" for s in sources):
        return None
    for source in sources:
        if source.get("kind") == "error" and str(source.get("title", "")).lower().startswith("web"):
            detail = str(source.get("text") or "").strip()
            return f"{source.get('title')}: {detail}" if detail else str(source.get("title"))
    return "Web search returned no usable results."


def gather(query: str, use_web: bool, use_docs: bool, k: int | None = None,
           doc_tags: list[str] | None = None, fetch_urls: list[str] | None = None) -> tuple[str, list[dict]]:
    """Return (context_block, sources). `context_block` is "" when nothing was
    retrieved; `sources` lists what was found (and any provider errors)."""
    k = k or config.RAG_TOP_K
    sources: list[dict] = []
    blocks: list[str] = []

    if use_docs:
        from . import rag
        try:
            hits = rag.retrieve(query, k, tags=doc_tags)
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
