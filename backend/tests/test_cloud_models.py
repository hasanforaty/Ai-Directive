"""Cloud-model activate/deactivate: persistence + picker filtering."""

from fastapi.testclient import TestClient
import pytest

from app import config, db, main, registry
from app.providers import ollama


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "cloud.db")
    db.init_db()


def test_enabled_by_default_then_toggle_persists():
    mid = "ollamacloud/glm-4.7"
    assert registry.cloud_model_enabled(mid) is True          # default: on
    registry.set_cloud_model_enabled(mid, False)
    assert registry.cloud_model_enabled(mid) is False         # persisted off
    registry.set_cloud_model_enabled(mid, True)
    assert registry.cloud_model_enabled(mid) is True          # back on


async def test_deactivated_cloud_model_drops_out_of_list_models(monkeypatch):
    async def fake_local():
        return []

    async def fake_cloud(key):
        return [
            {"id": "ollamacloud/keep", "label": "keep", "provider": "ollama", "type": "cloud", "available": True, "chat": True},
            {"id": "ollamacloud/hide", "label": "hide", "provider": "ollama", "type": "cloud", "available": True, "chat": True},
        ]

    monkeypatch.setattr(ollama, "list_local_models", fake_local)
    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY"})

    registry.set_cloud_model_enabled("ollamacloud/hide", False)
    ids = [m["id"] for m in await registry.list_models()]
    assert "ollamacloud/keep" in ids and "ollamacloud/hide" not in ids


async def test_cloud_catalog_lists_all_with_enabled_flag(monkeypatch):
    async def fake_cloud(key):
        return [{"id": "ollamacloud/a", "label": "a", "provider": "ollama", "type": "cloud", "available": True, "chat": True},
                {"id": "ollamacloud/b", "label": "b", "provider": "ollama", "type": "cloud", "available": True, "chat": True}]

    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY"})
    registry.set_cloud_model_enabled("ollamacloud/b", False)

    catalog = await registry.list_cloud_catalog()
    by_id = {m["id"]: m["enabled"] for m in catalog}
    assert by_id == {"ollamacloud/a": True, "ollamacloud/b": False}   # disabled still listed


async def test_cloud_catalog_empty_without_key(monkeypatch):
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": None})
    assert await registry.list_cloud_catalog() == []


async def test_other_providers_are_listed_and_disableable(monkeypatch):
    # With an OpenAI key (no Ollama key), curated OpenAI models show in the
    # management catalog and can be deactivated like Ollama Cloud ones.
    async def fake_local():
        return []

    monkeypatch.setattr(ollama, "list_local_models", fake_local)
    monkeypatch.setattr(config, "cloud_api_keys",
                        lambda: {"ollama": None, "openai": "sk-x", "anthropic": None, "gemini": None})

    catalog = await registry.list_cloud_catalog()
    openai_ids = [m["id"] for m in catalog if m["provider"] == "openai"]
    assert "gpt-4o" in openai_ids                              # keyed provider surfaced

    registry.set_cloud_model_enabled("gpt-4o", False)
    ids = [m["id"] for m in await registry.list_models()]
    assert "gpt-4o" not in ids                                 # deactivated → out of pickers
    assert "gpt-4o-mini" in ids                                # siblings unaffected


def test_cloud_model_endpoint_toggles_known_catalog_id(monkeypatch):
    async def fake_cloud(key):
        return [
            {"id": "ollamacloud/known", "label": "known", "provider": "ollama", "type": "cloud", "available": True, "chat": True}
        ]

    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY"})

    with TestClient(main.app) as client:
        resp = client.put("/api/models/cloud", json={"id": "ollamacloud/known", "enabled": False})

    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert registry.cloud_model_enabled("ollamacloud/known") is False


def test_cloud_model_endpoint_rejects_unknown_id(monkeypatch):
    async def fake_cloud(key):
        return [
            {"id": "ollamacloud/known", "label": "known", "provider": "ollama", "type": "cloud", "available": True, "chat": True}
        ]

    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY"})

    with TestClient(main.app) as client:
        resp = client.put("/api/models/cloud", json={"id": "ollamacloud/missing", "enabled": False})

    assert resp.status_code == 404
    assert db.get_setting("cloud_models_disabled") is None


def test_cloud_model_endpoint_rejects_non_cloud_id(monkeypatch):
    async def fake_cloud(key):
        return [
            {"id": "ollamacloud/known", "label": "known", "provider": "ollama", "type": "cloud", "available": True, "chat": True}
        ]

    monkeypatch.setattr(ollama, "list_cloud_models", fake_cloud)
    monkeypatch.setattr(config, "cloud_api_keys", lambda: {"ollama": "KEY"})

    with TestClient(main.app) as client:
        resp = client.put("/api/models/cloud", json={"id": "ollama/local-model", "enabled": False})

    assert resp.status_code == 404
    assert db.get_setting("cloud_models_disabled") is None
