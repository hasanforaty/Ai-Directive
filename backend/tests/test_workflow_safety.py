"""Workflow generated-code safety tests."""

import pytest
from fastapi.testclient import TestClient

from app import db, main, workflow


def _disable_code_sandbox(monkeypatch):
    monkeypatch.setattr(workflow.config, "SANDBOX_CODE_STEP", False)
    monkeypatch.setattr(workflow.sandbox, "available", lambda: False)


@pytest.mark.asyncio
async def test_workflow_rolls_up_estimated_model_usage(monkeypatch):
    async def fake_complete_json(*_args, **_kwargs):
        return {"ok": True}

    monkeypatch.setattr(workflow.structured, "complete_json", fake_complete_json)
    wf = {
        "steps": [
            {
                "type": "ai",
                "label": "decide",
                "config": {"model_id": "ollama/dummy", "instruction": "Return ok."},
                "output_schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}},
            },
        ],
    }

    status, log = await workflow.run_workflow(wf)

    assert status == "ok"
    assert log[0]["usage"]["total_tokens_est"] > 0
    assert log[0]["usage"]["usage_source"] == "estimate"


@pytest.mark.asyncio
async def test_ai_generated_code_blocks_host_fallback(monkeypatch):
    _disable_code_sandbox(monkeypatch)

    step = {
        "type": "code",
        "config": {
            "source": "def run(data):\n    return {'ok': True}",
            "generated_by": "ai_planner",
        },
    }

    with pytest.raises(RuntimeError, match="AI-generated workflow code is blocked"):
        await workflow.run_step(step, {})


@pytest.mark.asyncio
async def test_ai_generated_code_can_be_explicitly_allowed_on_host(monkeypatch):
    _disable_code_sandbox(monkeypatch)

    step = {
        "type": "code",
        "config": {
            "source": "def run(data):\n    return {'ok': True}",
            "generated_by": "ai_planner",
        },
    }

    assert await workflow.run_step(step, {}, allow_host_generated_code=True) == {"ok": True}


@pytest.mark.asyncio
async def test_user_authored_code_keeps_host_fallback(monkeypatch):
    _disable_code_sandbox(monkeypatch)

    step = {
        "type": "code",
        "config": {"source": "def run(data):\n    return {'trusted': True}"},
    }

    assert await workflow.run_step(step, {}) == {"trusted": True}


@pytest.mark.asyncio
async def test_nested_ai_generated_code_blocks_in_map(monkeypatch):
    _disable_code_sandbox(monkeypatch)

    step = {
        "type": "map",
        "config": {
            "over": "items",
            "step": {
                "type": "code",
                "config": {
                    "source": "def run(data):\n    return {'value': data['value']}",
                    "generated_by": "ai_planner",
                },
            },
        },
    }

    with pytest.raises(RuntimeError, match="AI-generated workflow code is blocked"):
        await workflow.run_step(step, {"items": [{"value": 1}]})


@pytest.mark.asyncio
async def test_mutating_tool_step_requires_explicit_trust(tmp_path):
    step = {
        "type": "tool",
        "label": "write",
        "config": {"tool": "write_file", "params": {"path": str(tmp_path / "out.txt"), "content": "hi"}},
    }

    with pytest.raises(RuntimeError, match="mutates state"):
        await workflow.run_step(step, {})

    assert await workflow.run_step(step, {}, allow_mutating_tools=True) == {
        "path": str(tmp_path / "out.txt"),
        "bytes": 2,
    }


@pytest.mark.asyncio
async def test_scheduled_mutating_tool_requires_persistent_step_trust(tmp_path):
    untrusted = {
        "steps": [
            {
                "type": "tool",
                "label": "write",
                "config": {"tool": "write_file", "params": {"path": str(tmp_path / "blocked.txt"), "content": "x"}},
            },
        ],
    }

    status, log = await workflow.run_workflow(untrusted, allow_trusted_mutating_tools=True)

    assert status == "error"
    assert "mutates state" in log[0]["error"]
    assert not (tmp_path / "blocked.txt").exists()

    trusted = {
        "steps": [
            {
                "type": "tool",
                "label": "write",
                "config": {
                    "tool": "write_file",
                    "params": {"path": str(tmp_path / "allowed.txt"), "content": "ok"},
                    "trust_mutation": True,
                },
            },
        ],
    }

    status, log = await workflow.run_workflow(trusted, allow_trusted_mutating_tools=True)

    assert status == "ok"
    assert log[0]["status"] == "done"
    assert (tmp_path / "allowed.txt").read_text() == "ok"


def test_workflow_run_endpoint_rejects_untrusted_mutating_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "workflow.db")
    db.init_db()

    with TestClient(main.app) as client:
        created = client.post("/api/workflows", json={
            "name": "write",
            "steps": [
                {
                    "type": "tool",
                    "label": "write",
                    "config": {
                        "tool": "write_file",
                        "params": {"path": str(tmp_path / "out.txt"), "content": "hi"},
                    },
                },
            ],
        }).json()

        blocked = client.post(f"/api/workflows/{created['id']}/run", json={})
        allowed = client.post(f"/api/workflows/{created['id']}/run", json={"allow_mutating_tools": True})

    assert blocked.status_code == 400
    assert "allow_mutating_tools=true" in blocked.json()["detail"]
    assert allowed.status_code == 200


def test_workflow_safety_endpoint(monkeypatch):
    _disable_code_sandbox(monkeypatch)

    with TestClient(main.app) as client:
        res = client.get("/api/workflows/safety")

    assert res.status_code == 200
    assert res.json() == {
        "sandbox_code_step_enabled": False,
        "sandbox_available": False,
        "code_steps_sandboxed": False,
        "generated_code_requires_approval": True,
    }
