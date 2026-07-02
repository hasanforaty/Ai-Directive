"""Text embeddings — the vector half of RAG.

Local-first and pluggable: the default provider is the **Ollama** embeddings
endpoint (reuses the daemon the app already talks to — no heavy ONNX/torch
dependency). Pull a small embedding model once: `ollama pull nomic-embed-text`.
Swap the provider later (e.g. fastembed) behind `embed()` without touching the
rest of RAG.
"""

from __future__ import annotations

import httpx

from . import config
from .providers import ollama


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
    doc_prefix, _ = _prefixes(config.RAG_EMBED_MODEL)
    return f"{config.RAG_EMBED_MODEL}|{'prefix' if doc_prefix else 'plain'}"


def scheme_model(value: str) -> str:
    return (value or "").split("|", 1)[0]


def _prefix_for(kind: str) -> str:
    doc_prefix, query_prefix = _prefixes(config.RAG_EMBED_MODEL)
    if kind == "document":
        return doc_prefix
    if kind == "query":
        return query_prefix
    return ""  # "plain": no prefix (matching pre-prefix stored vectors)


def embed(texts: list[str], kind: str = "document") -> list[list[float]]:
    """Embed a list of texts → a list of float vectors (one per input).

    `kind` is "document" (ingest), "query" (retrieval), or "plain" (no task
    prefix — used to score documents stored before prefixes existed).
    Raises EmbeddingError if the provider is unreachable or the model isn't
    installed, so ingest/retrieve can report a clear, actionable message.
    """
    if not texts:
        return []
    host = ollama.ollama_host()
    model = config.RAG_EMBED_MODEL
    prefix = _prefix_for(kind)
    vectors: list[list[float]] = []
    try:
        with httpx.Client(timeout=config.RAG_EMBED_TIMEOUT) as client:
            for text in texts:
                resp = client.post(f"{host}/api/embeddings",
                                   json={"model": model, "prompt": f"{prefix}{text}"})
                resp.raise_for_status()
                vec = resp.json().get("embedding") or []
                if not vec:
                    raise EmbeddingError(
                        f"embedding model '{model}' returned nothing — is it installed? "
                        f"Run `ollama pull {model}`.")
                vectors.append(vec)
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"embedding request failed ({exc}) — is Ollama running "
                             f"and '{model}' installed?") from exc
    return vectors


def embed_one(text: str, kind: str = "query") -> list[float]:
    return embed([text], kind=kind)[0]
