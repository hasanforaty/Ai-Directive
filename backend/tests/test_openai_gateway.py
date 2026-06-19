"""OpenAI-compatible Connection Control gateway endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app import db, gateway, main


class _TokenEv:
    type, source, text, data = "token", "ollama/qwen", "hello", {}


class _DoneEv:
    type, source, text, data = "done", "ollama/qwen", "", {}


class _UsageEv:
    type, source, text = "status", "ollama/qwen", ""
    data = {"phase": "provider_usage", "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}}


class _ErrorEv:
    type, source, text, data = "error", "ollama/qwen", "upstream broke token=secret123456", {}


def _fresh_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "gateway-openai.db")
    db.init_db()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _connection(**kwargs):
    params = {
        "name": "Gateway chat",
        "api_style": "openai",
        "model_alias": "aidir-chat",
        "route_type": "chat",
        "route_config": {"model_id": "ollama/qwen"},
    }
    params.update(kwargs)
    return gateway.create_connection(**params)


def test_openai_models_requires_gateway_token(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    with TestClient(main.app) as client:
        missing = client.get("/v1/models")
        wrong = client.get("/v1/models", headers=_headers("wrong"))

    assert missing.status_code == 401
    assert missing.json()["error"]["type"] == "authentication_error"
    assert wrong.status_code == 401


def test_openai_models_returns_only_token_alias(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()
    _connection(name="Other", model_alias="other-alias")

    with TestClient(main.app) as client:
        resp = client.get("/v1/models", headers=_headers(created["token"]))

    assert resp.status_code == 200
    assert resp.json()["data"] == [
        {"id": "aidir-chat", "object": "model", "created": 0, "owned_by": "ai-directive"}
    ]


def test_openai_chat_completion_runs_single_chat_and_records_event(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            captured["model_id"] = req.model_id
            captured["options"] = req.options
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={
                "model": "aidir-chat",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["object"] == "chat.completion"
    assert payload["model"] == "aidir-chat"
    assert payload["choices"][0]["message"] == {"role": "assistant", "content": "hello"}
    assert payload["usage"] == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    assert captured == {
        "messages": [{"role": "user", "content": "Hi"}],
        "model_id": "ollama/qwen",
        "options": {},
    }
    events = db.list_api_connection_events()
    assert len(events) == 1
    assert events[0]["status"] == "ok"
    assert events[0]["model_alias"] == "aidir-chat"
    assert events[0]["usage"]["total_tokens"] == 10
    assert "Hi" not in str(events[0])


def test_openai_chat_completion_rejects_alias_mismatch(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "other-alias", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 401
    assert "model alias" in resp.json()["error"]["message"]


def test_openai_chat_completion_rejects_streaming_and_audits(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "stream": True, "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "unsupported_streaming"
    events = db.list_api_connection_events()
    assert events[0]["status"] == "error"
    assert "streaming" in events[0]["error"]


def test_openai_chat_completion_rejects_non_chat_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_type="council", route_config={"model_id": "ollama/qwen"})

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 400
    assert "not chat" in resp.json()["error"]["message"]
    events = db.list_api_connection_events()
    assert events[0]["status"] == "error"


def test_openai_chat_completion_records_redacted_route_errors(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()

    class _FakePattern:
        async def stream(self, req):
            yield _ErrorEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 502
    events = db.list_api_connection_events()
    assert events[0]["status"] == "error"
    assert "secret123456" not in events[0]["error"]
    assert "[REDACTED]" in events[0]["error"]
