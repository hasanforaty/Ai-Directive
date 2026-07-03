from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, main
from app.agents import roles
from app.agents import role_catalog
from app.patterns import agent as agent_mod
from app.patterns.agent import AgentPattern
from app.patterns.base import ChatRequest


def test_builtin_roles_load_from_markdown():
    assert {"planner", "coder", "reviewer", "tester", "researcher", "data_analyst"} <= set(roles.ROLES)
    assert roles.ROLES["planner"].tools == ["read_file", "list_dir"]
    assert "You are a planner" in roles.ROLES["planner"].system
    assert roles.ROLES["planner"].source and roles.ROLES["planner"].source.endswith("planner.md")


def test_custom_role_dir_overrides_builtin(tmp_path: Path):
    custom = tmp_path / "roles"
    custom.mkdir()
    (custom / "planner.md").write_text(
        """---
name: planner
description: Custom planning role.
tools:
  - read_file
model: ollamacloud/qwen3-coder:480b
---

You are the custom planner.
""",
        encoding="utf-8",
    )

    loaded, errors = roles.load_roles(custom_dir=custom)

    assert errors == {}
    assert loaded["planner"].description == "Custom planning role."
    assert loaded["planner"].tools == ["read_file"]
    assert loaded["planner"].model == "ollamacloud/qwen3-coder:480b"
    assert loaded["planner"].system == "You are the custom planner."


def test_malformed_custom_role_is_quarantined(tmp_path: Path):
    custom = tmp_path / "roles"
    custom.mkdir()
    bad = custom / "bad.md"
    bad.write_text(
        """---
name: bad
tools:
  - read_file
---

Missing description.
""",
        encoding="utf-8",
    )

    loaded, errors = roles.load_roles(custom_dir=custom)

    assert "bad" not in loaded
    assert str(bad) in errors
    assert "description" in errors[str(bad)]


def test_load_role_file_requires_body(tmp_path: Path):
    path = tmp_path / "empty.md"
    path.write_text(
        """---
name: empty
description: Empty body.
tools: [read_file]
---
""",
        encoding="utf-8",
    )

    with pytest.raises(roles.RoleLoadError, match="body"):
        roles.load_role_file(path)


async def test_subagent_uses_role_model_override(monkeypatch):
    captured = {}

    async def fake_run_and_collect(req):
        captured["model_id"] = req.model_id
        return {"answer": "ok", "steps": []}

    monkeypatch.setattr(agent_mod, "run_and_collect", fake_run_and_collect)
    role = roles.Role(
        name="cloud_reviewer",
        description="Review with cloud model.",
        system="Review.",
        tools=["read_file"],
        model="ollamacloud/qwen3-coder:480b",
    )

    parent = ChatRequest(messages=[], model_id="ollama/local", options={})
    result = await AgentPattern()._run_subagent(
        parent, role, "check this", "auto", None, None, 1, 3, 30,
    )

    assert result["role"] == "cloud_reviewer"
    assert captured["model_id"] == "ollamacloud/qwen3-coder:480b"


async def test_delegate_marks_empty_child_answer_as_error(monkeypatch):
    async def fake_decide(*args, **kwargs):
        calls = fake_decide.calls
        fake_decide.calls += 1
        if calls == 0:
            return {"thought": "delegate", "action": "delegate", "action_input": {"role": "researcher", "goal": "answer only OK"}}
        return {"thought": "stop", "action": "finish", "action_input": {"answer": "done"}}
    fake_decide.calls = 0

    async def fake_run_and_collect(req):
        return {"answer": "", "steps": [], "error": "child failed"}

    monkeypatch.setattr(agent_mod.structured, "decide", fake_decide)
    monkeypatch.setattr(agent_mod, "run_and_collect", fake_run_and_collect)
    req = ChatRequest(messages=[], model_id="ollama/local", options={
        "goal": "delegate", "tools": ["delegate"], "max_steps": 2,
    })

    observations = []
    async for ev in AgentPattern().stream(req):
        if ev.data.get("phase") == "observation":
            observations.append(ev.data["result"])

    assert observations[0]["error"] == "child failed"


def test_role_catalog_lists_reviewed_entries():
    entries = role_catalog.list_entries()
    keys = {e["key"] for e in entries}
    assert {"security_reviewer", "frontend_reviewer", "qa_debugger"} <= keys
    assert {"api_contract_reviewer", "provider_routing_reviewer", "rag_curator", "release_checker"} <= keys
    assert {"optimist", "skeptic", "devils_advocate", "pragmatist"} <= keys
    assert all(e["source_url"].startswith("https://github.com/") for e in entries)


def test_stance_personas_catalog_entries():
    """Verify the four debate stance personas are in the catalog."""
    entries = role_catalog.list_entries()
    stance_keys = {e["key"] for e in entries if e.get("category") == "debate"}
    assert {"optimist", "skeptic", "devils_advocate", "pragmatist"} <= stance_keys
    for key in ["optimist", "skeptic", "devils_advocate", "pragmatist"]:
        entry = next(e for e in entries if e["key"] == key)
        assert entry["tools"] == []
        assert "debate" in entry["description"].lower() or "stance" in entry["description"].lower()


def test_stance_personas_load_from_catalog_files(tmp_path: Path, monkeypatch):
    """Verify the four debate stance personas can be loaded from their catalog files."""
    stance_roles = {"optimist", "skeptic", "devils_advocate", "pragmatist"}
    roles_dir = tmp_path / "agent-roles"
    monkeypatch.setattr(config, "AGENT_ROLES_DIR", roles_dir)

    # Install each stance persona and verify it loads correctly
    for key in stance_roles:
        loaded = role_catalog.install(key, target_dir=roles_dir)
        assert key in loaded, f"Role '{key}' not found after install"
        role = loaded[key]
        assert role.name == key
        assert role.system, f"Role '{key}' has empty system prompt"
        assert len(role.system) > 50, f"Role '{key}' system prompt too short"
        assert role.tools == []
        assert "You are" in role.system or "you are" in role.system


def test_role_catalog_api_install_roundtrip(tmp_path: Path, monkeypatch):
    roles_dir = tmp_path / "agent-roles"
    monkeypatch.setattr(config, "AGENT_ROLES_DIR", roles_dir)
    roles.reload_roles(custom_dir=roles_dir)

    try:
        client = TestClient(main.app)
        before = client.get("/api/agent/roles/catalog")
        assert before.status_code == 200
        security = next(e for e in before.json()["entries"] if e["key"] == "security_reviewer")
        assert security["installed"] is False

        res = client.post("/api/agent/roles/install", json={"key": "security_reviewer"})
        assert res.status_code == 200
        body = res.json()
        assert (roles_dir / "security_reviewer.md").is_file()
        assert any(r["name"] == "security_reviewer" for r in body["roles"])

        after = client.get("/api/agent/roles/catalog").json()
        security = next(e for e in after["entries"] if e["key"] == "security_reviewer")
        assert security["installed"] is True
    finally:
        roles.reload_roles(custom_dir=tmp_path / "missing")
