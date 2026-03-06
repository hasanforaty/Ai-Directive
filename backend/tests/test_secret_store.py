from pathlib import Path

import pytest

from app import config, db, secret_store


def test_secret_store_requires_env_key(monkeypatch):
    monkeypatch.delenv(secret_store.SECRETS_KEY_ENV, raising=False)
    with pytest.raises(secret_store.SecretKeyMissing):
        secret_store.encrypt_secret("sk-test")


def test_encrypted_provider_key_resolves(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", Path(tmp_path) / "app.db")
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test encryption key")
    for env_name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(env_name, raising=False)
    monkeypatch.setattr(config, "_from_keychain", lambda name: None)

    db.init_db()
    encrypted = secret_store.encrypt_secret("sk-encrypted")
    db.set_provider_secret("openai", "OPENAI_API_KEY", encrypted)

    assert config.cloud_api_keys()["openai"] == "sk-encrypted"
    status = config.provider_key_status()["openai"]
    assert status["present"] is True
    assert status["source"] == "encrypted"


def test_provider_key_status_locked_without_env_key(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", Path(tmp_path) / "app.db")
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test encryption key")
    monkeypatch.setattr(config, "_from_keychain", lambda name: None)

    db.init_db()
    encrypted = secret_store.encrypt_secret("sk-encrypted")
    db.set_provider_secret("openai", "OPENAI_API_KEY", encrypted)

    monkeypatch.delenv(secret_store.SECRETS_KEY_ENV, raising=False)
    status = config.provider_key_status()["openai"]
    assert status["present"] is False
    assert status["source"] == "locked"
    assert status["stored"] is True
