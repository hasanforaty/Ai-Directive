"""Research-backed orchestration patterns and tools."""

import pytest
from fastapi.testclient import TestClient

from app import db, main, tools
from app.patterns import get_pattern, list_patterns
from app.patterns.base import ChatRequest
from app.patterns.debate import CRITIQUE_SYSTEM as DEBATE_CRITIQUE_SYSTEM
from app.patterns.debate import JUDGE_SYSTEM as DEBATE_JUDGE_SYSTEM
from app.patterns.self_refine import CRITIQUE_SYSTEM, DRAFT_SYSTEM, REVISE_SYSTEM
from app.patterns.self_moa import AGGREGATOR_SYSTEM as SELF_MOA_AGGREGATOR_SYSTEM
from app.patterns.self_moa import CANDIDATE_SYSTEM as SELF_MOA_CANDIDATE_SYSTEM
from app.patterns.solo_performance import SOLO_SYSTEM


class _Delta:
    def __init__(self, content: str):
        self.content = content


class _Message:
    def __init__(self, content: str):
        self.content = content


class _Choice:
    def __init__(self, *, delta: _Delta | None = None, message: _Message | None = None):
        self.delta = delta
        self.message = message


class _Chunk:
    def __init__(self, text: str):
        self.choices = [_Choice(delta=_Delta(text))]


class _Response:
    def __init__(self, text: str):
        self.choices = [_Choice(message=_Message(text))]


async def _stream(*texts: str):
    for text in texts:
        yield _Chunk(text)


class _CapturePattern:
    def __init__(self):
        self.req = None

    async def stream(self, req):
        self.req = req
        from app.patterns.base import StreamEvent
        yield StreamEvent("token", source="judge", text="ok")
        yield StreamEvent("done", source="judge")


@pytest.mark.asyncio
async def test_solo_performance_pattern_streams_with_inner_panel_prompt(monkeypatch):
    captured = {}

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        captured["model_id"] = model_id
        captured["messages"] = messages
        assert stream is True
        return _stream("final ", "answer")

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    pattern = get_pattern("solo_performance")
    events = [event async for event in pattern.stream(ChatRequest(
        messages=[{"role": "user", "content": "Solve this."}],
        model_id="ollama/test",
    ))]

    assert any(row["id"] == "solo_performance" for row in list_patterns())
    assert captured["model_id"] == "ollama/test"
    assert captured["messages"][0] == {"role": "system", "content": SOLO_SYSTEM}
    assert "".join(event.text for event in events if event.type == "token") == "final answer"
    assert events[-1].type == "done"


@pytest.mark.asyncio
async def test_solo_performance_tool_is_read_only_and_calls_model(monkeypatch):
    captured = {}

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        captured["model_id"] = model_id
        captured["messages"] = messages
        assert stream is False
        return _Response("tool answer")

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    tool = tools.get("solo_performance_prompt")
    result = await tools.run_tool(
        tool,
        {"model_id": "ollama/test", "prompt": "Check the plan."},
        tools.ToolContext(),
    )

    assert tool is not None
    assert tool.mutates is False
    assert result == {"model_id": "ollama/test", "answer": "tool answer"}
    assert captured["messages"][0]["content"] == SOLO_SYSTEM


@pytest.mark.asyncio
async def test_self_refine_pattern_drafts_critiques_and_streams_revision(monkeypatch):
    calls = []
    responses = iter(["draft text", "critique text"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        calls.append({"model_id": model_id, "messages": messages, "stream": stream})
        if stream:
            return _stream("revised ", "answer")
        return _Response(next(responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    pattern = get_pattern("self_refine")
    events = [event async for event in pattern.stream(ChatRequest(
        messages=[{"role": "user", "content": "Improve this."}],
        model_id="ollama/test",
    ))]

    assert any(row["id"] == "self_refine" for row in list_patterns())
    assert calls[0]["messages"][0]["content"] == DRAFT_SYSTEM
    assert calls[1]["messages"][0]["content"] == CRITIQUE_SYSTEM
    assert calls[2]["messages"][0]["content"] == REVISE_SYSTEM
    assert calls[2]["stream"] is True
    assert "".join(event.text for event in events if event.type == "token") == "revised answer"
    assert [event.data.get("phase") for event in events if event.type == "status"][:3] == ["draft", "critique", "revise"]


@pytest.mark.asyncio
async def test_self_refine_tool_returns_intermediates(monkeypatch):
    responses = iter(["draft", "critique", "final"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        assert stream is False
        return _Response(next(responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    tool = tools.get("self_refine_prompt")
    result = await tools.run_tool(
        tool,
        {"model_id": "ollama/test", "prompt": "Check this."},
        tools.ToolContext(),
    )

    assert tool is not None
    assert tool.mutates is False
    assert result == {"model_id": "ollama/test", "draft": "draft", "critique": "critique", "answer": "final"}


@pytest.mark.asyncio
async def test_debate_pattern_answers_critiques_and_judges(monkeypatch):
    calls = []
    critique_responses = iter(["critique-a", "critique-b"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        calls.append({"model_id": model_id, "messages": messages, "stream": stream})
        if stream:
            if model_id == "judge-model":
                return _stream("verdict")
            return _stream(f"{model_id}-answer")
        return _Response(next(critique_responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    pattern = get_pattern("debate")
    events = [event async for event in pattern.stream(ChatRequest(
        messages=[{"role": "user", "content": "Should we ship?"}],
        model_id="member-a",
        options={"members": ["member-a", "member-b"], "judge": "judge-model"},
    ))]

    assert any(row["id"] == "debate" for row in list_patterns())
    assert any(call["messages"][0]["content"] == DEBATE_CRITIQUE_SYSTEM for call in calls)
    assert calls[-1]["model_id"] == "judge-model"
    assert calls[-1]["messages"][0]["content"] == DEBATE_JUDGE_SYSTEM
    assert "".join(event.text for event in events if event.source == "judge" and event.type == "token") == "verdict"
    assert any(event.data.get("phase") == "debate_critiques" for event in events if event.type == "status")


@pytest.mark.asyncio
async def test_debate_tool_returns_answers_critiques_and_verdict(monkeypatch):
    responses = iter(["answer-a", "answer-b", "critique-a", "critique-b", "verdict"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        assert stream is False
        return _Response(next(responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    tool = tools.get("multi_agent_debate")
    result = await tools.run_tool(
        tool,
        {"members": ["member-a", "member-b"], "judge": "judge-model", "prompt": "Pick a route."},
        tools.ToolContext(),
    )

    assert tool is not None
    assert tool.mutates is False
    assert result["members"] == ["member-a", "member-b"]
    assert result["judge"] == "judge-model"
    assert result["answers"] == {"member-a": "answer-a", "member-b": "answer-b"}
    assert result["critiques"] == {"member-a": "critique-a", "member-b": "critique-b"}
    assert result["answer"] == "verdict"


def test_chat_forwards_debate_members_and_judge(monkeypatch):
    db.init_db()
    capture = _CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda pattern_id: capture if pattern_id == "debate" else None)
    monkeypatch.setattr(main.prompt_budget, "fit_messages", lambda _model_id, messages, **kwargs: type("Budget", (), {"messages": messages, "report": {}})())

    conv = db.create_conversation(kind="debate")
    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "conversation_id": conv["id"],
            "content": "Debate this.",
            "model_id": "member-a",
            "pattern_id": "debate",
            "members": ["member-a", "member-b"],
            "judge": "judge-model",
        })

    assert response.status_code == 200
    assert capture.req.options == {"members": ["member-a", "member-b"], "judge": "judge-model",
                                   "member_systems": {}}


@pytest.mark.asyncio
async def test_self_moa_pattern_samples_candidates_and_streams_aggregate(monkeypatch):
    calls = []
    responses = iter(["candidate-1", "candidate-2"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        calls.append({"model_id": model_id, "messages": messages, "stream": stream})
        if stream:
            return _stream("aggregate ", "answer")
        return _Response(next(responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    pattern = get_pattern("self_moa")
    events = [event async for event in pattern.stream(ChatRequest(
        messages=[{"role": "user", "content": "Choose a design."}],
        model_id="ollama/test",
        options={"candidate_count": 2},
    ))]

    assert any(row["id"] == "self_moa" for row in list_patterns())
    assert calls[0]["messages"][0]["content"] == SELF_MOA_CANDIDATE_SYSTEM
    assert calls[1]["messages"][0]["content"] == SELF_MOA_CANDIDATE_SYSTEM
    assert calls[2]["messages"][0]["content"] == SELF_MOA_AGGREGATOR_SYSTEM
    assert calls[2]["stream"] is True
    assert "".join(event.text for event in events if event.source == "aggregator" and event.type == "token") == "aggregate answer"
    assert [event.data.get("phase") for event in events if event.type == "status"] == ["candidate", "candidate", "aggregate"]


@pytest.mark.asyncio
async def test_self_moa_tool_returns_candidates_and_final_answer(monkeypatch):
    responses = iter(["candidate-a", "candidate-b", "candidate-c", "final"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        assert stream is False
        return _Response(next(responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    tool = tools.get("self_moa_prompt")
    result = await tools.run_tool(
        tool,
        {"model_id": "ollama/test", "prompt": "Pick a route.", "candidate_count": 3},
        tools.ToolContext(),
    )

    assert tool is not None
    assert tool.mutates is False
    assert result == {
        "model_id": "ollama/test",
        "candidate_count": 3,
        "candidates": ["candidate-a", "candidate-b", "candidate-c"],
        "answer": "final",
    }


@pytest.mark.asyncio
async def test_chain_of_agents_tool_chunks_and_synthesizes(monkeypatch):
    calls = []
    responses = iter(["state-1", "state-2", "state-3", "final-answer"])

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        calls.append({"model_id": model_id, "messages": messages, "stream": stream})
        assert stream is False
        return _Response(next(responses))

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    tool = tools.get("chain_of_agents_summarize")
    result = await tools.run_tool(
        tool,
        {
            "model_id": "ollama/test",
            "task": "Find risks.",
            "text": "a" * 1200,
            "chunk_chars": 500,
        },
        tools.ToolContext(),
    )

    assert tool is not None
    assert tool.mutates is False
    assert result["chunk_count"] == 3
    assert result["partials"] == ["state-1", "state-2", "state-3"]
    assert result["state"] == "state-3"
    assert result["answer"] == "final-answer"
    assert len(calls) == 4
    assert "Previous running state:\nstate-1" in calls[1]["messages"][1]["content"]


@pytest.mark.asyncio
async def test_co_storm_scaffold_tool_builds_research_plan_prompt(monkeypatch):
    captured = {}

    async def fake_acompletion(model_id, *, messages, stream=False, **kwargs):
        captured["model_id"] = model_id
        captured["messages"] = messages
        assert stream is False
        return _Response("expert scaffold")

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    tool = tools.get("co_storm_scaffold")
    result = await tools.run_tool(
        tool,
        {
            "model_id": "ollama/test",
            "question": "How should we evaluate local councils?",
            "sources": ["paper A", "https://example.test/source"],
            "perspective_count": 20,
        },
        tools.ToolContext(),
    )

    assert tool is not None
    assert tool.mutates is False
    assert result == {
        "model_id": "ollama/test",
        "question": "How should we evaluate local councils?",
        "perspective_count": 8,
        "source_count": 2,
        "scaffold": "expert scaffold",
    }
    assert captured["model_id"] == "ollama/test"
    assert "Co-STORM-style research scaffold" in captured["messages"][0]["content"]
    assert "paper A" in captured["messages"][1]["content"]


def test_co_storm_scaffold_api_uses_registered_tool(monkeypatch):
    captured = {}

    async def fake_run_tool(tool, params, ctx):
        captured["tool"] = tool.name
        captured["params"] = params
        assert isinstance(ctx, tools.ToolContext)
        return {
            "model_id": params["model_id"],
            "question": params["question"],
            "perspective_count": 3,
            "source_count": len(params["sources"]),
            "scaffold": "api scaffold",
        }

    monkeypatch.setattr(main.tools, "run_tool", fake_run_tool)

    with TestClient(main.app) as client:
        resp = client.post("/api/research/co-storm", json={
            "model_id": " ollama/test ",
            "question": " Build a plan ",
            "sources": [" first ", "", "second"],
            "perspective_count": 3,
        })

    assert resp.status_code == 200
    assert resp.json()["result"]["scaffold"] == "api scaffold"
    assert captured == {
        "tool": "co_storm_scaffold",
        "params": {
            "model_id": "ollama/test",
            "question": "Build a plan",
            "sources": ["first", "second"],
            "perspective_count": 3,
        },
    }
