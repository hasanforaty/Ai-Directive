"""First-run diagnostics tests (mocked Ollama + registry — no real services)."""

from app import diagnostics
from app.providers.agentrouter import AuthCheck


def _mock(monkeypatch, *, reachable, local, cloud, in_docker=False, host="http://localhost:11434"):
    async def fake_reachable():
        return reachable

    async def fake_local():
        return [{"id": f"ollama/m{i}"} for i in range(local)]

    async def fake_models():
        return [{"id": f"cloud/c{i}", "type": "cloud", "available": i < cloud} for i in range(3)]

    monkeypatch.setattr(diagnostics.ollama, "is_reachable", fake_reachable)
    monkeypatch.setattr(diagnostics.ollama, "list_local_models", fake_local)
    monkeypatch.setattr(diagnostics.ollama, "ollama_host", lambda: host)
    monkeypatch.setattr(diagnostics.registry, "list_models", fake_models)
    monkeypatch.setattr(diagnostics, "running_in_docker", lambda: in_docker)
    monkeypatch.setattr(diagnostics.config, "cloud_api_keys", lambda: {})


def _by_id(result):
    return {c["id"]: c for c in result["checks"]}


async def test_all_good_when_ollama_has_models(monkeypatch):
    _mock(monkeypatch, reachable=True, local=2, cloud=0)
    r = await diagnostics.collect()
    assert r["ok"] is True
    assert r["ollama"]["model_count"] == 2
    assert _by_id(r)["ollama_ready"]["level"] == "ok"


async def test_ollama_running_but_empty_warns(monkeypatch):
    _mock(monkeypatch, reachable=True, local=0, cloud=0)
    r = await diagnostics.collect()
    assert r["ok"] is False                                  # no models anywhere
    assert _by_id(r)["ollama_no_models"]["level"] == "warn"


async def test_cloud_keys_make_it_usable_without_ollama(monkeypatch):
    _mock(monkeypatch, reachable=False, local=0, cloud=2)
    r = await diagnostics.collect()
    assert r["ok"] is True                                   # cloud is enough to chat
    assert r["cloud"]["available_model_count"] == 2
    assert _by_id(r)["cloud_ready"]["level"] == "ok"


async def test_unreachable_outside_docker_has_plain_fix(monkeypatch):
    _mock(monkeypatch, reachable=False, local=0, cloud=0)
    r = await diagnostics.collect()
    assert r["ok"] is False
    check = _by_id(r)["ollama_unreachable"]
    assert check["level"] == "error"
    assert check["fix_action"] is None                       # no one-click fix off-Docker
    assert "ollama serve" in check["fix"]


async def test_unreachable_in_docker_offers_host_fix(monkeypatch):
    _mock(monkeypatch, reachable=False, local=0, cloud=0, in_docker=True)
    r = await diagnostics.collect()
    check = _by_id(r)["ollama_unreachable_docker"]
    assert check["level"] == "error"
    assert check["fix_action"]["kind"] == "set_ollama_host"
    assert "host.docker.internal" in check["fix_action"]["host"]


async def test_docker_with_remote_host_no_localhost_fix(monkeypatch):
    # In Docker but already pointed at a real host → don't suggest the localhost fix.
    _mock(monkeypatch, reachable=False, local=0, cloud=0, in_docker=True,
          host="http://192.168.1.50:11434")
    r = await diagnostics.collect()
    assert "ollama_unreachable" in _by_id(r)                 # plain variant, not the docker one


async def test_diagnostics_flags_agentrouter_unauthorized_client(monkeypatch):
    _mock(monkeypatch, reachable=False, local=0, cloud=1)

    async def fake_agentrouter_check(key):
        assert key == "AR_KEY"
        return AuthCheck(
            ok=False,
            status_code=401,
            error_type="unauthorized_client_error",
            message="unauthorized client detected",
        )

    monkeypatch.setattr(diagnostics.config, "cloud_api_keys", lambda: {"agentrouter": "AR_KEY"})
    monkeypatch.setattr(diagnostics.agentrouter, "check_auth", fake_agentrouter_check)

    out = await diagnostics.collect()
    checks = _by_id(out)

    assert checks["agentrouter_auth_rejected"]["level"] == "warn"
    assert "unauthorized_client_error" in checks["agentrouter_auth_rejected"]["detail"]
    assert "rejected this app/client" in checks["agentrouter_auth_rejected"]["fix"]
