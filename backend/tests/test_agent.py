"""Agent loop control-flow tests (mocked model — no real inference, no Docker)."""

import tempfile
from pathlib import Path

import pytest

from app import structured
from app.patterns.agent import AgentPattern
from app.patterns.base import ChatRequest


def _script(decisions):
    """Make a fake structured.complete_json that returns scripted decisions."""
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
    monkeypatch.setattr(structured, "complete_json", _script([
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


async def test_agent_rejects_unknown_tool_and_continues(monkeypatch):
    monkeypatch.setattr(structured, "complete_json", _script([
        {"thought": "?", "action": "nonexistent", "action_input": {}},
        {"thought": "done", "action": "finish", "action_input": {"answer": "ok"}},
    ]))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "x", "tools": ["read_file", "list_dir"]})
    events = await _collect(req)
    obs = [e for e in events if e.data.get("phase") == "observation"]
    assert "error" in obs[0].data["result"]          # unknown tool surfaced as observation
    assert events[-1].type == "done"                  # loop recovered and finished


async def test_agent_step_cap_errors(monkeypatch):
    # Never finishes -> should hit the step cap and emit an error.
    monkeypatch.setattr(structured, "complete_json", _script(
        [{"thought": "loop", "action": "list_dir", "action_input": {"path": "."}}] * 10))
    req = ChatRequest(messages=[], model_id="ollama/dummy",
                      options={"goal": "x", "tools": ["list_dir"], "max_steps": 3})
    events = await _collect(req)
    assert events[-1].type == "error"
    assert "step limit" in events[-1].text
