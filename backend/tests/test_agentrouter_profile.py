import json
from pathlib import Path

import pytest

from app import config, db, provider_profiles, registry
from app.providers import ollama, openrouter


PROFILE_PATH = Path(__file__).resolve().parents[2] / "provider-profiles" / "agentrouter.json"


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "agentrouter-profile.db")
    db.init_db()


def _install_agentrouter_profile():
    return provider_profiles.install_profile(json.loads(PROFILE_PATH.read_text()))


def test_agentrouter_is_not_a_builtin_provider_until_profile_is_installed():
    assert "agentrouter" not in config.provider_names()
    assert config.provider_env("agentrouter") is None

    _install_agentrouter_profile()

    assert "agentrouter" in config.provider_names()
    assert config.provider_env("agentrouter") == "AGENT_ROUTER_TOKEN"


def test_agentrouter_profile_schema_matches_expected_gateway_policy():
    profile = _install_agentrouter_profile()
    ids = {m["id"] for m in profile["models"]}

    assert ids >= {"gpt-5", "claude-sonnet-4-5-20250929"}
    assert profile["base_url"] == "https://agentrouter.org/v1"
    assert all(m["paid"] is True and m["free"] is False for m in profile["models"])
    assert all(m["default_enabled"] is False for m in profile["models"])


async def test_registry_lists_agentrouter_profile_without_colliding_with_same_model_elsewhere(monkeypatch):
    _install_agentrouter_profile()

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

    agentrouter_id = "custom/agentrouter/claude-haiku-4-5-20251001"
    assert agentrouter_id in by_id
    assert "anthropic/claude-haiku-4-5-20251001" in by_id
    assert by_id[agentrouter_id]["enabled"] is False
    assert {"cloud", "gateway", "paid", "tools"}.issubset(set(by_id[agentrouter_id]["route_tags"]))
    assert by_id["anthropic/claude-haiku-4-5-20251001"]["enabled"] is True
    assert by_id["anthropic/claude-haiku-4-5-20251001"]["route_tags"] == ["cloud", "direct"]

    ids = [m["id"] for m in await registry.list_models()]
    assert agentrouter_id not in ids
    assert "anthropic/claude-haiku-4-5-20251001" in ids

    registry.set_cloud_model_enabled(agentrouter_id, True)
    ids = [m["id"] for m in await registry.list_models()]
    assert agentrouter_id in ids


def test_resolve_routes_agentrouter_profile_through_openai_compatible_base(monkeypatch):
    _install_agentrouter_profile()
    monkeypatch.setattr(
        config,
        "cloud_api_keys",
        lambda: {"agentrouter": "AR_KEY"},
    )

    resolved = registry.resolve("custom/agentrouter/claude-sonnet-4-5-20250929")

    assert resolved["model"] == "openai/claude-sonnet-4-5-20250929"
    assert resolved["api_base"] == "https://agentrouter.org/v1"
    assert resolved["api_key"] == "AR_KEY"
