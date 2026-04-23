"""/api/complete contract — the stateless endpoint the CLI drives."""

from fastapi.testclient import TestClient

from app import main


class _Ev:
    type, source, text, data = "done", "x", "", {}


class _TokenEv:
    type, source, text, data = "token", "x", "hello", {}


def test_complete_threads_participants_into_options(monkeypatch):
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured.update(req.options)
            captured["pattern_seen"] = True
            yield _Ev()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern())
    with TestClient(main.app) as client:
        resp = client.post("/api/complete", json={
            "messages": [{"role": "user", "content": "hi"}],
            "model_id": "ollama/x",
            "pattern_id": "group_chat",
            "participants": ["ollama/a", "ollama/b"],
        })
        assert resp.status_code == 200

    assert captured.get("participants") == ["ollama/a", "ollama/b"]   # threaded through
    assert captured.get("members") is None                           # council fields untouched


def test_complete_applies_concise_response_profile(monkeypatch):
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _Ev()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern())
    monkeypatch.setattr(main, "_response_profile", lambda: "concise")
    with TestClient(main.app) as client:
        resp = client.post("/api/complete", json={
            "messages": [{"role": "user", "content": "explain this"}],
            "model_id": "ollama/x",
            "pattern_id": "single_chat",
        })
        assert resp.status_code == 200

    assert captured["messages"][0]["role"] == "system"
    assert "concise" in captured["messages"][0]["content"].lower()
    assert captured["messages"][1] == {"role": "user", "content": "explain this"}


def test_settings_rejects_unknown_response_profile():
    with TestClient(main.app) as client:
        resp = client.put("/api/settings", json={"response_profile": "verbose"})
        assert resp.status_code == 400
        assert "response_profile" in resp.text


def test_complete_emits_usage_status(monkeypatch):
    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _Ev()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern())
    with TestClient(main.app) as client:
        resp = client.post("/api/complete", json={
            "messages": [{"role": "user", "content": "hello"}],
            "model_id": "ollama/x",
            "pattern_id": "single_chat",
        })
        assert resp.status_code == 200

    assert '"phase": "usage"' in resp.text
    assert '"total_tokens_est"' in resp.text


def test_complete_merges_provider_usage_without_leaking_internal_status(monkeypatch):
    class _ProviderUsageEv:
        type, source, text = "status", "x", ""
        data = {
            "phase": "provider_usage",
            "usage": {"input_tokens": 5, "output_tokens": 7, "total_tokens": 12, "source": "provider"},
        }

    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _ProviderUsageEv()
            yield _Ev()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern())
    with TestClient(main.app) as client:
        resp = client.post("/api/complete", json={
            "messages": [{"role": "user", "content": "hello"}],
            "model_id": "ollama/x",
            "pattern_id": "single_chat",
        })
        assert resp.status_code == 200

    assert '"phase": "provider_usage"' not in resp.text
    assert '"input_tokens": 5' in resp.text
    assert '"output_tokens": 7' in resp.text
    assert '"total_tokens": 12' in resp.text
    assert '"estimated": false' in resp.text
