"""Ollama Cloud: provider-key parity + cloud model listing/routing."""

import pytest

from app import config, db, registry
from app.providers import ollama


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ollama-cloud.db")
    db.init_db()


def test_ollama_is_a_first_class_key_provider():
    assert "ollama" in config.provider_names()
    assert config.provider_env("ollama") == "OLLAMA_API_KEY"


def test_resolve_routes_ollama_cloud_to_openai_endpoint(monkeypatch):
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY123"})
    out = registry.resolve("ollamacloud/qwen3-coder:480b")
    assert out["model"] == "openai/qwen3-coder:480b"
    assert out["api_base"] == config.OLLAMA_CLOUD_BASE
    assert out["api_key"] == "KEY123"


def test_resolve_local_ollama_still_uses_the_daemon(monkeypatch):
    monkeypatch.setattr(ollama, "ollama_host", lambda: "http://localhost:11434")
    out = registry.resolve("ollama/qwen2.5-coder:7b")
    assert out["model"] == "ollama_chat/qwen2.5-coder:7b"
    assert out["api_base"] == "http://localhost:11434"
    assert "api_key" not in out                                  # local needs no key


async def test_list_models_adds_cloud_when_key_present(monkeypatch):
    async def fake_local():
        return [{"id": "ollama/local-a", "label": "local-a", "provider": "ollama", "type": "local", "available": True, "chat": True}]

    async def fake_cloud(key):
        assert key == "KEY123"
        return [{"id": "ollamacloud/big-model", "label": "big-model",
                 "provider": "ollama", "type": "cloud", "available": True, "chat": True}]

    monkeypatch.setattr(ollama, "list_local_models", fake_local)
    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY123"})

    models = await registry.list_models()
    ids = [m["id"] for m in models]
    assert "ollamacloud/big-model" in ids
    cloud = next(m for m in models if m["id"] == "ollamacloud/big-model")
    assert cloud["type"] == "cloud" and cloud["provider"] == "ollama"
    assert cloud["route_tags"] == ["cloud", "direct", "hosted"]
    local = next(m for m in models if m["id"] == "ollama/local-a")
    assert local["route_tags"] == ["local", "private", "no-api-key"]


async def test_no_cloud_fetch_without_key(monkeypatch):
    called = {"cloud": False}

    async def fake_local():
        return []

    async def fake_cloud(key):
        called["cloud"] = True
        return []

    monkeypatch.setattr(ollama, "list_local_models", fake_local)
    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": None})

    await registry.list_models()
    assert called["cloud"] is False                              # don't hit ollama.com with no key
