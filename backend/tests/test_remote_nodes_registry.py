"""Controller-side remote node registry API."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, main, remote_nodes, secret_store


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", Path(tmp_path) / "remote-nodes.db")
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test encryption key")
    db.init_db()


def _create_payload(**overrides):
    payload = {
        "name": "Studio Mac",
        "slug": "studio-mac",
        "base_url": "http://localhost:8001",
        "token": "node-token",
        "enabled": True,
    }
    payload.update(overrides)
    return payload


def test_remote_node_crud_response_never_returns_token():
    with TestClient(main.app) as client:
        created = client.post("/api/remote-nodes", json=_create_payload())
        assert created.status_code == 200
        node = created.json()["node"]
        node_id = node["id"]

        listed = client.get("/api/remote-nodes")
        updated = client.put(
            f"/api/remote-nodes/{node_id}",
            json={"name": "Studio Mac M2", "enabled": False},
        )
        deleted = client.delete(f"/api/remote-nodes/{node_id}")
        empty = client.get("/api/remote-nodes")

    assert "token" not in node
    assert "token_ciphertext" not in node
    assert node["token_configured"] is True
    assert node["timeout_seconds"] == 120
    assert node["max_request_bytes"] == 1048576
    assert listed.json()["nodes"][0]["slug"] == "studio-mac"
    assert updated.json()["node"]["name"] == "Studio Mac M2"
    assert updated.json()["node"]["enabled"] is False
    assert deleted.json() == {"ok": True}
    assert empty.json() == {"nodes": []}


def test_remote_node_token_is_encrypted_at_rest():
    with TestClient(main.app) as client:
        resp = client.post("/api/remote-nodes", json=_create_payload(token="node-secret"))

    assert resp.status_code == 200
    row = db.get_remote_node(resp.json()["node"]["id"])
    assert row is not None
    assert row["token_ciphertext"] != "node-secret"
    assert secret_store.decrypt_secret(row["token_ciphertext"]) == "node-secret"


def test_remote_node_create_requires_encryption_key(monkeypatch):
    monkeypatch.delenv(secret_store.SECRETS_KEY_ENV, raising=False)
    with TestClient(main.app) as client:
        resp = client.post("/api/remote-nodes", json=_create_payload())

    assert resp.status_code == 400
    assert secret_store.SECRETS_KEY_ENV in resp.text


def test_remote_node_duplicate_slug_returns_conflict():
    with TestClient(main.app) as client:
        first = client.post("/api/remote-nodes", json=_create_payload())
        second = client.post("/api/remote-nodes", json=_create_payload(name="Other"))

    assert first.status_code == 200
    assert second.status_code == 409


@pytest.mark.parametrize(
    "url",
    [
        "ftp://localhost:8001",
        "http://user:pass@localhost:8001",
        "http://localhost:8001?token=x",
        "http://169.254.169.254",
    ],
)
def test_remote_node_create_rejects_unsafe_urls(url):
    with TestClient(main.app) as client:
        resp = client.post("/api/remote-nodes", json=_create_payload(base_url=url))

    assert resp.status_code == 400


def test_remote_node_create_and_update_policy_fields():
    with TestClient(main.app) as client:
        created = client.post("/api/remote-nodes", json=_create_payload(timeout_seconds=30, max_request_bytes=262144))
        node_id = created.json()["node"]["id"]
        updated = client.put(f"/api/remote-nodes/{node_id}", json={"timeout_seconds": 45, "max_request_bytes": 524288})

    assert created.status_code == 200
    assert created.json()["node"]["timeout_seconds"] == 30
    assert created.json()["node"]["max_request_bytes"] == 262144
    assert updated.status_code == 200
    assert updated.json()["node"]["timeout_seconds"] == 45
    assert updated.json()["node"]["max_request_bytes"] == 524288


@pytest.mark.parametrize("payload", [{"timeout_seconds": 0.5}, {"timeout_seconds": 900}, {"max_request_bytes": 10}, {"max_request_bytes": 99_999_999}])
def test_remote_node_rejects_unsafe_policy_values(payload):
    with TestClient(main.app) as client:
        resp = client.post("/api/remote-nodes", json=_create_payload(**payload))

    assert resp.status_code == 400


def test_remote_node_check_persists_ok_status(monkeypatch):
    async def fake_check(row):
        return {"ok": True, "model_count": 2, "latency_ms": 17, "health": {"ok": True}}

    monkeypatch.setattr(remote_nodes, "check_node", fake_check)
    with TestClient(main.app) as client:
        created = client.post("/api/remote-nodes", json=_create_payload()).json()["node"]
        resp = client.post(f"/api/remote-nodes/{created['id']}/check")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["check"]["model_count"] == 2
    assert body["node"]["last_status"] == "ok"
    assert body["node"]["last_error"] is None
    assert body["node"]["last_latency_ms"] == 17
    assert body["node"]["last_model_count"] == 2
    events = db.list_remote_node_events()
    assert events[0]["event"] == "check"
    assert events[0]["status"] == "ok"
    assert events[0]["latency_ms"] == 17


def test_remote_node_check_persists_error_status(monkeypatch):
    async def fake_check(row):
        raise remote_nodes.RemoteNodeError("bad token")

    monkeypatch.setattr(remote_nodes, "check_node", fake_check)
    with TestClient(main.app) as client:
        created = client.post("/api/remote-nodes", json=_create_payload()).json()["node"]
        resp = client.post(f"/api/remote-nodes/{created['id']}/check")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error"] == "bad token"
    assert body["node"]["last_status"] == "error"
    assert body["node"]["last_error"] == "bad token"
    assert db.list_remote_node_events()[0]["status"] == "error"


def test_remote_node_events_endpoint_returns_safe_rows(monkeypatch):
    async def fake_check(row):
        return {"ok": True, "model_count": 1, "latency_ms": 5, "health": {"ok": True}}

    monkeypatch.setattr(remote_nodes, "check_node", fake_check)
    with TestClient(main.app) as client:
        created = client.post("/api/remote-nodes", json=_create_payload()).json()["node"]
        client.post(f"/api/remote-nodes/{created['id']}/check")
        resp = client.get("/api/remote-nodes/events")

    assert resp.status_code == 200
    event = resp.json()["events"][0]
    assert event["node_slug"] == "studio-mac"
    assert "token" not in event
    assert "token_ciphertext" not in event
