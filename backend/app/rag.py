"""RAG — retrieve over your own documents, with citations.

Local-first spine: chunk a document, embed each chunk (via `embeddings.py` →
Ollama), and store the vectors in the existing SQLite. Retrieval embeds the query
and ranks chunks with hybrid vector + lexical scoring in plain Python — no second
datastore, no numpy, fine for local single-user corpora. Each retrieved chunk
carries its document title + source so answers can **cite** where a fact came
from.

Scale path (built): above `RAG_SCAN_LIMIT` chunks, retrieval narrows
candidates through SQLite indexes — `sqlite-vec` vec0 KNN (when the extension
loads) plus FTS5 BM25 — then runs the same hybrid scorer on that bounded set.
Small corpora keep the exact full scan, and every index failure falls back to
it, so results never depend on the extension being present.
"""

from __future__ import annotations

from collections import Counter
import math
import re

from . import config, db, embeddings

RAG_RERANK_MODEL_KEY = "rag_rerank_model"


def rerank_model() -> str:
    """Runtime-selected reranker model ('' = off); settings win over env."""
    try:
        return db.get_setting(RAG_RERANK_MODEL_KEY) or config.RAG_RERANK_MODEL
    except Exception:
        return config.RAG_RERANK_MODEL


_RERANK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scores"],
    "properties": {"scores": {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 10}}},
}


async def _llm_rerank(model_id: str, query: str, hits: list[dict]) -> list[dict]:
    """Blend one LLM relevance pass into the hybrid ranking (cross-encoder
    stand-in that needs no extra runtime). Fail-open: any error, or a score list
    of the wrong length, keeps the hybrid order."""
    from . import structured
    passages = [
        {"n": i + 1, "text": f"{hit.get('context') or ''} {hit['text']}".strip()[:800]}
        for i, hit in enumerate(hits)
    ]
    instruction = (
        "Score each numbered passage from 0 (irrelevant) to 10 (directly answers) "
        f"for how well it answers this query:\n{query}\n"
        f"Return exactly {len(hits)} numbers in passage order."
    )
    try:
        result = await structured.complete_json(model_id, instruction, passages, _RERANK_SCHEMA, max_retries=1)
        scores = result.get("scores") or []
        if len(scores) != len(hits):
            return hits
        for hit, score in zip(hits, scores):
            hit["llm_score"] = round(max(0.0, min(10.0, float(score))) / 10.0, 4)
            hit["score"] = round(0.5 * hit["score"] + 0.5 * hit["llm_score"], 4)
        hits.sort(key=lambda h: h["score"], reverse=True)
    except Exception:
        pass
    return hits


_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
_VECTOR_WEIGHT = 0.72
_LEXICAL_WEIGHT = 0.28
_DIVERSITY_DOC_PENALTY = 0.12


def chunk_text(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    """Split text into overlapping character windows, preferring paragraph breaks.

    Simple and pluggable — a token/semantic chunker can replace this without
    touching ingest/retrieve.
    """
    size = size or config.RAG_CHUNK_CHARS
    overlap = overlap or config.RAG_CHUNK_OVERLAP
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        # Prefer to break on a paragraph/sentence boundary near the window end.
        if end < len(text):
            for sep in ("\n\n", "\n", ". "):
                cut = text.rfind(sep, start + size // 2, end)
                if cut != -1:
                    end = cut + len(sep)
                    break
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


_CONTEXT_PROMPT = (
    "Document title: {title}\n"
    "Document beginning:\n{head}\n\n"
    "Chunk from this document:\n{chunk}\n\n"
    "Write 1-2 short sentences situating this chunk within the document "
    "(what it is about and where it fits), so the chunk can be found by "
    "search without the rest of the document. Output ONLY those sentences."
)


async def _contextualize_chunks(model_id: str, title: str, text: str, chunks: list[str]) -> list[str | None]:
    """Anthropic-style contextual retrieval: a short model-generated context per
    chunk, embedded and lexically indexed with it. Per-chunk failures degrade to
    no context rather than failing the ingest."""
    from . import model_runtime
    head = text[:2500]
    contexts: list[str | None] = []
    for chunk in chunks:
        try:
            resp = await model_runtime.acompletion(
                model_id,
                messages=[{"role": "user", "content": _CONTEXT_PROMPT.format(
                    title=title, head=head, chunk=chunk[:2000])}],
                stream=False, temperature=0, max_tokens=120, timeout=60,
            )
            context = (resp.choices[0].message.content or "").strip()
            contexts.append(context[:600] or None)
        except Exception:
            contexts.append(None)
    return contexts


async def ingest(title: str, text: str, source: str | None = None, tags: list[str] | None = None,
                 context_model: str | None = None) -> dict:
    """Chunk → embed → store a document. Returns {id, title, chunks, dims}.

    With `context_model` set (or `config.RAG_CONTEXT_MODEL` as the default the
    caller passes through), each chunk is embedded as `context + chunk` — the
    original text is still what users see and cite."""
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError("nothing to ingest (empty text)")
    contexts: list[str | None] = [None] * len(chunks)
    if context_model:
        contexts = await _contextualize_chunks(context_model, title, text, chunks)
    embed_texts = [f"{ctx}\n\n{chunk}" if ctx else chunk for ctx, chunk in zip(contexts, chunks)]
    vectors = await embeddings.embed(embed_texts, kind="document")  # raises EmbeddingError if unavailable
    result = db.create_rag_document(title, source, list(zip(chunks, vectors)), tags=tags,
                                    embedding_scheme=embeddings.scheme(), contexts=contexts)
    if context_model:
        result["contextualized"] = sum(1 for c in contexts if c)
    return {"title": title, **result}           # {title, id, chunks, dims}


async def reindex_all() -> dict:
    """Re-embed every document with the current model + prefix scheme.

    Run after switching embedding models or upgrading to task prefixes — mixed
    vector spaces silently degrade cosine ranking. Returns counts.
    """
    current = embeddings.scheme()
    docs = db.list_rag_documents()
    reindexed = 0
    for doc in docs:
        if doc.get("embedding_scheme") == current:
            continue
        texts = db.rag_doc_chunk_texts(doc["id"])
        if not texts:
            continue
        vectors = await embeddings.embed(texts, kind="document")
        db.update_rag_doc_embeddings(doc["id"], vectors, current)
        reindexed += 1
    return {"documents": len(docs), "reindexed": reindexed, "scheme": current}


def stale_document_count() -> int:
    """Documents whose stored vectors don't match the current scheme."""
    current = embeddings.scheme()
    return sum(1 for doc in db.list_rag_documents() if doc.get("embedding_scheme") != current)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _norm_text(value: str | None) -> str:
    return " ".join(str(value or "").lower().split())


def _match_reasons(query: str, chunk: dict) -> list[str]:
    phrase = _norm_text(query)
    terms = set(_tokens(query))
    if not phrase and not terms:
        return []
    title = _norm_text(chunk.get("title"))
    source = _norm_text(chunk.get("source"))
    text = _norm_text(chunk.get("text"))
    reasons: list[str] = []
    if phrase and title and phrase in title:
        reasons.append("title")
    if phrase and source and phrase in source:
        reasons.append("file")
    if phrase and text and phrase in text:
        reasons.append("exact text")
    if terms:
        title_source_terms = set(_tokens(f"{chunk.get('title') or ''} {chunk.get('source') or ''}"))
        if terms.issubset(title_source_terms) and not any(reason in reasons for reason in ("title", "file")):
            reasons.append("title/file terms")
    return reasons


def _source_label(title: str | None, source: str | None) -> str:
    title = " ".join(str(title or "").split())
    source = " ".join(str(source or "").split())
    if title and source and source != "text" and source.lower() != title.lower():
        return f"{title} · {source}"
    return title or source or "Untitled source"


def _citation_label(hit: dict) -> str:
    source = hit.get("source")
    ordinal = hit.get("ordinal")
    suffix = f" chunk {int(ordinal) + 1}" if isinstance(ordinal, int) else ""
    if source and source != "text":
        return f"{source}{suffix}"
    return f"{hit.get('title') or 'Untitled'}{suffix}"


def _lexical_scores(query: str, chunks: list[dict]) -> dict[int, float]:
    """Small BM25-style scorer over loaded chunks.

    This intentionally stays dependency-free and in-process like cosine ranking.
    It helps exact project terms, IDs, filenames, and phrases rank well even when
    the embedding model misses rare tokens.
    """
    q_terms = Counter(_tokens(query))
    if not q_terms:
        return {}

    docs = []
    df: Counter[str] = Counter()
    for chunk in chunks:
        text = f"{chunk.get('title') or ''} {chunk.get('source') or ''} {chunk.get('context') or ''} {chunk.get('text') or ''}"
        counts = Counter(_tokens(text))
        docs.append((chunk["id"], text.lower(), counts, sum(counts.values())))
        for term in q_terms:
            if counts.get(term):
                df[term] += 1

    n_docs = max(1, len(docs))
    avg_len = sum(length for *_rest, length in docs) / n_docs
    raw: dict[int, float] = {}
    phrase = " ".join(q_terms.keys())
    chunks_by_id = {chunk["id"]: chunk for chunk in chunks}

    for chunk_id, lower_text, counts, length in docs:
        score = 0.0
        for term, qtf in q_terms.items():
            tf = counts.get(term, 0)
            if not tf:
                continue
            # BM25-ish term saturation, with idf bounded for tiny local corpora.
            idf = math.log(1 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf + 1.2 * (1 - 0.75 + 0.75 * (length / max(avg_len, 1)))
            score += idf * ((tf * 2.2) / denom) * min(qtf, 2)
        if phrase and phrase in lower_text:
            score += 0.35
        reasons = _match_reasons(query, chunks_by_id.get(chunk_id, {}))
        if "title" in reasons:
            score += 0.5
        if "file" in reasons:
            score += 0.45
        if "title/file terms" in reasons:
            score += 0.25
        raw[chunk_id] = score

    best = max(raw.values(), default=0.0)
    if best <= 0:
        return {}
    return {chunk_id: score / best for chunk_id, score in raw.items()}


def _rerank_diverse(scored: list[dict], k: int) -> list[dict]:
    """MMR-light rerank that avoids one document crowding out all sources."""
    remaining = sorted(scored, key=lambda item: item["score"], reverse=True)
    selected: list[dict] = []
    selected_docs: Counter[int] = Counter()
    while remaining and len(selected) < k:
        best_index = 0
        best_value = -1.0
        for idx, item in enumerate(remaining):
            penalty = _DIVERSITY_DOC_PENALTY * selected_docs[item["doc_id"]]
            adjusted = item["score"] - penalty
            if adjusted > best_value:
                best_value = adjusted
                best_index = idx
        chosen = remaining.pop(best_index)
        chosen["rerank_score"] = round(best_value, 4)
        selected.append(chosen)
        selected_docs[chosen["doc_id"]] += 1
    return selected


async def retrieve(query: str, k: int | None = None, tags: list[str] | None = None,
                   rerank: str | None = None) -> list[dict]:
    """Return the top-k chunks for `query`, each with citation info.

    Ranking is hybrid: embedding cosine similarity plus a lightweight lexical
    rerank for exact terms/phrases. Each result includes `score` plus
    `vector_score` and `lexical_score` for debugging. Empty list when nothing has
    been ingested or no candidate has a positive signal.
    """
    k = k or config.RAG_TOP_K
    # At scale, narrow candidates through the SQLite indexes (vec0 KNN + FTS5
    # BM25) instead of loading and scoring every chunk in Python. Small corpora
    # keep the exact full scan — identical results, no index dependency. Chunks
    # awaiting reindex after a model switch aren't in the vec index but stay
    # reachable through the FTS side.
    current = embeddings.scheme()
    current_model = embeddings.scheme_model(current)
    qvec_current: list[float] | None = None
    chunks: list[dict] = []
    if db.rag_chunk_count() > config.RAG_SCAN_LIMIT:
        qvec_current = await embeddings.embed_one(query, kind="query")
        ids = db.rag_candidate_ids(
            qvec_current if db.rag_vec_available() else None,
            _tokens(query), limit=max(80, k * 8),
        )
        if ids:
            chunks = db.rag_chunks_by_ids(ids, tags=tags)
    if not chunks:
        chunks = db.all_rag_chunks(tags=tags)
    if not chunks:
        return []
    # One query vector per stored embedding scheme: current-scheme docs get the
    # task-prefixed query, pre-prefix docs of the same model get the plain
    # query, and docs from a *different* model score lexical-only (their vector
    # space is incomparable) until /api/rag/reindex re-embeds them.
    qvec_by_scheme: dict[str, list[float] | None] = {}
    for scheme in {c.get("embedding_scheme") or "" for c in chunks}:
        if scheme == current:
            qvec_by_scheme[scheme] = qvec_current if qvec_current is not None else await embeddings.embed_one(query, kind="query")
        elif embeddings.scheme_model(scheme) in ("", current_model):
            qvec_by_scheme[scheme] = await embeddings.embed_one(query, kind="plain")
        else:
            qvec_by_scheme[scheme] = None
    lexical = _lexical_scores(query, chunks)
    scored = []
    for c in chunks:
        qvec = qvec_by_scheme.get(c.get("embedding_scheme") or "")
        vector_score = _cosine(qvec, c["embedding"]) if qvec is not None else 0.0
        lexical_score = lexical.get(c["id"], 0.0)
        combined = (_VECTOR_WEIGHT * max(0.0, vector_score)) + (_LEXICAL_WEIGHT * lexical_score)
        if combined <= 0:
            continue
        scored.append({
            "chunk_id": c["id"],
            "doc_id": c["doc_id"], "title": c["title"], "source": c["source"],
            "ordinal": c["ordinal"], "text": c["text"], "context": c.get("context"),
            "score": round(combined, 4),
            "vector_score": round(vector_score, 4),
            "lexical_score": round(lexical_score, 4),
            "source_label": _source_label(c["title"], c["source"]),
            "match_reasons": _match_reasons(query, c),
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    # With a reranker, take a wider diverse pool, let the LLM re-score it, then
    # cut to k; without one, the diverse pool IS the result.
    effective_rerank = (rerank or "").strip() or rerank_model()
    pool = max(k * 3, k) if effective_rerank else k
    out = _rerank_diverse(scored, pool)
    if effective_rerank and len(out) > 1:
        out = (await _llm_rerank(effective_rerank, query, out))[:k]
    for hit in out:
        hit["citation"] = _citation_label(hit)
    return out
