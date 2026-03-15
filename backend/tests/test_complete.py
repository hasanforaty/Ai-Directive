"""/api/complete contract — the stateless endpoint the CLI drives."""

from fastapi.testclient import TestClient

from app import main


class _Ev:
    type, source, text, data = "done", "x", "", {}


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
