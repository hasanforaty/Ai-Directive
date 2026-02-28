"""Observability wiring — gated, opt-in, non-fatal.

Pure logic: no Langfuse server is contacted. We only verify that the toggle is
off by default and that init registers/declines the LiteLLM callback correctly.
"""

import importlib

import litellm
import pytest

from app import config, observability


@pytest.fixture(autouse=True)
def _restore_litellm_callbacks():
    """Snapshot + restore the global LiteLLM callbacks so tests don't leak."""
    success = list(getattr(litellm, "success_callback", []) or [])
    failure = list(getattr(litellm, "failure_callback", []) or [])
    yield
    litellm.success_callback = success
    litellm.failure_callback = failure
    importlib.reload(observability)


def _clear_langfuse_env(monkeypatch):
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
        monkeypatch.delenv(name, raising=False)
    # Keychain lookups must not leak real creds into the test.
    monkeypatch.setattr(config, "_from_keychain", lambda name: None)


def test_disabled_by_default(monkeypatch):
    _clear_langfuse_env(monkeypatch)
    assert config.observability_enabled() is False


def test_host_defaults_to_localhost(monkeypatch):
    _clear_langfuse_env(monkeypatch)
    assert config.langfuse_settings()["LANGFUSE_HOST"] == "http://localhost:3000"
    monkeypatch.setenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
    assert config.langfuse_settings()["LANGFUSE_HOST"] == "https://cloud.langfuse.com"


def test_init_is_noop_when_unconfigured(monkeypatch):
    _clear_langfuse_env(monkeypatch)
    importlib.reload(observability)  # reset the module-level _initialized flag
    before = list(getattr(litellm, "success_callback", []) or [])
    assert observability.init_observability() is False
    assert list(getattr(litellm, "success_callback", []) or []) == before


def test_init_registers_callback_when_configured(monkeypatch):
    _clear_langfuse_env(monkeypatch)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    importlib.reload(observability)
    assert config.observability_enabled() is True
    assert observability.init_observability() is True
    assert "langfuse" in (getattr(litellm, "success_callback", []) or [])
    assert "langfuse" in (getattr(litellm, "failure_callback", []) or [])
    # Idempotent: a second call doesn't duplicate the callback.
    observability.init_observability()
    assert (getattr(litellm, "success_callback", []) or []).count("langfuse") == 1
