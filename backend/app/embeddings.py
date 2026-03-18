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


def embed(texts: list[str]) -> list[list[float]]:
    """Embed a list of texts → a list of float vectors (one per input).

    Raises EmbeddingError if the provider is unreachable or the model isn't
    installed, so ingest/retrieve can report a clear, actionable message.
    """
    if not texts:
        return []
    host = ollama.ollama_host()
    model = config.RAG_EMBED_MODEL
    vectors: list[list[float]] = []
    try:
        with httpx.Client(timeout=config.RAG_EMBED_TIMEOUT) as client:
            for text in texts:
                resp = client.post(f"{host}/api/embeddings",
                                   json={"model": model, "prompt": text})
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


def embed_one(text: str) -> list[float]:
    return embed([text])[0]
