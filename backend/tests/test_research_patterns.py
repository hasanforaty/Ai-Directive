"""Research-backed orchestration patterns and tools."""

import pytest

from app import tools
from app.patterns import get_pattern, list_patterns
from app.patterns.base import ChatRequest
from app.patterns.self_refine import CRITIQUE_SYSTEM, DRAFT_SYSTEM, REVISE_SYSTEM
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
