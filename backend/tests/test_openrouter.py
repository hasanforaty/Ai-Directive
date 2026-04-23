import pytest

from app import config, db, registry
from app.providers import ollama, openrouter


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "openrouter.db")
    db.init_db()


def _raw_model(**overrides):
    raw = {
        "id": "meta-llama/llama-3.1-8b-instruct:free",
        "name": "Llama 3.1 8B Instruct",
        "context_length": 131072,
        "architecture": {
            "input_modalities": ["text"],
            "output_modalities": ["text"],
        },
        "supported_parameters": ["tools", "tool_choice"],
        "pricing": {"prompt": "0", "completion": "0"},
    }
    raw.update(overrides)
    return raw


def test_openrouter_is_configured_as_provider():
    assert "openrouter" in config.provider_names()
    assert config.provider_env("openrouter") == "OPENROUTER_API_KEY"


def test_normalize_free_text_model_defaults_on():
    model = openrouter.normalize_model(_raw_model())

    assert model is not None
    assert model["id"] == "openrouter/meta-llama/llama-3.1-8b-instruct:free"
    assert model["provider"] == "openrouter"
    assert model["upstream_provider"] == "meta-llama"
    assert model["free"] is True
    assert model["paid"] is False
    assert model["tools"] is True
    assert model["vision"] is False
    assert model["context_length"] == 131072
    assert model["route_tags"] == ["cloud", "gateway", "free", "tools", "high-context"]
    assert model["default_enabled"] is True


def test_normalize_paid_or_vision_models_default_off():
    paid = openrouter.normalize_model(
        _raw_model(
            id="anthropic/claude-sonnet-4",
            pricing={"prompt": "0.000003", "completion": "0.000015"},
        )
    )
    vision = openrouter.normalize_model(
        _raw_model(
            id="google/gemini-flash",
            architecture={
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
        )
    )

    assert paid is not None and paid["paid"] is True and paid["default_enabled"] is False
    assert vision is not None and vision["vision"] is True and vision["default_enabled"] is False


def test_normalize_skips_non_text_chat_models():
    assert openrouter.normalize_model(
        _raw_model(
            architecture={
                "input_modalities": ["text"],
                "output_modalities": ["image"],
            }
        )
    ) is None


async def test_registry_lists_openrouter_catalog_and_hides_default_off_models(monkeypatch):
    async def fake_local():
        return []

    async def fake_ollama_cloud(key):
        return []

    async def fake_openrouter_models(key):
        assert key == "OR_KEY"
        return [
            {
                "id": "openrouter/free-model",
                "label": "Free Model",
                "provider": "openrouter",
                "type": "cloud",
                "available": True,
                "chat": True,
                "free": True,
                "paid": False,
                "default_enabled": True,
            },
            {
                "id": "openrouter/paid-model",
                "label": "Paid Model",
                "provider": "openrouter",
                "type": "cloud",
                "available": True,
                "chat": True,
                "free": False,
                "paid": True,
                "default_enabled": False,
            },
        ]

    monkeypatch.setattr(ollama, "list_local_models", fake_local)
    monkeypatch.setattr(ollama, "list_cloud_models", fake_ollama_cloud)
    monkeypatch.setattr(openrouter, "list_models", fake_openrouter_models)
    monkeypatch.setattr(
        config,
        "cloud_api_keys",
        lambda: {"ollama": None, "openrouter": "OR_KEY", "openai": None, "anthropic": None, "gemini": None},
    )

    catalog = await registry.list_cloud_catalog()
    by_id = {m["id"]: m for m in catalog}
    assert by_id["openrouter/free-model"]["enabled"] is True
    assert by_id["openrouter/free-model"]["route_tags"] == ["cloud", "gateway", "free"]
    assert by_id["openrouter/paid-model"]["enabled"] is False
    assert by_id["openrouter/paid-model"]["route_tags"] == ["cloud", "gateway", "paid"]

    ids = [m["id"] for m in await registry.list_models()]
    assert "openrouter/free-model" in ids
    assert "openrouter/paid-model" not in ids

    registry.set_cloud_model_enabled("openrouter/paid-model", True)
    ids = [m["id"] for m in await registry.list_models()]
    assert "openrouter/paid-model" in ids


def test_resolve_routes_openrouter_through_openai_compatible_base(monkeypatch):
    monkeypatch.setattr(
        config,
        "cloud_api_keys",
        lambda: {"openrouter": "OR_KEY"},
    )

    resolved = registry.resolve("openrouter/meta-llama/llama-3.1-8b-instruct:free")

    assert resolved["model"] == "openai/meta-llama/llama-3.1-8b-instruct:free"
    assert resolved["api_base"] == config.OPENROUTER_BASE
    assert resolved["api_key"] == "OR_KEY"
