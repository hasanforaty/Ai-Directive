"""Remote node-serving API contract."""

import json

from fastapi.testclient import TestClient

from app import config, db, main, secret_store


class _Ev:
    type, source, text, data = "token", "ollama/x", "hello", {"n": 1}


def _auth(token: str = "node-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _sse_events(text: str) -> list[dict]:
    return [
        json.loads(frame.removeprefix("data: "))
        for frame in text.strip().split("\n\n")
        if frame.startswith("data: ")
    ]


def test_node_routes_require_configured_token(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "")
    monkeypatch.setattr(main.db, "get_setting", lambda key, default=None: default)
    with TestClient(main.app) as client:
        resp = client.get("/api/node/health")

    assert resp.status_code == 503
    assert "not configured" in resp.text


def test_node_routes_accept_settings_managed_token(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "")
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test-secret")
    ciphertext = secret_store.encrypt_secret("stored-node-token")
    monkeypatch.setattr(
        main.db,
        "get_setting",
        lambda key, default=None: ciphertext if key == main.NODE_SERVING_TOKEN_KEY else default,
    )

    with TestClient(main.app) as client:
        resp = client.get("/api/node/health", headers=_auth("stored-node-token"))

    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_node_serving_token_can_be_generated_once_from_settings(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "")
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test-secret")
    settings: dict[str, str] = {}
    monkeypatch.setattr(main.db, "get_setting", lambda key, default=None: settings.get(key, default))
    monkeypatch.setattr(main.db, "set_setting", lambda key, value: settings.__setitem__(key, value))

    with TestClient(main.app) as client:
        generated = client.post("/api/settings/node-serving/token")
        token = generated.json()["token"]
        health = client.get("/api/node/health", headers=_auth(token))

    assert generated.status_code == 200
    assert generated.json()["info"]["configured"] is True
    assert generated.json()["info"]["token_source"] == "encrypted"
    assert token
    assert health.status_code == 200


def test_node_routes_reject_missing_or_wrong_token(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "node-token")
    with TestClient(main.app) as client:
        missing = client.get("/api/node/health")
        wrong = client.get("/api/node/health", headers=_auth("wrong"))

    assert missing.status_code == 401
    assert wrong.status_code == 401


def test_node_health_returns_identity(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "node-token")
    monkeypatch.setattr(config, "NODE_ID", "Studio Mac")
    monkeypatch.setattr(config, "NODE_NAME", "Studio Mac")

    with TestClient(main.app) as client:
        resp = client.get("/api/node/health", headers=_auth())

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["node"]["id"] == "studio-mac"
    assert body["node"]["name"] == "Studio Mac"
    assert body["node"]["protocol_version"] == config.NODE_PROTOCOL_VERSION


def test_node_serving_info_warns_for_loopback(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "node-token")

    with TestClient(main.app, base_url="http://localhost:8000") as client:
        resp = client.get("/api/settings/node-serving")

    assert resp.status_code == 200
    assert any("--host 0.0.0.0" in warning for warning in resp.json()["serving_warnings"])


async def test_node_models_lists_only_chat_capable_node_local_models(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "node-token")

    async def fake_models():
        return [
            {"id": "ollama/qwen", "label": "qwen", "provider": "ollama", "type": "local", "available": True, "chat": True},
            {"id": "ollama/embed", "label": "embed", "provider": "ollama", "type": "local", "available": True, "chat": False},
            {"id": "ollama/down", "label": "down", "provider": "ollama", "type": "local", "available": False, "chat": True},
            {"id": "remote/studio/ollama/qwen", "label": "qwen", "provider": "remote:studio", "type": "cloud", "available": True, "chat": True},
        ]

    monkeypatch.setattr(main.registry, "list_models", fake_models)
    with TestClient(main.app) as client:
        resp = client.get("/api/node/models", headers=_auth())

    assert resp.status_code == 200
    assert [m["id"] for m in resp.json()["models"]] == ["ollama/qwen"]


def test_node_complete_rejects_remote_model_ids(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "node-token")
    with TestClient(main.app) as client:
        resp = client.post(
            "/api/node/complete",
            headers=_auth(),
            json={"messages": [{"role": "user", "content": "hi"}], "model_id": "remote/studio/ollama/qwen"},
        )

    assert resp.status_code == 400
    assert "node-local model id" in resp.text


def test_node_complete_streams_single_chat_without_options(monkeypatch):
    monkeypatch.setattr(config, "NODE_TOKEN", "node-token")
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            captured["model_id"] = req.model_id
            captured["options"] = req.options
            yield _Ev()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/node/complete",
            headers=_auth(),
            json={"messages": [{"role": "user", "content": "hi"}], "model_id": "ollama/qwen"},
    )

    assert resp.status_code == 200
    events = _sse_events(resp.text)
    assert events[0] == {"type": "token", "source": "ollama/x", "text": "hello", "data": {"n": 1}}
    assert events[1]["type"] == "status"
    assert events[1]["data"]["phase"] == "usage"
    assert any(event["event"] == "serve_complete" and event["status"] == "ok" for event in db.list_remote_node_events())
    assert captured == {
        "messages": [{"role": "user", "content": "hi"}],
        "model_id": "ollama/qwen",
        "options": {},
    }
