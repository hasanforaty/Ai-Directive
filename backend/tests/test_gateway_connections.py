"""Connection Control phase 1: tokens, safe rows, and audit events."""

from pathlib import Path

from app import db, gateway


def _fresh_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "gateway.db")
    db.init_db()


def test_create_connection_returns_token_once_and_safe_rows(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    created = gateway.create_connection(
        name="Cursor docs",
        api_style="openai",
        model_alias="project-docs",
        route_type="chat",
        route_config={"model_id": "ollama/qwen", "use_docs": True, "doc_tags": ["api"]},
        limits={"max_runtime_seconds": 120},
    )

    token = created["token"]
    connection = created["connection"]
    assert token.startswith(gateway.TOKEN_PREFIX)
    assert connection["model_alias"] == "project-docs"
    assert connection["route_config"]["doc_tags"] == ["api"]
    assert connection["limits"]["max_runtime_seconds"] == 120
    assert connection["token_configured"] is True
    assert "token_hash" not in connection
    assert "token" not in connection

    listed = db.list_api_connections()
    assert len(listed) == 1
    assert "token_hash" not in listed[0]
    assert gateway.authenticate_token(token, api_style="openai", model_alias="project-docs")["id"] == connection["id"]


def test_connection_auth_rejects_disabled_wrong_style_or_alias(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    created = gateway.create_connection(
        name="Anthropic only",
        api_style="anthropic",
        model_alias="aidir-claude",
        route_type="chat",
    )
    token = created["token"]
    cid = created["connection"]["id"]

    assert gateway.authenticate_token(token, api_style="openai") is None
    assert gateway.authenticate_token(token, api_style="anthropic", model_alias="other") is None
    assert gateway.authenticate_token(token, api_style="anthropic", model_alias="aidir-claude") is not None

    db.update_api_connection(cid, enabled=False)
    assert gateway.authenticate_token(token, api_style="anthropic", model_alias="aidir-claude") is None


def test_rotate_connection_token_invalidates_old_token(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = gateway.create_connection(name="Route", model_alias="route-a", route_type="chat")
    old_token = created["token"]

    rotated = gateway.rotate_connection_token(created["connection"]["id"])

    assert rotated["token"] != old_token
    assert gateway.authenticate_token(old_token, api_style="openai", model_alias="route-a") is None
    assert gateway.authenticate_token(rotated["token"], api_style="openai", model_alias="route-a") is not None
    assert rotated["connection"]["token_prefix"] != created["connection"]["token_prefix"]
    assert "token_hash" not in rotated["connection"]


def test_gateway_event_redacts_secret_like_error_text(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = gateway.create_connection(name="Route", model_alias="route-a", route_type="chat")
    conn = created["connection"]

    event = gateway.record_event(
        conn,
        status="error",
        error="upstream failed Authorization: Bearer sk-live-secret token=abc123456789",
        latency_ms=17,
        usage={"total_tokens_est": 42},
    )

    assert event["connection_id"] == conn["id"]
    assert event["model_alias"] == "route-a"
    assert event["latency_ms"] == 17
    assert event["usage"]["total_tokens_est"] == 42
    assert "sk-live-secret" not in event["error"]
    assert "abc123456789" not in event["error"]
    assert "[REDACTED]" in event["error"]


def test_gateway_validation_rejects_unsafe_contract_values(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    for kwargs in (
        {"name": "bad style", "api_style": "raw", "model_alias": "ok", "route_type": "chat"},
        {"name": "bad alias", "api_style": "openai", "model_alias": "../bad", "route_type": "chat"},
        {"name": "bad route", "api_style": "openai", "model_alias": "ok", "route_type": "shell"},
    ):
        try:
            gateway.create_connection(**kwargs)
        except gateway.GatewayConfigError:
            pass
        else:
            raise AssertionError(f"expected GatewayConfigError for {kwargs}")
