"""Fan-out round semantics shared by council and group chat: duplicate member
seats stay separate streams, one hung member can't block the round, and panels
whose local models can't co-reside in RAM run sequentially."""

import asyncio
from types import SimpleNamespace

from app import model_runtime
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


async def test_fanout_fits_when_single_local_model():
    assert await model_runtime.fanout_fits_in_memory(["ollama/a", "ollama/a", "gpt-4o"]) is True


async def test_fanout_fit_math(monkeypatch):
    async def fake_installed():
        return {"big": {"size_bytes": 5 * 1024**3}, "small": {"size_bytes": 1 * 1024**3}}

    monkeypatch.setattr("app.model_runtime.ollama.installed", fake_installed)
    monkeypatch.setattr("app.model_runtime._host_ram_bytes", lambda: 16 * 1024**3)
    # 5GB + 1GB fits comfortably on 16GB; an unknown size fails open.
    assert await model_runtime.fanout_fits_in_memory(["ollama/big", "ollama/unknown"]) is True
    assert await model_runtime.fanout_fits_in_memory(["ollama/big", "ollama/small"]) is True

    async def two_big():
        return {"big": {"size_bytes": 9 * 1024**3}, "big2": {"size_bytes": 9 * 1024**3}}

    monkeypatch.setattr("app.model_runtime.ollama.installed", two_big)
    assert await model_runtime.fanout_fits_in_memory(["ollama/big", "ollama/big2"]) is False


async def test_council_runs_members_sequentially_when_models_do_not_fit(monkeypatch):
    async def no_fit(_ids):
        return False

    monkeypatch.setattr("app.patterns.council.model_runtime.fanout_fits_in_memory", no_fit)

    active = {"n": 0}
    overlap = {"max": 0}

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        async def chunks():
            active["n"] += 1
            overlap["max"] = max(overlap["max"], active["n"])
            await asyncio.sleep(0.05)
            yield _chunk(f"answer from {model_id}")
            active["n"] -= 1

        return chunks()

    monkeypatch.setattr("app.patterns.council.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/a",
        options={"members": ["ollama/a", "ollama/b"], "judge": "ollama/a"},
    )
    events = [ev async for ev in CouncilPattern().stream(req)]

    seq = [ev for ev in events if ev.type == "status" and ev.data.get("phase") == "members_sequential"]
    assert len(seq) == 1
    # Members never generated at the same time (the judge runs after both).
    assert overlap["max"] == 1
    assert {ev.source for ev in events if ev.type == "done"} == {"ollama/a", "ollama/b", "judge"}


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


async def test_council_member_personas_apply_per_seat(monkeypatch):
    seen: dict[str, list[dict]] = {}

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        # Keyed by first-token answer text below; capture per call order.
        seen.setdefault(model_id, []).append(messages)

        async def chunks():
            yield _chunk(f"answer {len(seen[model_id])}")

        return chunks()

    monkeypatch.setattr("app.patterns.council.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "should we ship?"}],
        model_id="ollama/a",
        options={
            "members": ["ollama/a", "ollama/a"],
            "judge": "ollama/judge",
            "member_systems": {"0": "You are the optimist.", "1": "You are the skeptic."},
        },
    )
    [ev async for ev in CouncilPattern().stream(req)]

    member_calls = seen["ollama/a"]
    systems = [m[0]["content"] for m in member_calls if m[0]["role"] == "system"]
    assert sorted(systems) == ["You are the optimist.", "You are the skeptic."]
    # The shared history is intact after each persona prompt.
    assert all(m[-1] == {"role": "user", "content": "should we ship?"} for m in member_calls)
    # The judge got no persona system prompt of its own beyond JUDGE_SYSTEM.
    judge_call = seen["ollama/judge"][0]
    assert "optimist" not in judge_call[0]["content"]
