"""Workflow starter templates — shape, safety, auto-model resolution, install."""

import pytest
from fastapi.testclient import TestClient

from app import db, main, registry, tools, workflow_templates


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "wt.db")
    db.init_db()


def _fake_models(monkeypatch, models):
    async def fake_list():
        return models
    monkeypatch.setattr(registry, "list_models", fake_list)


def test_templates_use_only_registered_readonly_tools():
    for template in workflow_templates.list_templates():
        for step in template["steps"]:
            if step["type"] != "tool":
                continue
            tool = tools.get(step["config"]["tool"])
            assert tool is not None, f"{template['id']}: unknown tool {step['config']['tool']}"
            # Templates must never trip the mutating-tool trust gate.
            assert tool.mutates is False, f"{template['id']}: mutating tool {tool.name}"


async def test_resolve_prefers_local_chat_models(monkeypatch):
    _fake_models(monkeypatch, [
        {"id": "gpt-4o", "type": "cloud", "available": True, "chat": True},
        {"id": "ollama/vision-vl", "type": "local", "available": True, "chat": True, "vision": True},
        {"id": "ollama/small", "type": "local", "available": True, "chat": True},
        {"id": "ollama/embed", "type": "local", "available": True, "chat": False},
    ])
    resolved = await workflow_templates.resolve_template("web-page-brief")
    ai_steps = [s for s in resolved["steps"] if s["type"] == "ai"]
    assert all(s["config"]["model_id"] == "ollama/small" for s in ai_steps)


async def test_resolve_fails_clearly_without_chat_models(monkeypatch):
    _fake_models(monkeypatch, [])
    with pytest.raises(ValueError):
        await workflow_templates.resolve_template("web-page-brief")


def test_install_creates_editable_workflow(monkeypatch):
    _fake_models(monkeypatch, [
        {"id": "ollama/small", "type": "local", "available": True, "chat": True},
    ])
    client = TestClient(main.app)
    listed = client.get("/api/workflows/templates").json()["templates"]
    assert {t["id"] for t in listed} >= {"web-page-brief", "daily-web-digest", "knowledge-answer"}

    res = client.post("/api/workflows/templates/daily-web-digest/install")
    assert res.status_code == 200
    wf = res.json()
    assert wf["name"] == "Daily web digest"
    assert [s["type"] for s in wf["steps"]] == ["tool", "ai"]
    assert wf["steps"][1]["config"]["model_id"] == "ollama/small"
    # It's a normal workflow now — appears in the regular list.
    assert any(w["id"] == wf["id"] for w in db.list_workflows())

    assert client.post("/api/workflows/templates/nope/install").status_code == 404
