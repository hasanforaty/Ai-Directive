from fastapi.testclient import TestClient
import json
from pathlib import Path

import pytest

from app import config, db, provider_profiles, registry, secret_store
from app.main import app
from app.providers import ollama


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "profiles.db")
    monkeypatch.setattr(config, "_from_keychain", lambda name: None)
    monkeypatch.delenv("AIDIR_PROVIDER_TESTROUTER_API_KEY", raising=False)
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test encryption key")
    db.init_db()


def _profile(**overrides):
    profile = {
        "schema_version": 1,
        "id": "testrouter",
        "label": "Test Router",
        "kind": "openai_compatible",
        "base_url": "https://router.example/v1",
        "auth": {"type": "bearer", "env_name": "AIDIR_PROVIDER_TESTROUTER_API_KEY"},
        "models": [
            {
                "id": "vendor/model-a",
                "label": "Model A",
                "upstream_provider": "vendor",
                "free": True,
                "tools": True,
                "context_length": 131072,
            },
            {
                "id": "vendor/model-paid",
                "label": "Model Paid",
                "paid": True,
                "default_enabled": False,
            },
        ],
    }
    profile.update(overrides)
    return profile


def test_profile_validation_rejects_builtin_provider_id():
    with pytest.raises(provider_profiles.ProviderProfileError):
        provider_profiles.normalize_profile(_profile(id="openrouter"))


def test_checked_in_provider_profiles_are_valid():
    root = Path(__file__).resolve().parents[2]
    profiles = sorted((root / "provider-profiles").glob("*.json"))
    assert profiles
    for path in profiles:
        normalized = provider_profiles.normalize_profile(json.loads(path.read_text()))
        assert normalized["models"] or normalized["models_endpoint"]


def test_install_profile_adds_provider_status(monkeypatch):
    provider_profiles.install_profile(_profile())
    monkeypatch.setenv("AIDIR_PROVIDER_TESTROUTER_API_KEY", "sk-test")

    assert config.provider_env("testrouter") == "AIDIR_PROVIDER_TESTROUTER_API_KEY"
    status = config.provider_key_status()["testrouter"]
    assert status["present"] is True
    assert status["source"] == "env"
    assert status["label"] == "Test Router"
    assert status["custom"] is True


@pytest.mark.asyncio
async def test_custom_models_list_and_resolve(monkeypatch):
    provider_profiles.install_profile(_profile())
    monkeypatch.setenv("AIDIR_PROVIDER_TESTROUTER_API_KEY", "sk-test")

    async def no_local_models():
        return []

    monkeypatch.setattr(ollama, "list_local_models", no_local_models)

    models = await registry.list_models()
    ids = {m["id"]: m for m in models}

    assert "custom/testrouter/vendor/model-a" in ids
    assert ids["custom/testrouter/vendor/model-a"]["provider"] == "testrouter"
    assert ids["custom/testrouter/vendor/model-a"]["provider_label"] == "Test Router"
    assert ids["custom/testrouter/vendor/model-a"]["route_tags"] == ["cloud", "gateway", "free", "tools", "high-context"]
    # Paid/default-off custom models stay out of pickers until activated.
    assert "custom/testrouter/vendor/model-paid" not in ids

    resolved = registry.resolve("custom/testrouter/vendor/model-a")
    assert resolved == {
        "model": "openai/vendor/model-a",
        "api_base": "https://router.example/v1",
        "api_key": "sk-test",
    }


def test_provider_profile_endpoint_installs_and_deletes():
    client = TestClient(app)

    install = client.post("/api/settings/provider-profiles", json={"profile": _profile()})
    assert install.status_code == 200
    assert install.json()["providers"]["testrouter"]["label"] == "Test Router"

    delete = client.delete("/api/settings/provider-profiles/testrouter")
    assert delete.status_code == 200
    assert "testrouter" not in delete.json()["providers"]
