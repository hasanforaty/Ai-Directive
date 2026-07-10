"""Anthropic-compatible /v1/messages adapter."""

from fastapi.testclient import TestClient

from app import config, db, gateway, main


class _TokenEv:
    type, source, text, data = "token", "ollama/qwen", "hello", {}


class _DoneEv:
    type, source, text, data = "done", "ollama/qwen", "", {}


def _headers(token: str = "compat-token") -> dict[str, str]:
    return {"x-api-key": token}


def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "anthropic-gateway.db")
    db.init_db()


async def _models():
    return [
        {"id": "ollama/qwen", "provider": "ollama", "type": "local", "available": True, "chat": True},
        {"id": "openrouter/openrouter/free", "provider": "openrouter", "type": "cloud", "available": True, "chat": True},
    ]


def test_anthropic_messages_requires_configured_token(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")

    with TestClient(main.app) as client:
        resp = client.post("/v1/messages", json={"model": "ollama/qwen", "messages": [{"role": "user", "content": "hi"}]})

    assert resp.status_code == 503


def test_anthropic_messages_rejects_wrong_token(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "compat-token")

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers=_headers("wrong"),
            json={"model": "ollama/qwen", "messages": [{"role": "user", "content": "hi"}]},
        )

    assert resp.status_code == 401


def test_anthropic_messages_rejects_cloud_model_by_default(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "compat-token")
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_ALLOW_CLOUD", False)
    monkeypatch.setattr(main.registry, "list_models", _models)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers=_headers(),
            json={"model": "openrouter/openrouter/free", "messages": [{"role": "user", "content": "hi"}]},
        )

    assert resp.status_code == 400
    assert "local Ollama" in resp.text


def test_anthropic_messages_maps_text_blocks_to_single_chat(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "compat-token")
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_ALLOW_CLOUD", False)
    monkeypatch.setattr(main.registry, "list_models", _models)
    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            captured["model_id"] = req.model_id
            captured["options"] = req.options
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers=_headers(),
            json={
                "model": "ollama/qwen",
                "system": "Be brief.",
                "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}],
            },
        )

    assert resp.status_code == 200
    assert resp.json()["content"] == [{"type": "text", "text": "hello"}]
    assert captured == {
        "messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}],
        "model_id": "ollama/qwen",
        "options": {},
    }


def test_anthropic_messages_streams_anthropic_sse(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "compat-token")
    monkeypatch.setattr(main.registry, "list_models", _models)

    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers={"Authorization": "Bearer compat-token"},
            json={"model": "ollama/qwen", "stream": True, "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 200
    assert "event: message_start" in resp.text
    assert "event: content_block_delta" in resp.text
    assert '"text": "hello"' in resp.text
    assert "event: message_stop" in resp.text


def test_anthropic_messages_accepts_gateway_token(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")
    created = gateway.create_connection(
        name="Anthropic route",
        api_style="anthropic",
        model_alias="aidir-anthropic",
        route_type="chat",
        route_config={"model_id": "ollama/qwen"},
    )

    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers={"Authorization": f"Bearer {created['token']}"},
            json={"model": "aidir-anthropic", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["model"] == "aidir-anthropic"
    assert resp.json()["content"] == [{"type": "text", "text": "hello"}]
    events = db.list_api_connection_events()
    assert events[0]["status"] == "ok"
    assert events[0]["model_alias"] == "aidir-anthropic"


def test_anthropic_gateway_forwards_base64_image_when_allowed(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")
    created = gateway.create_connection(
        name="Anthropic route", api_style="anthropic", model_alias="aidir-anthropic",
        route_type="chat", route_config={"model_id": "ollama/qwen", "allow_images": True},
    )
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _TokenEv()
            yield _DoneEv()

    async def _vision(_model_id):
        return True

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)
    monkeypatch.setattr(main, "_model_is_vision", _vision)
    b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers={"Authorization": f"Bearer {created['token']}"},
            json={"model": "aidir-anthropic", "messages": [{"role": "user", "content": [
                {"type": "text", "text": "describe"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
            ]}]},
        )

    assert resp.status_code == 200
    content = captured["messages"][-1]["content"]
    assert isinstance(content, list)
    assert {"type": "text", "text": "describe"} in content
    assert any(p.get("type") == "image_url" and p["image_url"]["url"] == f"data:image/png;base64,{b64}" for p in content)


def _document_capture(monkeypatch, route_config):
    created = gateway.create_connection(
        name="Anthropic route", api_style="anthropic", model_alias="aidir-anthropic",
        route_type="chat", route_config=route_config,
    )
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)
    import base64
    b64 = base64.b64encode(b"The launch code is ZULU-9.").decode()
    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers={"Authorization": f"Bearer {created['token']}"},
            json={"model": "aidir-anthropic", "messages": [{"role": "user", "content": [
                {"type": "text", "text": "What is the code?"},
                {"type": "document", "source": {"type": "base64", "media_type": "text/plain", "data": b64}},
            ]}]},
        )
    return resp, captured


def test_anthropic_gateway_extracts_document_when_allowed(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")
    resp, captured = _document_capture(monkeypatch, {"model_id": "ollama/qwen", "allow_files": True})
    assert resp.status_code == 200
    content = captured["messages"][-1]["content"]
    assert isinstance(content, str)
    assert "The launch code is ZULU-9." in content   # extracted doc text injected
    assert "What is the code?" in content             # original user text kept


def test_anthropic_gateway_drops_document_when_not_opted_in(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")
    resp, captured = _document_capture(monkeypatch, {"model_id": "ollama/qwen"})   # no allow_files
    assert resp.status_code == 200
    assert captured["messages"][-1]["content"] == "What is the code?"   # document dropped


def test_anthropic_messages_gateway_streams_sse(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")
    created = gateway.create_connection(
        name="Anthropic route",
        api_style="both",
        model_alias="aidir-anthropic",
        route_type="chat",
        route_config={"model_id": "ollama/qwen"},
    )

    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages",
            headers={"x-api-key": created["token"]},
            json={"model": "aidir-anthropic", "stream": True, "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 200
    assert "event: message_start" in resp.text
    assert "event: content_block_delta" in resp.text
    assert '"text": "hello"' in resp.text
    assert "event: message_stop" in resp.text


def test_anthropic_count_tokens_accepts_legacy_token(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "compat-token")
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_ALLOW_CLOUD", False)
    monkeypatch.setattr(main.registry, "list_models", _models)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages/count_tokens",
            headers=_headers(),
            json={
                "model": "ollama/qwen",
                "system": "Be brief.",
                "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi there"}]}],
            },
        )

    assert resp.status_code == 200
    assert resp.json()["input_tokens"] > 0


def test_anthropic_count_tokens_accepts_gateway_token(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "ANTHROPIC_COMPAT_TOKEN", "")
    created = gateway.create_connection(
        name="Anthropic route",
        api_style="both",
        model_alias="aidir-anthropic",
        route_type="chat",
        route_config={"model_id": "ollama/qwen"},
    )

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/messages/count_tokens",
            headers={"Authorization": f"Bearer {created['token']}"},
            json={"model": "aidir-anthropic", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["input_tokens"] > 0
