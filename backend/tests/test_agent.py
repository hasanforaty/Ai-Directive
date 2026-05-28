"""Agent loop control-flow tests (mocked model — no real inference, no Docker)."""

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db, main, structured, tools, web
from app.patterns.agent import AgentPattern, run_and_collect
from app.patterns.base import ChatRequest


def _script(decisions):
    """Make a fake structured.decide that returns scripted decisions."""
    state = {"i": 0}

    async def fake(*a, **k):
        d = decisions[state["i"]]
        state["i"] += 1
        return d
    return fake


async def _collect(req):
    events = []
    async for ev in AgentPattern().stream(req):
        events.append(ev)
    return events


async def test_agent_runs_tool_then_finishes(monkeypatch):
    ws = Path(tempfile.mkdtemp())
    (ws / "a.txt").write_text("hi")
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "list", "action": "list_dir", "action_input": {"path": "."}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "found 1 file"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "list", "tools": ["read_file", "list_dir"], "workspace": ws})
    events = await _collect(req)
    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert obs and obs[0].data["result"]["count"] == 1
    assert events[-1].type == "done"
    answer = next(e.text for e in events if e.type == "token")
    assert answer == "found 1 file"


async def test_agent_collects_estimated_step_usage(monkeypatch, tmp_path):
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "list files", "action": "list_dir", "action_input": {"path": "."}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    (tmp_path / "a.txt").write_text("hi")
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "list", "tools": ["list_dir"], "workspace": tmp_path})

    result = await run_and_collect(req)

    assert result["steps"][0]["usage"]["total_tokens_est"] > 0
    assert result["steps"][0]["usage"]["usage_source"] == "estimate"


async def test_agent_rejects_unknown_tool_and_continues(monkeypatch):
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "?", "action": "nonexistent", "action_input": {}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "x", "tools": ["read_file", "list_dir"]})
    events = await _collect(req)
    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert "error" in obs[0].data["result"]          # unknown tool surfaced as observation
    assert events[-1].type == "done"                  # loop recovered and finished


def test_sensitive_read_tool_metadata_is_explicit():
    assert tools.get("read_file").sensitive_read is True
    assert "local file" in tools.get("read_file").sensitive_reason
    assert tools.get("list_dir").sensitive_read is True
    assert tools.get("rag_search").sensitive_read is True
    assert tools.get("web_search").sensitive_read is False


async def test_agent_allows_non_sensitive_tool_without_approval(monkeypatch):
    monkeypatch.setattr(web, "search", lambda query, max_results: [
        {"title": "Example", "url": "https://example.test", "snippet": query}
    ])
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "search", "action": "web_search", "action_input": {"query": "news"}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "search", "tools": ["web_search"]})

    events = await _collect(req)

    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert obs[0].data["result"]["results"][0]["title"] == "Example"
    assert not [e for e in events if e.data.get("phase") == "await_approval"]


async def test_agent_blocks_sensitive_read_without_approval_or_allowlist(monkeypatch, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "read", "action": "read_file", "action_input": {"path": str(secret)}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "read", "tools": ["read_file"]})

    events = await _collect(req)

    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert "outside a narrowed safe context" in obs[0].data["result"]["error"]
    assert "private" not in str(obs[0].data["result"])


async def test_agent_allows_project_scoped_read_in_auto_mode(monkeypatch, tmp_path):
    project = tmp_path / "project"
    backend = project / "backend"
    backend.mkdir(parents=True)
    (project / "README.md").write_text("project read ok")
    monkeypatch.setattr(config, "BACKEND_DIR", backend)
    monkeypatch.setattr(config, "WORKSPACES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(config, "browse_roots", lambda: [tmp_path])
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "read", "action": "read_file", "action_input": {"path": "README.md"}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy", options={
        "goal": "read readme", "tools": ["read_file"],
    })

    events = await _collect(req)

    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert obs[0].data["result"]["content"] == "project read ok"


async def test_agent_allows_approved_sensitive_read(monkeypatch, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    approvals = []

    async def approver(decision):
        approvals.append(decision["action"])
        return True

    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "read", "action": "read_file", "action_input": {"path": str(secret)}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy", options={
        "goal": "read", "tools": ["read_file"], "mode": "approve", "approver": approver,
    })

    events = await _collect(req)

    waits = [e for e in events if e.data.get("phase") == "await_approval"]
    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert waits[0].data["sensitive_read"] is True
    assert approvals == ["read_file"]
    assert obs[0].data["result"]["content"] == "private"


async def test_agent_allows_sensitive_read_with_explicit_allowlist(monkeypatch, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "read", "action": "read_file", "action_input": {"path": str(secret)}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy", options={
        "goal": "read", "tools": ["read_file"], "sensitive_tool_allowlist": ["read_file"],
    })

    events = await _collect(req)

    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert obs[0].data["result"]["content"] == "private"
    assert not [e for e in events if e.data.get("phase") == "await_approval"]


async def test_agent_unknown_tool_fails_closed_before_tool_run(monkeypatch):
    async def fail_if_called(*args, **kwargs):
        raise AssertionError("unknown tool should not run")

    monkeypatch.setattr(tools, "run_tool", fail_if_called)
    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "bad", "action": "not_a_tool", "action_input": {}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "x", "tools": ["web_search"]})

    events = await _collect(req)

    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert "unknown tool 'not_a_tool'" in obs[0].data["result"]["error"]
    assert events[-1].type == "done"


async def test_agent_mutating_approval_behavior_unchanged(monkeypatch, tmp_path):
    approvals = []

    async def approver(decision):
        approvals.append(decision["action"])
        return True

    monkeypatch.setattr(structured, "decide", _script([
        {"thought": "write", "action": "write_file", "action_input": {"path": "out.txt", "content": "hi"}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy", options={
        "goal": "write", "tools": ["write_file"], "workspace": tmp_path,
        "mode": "approve", "approver": approver,
    })

    events = await _collect(req)

    waits = [e for e in events if e.data.get("phase") == "await_approval"]
    assert approvals == ["write_file"]
    assert waits[0].data["tool"] == "write_file"
    assert "sensitive_read" not in waits[0].data
    assert (tmp_path / "out.txt").read_text() == "hi"


async def test_agent_use_skill_narrows_available_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(structured, "decide", _script([
        {
            "thought": "review first",
            "action": "use_skill",
            "action_input": {"skill": "code_review", "arguments": {"scope": "a.txt"}},
        },
        {"thought": "try write", "action": "write_file", "action_input": {"path": "x.txt", "content": "x"}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy", options={
        "goal": "review",
        "tools": ["read_file", "list_dir", "write_file"],
        "workspace": tmp_path,
    })

    events = await _collect(req)
    obs = [e for e in events if e.data.get("phase") == "observation"]

    assert obs[0].data["result"]["loaded"] is True
    assert obs[0].data["result"]["allowed_tools"] == ["read_file", "list_dir"]
    assert "unknown tool 'write_file'" in obs[1].data["result"]["error"]
    assert events[-1].type == "done"


async def test_agent_step_cap_errors(monkeypatch):
    # Never finishes -> should hit the step cap and emit an error.
    monkeypatch.setattr(structured, "decide", _script(
        [{"thought": "loop", "action": "list_dir", "action_input": {"path": "/etc"}}] * 10))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "x", "tools": ["list_dir"], "max_steps": 3})
    events = await _collect(req)
    assert events[-1].type == "error"
    assert "step limit" in events[-1].text
    assert any(e.type == "token" and "I could not complete the agent run" in e.text for e in events)


async def test_agent_breaks_repeated_successful_tool_loop(monkeypatch, tmp_path):
    (tmp_path / "a.txt").write_text("hi")
    monkeypatch.setattr(structured, "decide", _script(
        [{"thought": "loop", "action": "list_dir", "action_input": {"path": "."}}] * 10))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "list once", "tools": ["list_dir"], "workspace": tmp_path, "max_steps": 8})

    events = await _collect(req)

    observations = [e for e in events if e.data.get("phase") == "observation"]
    assert len(observations) == 2
    assert events[-1].type == "error"
    assert "repeated the same successful list_dir call" in events[-1].text
    assert any(e.type == "token" and "Last action: list_dir" in e.text for e in events)


async def test_agent_relative_host_paths_resolve_against_default_browse_root(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("ok")
    monkeypatch.setattr(config, "BACKEND_DIR", project / "backend")
    monkeypatch.setattr(config, "WORKSPACES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(config, "browse_roots", lambda: [tmp_path])

    out = await tools.run_tool(tools.get("read_file"), {"path": "README.md"}, tools.ToolContext())

    assert out["path"] == str(project / "README.md")
    assert out["content"] == "ok"


def test_agent_run_rejects_missing_data_file_without_creating_session(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "WORKSPACES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(config, "browse_roots", lambda: [tmp_path])
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    db.init_db()

    with TestClient(main.app) as client:
        res = client.post("/api/agent/run", json={
            "goal": "analyze",
            "model_id": "ollama/test",
            "data_files": [str(tmp_path / "missing.csv")],
        })

    assert res.status_code == 400
    assert db.list_agent_sessions() == []


def test_agent_run_copy_failure_marks_session_error(tmp_path, monkeypatch):
    data_file = tmp_path / "data.csv"
    data_file.write_text("x,y\n1,2\n")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "WORKSPACES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(config, "browse_roots", lambda: [tmp_path])
    monkeypatch.setenv("AIDIR_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setattr(main.shutil, "copy2", lambda *a, **k: (_ for _ in ()).throw(OSError("copy failed")))
    db.init_db()

    with TestClient(main.app) as client:
        res = client.post("/api/agent/run", json={
            "goal": "analyze",
            "model_id": "ollama/test",
            "data_files": [str(data_file)],
        })

    assert res.status_code == 400
    sessions = db.list_agent_sessions()
    assert len(sessions) == 1
    assert sessions[0]["status"] == "error"
    assert "copy failed" in (sessions[0]["error"] or "")
