"""Remote-node model discovery and completion routing."""

from pathlib import Path

import pytest

from app import db, model_runtime, registry, remote_nodes, secret_store


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", Path(tmp_path) / "remote-routing.db")
    monkeypatch.setenv(secret_store.SECRETS_KEY_ENV, "test encryption key")
    db.init_db()


def _add_node(enabled: bool = True) -> dict:
    return db.create_remote_node(
        name="Studio Mac",
        slug="studio-mac",
        base_url="http://localhost:8001",
        token_ciphertext=secret_store.encrypt_secret("node-token"),
        enabled=enabled,
    )


async def test_registry_lists_reachable_remote_models(monkeypatch):
    async def fake_local():
        return []

    async def fake_fetch(node, token):
        assert node["slug"] == "studio-mac"
        assert token == "node-token"
        return [
            {"id": "ollama/qwen:latest", "label": "qwen", "provider": "ollama", "type": "local", "available": True, "chat": True},
            {"id": "ollama/embed", "label": "embed", "provider": "ollama", "type": "local", "available": True, "chat": False},
        ]

    _add_node()
    monkeypatch.setattr(registry.ollama, "list_local_models", fake_local)
    monkeypatch.setattr(registry.config, "cloud_api_keys", lambda: {})
    monkeypatch.setattr(remote_nodes, "_fetch_node_models", fake_fetch)

    models = [m for m in await registry.list_models() if m.get("remote")]

    assert models == [
        {
            "id": "remote/studio-mac/ollama/qwen:latest",
            "label": "qwen",
            "provider": "remote:studio-mac",
            "type": "cloud",
            "available": True,
            "chat": True,
            "remote": True,
            "node_slug": "studio-mac",
            "node_name": "Studio Mac",
            "node_model_id": "ollama/qwen:latest",
            "route_tags": ["remote-node", "private"],
        }
    ]


async def test_registry_skips_disabled_remote_nodes(monkeypatch):
    async def fake_local():
        return []

    async def fake_fetch(node, token):
        raise AssertionError("disabled nodes should not be queried")

    _add_node(enabled=False)
    monkeypatch.setattr(registry.ollama, "list_local_models", fake_local)
    monkeypatch.setattr(registry.config, "cloud_api_keys", lambda: {})
    monkeypatch.setattr(remote_nodes, "_fetch_node_models", fake_fetch)

    assert [m for m in await registry.list_models() if m.get("remote")] == []


async def test_runtime_streams_remote_completion(monkeypatch):
    _add_node()

    async def fake_stream(model_id, messages):
        assert model_id == "remote/studio-mac/ollama/qwen:latest"
        assert messages == [{"role": "user", "content": "hi"}]
        yield {"type": "token", "text": "hel"}
        yield {"type": "token", "text": "lo"}
        yield {"type": "done"}

    monkeypatch.setattr(remote_nodes, "stream_completion", fake_stream)

    stream = await model_runtime.acompletion(
        "remote/studio-mac/ollama/qwen:latest",
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    chunks = [chunk async for chunk in stream]

    assert [c.choices[0].delta.content for c in chunks] == ["hel", "lo"]


async def test_runtime_collects_remote_non_stream_completion(monkeypatch):
    _add_node()

    async def fake_stream(model_id, messages):
        yield {"type": "token", "text": "done"}

    monkeypatch.setattr(remote_nodes, "stream_completion", fake_stream)

    resp = await model_runtime.acompletion(
        "remote/studio-mac/ollama/qwen:latest",
        messages=[{"role": "user", "content": "hi"}],
        stream=False,
    )

    assert resp.choices[0].message.content == "done"


async def test_remote_completion_rejects_request_above_node_limit():
    _add_node()
    db.update_remote_node(1, max_request_bytes=16_384)

    huge = "x" * 20_000
    with pytest.raises(remote_nodes.RemoteNodeError, match="byte limit"):
        async for _ in remote_nodes.stream_completion(
            "remote/studio-mac/ollama/qwen:latest",
            messages=[{"role": "user", "content": huge}],
        ):
            pass
