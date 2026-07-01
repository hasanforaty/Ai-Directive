"""Grounded-chat context assembly (mocked retrievers — no model/network)."""

from app import grounding, rag, web


def test_docs_only_builds_block_and_sources(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda q, k=None, tags=None: [
        {"title": "Doc A", "source": "a", "score": 0.9, "text": "alpha", "doc_id": 1, "ordinal": 0},
        {"title": "Doc B", "source": "b", "score": 0.8, "text": "beta", "doc_id": 2, "ordinal": 0},
    ])
    block, sources = grounding.gather("q", use_web=False, use_docs=True)
    assert "From your documents" in block and "[1] Doc A: alpha" in block
    assert [s["kind"] for s in sources] == ["doc", "doc"]
    assert sources[0]["n"] == 1 and sources[1]["n"] == 2
    assert "do not append a standalone References" in block
    assert "does not contain enough information" in block
    assert "Do not infer unstated policies" in block
    assert "Answer the exact question first" in block
    assert "not a direct answer" in block


def test_docs_grounding_passes_tag_scope(monkeypatch):
    seen = {}

    def fake_retrieve(q, k=None, tags=None):
        seen["tags"] = tags
        return [{"title": "Doc A", "source": "a", "score": 0.9, "text": "alpha", "doc_id": 1, "ordinal": 0}]

    monkeypatch.setattr(rag, "retrieve", fake_retrieve)

    block, sources = grounding.gather("q", use_web=False, use_docs=True, doc_tags=["project-x"])

    assert seen["tags"] == ["project-x"]
    assert "tagged project-x" in block
    assert sources[0]["tags"] == ["project-x"]


def test_web_and_docs_numbering_continues(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda q, k=None, tags=None: [
        {"title": "Doc A", "source": "a", "score": 0.9, "text": "alpha", "doc_id": 1, "ordinal": 0}])
    monkeypatch.setattr(web, "search", lambda q, k=5: [
        {"title": "Web X", "url": "https://x.test", "snippet": "xx"}])
    block, sources = grounding.gather("q", use_web=True, use_docs=True)
    assert [s["kind"] for s in sources] == ["doc", "web"]
    assert sources[1]["n"] == 2                         # web continues after the doc
    assert "[2] Web X (https://x.test)" in block
    assert "copy it exactly from the retrieved source" in block


def test_web_fetch_builds_block_and_sources(monkeypatch):
    monkeypatch.setattr(web, "fetch", lambda url: {
        "title": "Fetched Page",
        "url": "https://example.test/final",
        "text": "Fetched alpha body",
        "truncated": False,
    })

    block, sources = grounding.gather("q", use_web=False, use_docs=False, fetch_urls=["https://example.test"])

    assert "Fetched web pages" in block
    assert "[1] Fetched Page (https://example.test/final): Fetched alpha body" in block
    assert sources[0]["kind"] == "web"
    assert sources[0]["fetched"] is True


def test_web_failure_degrades_to_error_source(monkeypatch):
    def boom(*a, **k):
        raise web.WebError("no search provider configured")
    monkeypatch.setattr(web, "search", boom)
    block, sources = grounding.gather("q", use_web=True, use_docs=False)
    assert block == ""                                 # nothing retrieved
    assert sources[0]["kind"] == "error" and "provider" in sources[0]["text"]
    assert "Web search failed" in grounding.web_failure_message(sources)


def test_web_empty_results_gets_failure_source(monkeypatch):
    monkeypatch.setattr(web, "search", lambda q, k=5: [])
    block, sources = grounding.gather("q", use_web=True, use_docs=False)
    assert block == ""
    assert sources[0]["kind"] == "error"
    assert "no results" in sources[0]["title"].lower()
    assert "no results" in grounding.web_failure_message(sources).lower()


def test_nothing_requested_is_empty():
    block, sources = grounding.gather("q", use_web=False, use_docs=False)
    assert block == "" and sources == []
