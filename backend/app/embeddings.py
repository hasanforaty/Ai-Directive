"""Text embeddings — the vector half of RAG.

Local-first and pluggable: the default provider is the **Ollama** embeddings
endpoint (reuses the daemon the app already talks to — no heavy ONNX/torch
dependency). Pull a small embedding model once: `ollama pull nomic-embed-text`.
Swap the provider later (e.g. fastembed) behind `embed()` without touching the
rest of RAG.
"""

from __future__ import annotations

import httpx

from . import config, db
from .providers import ollama

# Settings key for the runtime-selected embedding model (falls back to the
# AIDIR_RAG_EMBED_MODEL env default). Switching models marks existing docs
# stale until /api/rag/reindex re-embeds them.
RAG_EMBED_MODEL_KEY = "rag_embed_model"


def current_model() -> str:
    try:
        return db.get_setting(RAG_EMBED_MODEL_KEY) or config.RAG_EMBED_MODEL
    except Exception:
        return config.RAG_EMBED_MODEL


class EmbeddingError(Exception):
    """Embedding failed (model missing / daemon down) — surfaced to the caller."""


# Task prefixes. Nomic embedding models are TRAINED with these markers — bare
# text measurably degrades retrieval (see the nomic-embed-text model card).
# Other model families (bge, qwen3-embedding, embeddinggemma) use no prefix or
# their own instruction format; extend this table when adding one.
_PREFIX_RULES: list[tuple[str, tuple[str, str]]] = [
    ("nomic-embed", ("search_document: ", "search_query: ")),
]


def _prefixes(model: str) -> tuple[str, str]:
    """(document_prefix, query_prefix) for a model, ("", "") when none apply."""
    base = model.lower()
    for marker, pair in _PREFIX_RULES:
        if marker in base:
            return pair
    return ("", "")


def scheme() -> str:
    """Identifier for how vectors are currently produced: `<model>|prefix|plain`.

    Stored per document so retrieval can tell which query vector matches which
    stored vectors (and which documents need a reindex after a model switch).
    """
    model = current_model()
    doc_prefix, _ = _prefixes(model)
    return f"{model}|{'prefix' if doc_prefix else 'plain'}"


def scheme_model(value: str) -> str:
    return (value or "").split("|", 1)[0]


def _prefix_for(kind: str) -> str:
    doc_prefix, query_prefix = _prefixes(current_model())
    if kind == "document":
        return doc_prefix
    if kind == "query":
        return query_prefix
    return ""  # "plain": no prefix (matching pre-prefix stored vectors)


# One batched /api/embed request per this many inputs. Bounds request size for
# huge documents while still cutting hundreds of per-chunk round-trips to a few.
_BATCH_SIZE = 32


def _missing_model_error(model: str) -> EmbeddingError:
    return EmbeddingError(
        f"embedding model '{model}' returned nothing — is it installed? "
        f"Run `ollama pull {model}`.")


async def _embed_legacy(client: httpx.AsyncClient, host: str, model: str,
                        inputs: list[str]) -> list[list[float]]:
    """Per-text /api/embeddings — for daemons predating the batched /api/embed."""
    vectors: list[list[float]] = []
    for text in inputs:
        resp = await client.post(f"{host}/api/embeddings", json={"model": model, "prompt": text})
        resp.raise_for_status()
        vec = resp.json().get("embedding") or []
        if not vec:
            raise _missing_model_error(model)
        vectors.append(vec)
    return vectors


async def embed(texts: list[str], kind: str = "document") -> list[list[float]]:
    """Embed a list of texts → a list of float vectors (one per input).

    `kind` is "document" (ingest), "query" (retrieval), or "plain" (no task
    prefix — used to score documents stored before prefixes existed).

    Uses Ollama's batched `/api/embed` (one request per `_BATCH_SIZE` inputs)
    and falls back to the legacy per-text `/api/embeddings` on daemons that
    don't have it. Async so ingest of a large document doesn't block the event
    loop. Raises EmbeddingError if the provider is unreachable or the model
    isn't installed, so ingest/retrieve can report a clear, actionable message.
    """
    if not texts:
        return []
    host = ollama.ollama_host()
    model = current_model()
    prefix = _prefix_for(kind)
    inputs = [f"{prefix}{text}" for text in texts]
    vectors: list[list[float]] = []
    try:
        async with httpx.AsyncClient(timeout=config.RAG_EMBED_TIMEOUT) as client:
            for start in range(0, len(inputs), _BATCH_SIZE):
                batch = inputs[start:start + _BATCH_SIZE]
                resp = await client.post(f"{host}/api/embed",
                                         json={"model": model, "input": batch})
                if resp.status_code in (404, 405):
                    # Older daemon without /api/embed — finish everything legacy.
                    vectors.extend(await _embed_legacy(client, host, model, inputs[start:]))
                    break
                resp.raise_for_status()
                embs = resp.json().get("embeddings") or []
                if len(embs) != len(batch) or any(not v for v in embs):
                    raise _missing_model_error(model)
                vectors.extend(embs)
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"embedding request failed ({exc}) — is Ollama running "
                             f"and '{model}' installed?") from exc
    return vectors


async def embed_one(text: str, kind: str = "query") -> list[float]:
    return (await embed([text], kind=kind))[0]
