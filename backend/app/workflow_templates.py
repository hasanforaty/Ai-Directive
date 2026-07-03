"""Curated workflow starter templates — the Workflows page shouldn't open blank.

Templates are plain saved-workflow definitions (the same JSON shape the editor
produces) using only **read-only** tools, so none of them trips the
mutating-tool trust gate or the AI-planner sandbox policy. Model ids are the
`__AUTO_MODEL__` placeholder until install, when the first available local
chat model (else any chat model) is substituted — templates must work on any
machine regardless of which models are pulled.

Installing copies a template into a normal editable workflow; users then edit
the static tool params (the URL/query) and optionally add a schedule.
"""

from __future__ import annotations

import copy

from . import registry

AUTO_MODEL = "__AUTO_MODEL__"

TEMPLATES: list[dict] = [
    {
        "id": "web-page-brief",
        "name": "Web page brief",
        "description": "Fetch one web page (edit the URL) and distill it into a "
                       "typed brief: title, summary, key points.",
        "steps": [
            {
                "type": "tool",
                "label": "Fetch the page",
                "config": {"tool": "web_fetch", "params": {"url": "https://example.com"}},
            },
            {
                "type": "ai",
                "label": "Distill into a brief",
                "config": {
                    "model_id": AUTO_MODEL,
                    "instruction": "Summarize the fetched page for a busy reader. "
                                   "Be faithful to the text; do not add outside facts.",
                },
                "output_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title", "summary", "key_points"],
                    "properties": {
                        "title": {"type": "string"},
                        "summary": {"type": "string"},
                        "key_points": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        ],
    },
    {
        "id": "daily-web-digest",
        "name": "Daily web digest",
        "description": "Search the web for a topic (edit the query), then "
                       "synthesize a short digest. Add a cron schedule to run it daily.",
        "steps": [
            {
                "type": "tool",
                "label": "Search the web",
                "config": {"tool": "web_search", "params": {"query": "local-first AI news", "k": 6}},
            },
            {
                "type": "ai",
                "label": "Write the digest",
                "config": {
                    "model_id": AUTO_MODEL,
                    "instruction": "Turn these search results into a digest: 3-6 "
                                   "headlines with one-sentence takeaways, then a "
                                   "two-sentence overall summary. Only use the results.",
                },
                "output_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["headlines", "summary"],
                    "properties": {
                        "headlines": {"type": "array", "items": {"type": "string"}},
                        "summary": {"type": "string"},
                    },
                },
            },
        ],
    },
    {
        "id": "knowledge-answer",
        "name": "Knowledge Q&A brief",
        "description": "Retrieve from your ingested documents (edit the question) "
                       "and answer with citations — a reusable grounded-answer pipeline.",
        "steps": [
            {
                "type": "tool",
                "label": "Retrieve passages",
                "config": {"tool": "rag_search", "params": {"query": "what is our refund policy?", "k": 5}},
            },
            {
                "type": "ai",
                "label": "Answer from the passages",
                "config": {
                    "model_id": AUTO_MODEL,
                    "instruction": "Answer the question the passages were retrieved "
                                   "for, using ONLY the passages. Cite each claim "
                                   "with its source title. If the passages don't "
                                   "contain the answer, say so.",
                },
                "output_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["answer", "citations"],
                    "properties": {
                        "answer": {"type": "string"},
                        "citations": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        ],
    },
]


def list_templates() -> list[dict]:
    return copy.deepcopy(TEMPLATES)


def get_template(template_id: str) -> dict | None:
    return next((copy.deepcopy(t) for t in TEMPLATES if t["id"] == template_id), None)


async def resolve_template(template_id: str) -> dict | None:
    """A template with `__AUTO_MODEL__` replaced by an available chat model.

    Prefers local models (templates should run offline); falls back to any
    available chat model. Raises ValueError when no chat model exists at all.
    """
    template = get_template(template_id)
    if template is None:
        return None
    models = [m for m in await registry.list_models() if m.get("available") and m.get("chat", True)]
    if not models:
        raise ValueError("no chat model is available to fill the template — pull or enable one first")
    # Prefer a local GENERALIST: vision models are specialists and often the
    # heaviest local model installed — auto-resolving to one silently costs
    # RAM and answer quality on text pipelines.
    chosen = next(
        (m for m in models if m.get("type") == "local" and not m.get("vision")),
        next((m for m in models if m.get("type") == "local"), models[0]),
    )["id"]
    for step in template["steps"]:
        if step.get("config", {}).get("model_id") == AUTO_MODEL:
            step["config"]["model_id"] = chosen
    return template
