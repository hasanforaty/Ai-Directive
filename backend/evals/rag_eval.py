"""RAG retrieval eval — prove the retrieval upgrades don't silently regress.

    cd backend && uv run python -m evals.rag_eval               # hermetic (no model)
    uv run python -m evals.rag_eval --live                      # real Ollama embeddings
    uv run python -m evals.rag_eval --min-recall 0.9            # regression gate

Hermetic by default: a deterministic hashed bag-of-words embedder replaces
Ollama, and follow-up rewriting is exercised with a canned model double, so the
suite runs anywhere (CI included) and a failure means the *retrieval logic*
changed — weights, candidate narrowing, scheme handling, tag scoping — not the
embedding model. `--live` swaps in real embeddings for honest absolute numbers.

Metrics: recall@k (needle document in the top k), MRR, and negative-control
pass rate (irrelevant queries must NOT retrieve confidently). The gate fails
the process (exit 1) when recall or the negative rate drops below the limits.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from app import db, embeddings, grounding, model_runtime, rag

# --- hermetic corpus + queries ------------------------------------------------
# Designed so every positive item is answerable by exactly one document and the
# hermetic embedder can find it (shared topical tokens), while negatives share
# no meaningful vocabulary with the corpus.

CORPUS: list[dict] = [
    {"title": "Launch codes", "text": "The rollout password is ZX-991-BETA. Deployment happens on Friday after the freeze.", "tags": ["ops"]},
    {"title": "Cats", "text": "Cats sleep sixteen hours a day and purr when they are content near warm windows.", "tags": ["animals"]},
    {"title": "Dogs", "text": "Dogs need daily walks and respond well to training with small treats and praise.", "tags": ["animals"]},
    {"title": "Billing policy", "text": "Invoices are issued monthly. Refunds require a receipt and must be requested within thirty days.", "tags": ["policy"]},
    {"title": "Infra notes", "text": "The staging cluster runs on four nodes with nightly backups to the vault.", "tags": ["ops"]},
    {"title": "Travel", "text": "The Lisbon office is reachable by tram twenty-eight from the downtown stop.", "tags": []},
]

# kind: exact (rare-token/lexical), semantic (shared topical words, no rare
# token), tags (scoped retrieval), followup (rewrite wiring), negative
# (nothing relevant — retrieval must not be confident).
ITEMS: list[dict] = [
    {"id": "exact-token", "kind": "exact", "query": "what is ZX-991-BETA", "expect": "Launch codes"},
    {"id": "exact-tram", "kind": "exact", "query": "tram twenty-eight stop", "expect": "Travel"},
    {"id": "semantic-cats", "kind": "semantic", "query": "how many hours do cats sleep", "expect": "Cats"},
    {"id": "semantic-refunds", "kind": "semantic", "query": "refunds receipt deadline", "expect": "Billing policy"},
    {"id": "semantic-dogs", "kind": "semantic", "query": "training a dog with treats", "expect": "Dogs"},
    {"id": "tag-scoped-hit", "kind": "tags", "query": "nightly backups", "tags": ["ops"], "expect": "Infra notes"},
    {"id": "tag-scoped-miss", "kind": "tags", "query": "cats sleep", "tags": ["policy"], "expect": None},
    {
        "id": "followup-refunds", "kind": "followup",
        "history": [
            {"role": "user", "content": "Tell me about the billing policy."},
            {"role": "assistant", "content": "Invoices are issued monthly."},
        ],
        "query": "what about refunds?",
        "standalone": "billing policy refunds receipt deadline",
        "expect": "Billing policy",
    },
    {"id": "negative-quantum", "kind": "negative", "query": "quantum entanglement research papers", "expect": None},
    {"id": "negative-recipes", "kind": "negative", "query": "sourdough starter hydration ratio", "expect": None},
]

# Below this top-1 score a query counts as "not retrieved" — negatives must
# stay under it. Calibrated for the hermetic embedder; real embedding models
# score junk higher (nomic gives unrelated text ~0.3-0.5 cosine), so expect a
# lower negative pass rate under --live and relax --min-negative accordingly.
NEGATIVE_SCORE_CEILING = 0.35

_STOPWORDS = {
    "the", "a", "an", "is", "are", "do", "how", "what", "with", "and", "of",
    "to", "in", "on", "for", "about", "search", "document", "query",
}


async def _hashed_embed(texts: list[str], kind: str = "document") -> list[list[float]]:
    """Deterministic bag-of-words embedding (crc32-hashed, L2-normalized).

    Real enough for cosine ranking to behave (shared topical tokens → higher
    similarity), with zero model/network dependency. NOT salted like `hash()`
    — results are stable across processes, which the gate depends on."""
    out: list[list[float]] = []
    for text in texts:
        vec = [0.0] * 64
        for tok in re.findall(r"[a-z0-9-]+", text.lower()):
            if tok in _STOPWORDS:
                continue
            vec[zlib.crc32(tok.encode()) % 64] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        out.append([x / norm for x in vec])
    return out


async def _hashed_embed_one(text: str, kind: str = "query") -> list[float]:
    return (await _hashed_embed([text], kind=kind))[0]


class _CannedRewrite:
    """model_runtime.acompletion double returning the item's standalone query."""

    def __init__(self, standalone: str):
        self.standalone = standalone

    async def __call__(self, model_id, *, messages, stream=False, **kwargs):
        class _Msg:  # minimal LiteLLM response shape
            content = self.standalone
        class _Choice:
            message = _Msg()
        class _Resp:
            choices = [_Choice()]
        return _Resp()


@dataclass
class ItemResult:
    id: str
    kind: str
    expects_hit: bool
    ok: bool
    rank: int | None          # 1-based rank of the expected doc, None if absent
    top_title: str | None
    top_score: float | None
    detail: str = ""

    def as_dict(self) -> dict:
        return self.__dict__.copy()


async def _eval_item(item: dict, k: int, live: bool, rewrite_model: str | None = None) -> ItemResult:
    query = item["query"]
    if item["kind"] == "followup":
        if live and rewrite_model:
            query = await grounding.rewrite_query(rewrite_model, item["history"], query)
        else:
            # Hermetic (and live without --rewrite-model): exercise the wiring
            # with a canned model double instead of a real completion.
            original = model_runtime.acompletion
            model_runtime.acompletion = _CannedRewrite(item["standalone"])
            try:
                query = await grounding.rewrite_query("__rag_eval__", item["history"], query)
            finally:
                model_runtime.acompletion = original
            if query != item["standalone"]:
                return ItemResult(item["id"], item["kind"], True, False, None, None, None,
                                  detail=f"rewrite wiring returned {query!r}")

    hits = await rag.retrieve(query, k=k, tags=item.get("tags"))
    top = hits[0] if hits else None
    if item["expect"] is None:
        confident = bool(top and top["score"] >= NEGATIVE_SCORE_CEILING)
        return ItemResult(item["id"], item["kind"], False, not confident, None,
                          top["title"] if top else None,
                          round(top["score"], 4) if top else None,
                          detail="over-retrieved" if confident else "")
    rank = next((i + 1 for i, h in enumerate(hits) if h["title"] == item["expect"]), None)
    return ItemResult(item["id"], item["kind"], True, rank is not None, rank,
                      top["title"] if top else None,
                      round(top["score"], 4) if top else None,
                      detail="" if rank else f"expected {item['expect']!r} not in top {k}")


async def run_suite(live: bool = False, k: int = 5, rewrite_model: str | None = None) -> dict:
    """Ingest the corpus into a throwaway DB, run every item, return the report."""
    original_db, original_embed, original_embed_one = db.DB_PATH, embeddings.embed, embeddings.embed_one
    tmp = Path(tempfile.mkdtemp(prefix="rag-eval-")) / "eval.db"
    db.DB_PATH = tmp
    if not live:
        embeddings.embed = _hashed_embed
        embeddings.embed_one = _hashed_embed_one
    try:
        db.init_db()
        for doc in CORPUS:
            await rag.ingest(doc["title"], doc["text"], source=f"{doc['title']}.md", tags=doc["tags"])
        results = [await _eval_item(item, k, live, rewrite_model) for item in ITEMS]
    finally:
        db.DB_PATH = original_db
        embeddings.embed = original_embed
        embeddings.embed_one = original_embed_one

    positives = [r for r in results if r.expects_hit]
    negatives = [r for r in results if not r.expects_hit]
    ranked = [r.rank for r in positives if r.rank]
    report = {
        "mode": "live" if live else "hermetic",
        "k": k,
        "items": [r.as_dict() for r in results],
        "recall_at_k": round(sum(1 for r in positives if r.ok) / len(positives), 4) if positives else None,
        "mrr": round(sum(1.0 / r for r in ranked) / len(positives), 4) if positives else None,
        "negative_pass_rate": round(sum(1 for r in negatives if r.ok) / len(negatives), 4) if negatives else None,
    }
    return report


def evaluate_gate(report: dict, min_recall: float, min_negative: float) -> list[str]:
    """Return human-readable failures; empty list means the gate passes."""
    failures: list[str] = []
    recall = report.get("recall_at_k")
    if recall is not None and recall < min_recall:
        failures.append(f"recall@{report['k']} {recall} < required {min_recall}")
    negative = report.get("negative_pass_rate")
    if negative is not None and negative < min_negative:
        failures.append(f"negative-control pass rate {negative} < required {min_negative}")
    for item in report["items"]:
        if not item["ok"]:
            failures.append(f"  item {item['id']} ({item['kind']}): {item['detail'] or 'failed'}")
    return failures if (recall is not None and recall < min_recall) or (
        negative is not None and negative < min_negative) else []


def format_report(report: dict) -> str:
    lines = [f"RAG retrieval eval — {report['mode']}, k={report['k']}",
             f"recall@{report['k']}={report['recall_at_k']}  mrr={report['mrr']}  "
             f"negatives-pass={report['negative_pass_rate']}", ""]
    for item in report["items"]:
        mark = "ok " if item["ok"] else "FAIL"
        rank = f"rank={item['rank']}" if item["rank"] else f"top={item['top_title']} ({item['top_score']})"
        lines.append(f"  [{mark}] {item['id']:<18} {item['kind']:<9} {rank} {item['detail']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="RAG retrieval regression eval.")
    ap.add_argument("--live", action="store_true", help="use real Ollama embeddings (needs the daemon)")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--min-recall", type=float, default=1.0,
                    help="regression gate for recall@k (hermetic default: everything must pass)")
    ap.add_argument("--min-negative", type=float, default=1.0,
                    help="regression gate for the negative-control pass rate")
    ap.add_argument("--rewrite-model", default=None,
                    help="live mode: real model for the follow-up rewrite (default: canned double)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    report = asyncio.run(run_suite(live=args.live, k=args.k, rewrite_model=args.rewrite_model))
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    failures = evaluate_gate(report, args.min_recall, args.min_negative)
    if failures:
        print("\nREGRESSION GATE FAILED:")
        print("\n".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
