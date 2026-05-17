"""RAG — retrieve over your own documents, with citations.

Local-first spine: chunk a document, embed each chunk (via `embeddings.py` →
Ollama), and store the vectors in the existing SQLite. Retrieval embeds the query
and ranks chunks with hybrid vector + lexical scoring in plain Python — no second
datastore, no numpy, fine for local single-user corpora. Each retrieved chunk
carries its document title + source so answers can **cite** where a fact came
from.

Scale path (documented, not built): swap the in-Python cosine pass for
`sqlite-vec` KNN and/or SQLite FTS5 BM25 behind `retrieve()` — the storage /
retrieval seam is isolated here.
"""

from __future__ import annotations

from collections import Counter
import math
import re

from . import config, db, embeddings

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
_VECTOR_WEIGHT = 0.72
_LEXICAL_WEIGHT = 0.28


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


def ingest(title: str, text: str, source: str | None = None, tags: list[str] | None = None) -> dict:
    """Chunk → embed → store a document. Returns {id, title, chunks, dims}."""
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError("nothing to ingest (empty text)")
    vectors = embeddings.embed(chunks)          # raises EmbeddingError if unavailable
    result = db.create_rag_document(title, source, list(zip(chunks, vectors)), tags=tags)
    return {"title": title, **result}           # {title, id, chunks, dims}


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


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
        text = f"{chunk.get('title') or ''} {chunk.get('source') or ''} {chunk.get('text') or ''}"
        counts = Counter(_tokens(text))
        docs.append((chunk["id"], text.lower(), counts, sum(counts.values())))
        for term in q_terms:
            if counts.get(term):
                df[term] += 1

    n_docs = max(1, len(docs))
    avg_len = sum(length for *_rest, length in docs) / n_docs
    raw: dict[int, float] = {}
    phrase = " ".join(q_terms.keys())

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
        raw[chunk_id] = score

    best = max(raw.values(), default=0.0)
    if best <= 0:
        return {}
    return {chunk_id: score / best for chunk_id, score in raw.items()}


def retrieve(query: str, k: int | None = None, tags: list[str] | None = None) -> list[dict]:
    """Return the top-k chunks for `query`, each with citation info.

    Ranking is hybrid: embedding cosine similarity plus a lightweight lexical
    rerank for exact terms/phrases. Each result includes `score` plus
    `vector_score` and `lexical_score` for debugging. Empty list when nothing has
    been ingested or no candidate has a positive signal.
    """
    k = k or config.RAG_TOP_K
    chunks = db.all_rag_chunks(tags=tags)
    if not chunks:
        return []
    qvec = embeddings.embed_one(query)
    lexical = _lexical_scores(query, chunks)
    scored = []
    for c in chunks:
        vector_score = _cosine(qvec, c["embedding"])
        lexical_score = lexical.get(c["id"], 0.0)
        combined = (_VECTOR_WEIGHT * max(0.0, vector_score)) + (_LEXICAL_WEIGHT * lexical_score)
        if combined <= 0:
            continue
        scored.append({
            "doc_id": c["doc_id"], "title": c["title"], "source": c["source"],
            "ordinal": c["ordinal"], "text": c["text"],
            "score": round(combined, 4),
            "vector_score": round(vector_score, 4),
            "lexical_score": round(lexical_score, 4),
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:k]
