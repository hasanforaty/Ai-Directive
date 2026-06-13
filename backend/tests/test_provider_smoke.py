"""Provider smoke diagnostics are opt-in and safely classified."""

from fastapi.testclient import TestClient

from app import main, provider_smoke


def test_classify_provider_errors():
    assert provider_smoke.classify_error(Exception("429 rate limit"))["category"] == "rate_limit"
    assert provider_smoke.classify_error(Exception("insufficient_quota"))["category"] == "quota"
    assert provider_smoke.classify_error(Exception("401 unauthorized"))["category"] == "auth"
    assert provider_smoke.classify_error(Exception("unauthorized_client_error"))["category"] == "client_rejected"
    assert provider_smoke.classify_error(Exception("model not found"))["category"] == "unsupported_model"


async def test_smoke_model_records_success(monkeypatch):
    provider_smoke.RECENT_RESULTS.clear()

    class _Msg:
        content = "OK"
    class _Resp:
        choices = [type("Choice", (), {"message": _Msg()})()]

    async def fake_acompletion(*args, **kwargs):
        return _Resp()

    monkeypatch.setattr(provider_smoke.model_runtime, "acompletion", fake_acompletion)
    result = await provider_smoke.smoke_model("openrouter/test/free")

    assert result["ok"] is True
    assert result["category"] == "ok"
    assert provider_smoke.recent_results()[0] == result


async def test_smoke_model_records_classified_failure(monkeypatch):
    provider_smoke.RECENT_RESULTS.clear()

    async def fake_acompletion(*args, **kwargs):
        raise RuntimeError("Provider returned error: 429 rate limit")

    monkeypatch.setattr(provider_smoke.model_runtime, "acompletion", fake_acompletion)
    result = await provider_smoke.smoke_model("openrouter/test/free")

    assert result["ok"] is False
    assert result["category"] == "rate_limit"
    assert provider_smoke.recent_results()[0] == result


def test_dev_provider_smoke_blocks_paid_without_opt_in(monkeypatch):
    async def fake_models():
        return [{"id": "custom/agentrouter/gpt-5", "available": True, "chat": True, "paid": True, "provider": "agentrouter"}]

    monkeypatch.setattr(main.registry, "list_models", fake_models)

    with TestClient(main.app) as client:
        res = client.post("/api/dev/provider-smoke", json={"model_id": "custom/agentrouter/gpt-5"})

    assert res.status_code == 400
    assert "allow_paid" in res.json()["detail"]


def test_dev_provider_smoke_runs_selected_model(monkeypatch):
    async def fake_models():
        return [{"id": "openrouter/free", "available": True, "chat": True, "paid": False, "provider": "openrouter"}]

    async def fake_smoke(model_id, timeout_seconds=20):
        return {
            "model_id": model_id,
            "provider": "openrouter",
            "checked_at": 1,
            "ok": True,
            "category": "ok",
            "message": "OK",
            "duration_ms": 5,
        }

    monkeypatch.setattr(main.registry, "list_models", fake_models)
    monkeypatch.setattr(main.provider_smoke, "smoke_model", fake_smoke)

    with TestClient(main.app) as client:
        res = client.post("/api/dev/provider-smoke", json={"model_id": "openrouter/free"})

    assert res.status_code == 200
    assert res.json()["model_id"] == "openrouter/free"


def test_dev_status_shape(monkeypatch):
    async def fake_collect():
        return {
            "ok": True,
            "running_in_docker": False,
            "ollama": {"host": "http://localhost:11434", "reachable": True, "model_count": 1},
            "cloud": {"available_model_count": 1},
            "checks": [],
        }

    async def fake_models():
        return [
            {"id": "ollama/a", "available": True, "chat": True, "provider": "ollama"},
            {"id": "openrouter/b", "available": True, "chat": True, "provider": "openrouter"},
            {"id": "embed", "available": True, "chat": False, "provider": "ollama"},
        ]

    async def fake_services(diag, request):
        return [
            {"id": "backend", "name": "Backend API", "level": "ok", "status": "ok", "detail": "ready", "url": "/api/health", "page": None},
        ]

    monkeypatch.setattr(main.diagnostics, "collect", fake_collect)
    monkeypatch.setattr(main.registry, "list_models", fake_models)
    monkeypatch.setattr(main.config, "provider_key_status", lambda: {"openrouter": {"present": True}})
    monkeypatch.setattr(main.provider_smoke, "recent_results", lambda: [])
    monkeypatch.setattr(main.db, "list_mcp_tool_calls", lambda limit=50: [{
        "id": 7,
        "server": "markitdown",
        "tool": "convert_to_markdown",
        "mutates": False,
        "status": "ok",
        "error": None,
        "input_summary": '{"uri": "file.pdf"}',
        "output_summary": '{"text": "# File"}',
        "created_at": 123.0,
    }])
    monkeypatch.setattr(main, "_dev_service_status", fake_services)

    with TestClient(main.app) as client:
        res = client.get("/api/dev/status")

    assert res.status_code == 200
    body = res.json()
    assert body["health"]["ollama_reachable"] is True
    assert body["models"]["available_chat"] == 2
    assert body["models"]["by_provider"] == {"ollama": 1, "openrouter": 1}
    assert body["services"][0]["id"] == "backend"
    assert body["mcp_tool_calls"][0]["server"] == "markitdown"
    assert body["mcp_tool_calls"][0]["mutates"] is False
    assert {cmd["id"] for cmd in body["test_commands"]} >= {"backend", "frontend", "cli"}


async def test_searxng_probe_reports_timeout_class(monkeypatch):
    class FakeClient:
        def __init__(self, timeout):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, *args, **kwargs):
            raise main.httpx.ReadTimeout("")

    monkeypatch.setattr(main.config, "WEB_ENABLED", True)
    monkeypatch.setattr(main.config, "SEARXNG_URL", "http://localhost:8888")
    monkeypatch.setattr(main.config, "WEB_TIMEOUT", 10.0)
    monkeypatch.setattr(main.httpx, "AsyncClient", FakeClient)

    row = await main._searxng_service_row()

    assert row["level"] == "error"
    assert row["status"] == "unhealthy"
    assert row["detail"] == "Search endpoint failed: ReadTimeout"
