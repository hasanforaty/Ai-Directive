"""Agent loop control-flow tests (mocked model — no real inference, no Docker)."""

import tempfile
from pathlib import Path

import pytest

from app import structured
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
        [{"thought": "loop", "action": "list_dir", "action_input": {"path": "."}}] * 10))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "x", "tools": ["list_dir"], "max_steps": 3})
    events = await _collect(req)
    assert events[-1].type == "error"
    assert "step limit" in events[-1].text
