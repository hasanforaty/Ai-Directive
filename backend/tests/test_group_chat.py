import asyncio
from types import SimpleNamespace

from app.patterns.base import ChatRequest
from app.patterns.group_chat import GroupChatPattern


def _chunk(text: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text))],
        usage=None,
    )


async def test_group_participants_start_in_parallel_and_do_not_see_same_round_replies(monkeypatch):
    participants = ["ollama/a", "ollama/b"]
    started: set[str] = set()
    all_started = asyncio.Event()
    captured_messages: dict[str, list[dict]] = {}

    async def fake_acompletion(model_id, messages, stream):
        assert stream is True
        captured_messages[model_id] = messages
        started.add(model_id)
        if started == set(participants):
            all_started.set()

        async def chunks():
            await asyncio.wait_for(all_started.wait(), timeout=0.5)
            yield _chunk(f"answer from {model_id}")

        return chunks()

    monkeypatch.setattr("app.patterns.group_chat.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.group_chat.context.context_window", lambda _model_id: 4096)

    events = []
    req = ChatRequest(
        messages=[],
        model_id="ollama/a",
        options={
            "participants": participants,
            "transcript": [{"speaker": "User", "content": "Say one short sentence."}],
        },
    )
    async for ev in GroupChatPattern().stream(req):
        events.append(ev)

    assert {ev.source for ev in events if ev.type == "done"} == set(participants)
    assert "answer from ollama/a" not in captured_messages["ollama/b"][1]["content"]
    assert "answer from ollama/b" not in captured_messages["ollama/a"][1]["content"]
    assert "Say one short sentence." in captured_messages["ollama/a"][1]["content"]
    assert "Say one short sentence." in captured_messages["ollama/b"][1]["content"]
