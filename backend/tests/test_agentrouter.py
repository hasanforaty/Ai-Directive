import pytest

from app import config, db, registry
from app.providers import agentrouter, ollama, openrouter


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "agentrouter.db")
    db.init_db()


def test_agentrouter_is_configured_as_provider():
    assert "agentrouter" in config.provider_names()
    assert config.provider_env("agentrouter") == "AGENT_ROUTER_TOKEN"


async def test_agentrouter_curated_catalog_requires_key_and_defaults_off():
    assert await agentrouter.list_models(None) == []

    models = await agentrouter.list_models("AR_KEY")
    ids = {m["id"] for m in models}

    assert "agentrouter/gpt-5" in ids
    assert "agentrouter/claude-sonnet-4-5-20250929" in ids
    assert all(m["provider"] == "agentrouter" for m in models)
    assert {m["upstream_provider"] for m in models} >= {"openai", "anthropic"}
    assert all(m["paid"] is True and m["free"] is False for m in models)
    assert all({"cloud", "gateway", "paid", "tools"}.issubset(set(m["route_tags"])) for m in models)
    assert all(m["default_enabled"] is False for m in models)


async def test_registry_lists_agentrouter_catalog_without_colliding_with_same_model_elsewhere(monkeypatch):
    async def fake_local():
        return []

    async def fake_ollama_cloud(key):
        return []

    async def fake_openrouter_models(key):
        return []

    monkeypatch.setattr(ollama, "list_local_models", fake_local)
    monkeypatch.setattr(ollama, "list_cloud_models", fake_ollama_cloud)
    monkeypatch.setattr(openrouter, "list_models", fake_openrouter_models)
    monkeypatch.setattr(
        config,
        "cloud_api_keys",
        lambda: {
            "ollama": None,
            "openrouter": None,
            "agentrouter": "AR_KEY",
            "openai": None,
            "anthropic": "ANTHROPIC_KEY",
            "gemini": None,
        },
    )

    catalog = await registry.list_cloud_catalog()
    by_id = {m["id"]: m for m in catalog}

    assert "agentrouter/claude-haiku-4-5-20251001" in by_id
    assert "anthropic/claude-haiku-4-5-20251001" in by_id
    assert by_id["agentrouter/claude-haiku-4-5-20251001"]["enabled"] is False
    assert {"cloud", "gateway", "paid", "tools"}.issubset(set(by_id["agentrouter/claude-haiku-4-5-20251001"]["route_tags"]))
    assert by_id["anthropic/claude-haiku-4-5-20251001"]["enabled"] is True
    assert by_id["anthropic/claude-haiku-4-5-20251001"]["route_tags"] == ["cloud", "direct"]

    ids = [m["id"] for m in await registry.list_models()]
    assert "agentrouter/claude-haiku-4-5-20251001" not in ids
    assert "anthropic/claude-haiku-4-5-20251001" in ids

    registry.set_cloud_model_enabled("agentrouter/claude-haiku-4-5-20251001", True)
    ids = [m["id"] for m in await registry.list_models()]
    assert "agentrouter/claude-haiku-4-5-20251001" in ids


def test_resolve_routes_agentrouter_through_openai_compatible_base(monkeypatch):
    monkeypatch.setattr(
        config,
        "cloud_api_keys",
        lambda: {"agentrouter": "AR_KEY"},
    )

    resolved = registry.resolve("agentrouter/claude-sonnet-4-5-20250929")

    assert resolved["model"] == "openai/claude-sonnet-4-5-20250929"
    assert resolved["api_base"] == config.AGENTROUTER_BASE
    assert resolved["api_key"] == "AR_KEY"


def test_agentrouter_unauthorized_client_error_is_actionable():
    from app import model_runtime

    text = model_runtime.provider_error_text(
        "agentrouter/claude-sonnet-4-5-20250929",
        Exception("litellm.AuthenticationError: unauthorized_client_error"),
    )

    assert "AgentRouter rejected this app/client" in text
    assert "OpenRouter or a direct provider route" in text
