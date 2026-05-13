"""RAG — retrieve over your own documents, with citations.

Local-first spine: chunk a document, embed each chunk (via `embeddings.py` →
Ollama), and store the vectors in the existing SQLite. Retrieval embeds the query
and ranks chunks by cosine similarity in plain Python — no second datastore, no
numpy, fine for local single-user corpora. Each retrieved chunk carries its
document title + source so answers can **cite** where a fact came from.

Scale path (documented, not built): swap the in-Python cosine for `sqlite-vec`
KNN behind `retrieve()`, and add lexical (BM25/FTS5) for hybrid search — the
storage/retrieval seam is isolated here.
"""

from __future__ import annotations

import math

from . import config, db, embeddings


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


def retrieve(query: str, k: int | None = None, tags: list[str] | None = None) -> list[dict]:
    """Return the top-k most similar chunks to `query`, each with citation info.

    Each result: {doc_id, title, source, ordinal, text, score}. Empty list when
    nothing has been ingested.
    """
    k = k or config.RAG_TOP_K
    chunks = db.all_rag_chunks(tags=tags)
    if not chunks:
        return []
    qvec = embeddings.embed_one(query)
    scored = []
    for c in chunks:
        scored.append({
            "doc_id": c["doc_id"], "title": c["title"], "source": c["source"],
            "ordinal": c["ordinal"], "text": c["text"],
            "score": round(_cosine(qvec, c["embedding"]), 4),
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:k]
