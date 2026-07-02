"""RAG spine — chunking, ingest counts, cosine retrieval ranking, tool wiring.

Hermetic: a deterministic fake embedder replaces the Ollama call, so these run
without a model or network. (Live end-to-end is verified separately.)"""

from fastapi.testclient import TestClient
import pytest

from app import config, db, embeddings, main, rag, tools, web


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    """Point the DB at a temp file so tests don't touch the real app.db.

    `db._connect` resolves the module-global `DB_PATH`, so patching it there
    redirects every connection while keeping the real row factory + pragmas.
    """
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "rag_test.db")
    db.init_db()


def _fake_embedder(monkeypatch):
    """Embed by keyword presence → deterministic, no network.

    Vector dims: [has 'cat', has 'dog', has 'finance']. Cosine then ranks by
    topical overlap, which is enough to assert ordering.
    """
    async def fake_embed(texts, kind="document"):
        out = []
        for t in texts:
            low = t.lower()
            out.append([
                1.0 if "cat" in low else 0.0,
                1.0 if "dog" in low else 0.0,
                1.0 if "finance" in low else 0.0,
            ])
        return out

    async def fake_embed_one(t, kind="query"):
        return (await fake_embed([t]))[0]

    monkeypatch.setattr(embeddings, "embed", fake_embed)
    monkeypatch.setattr(embeddings, "embed_one", fake_embed_one)


# --- embedding schemes / task prefixes --------------------------------------

def test_nomic_models_get_task_prefixes(monkeypatch):
    monkeypatch.setattr(config, "RAG_EMBED_MODEL", "nomic-embed-text")
    assert embeddings._prefix_for("document") == "search_document: "
    assert embeddings._prefix_for("query") == "search_query: "
    assert embeddings._prefix_for("plain") == ""
    assert embeddings.scheme() == "nomic-embed-text|prefix"


def test_non_nomic_models_get_no_prefix(monkeypatch):
    monkeypatch.setattr(config, "RAG_EMBED_MODEL", "bge-m3")
    assert embeddings._prefix_for("document") == ""
    assert embeddings._prefix_for("query") == ""
    assert embeddings.scheme() == "bge-m3|plain"


async def test_stale_scheme_docs_score_lexical_only_until_reindex(monkeypatch):
    _fake_embedder(monkeypatch)
    doc = await rag.ingest("Pets", "The cat sat quietly. " * 30)
    # Simulate a doc embedded by a different model: its vectors are incomparable.
    with db._cursor() as cur:
        cur.execute("UPDATE rag_documents SET embedding_scheme = 'other-model|plain' WHERE id = ?",
                    (doc["id"],))
    assert rag.stale_document_count() == 1
    hits = await rag.retrieve("cat", k=3)
    assert hits and hits[0]["vector_score"] == 0.0      # lexical-only
    assert hits[0]["lexical_score"] > 0

    result = await rag.reindex_all()
    assert result["reindexed"] == 1
    assert rag.stale_document_count() == 0
    hits = await rag.retrieve("cat", k=3)
    assert hits[0]["vector_score"] > 0                   # vectors comparable again


# --- chunking ---------------------------------------------------------------

def test_chunk_short_text_is_one_chunk():
    assert rag.chunk_text("hello world") == ["hello world"]


def test_chunk_long_text_overlaps_and_covers(monkeypatch):
    text = "\n\n".join(f"Paragraph {i} with some words." for i in range(40))
    chunks = rag.chunk_text(text, size=200, overlap=40)
    assert len(chunks) > 1
    assert "Paragraph 0" in chunks[0] and "Paragraph 39" in chunks[-1]


# --- ingest + retrieve ------------------------------------------------------

async def test_ingest_returns_observability_counts(monkeypatch):
    _fake_embedder(monkeypatch)
    res = await rag.ingest("Pets", "All about the cat.\n\nAlso the dog.", source="text", tags=["Pets", "pets"])
    assert res["title"] == "Pets"
    assert res["chunks"] >= 1
    assert res["dims"] == 3
    assert res["tags"] == ["pets"]
    docs = db.list_rag_documents()
    assert docs[0]["chunks"] == res["chunks"]      # listing reflects ingest
    assert docs[0]["tags"] == ["pets"]


def test_rag_endpoint_uses_first_line_as_default_title(monkeypatch):
    _fake_embedder(monkeypatch)
    resp = TestClient(main.app).post("/api/rag/documents", json={
        "text": "\n\nSecret Project Brief\nThe color is cobalt green.",
        "tags": ["project-x"],
    })
    assert resp.status_code == 200
    assert resp.json()["title"] == "Secret Project Brief"
    assert resp.json()["tags"] == ["project-x"]
    assert db.list_rag_documents()[0]["title"] == "Secret Project Brief"


def test_rag_url_can_prefer_markitdown_mcp(monkeypatch):
    _fake_embedder(monkeypatch)
    monkeypatch.setattr(web, "fetch", lambda url: {
        "url": url,
        "title": "Built in title",
        "text": "Built in cat text.",
        "truncated": False,
    })

    async def fake_markitdown(params, ctx):
        assert params["uri"] == "https://example.com/project"
        return {"is_error": False, "text": "# Converted URL\n\nThe dog project uses cobalt green.", "structured": None}

    main.tools.register(main.tools.Tool(
        name=main.MARKITDOWN_TOOL_NAME,
        description="fake markitdown",
        input_schema={"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"]},
        run=lambda _params, _ctx: {},
        run_async=fake_markitdown,
        mutates=False,
    ))
    try:
        resp = TestClient(main.app).post("/api/rag/documents", json={
            "url": "https://example.com/project",
            "converter": "markitdown",
        })
    finally:
        main.tools.REGISTRY.pop(main.MARKITDOWN_TOOL_NAME, None)

    assert resp.status_code == 200
    assert resp.json()["title"] == "Built in title"
    assert resp.json()["converter"] == "markitdown"
    hits = TestClient(main.app).post("/api/rag/search", json={"query": "dog", "k": 1})
    assert hits.status_code == 200
    assert hits.json()["results"][0]["title"] == "Built in title"


def test_rag_url_markitdown_falls_back_when_unavailable(monkeypatch):
    _fake_embedder(monkeypatch)
    main.tools.REGISTRY.pop(main.MARKITDOWN_TOOL_NAME, None)
    monkeypatch.setattr(web, "fetch", lambda url: {
        "url": url,
        "title": "Fallback URL",
        "text": "The cat fallback URL path works.",
        "truncated": False,
    })

    resp = TestClient(main.app).post("/api/rag/documents", json={
        "url": "https://example.com/fallback",
        "converter": "markitdown",
    })

    assert resp.status_code == 200
    assert resp.json()["converter"] == "built-in"
    assert "MarkItDown MCP tool is not enabled" in resp.json()["conversion_warning"]


def test_rag_url_rejects_invalid_converter(monkeypatch):
    _fake_embedder(monkeypatch)
    resp = TestClient(main.app).post("/api/rag/documents", json={
        "url": "https://example.com/project",
        "converter": "unknown",
    })

    assert resp.status_code == 400
    assert "converter must be" in resp.json()["detail"]


def test_rag_url_does_not_call_markitdown_when_safe_fetch_rejects(monkeypatch):
    _fake_embedder(monkeypatch)
    called = {"markitdown": False}

    def fake_fetch(_url):
        raise web.WebError("blocked private URL")

    async def fake_markitdown(_params, _ctx):
        called["markitdown"] = True
        return {"is_error": False, "text": "should not run", "structured": None}

    monkeypatch.setattr(web, "fetch", fake_fetch)
    main.tools.register(main.tools.Tool(
        name=main.MARKITDOWN_TOOL_NAME,
        description="fake markitdown",
        input_schema={"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"]},
        run=lambda _params, _ctx: {},
        run_async=fake_markitdown,
        mutates=False,
    ))
    try:
        resp = TestClient(main.app).post("/api/rag/documents", json={
            "url": "http://127.0.0.1/private",
            "converter": "markitdown",
        })
    finally:
        main.tools.REGISTRY.pop(main.MARKITDOWN_TOOL_NAME, None)

    assert resp.status_code == 400
    assert called["markitdown"] is False


def test_rag_file_upload_ingests_text_file_with_filename_title(monkeypatch):
    _fake_embedder(monkeypatch)
    resp = TestClient(main.app).post(
        "/api/rag/files",
        files={"file": ("project-notes.md", b"The cat project uses cobalt green.", "text/markdown")},
    )
    assert resp.status_code == 200
    assert resp.json()["title"] == "project-notes"
    docs = db.list_rag_documents()
    assert docs[0]["source"] == "project-notes.md"
    hits = TestClient(main.app).post("/api/rag/search", json={"query": "cat", "k": 1})
    assert hits.status_code == 200
    assert hits.json()["results"][0]["title"] == "project-notes"


def test_rag_file_upload_can_prefer_markitdown_mcp(monkeypatch):
    _fake_embedder(monkeypatch)

    async def fake_markitdown(params, ctx):
        assert params["uri"].startswith("file://")
        return {"is_error": False, "text": "# Converted\n\nThe dog project uses cobalt green.", "structured": None}

    main.tools.register(main.tools.Tool(
        name=main.MARKITDOWN_TOOL_NAME,
        description="fake markitdown",
        input_schema={"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"]},
        run=lambda _params, _ctx: {},
        run_async=fake_markitdown,
        mutates=False,
    ))
    try:
        resp = TestClient(main.app).post(
            "/api/rag/files",
            data={"converter": "markitdown"},
            files={"file": ("project-notes.pdf", b"%PDF fake", "application/pdf")},
        )
    finally:
        main.tools.REGISTRY.pop(main.MARKITDOWN_TOOL_NAME, None)

    assert resp.status_code == 200
    assert resp.json()["converter"] == "markitdown"
    hits = TestClient(main.app).post("/api/rag/search", json={"query": "dog", "k": 1})
    assert hits.status_code == 200
    assert hits.json()["results"][0]["title"] == "project-notes"


def test_rag_file_upload_falls_back_when_markitdown_unavailable(monkeypatch):
    _fake_embedder(monkeypatch)
    main.tools.REGISTRY.pop(main.MARKITDOWN_TOOL_NAME, None)
    resp = TestClient(main.app).post(
        "/api/rag/files",
        data={"converter": "markitdown"},
        files={"file": ("fallback.txt", b"The cat fallback path works.", "text/plain")},
    )

    assert resp.status_code == 200
    assert resp.json()["converter"] == "built-in"
    assert "MarkItDown MCP tool is not enabled" in resp.json()["conversion_warning"]


def test_rag_file_upload_rejects_unsupported_binary(monkeypatch):
    _fake_embedder(monkeypatch)
    resp = TestClient(main.app).post(
        "/api/rag/files",
        files={"file": ("blob.bin", b"\x00\x01\x02\x03" * 100, "application/octet-stream")},
    )
    assert resp.status_code == 400
    assert "not extractable" in resp.json()["detail"]


async def test_retrieve_ranks_relevant_chunk_first(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats", "The cat sat on the mat.", source="a")
    await rag.ingest("Money", "Quarterly finance report.", source="b")
    hits = await rag.retrieve("tell me about the cat", k=2)
    assert hits[0]["title"] == "Cats"              # most similar first
    assert hits[0]["score"] >= hits[-1]["score"]
    assert hits[0]["vector_score"] > 0
    assert hits[0]["lexical_score"] > 0
    assert hits[0]["source_label"] == "Cats · a"
    assert hits[0]["citation"] == "a chunk 1"
    assert "source" in hits[0] and "text" in hits[0]   # citation info present


async def test_retrieve_uses_lexical_signal_for_rare_exact_terms(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("Architecture", "General architecture notes without the release code.", source="a")
    await rag.ingest("Launch brief", "The customer launch code is ZX-991-BETA.", source="launch.md")

    hits = await rag.retrieve("ZX-991-BETA", k=5)

    assert [h["title"] for h in hits] == ["Launch brief"]
    assert hits[0]["vector_score"] == 0
    assert hits[0]["lexical_score"] > 0
    assert "exact text" in hits[0]["match_reasons"]


async def test_retrieve_uses_title_and_source_for_lexical_ranking(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("General notes", "No named token here.", source="notes.md")
    await rag.ingest("Project Cobalt", "The launch details are internal.", source="cobalt-plan.md")

    hits = await rag.retrieve("cobalt", k=5)

    assert [h["title"] for h in hits] == ["Project Cobalt"]
    assert hits[0]["lexical_score"] > 0
    assert "title" in hits[0]["match_reasons"]
    assert "file" in hits[0]["match_reasons"]


async def test_retrieve_exposes_title_file_token_match_reason(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("Project Apollo Notes", "No named token here.", source="apollo-plan.md")

    hits = await rag.retrieve("project notes", k=5)

    assert [h["title"] for h in hits] == ["Project Apollo Notes"]
    assert "title/file terms" in hits[0]["match_reasons"]


async def test_retrieve_can_be_limited_to_tags(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats", "The cat sat on the mat.", source="a", tags=["animals"])
    await rag.ingest("Money", "The cat finance budget.", source="b", tags=["finance"])

    hits = await rag.retrieve("cat", k=5, tags=["finance"])

    assert [h["title"] for h in hits] == ["Money"]


async def test_retrieve_diversifies_across_documents(monkeypatch):
    _fake_embedder(monkeypatch)
    monkeypatch.setattr(config, "RAG_CHUNK_CHARS", 90)
    monkeypatch.setattr(config, "RAG_CHUNK_OVERLAP", 0)
    await rag.ingest("Large Cat Manual", " ".join(["cat manual"] * 120), source="manual.md")
    await rag.ingest("Short Cat Note", "cat note with exact project detail", source="note.md")

    hits = await rag.retrieve("cat", k=3)

    assert hits[0]["title"] == "Large Cat Manual"
    assert hits[1]["title"] == "Short Cat Note"
    assert hits[1]["rerank_score"] <= hits[1]["score"]


def test_rag_tag_endpoints_retag_document(monkeypatch):
    _fake_embedder(monkeypatch)
    client = TestClient(main.app)
    created = client.post("/api/rag/documents", json={
        "title": "Cats",
        "text": "The cat sat on the mat.",
        "tags": ["animals"],
    }).json()

    tags = client.get("/api/rag/tags")
    assert tags.status_code == 200
    assert tags.json()["tags"][0]["name"] == "animals"

    retag = client.put(f"/api/rag/documents/{created['id']}/tags", json={"tags": ["project-x", "research"]})
    assert retag.status_code == 200
    assert retag.json()["tags"] == ["project-x", "research"]
    assert db.list_rag_documents()[0]["tags"] == ["project-x", "research"]
    assert [t["name"] for t in db.list_rag_tags()] == ["project-x", "research"]


async def test_deleting_document_removes_orphan_tags(monkeypatch):
    _fake_embedder(monkeypatch)
    created = await rag.ingest("Cats", "The cat sat on the mat.", source="a", tags=["animals"])

    db.delete_rag_document(created["id"])

    assert db.list_rag_tags() == []


async def test_retrieve_empty_when_nothing_ingested(monkeypatch):
    _fake_embedder(monkeypatch)
    assert await rag.retrieve("anything") == []


# --- tool wiring ------------------------------------------------------------

def test_rag_search_tool_registered():
    assert tools.get("rag_search") is not None
    assert tools.get("rag_search").mutates is False


async def test_rag_search_tool_accepts_tag_scope(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats", "The cat sat on the mat.", source="a", tags=["animals"])
    await rag.ingest("Money", "The cat finance budget.", source="b", tags=["finance"])
    tool = tools.get("rag_search")

    out = await tools.run_tool(tool, {"query": "cat", "tags": ["finance"]}, tools.ToolContext())

    assert [h["title"] for h in out["results"]] == ["Money"]


# --- indexed candidate narrowing (FTS5 + sqlite-vec) -------------------------

async def test_indexed_retrieval_matches_full_scan(monkeypatch):
    """Force the index path (scan limit 0) and check the same top hit wins."""
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats", "The cat sat on the mat.", source="cats.md")
    await rag.ingest("Money", "Quarterly finance report about budgets.", source="money.md")
    await rag.ingest("Dogs", "The dog barked at dawn.", source="dogs.md")

    full = await rag.retrieve("tell me about the cat", k=2)

    monkeypatch.setattr(config, "RAG_SCAN_LIMIT", 0)
    narrowed = await rag.retrieve("tell me about the cat", k=2)

    assert narrowed and narrowed[0]["title"] == full[0]["title"] == "Cats"


async def test_indexed_retrieval_respects_tag_scope(monkeypatch):
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats A", "The cat sat on the mat.", source="a", tags=["animals"])
    await rag.ingest("Cats B", "The cat chased finance spreadsheets.", source="b", tags=["finance"])

    monkeypatch.setattr(config, "RAG_SCAN_LIMIT", 0)
    hits = await rag.retrieve("cat", k=5, tags=["finance"])
    assert hits and all(h["title"] == "Cats B" for h in hits)


async def test_deleting_document_cleans_indexes(monkeypatch):
    _fake_embedder(monkeypatch)
    doc = await rag.ingest("Cats", "The cat sat on the mat.", source="a")
    db.delete_rag_document(doc["id"])
    assert db.rag_candidate_ids(None, ["cat"], limit=10) == set()


def test_fts_backfill_covers_preexisting_chunks(monkeypatch):
    # Rows inserted behind the index's back are picked up by init_db's backfill.
    with db._cursor() as cur:
        cur.execute("INSERT INTO rag_documents(title, source, embedding_scheme, created_at) "
                    "VALUES('Legacy', 'legacy.md', '', 0)")
        doc_id = cur.lastrowid
        cur.execute("INSERT INTO rag_chunks(doc_id, ordinal, text, embedding, dims) "
                    "VALUES(?, 0, 'legacy zebra text', '[1.0]', 1)", (doc_id,))
    db.init_db()
    assert db.rag_candidate_ids(None, ["zebra"], limit=10) != set()


# --- contextual retrieval (opt-in) -------------------------------------------

async def test_contextual_ingest_embeds_and_indexes_context(monkeypatch):
    from types import SimpleNamespace
    from app import model_runtime

    embedded: list[str] = []

    async def fake_embed(texts, kind="document"):
        embedded.extend(texts)
        return [[1.0, 0.0, 0.0] for _ in texts]

    async def fake_embed_one(t, kind="query"):
        return [1.0, 0.0, 0.0]

    monkeypatch.setattr(embeddings, "embed", fake_embed)
    monkeypatch.setattr(embeddings, "embed_one", fake_embed_one)

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="This chunk covers the zebra migration section of the wildlife report."))])

    monkeypatch.setattr(model_runtime, "acompletion", fake_acompletion)

    res = await rag.ingest("Wildlife", "The animals crossed the river.",
                           context_model="ollama/ctx-model")
    assert res["contextualized"] == 1
    # The embedded text carries the generated context; the stored text doesn't.
    assert any("zebra migration" in t for t in embedded)
    hits = await rag.retrieve("zebra migration report", k=1)
    assert hits and hits[0]["text"] == "The animals crossed the river."
    assert "zebra migration" in hits[0]["context"]
    assert hits[0]["lexical_score"] > 0          # context is lexically searchable


async def test_contextual_ingest_survives_model_failure(monkeypatch):
    from app import model_runtime
    _fake_embedder(monkeypatch)

    async def boom(*a, **k):
        raise RuntimeError("model down")

    monkeypatch.setattr(model_runtime, "acompletion", boom)
    res = await rag.ingest("Pets", "The cat sat.", context_model="ollama/ctx-model")
    assert res["contextualized"] == 0            # degraded, not failed
    hits = await rag.retrieve("cat", k=1)
    assert hits and hits[0]["context"] is None


def test_contextual_ingest_endpoint_requires_a_model(monkeypatch):
    _fake_embedder(monkeypatch)
    monkeypatch.setattr(config, "RAG_CONTEXT_MODEL", "")
    resp = TestClient(main.app).post("/api/rag/documents", json={
        "text": "some text", "contextualize": True,
    })
    assert resp.status_code == 400
    assert "context_model" in resp.json()["detail"]


# --- LLM reranker + runtime RAG model settings --------------------------------

async def test_llm_rerank_blends_scores_and_reorders(monkeypatch):
    from app import structured
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats", "The cat sat on the mat.", source="a")
    await rag.ingest("Dogs", "The dog and the cat played.", source="b")

    async def fake_complete_json(model_id, instruction, input_data=None, output_schema=None, max_retries=2, images=None):
        # Score the LAST passage highest regardless of hybrid order.
        n = len(input_data)
        return {"scores": [1] * (n - 1) + [10]}

    monkeypatch.setattr(structured, "complete_json", fake_complete_json)
    baseline = await rag.retrieve("cat", k=2)
    reranked = await rag.retrieve("cat", k=2, rerank="ollama/judge")
    assert [h["title"] for h in baseline] != [h["title"] for h in reranked] or \
        reranked[0].get("llm_score") is not None
    assert all("llm_score" in h for h in reranked)


async def test_llm_rerank_fails_open(monkeypatch):
    from app import structured
    _fake_embedder(monkeypatch)
    await rag.ingest("Cats", "The cat sat on the mat.", source="a")
    await rag.ingest("Dogs", "The dog barked.", source="b")

    async def boom(*a, **k):
        raise ValueError("no json")

    monkeypatch.setattr(structured, "complete_json", boom)
    hits = await rag.retrieve("cat", k=2, rerank="ollama/judge")
    assert hits and hits[0]["title"] == "Cats"          # hybrid order kept


def test_settings_roundtrip_rag_models(monkeypatch):
    client = TestClient(main.app)
    res = client.put("/api/settings", json={
        "rag_embed_model": "bge-m3",
        "rag_rerank_model": "ollama/judge",
        "rag_context_model": "ollama/ctx",
    })
    assert res.status_code == 200
    body = res.json()
    assert body["rag_embed_model"] == "bge-m3"
    assert body["rag_rerank_model"] == "ollama/judge"
    assert body["rag_context_model"] == "ollama/ctx"
    assert embeddings.scheme() == "bge-m3|plain"        # scheme follows the setting

    res = client.put("/api/settings", json={"rag_embed_model": "", "rag_rerank_model": "", "rag_context_model": ""})
    assert res.json()["rag_embed_model"] == config.RAG_EMBED_MODEL
