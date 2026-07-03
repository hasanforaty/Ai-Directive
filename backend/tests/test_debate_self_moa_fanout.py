"""Fan-out round semantics for debate and self-MoA, mirroring
test_fanout_members.py: duplicate members stay separate seats end-to-end,
one hung member/candidate can't block the round, panels whose local models
can't co-reside in RAM run sequentially, and an early generator close cancels
still-running work."""

import asyncio
from types import SimpleNamespace

from app.patterns.base import ChatRequest
from app.patterns.debate import DebatePattern
from app.patterns.self_moa import SelfMoAPattern


def _chunk(text: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text))],
        usage=None,
    )


# --- debate.py ---------------------------------------------------------

async def test_debate_duplicate_members_stay_separate_seats(monkeypatch):
    calls = {"n": 0}

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        calls["n"] += 1
        n = calls["n"]
        if stream:
            async def chunks():
                yield _chunk(f"answer {n}")
            return chunks()
        # Non-streaming calls (critique/judge) via complete_text.
        content = f"text {n} for {model_id}"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.debate.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "should we ship?"}],
        model_id="ollama/a",
        options={"members": ["ollama/a", "ollama/a"], "judge": "ollama/a"},
    )
    events = [ev async for ev in DebatePattern().stream(req)]

    # Answers: two distinct seats, uncorrupted separate streams.
    answer_done = {ev.source for ev in events if ev.type == "done" and ev.source not in ("judge",)}
    assert answer_done == {"ollama/a", "ollama/a #2"}
    answer_texts: dict[str, str] = {}
    for ev in events:
        if ev.type == "token" and ev.source not in ("judge",):
            answer_texts[ev.source] = answer_texts.get(ev.source, "") + ev.text
    assert len(answer_texts) == 2
    assert sorted(answer_texts.values()) == ["answer 1", "answer 2"]

    # Critiques: one per seat, keyed distinctly (not collapsed by model id).
    critique_events = [ev for ev in events if ev.type == "status" and ev.data.get("phase") == "critique"]
    critique_seats = {ev.source for ev in critique_events}
    assert critique_seats == {"ollama/a", "ollama/a #2"}

    # Judge still ran and produced a verdict.
    assert any(ev.type == "token" and ev.source == "judge" for ev in events)
    assert any(ev.type == "done" and ev.source == "judge" for ev in events)


async def test_debate_member_timeout_lets_debate_complete(monkeypatch):
    monkeypatch.setattr("app.config.MEMBER_TIMEOUT_SECONDS", 0.2)

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        if model_id == "ollama/hung":
            if stream:
                async def hang():
                    await asyncio.sleep(30)
                    yield _chunk("never")
                return hang()

        if stream:
            async def chunks():
                yield _chunk(f"answer from {model_id}")
            return chunks()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=f"text from {model_id}"))])

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.debate.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/fast",
        options={"members": ["ollama/fast", "ollama/hung"], "judge": "ollama/fast"},
    )
    events = [ev async for ev in DebatePattern().stream(req)]

    errors = [ev for ev in events if ev.type == "error" and ev.source == "ollama/hung"]
    assert len(errors) == 1
    assert "no complete answer" in errors[0].text
    # Debate still reaches the judge despite the hung member.
    assert any(ev.type == "token" and ev.source == "judge" for ev in events)
    assert any(ev.type == "done" and ev.source == "judge" for ev in events)


async def test_debate_member_hung_in_critique_phase_times_out_and_judge_runs(monkeypatch):
    monkeypatch.setattr("app.config.MEMBER_TIMEOUT_SECONDS", 0.2)
    judge_calls: list[list[dict]] = []

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        if stream:
            # Answer phase and judge verdict both stream; every member answers fine.
            if model_id == "ollama/judge":
                judge_calls.append(messages)

            async def chunks():
                yield _chunk(f"answer from {model_id}")
            return chunks()
        # Critique phase (non-streaming): only this member hangs, and only here.
        if model_id == "ollama/hangs-critique":
            await asyncio.sleep(30)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="never"))])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=f"critique from {model_id}"))])

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.debate.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/fast",
        options={"members": ["ollama/fast", "ollama/hangs-critique"], "judge": "ollama/judge"},
    )
    events = [ev async for ev in DebatePattern().stream(req)]

    # The answer phase succeeded for both members — no error there.
    answer_done = {ev.source for ev in events if ev.type == "done" and ev.source != "judge"}
    assert answer_done == {"ollama/fast", "ollama/hangs-critique"}
    # The critique hang was cut off with an error event for that seat.
    errors = [ev for ev in events if ev.type == "error"]
    assert len(errors) == 1 and errors[0].source == "ollama/hangs-critique"
    assert "no critique" in errors[0].text
    # Both seats still emitted a critique status; the hung one is empty.
    critiques = {ev.source: ev.data["critique"] for ev in events
                 if ev.type == "status" and ev.data.get("phase") == "critique"}
    assert critiques["ollama/fast"] == "critique from ollama/fast"
    assert critiques["ollama/hangs-critique"] == ""
    # The debate still reached the judge, and the judge saw "(no critique)".
    assert any(ev.type == "done" and ev.source == "judge" for ev in events)
    assert len(judge_calls) == 1
    judge_prompt = judge_calls[0][-1]["content"]
    assert "(no critique)" in judge_prompt
    assert "critique from ollama/fast" in judge_prompt


async def test_debate_runs_members_sequentially_when_models_do_not_fit(monkeypatch):
    async def no_fit(_ids):
        return False

    monkeypatch.setattr("app.patterns.debate.model_runtime.fanout_fits_in_memory", no_fit)

    active = {"n": 0}
    overlap = {"max": 0}

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        if stream:
            async def chunks():
                active["n"] += 1
                overlap["max"] = max(overlap["max"], active["n"])
                await asyncio.sleep(0.05)
                yield _chunk(f"answer from {model_id}")
                active["n"] -= 1
            return chunks()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=f"text from {model_id}"))])

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.debate.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/a",
        options={"members": ["ollama/a", "ollama/b"], "judge": "ollama/a"},
    )
    events = [ev async for ev in DebatePattern().stream(req)]

    seq = [ev for ev in events if ev.type == "status" and ev.data.get("phase") == "members_sequential"]
    assert len(seq) == 1
    # Members' answers never overlapped in time.
    assert overlap["max"] == 1
    assert {ev.source for ev in events if ev.type == "done"} >= {"ollama/a", "ollama/b", "judge"}


async def test_debate_cancels_members_when_stream_closed_early(monkeypatch):
    cancelled = asyncio.Event()

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        if stream:
            async def chunks():
                try:
                    yield _chunk("first")
                    await asyncio.sleep(30)
                    yield _chunk("never")
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
            return chunks()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="text"))])

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)
    monkeypatch.setattr("app.patterns.debate.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/slow",
        options={"members": ["ollama/slow"], "judge": "ollama/slow"},
    )
    agen = DebatePattern().stream(req)
    async for ev in agen:
        if ev.type == "token":
            break  # consumer walks away mid-answer (client disconnect)
    await agen.aclose()
    await asyncio.wait_for(cancelled.wait(), 1)


# --- self_moa.py --------------------------------------------------------

async def test_self_moa_hung_candidate_times_out_and_aggregate_still_runs(monkeypatch):
    monkeypatch.setattr("app.config.MEMBER_TIMEOUT_SECONDS", 0.2)
    calls = {"n": 0}

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        calls["n"] += 1
        n = calls["n"]
        if stream:
            async def chunks():
                yield _chunk("final answer")
            return chunks()
        # First candidate call hangs; the rest resolve immediately.
        if n == 1:
            await asyncio.sleep(30)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="never"))])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=f"candidate {n}"))])

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/a",
        options={"candidate_count": 2},
    )
    events = [ev async for ev in SelfMoAPattern().stream(req)]

    errors = [ev for ev in events if ev.type == "error"]
    assert len(errors) == 1
    assert "no candidate" in errors[0].text
    # The aggregate phase still runs and streams a final answer.
    assert any(ev.type == "status" and ev.data.get("phase") == "aggregate" for ev in events)
    assert any(ev.type == "token" and ev.source == "aggregator" for ev in events)
    assert any(ev.type == "done" and ev.source == "aggregator" for ev in events)


async def test_self_moa_cancels_candidate_when_stream_closed_early(monkeypatch):
    cancelled = asyncio.Event()
    started = asyncio.Event()

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        if not stream:
            started.set()
            try:
                await asyncio.sleep(30)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="never"))])
            except asyncio.CancelledError:
                cancelled.set()
                raise

        async def chunks():
            yield _chunk("aggregate")
        return chunks()

    monkeypatch.setattr("app.patterns.research_common.model_runtime.acompletion", fake_acompletion)

    req = ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model_id="ollama/slow",
        options={"candidate_count": 2},
    )
    agen = SelfMoAPattern().stream(req)
    ev = await agen.__anext__()
    assert ev.type == "status" and ev.data.get("phase") == "candidate"
    # Resuming the generator past this point kicks off the candidate call as
    # a task and then suspends the generator at `await task`, which never
    # resolves on its own here. Simulate the consumer walking away
    # (client disconnect) while that `__anext__()` is in flight — cancelling
    # it delivers CancelledError into the generator's `await task`, which the
    # generator's `finally` must still turn into a real task cancellation.
    resume = asyncio.ensure_future(agen.__anext__())
    await asyncio.wait_for(started.wait(), 1)
    resume.cancel()
    try:
        await resume
    except asyncio.CancelledError:
        pass
    await asyncio.wait_for(cancelled.wait(), 1)
    await agen.aclose()
