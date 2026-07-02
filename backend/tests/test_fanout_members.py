"""Fan-out round semantics shared by council and group chat: duplicate member
seats stay separate streams, and one hung member can't block the round."""

import asyncio
from types import SimpleNamespace

from app.patterns.base import ChatRequest, seat_labels
from app.patterns.council import CouncilPattern
from app.patterns.group_chat import GroupChatPattern


def _chunk(text: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text))],
        usage=None,
    )


def test_seat_labels_unique_for_duplicates():
    assert seat_labels(["a", "b"]) == ["a", "b"]
    assert seat_labels(["a", "a", "a"]) == ["a", "a #2", "a #3"]


async def test_council_duplicate_members_stream_as_separate_seats(monkeypatch):
    calls = {"n": 0}

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        calls["n"] += 1

        async def chunks():
            yield _chunk(f"answer {calls['n']}")

        return chunks()

    monkeypatch.setattr("app.patterns.council.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/a",
        options={"members": ["ollama/a", "ollama/a"], "judge": "ollama/a"},
    )
    events = [ev async for ev in CouncilPattern().stream(req)]

    member_done = {ev.source for ev in events if ev.type == "done" and ev.source != "judge"}
    assert member_done == {"ollama/a", "ollama/a #2"}
    member_texts = {}
    for ev in events:
        if ev.type == "token" and ev.source != "judge":
            member_texts[ev.source] = member_texts.get(ev.source, "") + ev.text
    # Two seats, two separate (uncorrupted) answers.
    assert len(member_texts) == 2
    assert sorted(member_texts.values()) == ["answer 1", "answer 2"]


async def test_council_member_timeout_lets_judge_proceed(monkeypatch):
    monkeypatch.setattr("app.config.MEMBER_TIMEOUT_SECONDS", 0.2)

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        if model_id == "ollama/hung":
            async def hang():
                await asyncio.sleep(30)
                yield _chunk("never")

            return hang()

        async def chunks():
            yield _chunk(f"answer from {model_id}")

        return chunks()

    monkeypatch.setattr("app.patterns.council.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/fast",
        options={"members": ["ollama/fast", "ollama/hung"], "judge": "ollama/fast"},
    )
    events = [ev async for ev in CouncilPattern().stream(req)]

    errors = [ev for ev in events if ev.type == "error"]
    assert len(errors) == 1 and errors[0].source == "ollama/hung"
    assert "no complete answer" in errors[0].text
    # The judge still ran and streamed a verdict.
    assert any(ev.type == "token" and ev.source == "judge" for ev in events)
    assert any(ev.type == "done" and ev.source == "judge" for ev in events)


async def test_council_cancels_members_when_stream_closed_early(monkeypatch):
    cancelled = asyncio.Event()

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        async def chunks():
            try:
                yield _chunk("first")
                await asyncio.sleep(30)
                yield _chunk("never")
            except asyncio.CancelledError:
                cancelled.set()
                raise

        return chunks()

    monkeypatch.setattr("app.patterns.council.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/slow",
        options={"members": ["ollama/slow"], "judge": "ollama/slow"},
    )
    agen = CouncilPattern().stream(req)
    async for ev in agen:
        if ev.type == "token":
            break  # consumer walks away mid-answer (client disconnect)
    await agen.aclose()
    await asyncio.wait_for(cancelled.wait(), 1)


async def test_group_duplicate_participants_stream_as_separate_seats(monkeypatch):
    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        async def chunks():
            yield _chunk(f"reply from {model_id}")

        return chunks()

    monkeypatch.setattr("app.patterns.group_chat.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.group_chat.context.context_window", lambda _mid: 4096)

    req = ChatRequest(
        messages=[],
        model_id="ollama/a",
        options={
            "participants": ["ollama/a", "ollama/a"],
            "transcript": [{"speaker": "User", "content": "hello"}],
        },
    )
    events = [ev async for ev in GroupChatPattern().stream(req)]
    assert {ev.source for ev in events if ev.type == "done"} == {"ollama/a", "ollama/a #2"}
