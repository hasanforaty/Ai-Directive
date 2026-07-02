"""Embedded website chat routes."""

from pathlib import Path

from fastapi.testclient import TestClient

from app import db, embeds, gateway, main


class _UsageEv:
    type, source, text = "status", "ollama/qwen", ""
    data = {"phase": "provider_usage", "usage": {"input_tokens": 5, "output_tokens": 4, "total_tokens": 9}}


class _TokenEv:
    type, source, text, data = "token", "ollama/qwen", "hotel answer", {}


class _DoneEv:
    type, source, text, data = "done", "ollama/qwen", "", {}


def _fresh_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "embed-chat.db")
    main.EMBED_RATE_WINDOWS.clear()
    db.init_db()


def _gateway_connection():
    return gateway.create_connection(
        name="Hotel support route",
        api_style="openai",
        model_alias="hotel-support",
        route_type="chat",
        route_config={"model_id": "ollama/qwen", "use_docs": True, "doc_tags": ["hotel-demo"], "strict_grounding": False},
    )["connection"]


def test_embed_chat_create_returns_key_once_and_safe_rows(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = _gateway_connection()

    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["http://localhost:5173/path", "https://example.com/"],
        widget_config={"title": "Hotel concierge"},
        limits={"max_messages": 8},
    )

    assert created["key"].startswith(embeds.TOKEN_PREFIX)
    chat = created["chat"]
    assert chat["connection_id"] == connection["id"]
    assert chat["allowed_origins"] == ["http://localhost:5173", "https://example.com"]
    assert chat["public_key_configured"] is True
    assert "public_key_hash" not in chat

    listed = db.list_embed_chats()
    assert len(listed) == 1
    assert listed[0]["connection_name"] == "Hotel support route"
    assert "public_key_hash" not in listed[0]
    assert embeds.authenticate_key(created["key"])["id"] == chat["id"]


def test_embed_chat_public_endpoint_rejects_bad_key_and_origin(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = _gateway_connection()
    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["https://allowed.example"],
    )

    with TestClient(main.app) as client:
        wrong_key = client.post("/api/embed/chat", json={"key": "embed_wrong", "messages": [{"role": "user", "content": "Hi"}]})
        wrong_origin = client.post(
            "/api/embed/chat",
            json={
                "key": created["key"],
                "parent_origin": "https://blocked.example",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )

    assert wrong_key.status_code == 401
    assert wrong_origin.status_code == 403


def test_embed_chat_public_endpoint_runs_bound_gateway_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = _gateway_connection()
    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["http://localhost:5173"],
        widget_config={"directive": "Answer only from hotel policy."},
        limits={"max_messages": 4},
    )
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            captured["model_id"] = req.model_id
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/embed/chat",
            json={
                "key": created["key"],
                "parent_origin": "http://localhost:5173",
                "messages": [{"role": "user", "content": "What time is checkout?"}],
            },
        )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["response"] == "hotel answer"
    assert payload["usage"] == {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}
    assert payload["event"]["status"] == "ok"
    assert payload["event"]["usage"]["embed_chat_id"] == created["chat"]["id"]
    assert captured["model_id"] == "ollama/qwen"
    assert captured["messages"][:2] == [
        {"role": "system", "content": "Answer only from hotel policy."},
        {"role": "user", "content": "What time is checkout?"},
    ]


def test_embed_chat_returns_strict_grounding_metadata(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = gateway.create_connection(
        name="Hotel support route",
        api_style="openai",
        model_alias="hotel-support",
        route_type="chat",
        route_config={
            "model_id": "ollama/qwen",
            "use_docs": True,
            "doc_tags": ["hotel-demo"],
            "grounding_verifier_mode": "strict",
            "grounding_verifier_model": "ollama/verifier",
        },
    )["connection"]
    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["http://localhost:5173"],
        limits={"retain_transcripts": True},
    )

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        return (
            "Use retrieved context.\n\nFrom your documents tagged hotel-demo:\n[1] Hotel: Rollaway beds are available only in King Harbor View rooms for $25/night.",
            [{"kind": "doc", "n": 1, "title": "Hotel", "source": "guide", "text": "Rollaway beds are available only in King Harbor View rooms for $25/night.", "tags": doc_tags}],
        )

    class _FakePattern:
        async def stream(self, req):
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    async def fake_verify(model_id, question, draft_answer, sources):
        return {
            "support_level": "partial",
            "direct_answer_supported": False,
            "related_info_supported": True,
            "unsupported_claims": ["Two-bed room reservation is not in the guide."],
            "safe_final_answer": "I do not have direct information about reserving a two-bed room. Related: rollaway beds are available. [1]",
            "reason": "Only related rollaway-bed facts were retrieved.",
        }

    monkeypatch.setattr(main.grounding, "gather", fake_gather)
    monkeypatch.setattr(main.grounding, "verify_answer", fake_verify)
    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/embed/chat",
            json={
                "key": created["key"],
                "parent_origin": "http://localhost:5173",
                "session_id": "session_grounding_1",
                "messages": [{"role": "user", "content": "Can I reserve a two-bed room?"}],
            },
        )
        listed = client.get(f"/api/embed/chats/{created['chat']['id']}/transcripts")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["response"].startswith("I do not have direct information")
    assert payload["grounding_verifier"]["support_level"] == "partial"
    assert payload["event"]["usage"]["grounding_verifier"]["support_level"] == "partial"
    transcript = listed.json()["transcripts"][0]
    assert transcript["assistant_response"].startswith("I do not have direct information")
    assert transcript["usage"]["grounding_verifier"]["support_level"] == "partial"


def test_embed_chat_does_not_force_sources_for_greeting(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = gateway.create_connection(
        name="Hotel support route",
        api_style="openai",
        model_alias="hotel-support",
        route_type="chat",
        route_config={
            "model_id": "ollama/qwen",
            "use_docs": True,
            "doc_tags": ["hotel-demo"],
            "grounding_verifier_mode": "auto",
            "grounding_verifier_model": "ollama/verifier",
        },
    )["connection"]
    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["http://localhost:5173"],
    )

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        return (
            "Use retrieved context.\n\nFrom your documents tagged hotel-demo:\n[1] Hotel: Checkout is at 11 AM.",
            [{"kind": "doc", "n": 1, "title": "Hotel", "source": "guide", "text": "Checkout is at 11 AM.", "tags": doc_tags}],
        )

    class _FakePattern:
        async def stream(self, req):
            yield _UsageEv()
            yield type("GreetingEv", (), {"type": "token", "source": "ollama/qwen", "text": "Hi. How can I help?", "data": {}})()
            yield _DoneEv()

    async def fake_verify(model_id, question, draft_answer, sources):
        raise AssertionError("auto verifier should skip the second model call for greetings")

    monkeypatch.setattr(main.grounding, "gather", fake_gather)
    monkeypatch.setattr(main.grounding, "verify_answer", fake_verify)
    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/embed/chat",
            json={
                "key": created["key"],
                "parent_origin": "http://localhost:5173",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["response"] == "Hi. How can I help?"
    assert "not available in the sources" not in payload["response"]
    assert payload["grounding_verifier"]["support_level"] == "not_applicable"


def test_embed_chat_enforces_per_session_rate_limit(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = _gateway_connection()
    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["http://localhost:5173"],
        limits={"max_calls_per_minute": 1},
    )

    class _FakePattern:
        async def stream(self, req):
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    body = {
        "key": created["key"],
        "parent_origin": "http://localhost:5173",
        "session_id": "session_rate_limit_1",
        "messages": [{"role": "user", "content": "What time is checkout?"}],
    }
    with TestClient(main.app) as client:
        first = client.post("/api/embed/chat", json=body)
        second = client.post("/api/embed/chat", json=body)

    assert first.status_code == 200
    assert second.status_code == 400
    assert "too many requests" in second.json()["detail"]


def test_embed_chat_retains_and_prunes_transcripts_when_enabled(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    connection = _gateway_connection()
    created = embeds.create_chat(
        name="Website chat",
        connection_id=connection["id"],
        allowed_origins=["http://localhost:5173"],
        limits={"retain_transcripts": True, "max_transcript_rows": 1, "max_transcript_storage_kb": 64},
    )

    class _FakePattern:
        async def stream(self, req):
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        first = client.post(
            "/api/embed/chat",
            json={
                "key": created["key"],
                "parent_origin": "http://localhost:5173",
                "session_id": "session_transcript_1",
                "messages": [{"role": "user", "content": "First question token=secret123456"}],
            },
        )
        second = client.post(
            "/api/embed/chat",
            json={
                "key": created["key"],
                "parent_origin": "http://localhost:5173",
                "session_id": "session_transcript_2",
                "messages": [{"role": "user", "content": "Second question"}],
            },
        )
        listed = client.get(f"/api/embed/chats/{created['chat']['id']}/transcripts")
        cleared = client.delete(f"/api/embed/chats/{created['chat']['id']}/transcripts")

    assert first.status_code == 200
    assert second.status_code == 200
    assert listed.status_code == 200
    payload = listed.json()
    assert payload["count"] == 1
    assert len(payload["transcripts"]) == 1
    transcript = payload["transcripts"][0]
    assert transcript["status"] == "ok"
    assert transcript["user_message"] == "Second question"
    assert transcript["assistant_response"] == "hotel answer"
    assert transcript["origin"] == "http://localhost:5173"
    assert transcript["usage"]["event_id"]
    assert "secret123456" not in str(payload)
    assert cleared.status_code == 200
    assert cleared.json()["deleted"] == 1
    assert db.count_embed_chat_transcripts(created["chat"]["id"]) == 0


def test_embed_widget_assets_are_served(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    with TestClient(main.app) as client:
        script = client.get("/embed/widget.js")
        frame = client.get("/embed/frame?key=embed_demo&title=Demo")

    assert script.status_code == 200
    assert "data-aidir-key" in script.text
    assert "data-accent-color" in script.text
    assert "data-button-label" in script.text
    assert frame.status_code == 200
    assert "Demo" in frame.text
    assert "Sources used" in frame.text
    assert "--accent" in frame.text
    assert "session_id: sessionId()" in frame.text
    assert "'] ' +" not in frame.text
