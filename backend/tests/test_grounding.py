"""Grounded-chat context assembly (mocked retrievers — no model/network)."""

from app import grounding, rag, structured, web


def _async_retrieve(hits):
    async def fake(q, k=None, tags=None):
        return hits
    return fake


async def test_docs_only_builds_block_and_sources(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", _async_retrieve([
        {"title": "Doc A", "source": "a", "score": 0.9, "text": "alpha", "doc_id": 1, "ordinal": 0},
        {"title": "Doc B", "source": "b", "score": 0.8, "text": "beta", "doc_id": 2, "ordinal": 0},
    ]))
    block, sources = await grounding.gather("q", use_web=False, use_docs=True)
    assert "From your documents" in block and "[1] Doc A: alpha" in block
    assert [s["kind"] for s in sources] == ["doc", "doc"]
    assert sources[0]["n"] == 1 and sources[1]["n"] == 2
    assert "do not append a standalone References" in block
    assert "does not contain enough information" in block
    assert "Do not infer unstated policies" in block
    assert "Answer the exact question first" in block
    assert "not a direct answer" in block


async def test_docs_grounding_passes_tag_scope(monkeypatch):
    seen = {}

    async def fake_retrieve(q, k=None, tags=None):
        seen["tags"] = tags
        return [{"title": "Doc A", "source": "a", "score": 0.9, "text": "alpha", "doc_id": 1, "ordinal": 0}]

    monkeypatch.setattr(rag, "retrieve", fake_retrieve)

    block, sources = await grounding.gather("q", use_web=False, use_docs=True, doc_tags=["project-x"])

    assert seen["tags"] == ["project-x"]
    assert "tagged project-x" in block
    assert sources[0]["tags"] == ["project-x"]


async def test_web_and_docs_numbering_continues(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", _async_retrieve([
        {"title": "Doc A", "source": "a", "score": 0.9, "text": "alpha", "doc_id": 1, "ordinal": 0}]))
    monkeypatch.setattr(web, "search", lambda q, k=5: [
        {"title": "Web X", "url": "https://x.test", "snippet": "xx"}])
    block, sources = await grounding.gather("q", use_web=True, use_docs=True)
    assert [s["kind"] for s in sources] == ["doc", "web"]
    assert sources[1]["n"] == 2                         # web continues after the doc
    assert "[2] Web X (https://x.test)" in block
    assert "copy it exactly from the retrieved source" in block


async def test_web_fetch_builds_block_and_sources(monkeypatch):
    monkeypatch.setattr(web, "fetch", lambda url: {
        "title": "Fetched Page",
        "url": "https://example.test/final",
        "text": "Fetched alpha body",
        "truncated": False,
    })

    block, sources = await grounding.gather("q", use_web=False, use_docs=False, fetch_urls=["https://example.test"])

    assert "Fetched web pages" in block
    assert "[1] Fetched Page (https://example.test/final): Fetched alpha body" in block
    assert sources[0]["kind"] == "web"
    assert sources[0]["fetched"] is True


async def test_web_failure_degrades_to_error_source(monkeypatch):
    def boom(*a, **k):
        raise web.WebError("no search provider configured")
    monkeypatch.setattr(web, "search", boom)
    block, sources = await grounding.gather("q", use_web=True, use_docs=False)
    assert block == ""                                 # nothing retrieved
    assert sources[0]["kind"] == "error" and "provider" in sources[0]["text"]
    assert "Web search failed" in grounding.web_failure_message(sources)


async def test_web_empty_results_gets_failure_source(monkeypatch):
    monkeypatch.setattr(web, "search", lambda q, k=5: [])
    block, sources = await grounding.gather("q", use_web=True, use_docs=False)
    assert block == ""
    assert sources[0]["kind"] == "error"
    assert "no results" in sources[0]["title"].lower()
    assert "no results" in grounding.web_failure_message(sources).lower()


async def test_nothing_requested_is_empty():
    block, sources = await grounding.gather("q", use_web=False, use_docs=False)
    assert block == "" and sources == []


def test_verifier_input_keeps_only_bounded_source_text():
    payload = grounding.verifier_input(
        "Can I reserve a two-bed room?",
        "Yes, book a King Harbor room.",
        [
            {"kind": "doc", "n": 1, "title": "Hotel", "text": "Rollaway beds are available only in King Harbor View rooms."},
            {"kind": "error", "title": "Web failed", "text": "timeout"},
        ],
    )

    assert payload["question"] == "Can I reserve a two-bed room?"
    assert payload["sources"] == [
        {
            "n": 1,
            "kind": "doc",
            "title": "Hotel",
            "text": "Rollaway beds are available only in King Harbor View rooms.",
        }
    ]


async def test_verifier_summary_omits_safe_answer_body():
    result = grounding.normalize_verifier_result(
        {
            "support_level": "partial",
            "direct_answer_supported": False,
            "related_info_supported": True,
            "unsupported_claims": ["Two-bed room reservation is not stated."],
            "safe_final_answer": "I do not have direct information about two-bed rooms. Related: rollaway beds are available.",
            "reason": "The source only mentions rollaway beds.",
        },
        fallback_answer="draft",
    )

    summary = grounding.verifier_summary(result)

    assert summary == {
        "support_level": "partial",
        "direct_answer_supported": False,
        "related_info_supported": True,
        "unsupported_claims": ["Two-bed room reservation is not stated."],
        "reason": "The source only mentions rollaway beds.",
    }
    assert "safe_final_answer" not in summary


async def test_verify_answer_accepts_partial_related_information(monkeypatch):
    captured = {}

    async def fake_complete_json(model_id, instruction, input_data=None, output_schema=None, max_retries=2, images=None):
        captured["model_id"] = model_id
        captured["input_data"] = input_data
        captured["schema"] = output_schema
        return {
            "support_level": "partial",
            "direct_answer_supported": False,
            "related_info_supported": True,
            "unsupported_claims": ["The guide does not state whether two-bed rooms can be reserved."],
            "safe_final_answer": (
                "I do not have direct information about reserving a two-bed room. "
                "Related: rollaway beds are available only in King Harbor View rooms for $25/night. [1]"
            ),
            "reason": "The source has related rollaway-bed policy but not the exact reservation policy.",
        }

    monkeypatch.setattr(structured, "complete_json", fake_complete_json)

    result = await grounding.verify_answer(
        "ollama/qwen",
        "Can I reserve a two-bed room?",
        "Yes, reserve a King Harbor View room.",
        [{"kind": "doc", "n": 1, "title": "Hotel", "text": "Rollaway beds are available only in King Harbor View rooms for $25/night."}],
    )

    assert captured["model_id"] == "ollama/qwen"
    assert captured["schema"] == grounding.ANSWER_VERIFIER_SCHEMA
    assert captured["input_data"]["question"] == "Can I reserve a two-bed room?"
    assert result["support_level"] == "partial"
    assert result["direct_answer_supported"] is False
    assert result["related_info_supported"] is True
    assert result["safe_final_answer"].startswith("I do not have direct information")


async def test_verify_answer_allows_non_source_dependent_turns(monkeypatch):
    async def fake_complete_json(model_id, instruction, input_data=None, output_schema=None, max_retries=2, images=None):
        assert "not_applicable" in output_schema["properties"]["support_level"]["enum"]
        assert "not asking a source-dependent question" in instruction
        return {
            "support_level": "not_applicable",
            "direct_answer_supported": False,
            "related_info_supported": False,
            "unsupported_claims": [],
            "safe_final_answer": "Hi. How can I help?",
            "reason": "Greeting; no source-backed factual answer is needed.",
        }

    monkeypatch.setattr(structured, "complete_json", fake_complete_json)

    result = await grounding.verify_answer(
        "ollama/qwen",
        "Hi",
        "Hi. How can I help?",
        [{"kind": "doc", "n": 1, "title": "Hotel", "text": "Checkout is at 11 AM."}],
    )

    assert result["support_level"] == "not_applicable"
    assert result["safe_final_answer"] == "Hi. How can I help?"


# --- query rewriting ---------------------------------------------------------

async def test_rewrite_query_resolves_follow_up(monkeypatch):
    from types import SimpleNamespace
    from app import model_runtime

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        assert kwargs.get("temperature") == 0
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="release date of Project Cobalt"))])

    monkeypatch.setattr(model_runtime, "acompletion", fake_acompletion)
    history = [{"role": "user", "content": "Tell me about Project Cobalt."},
               {"role": "assistant", "content": "Project Cobalt is an internal launch."}]
    out = await grounding.rewrite_query("m", history, "when does it launch?")
    assert out == "release date of Project Cobalt"


async def test_rewrite_query_without_history_returns_question():
    out = await grounding.rewrite_query("m", [], "standalone question")
    assert out == "standalone question"


async def test_rewrite_query_fails_open_on_model_error(monkeypatch):
    from app import model_runtime

    async def boom(*a, **k):
        raise RuntimeError("model down")

    monkeypatch.setattr(model_runtime, "acompletion", boom)
    history = [{"role": "user", "content": "hi"}]
    out = await grounding.rewrite_query("m", history, "what about it?")
    assert out == "what about it?"


async def test_rewrite_query_disabled_by_knob(monkeypatch):
    from app import config as app_config
    monkeypatch.setattr(app_config, "RAG_QUERY_REWRITE", False)
    history = [{"role": "user", "content": "hi"}]
    out = await grounding.rewrite_query("m", history, "what about it?")
    assert out == "what about it?"
