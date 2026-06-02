from fastapi.testclient import TestClient

from app import context, main, prompt_budget
from app.patterns.base import StreamEvent


class CapturePattern:
    def __init__(self):
        self.request = None

    async def stream(self, req):
        self.request = req
        yield StreamEvent("token", req.model_id, text="ok")
        yield StreamEvent("done", req.model_id)


def test_fit_messages_trims_grounded_context(monkeypatch):
    monkeypatch.setattr(context, "context_window", lambda _model_id: 1200)
    big_context = " ".join(f"alpha{i}" for i in range(1600))
    messages = [
        {"role": "system", "content": "Answer briefly."},
        {"role": "user", "content": f"{big_context}\n\n---\n\nQuestion: what matters?"},
    ]

    result = prompt_budget.fit_messages("ollama/test", messages, response_reserve=200)

    assert result.report["compacted"] is True
    assert result.report["trimmed_context_chars"] > 0
    assert result.report["input_tokens_after"] <= result.report["budget_tokens"]
    assert "Question: what matters?" in result.messages[-1]["content"]


def test_fit_messages_fails_when_current_turn_has_no_trimmable_context(monkeypatch):
    monkeypatch.setattr(context, "context_window", lambda _model_id: 900)
    messages = [{"role": "user", "content": "B" * 12000}]

    try:
        prompt_budget.fit_messages("ollama/test", messages, response_reserve=200)
    except prompt_budget.PromptBudgetError as exc:
        assert "current user turn" in str(exc)
    else:
        raise AssertionError("expected PromptBudgetError")


def test_complete_emits_context_budget_status(monkeypatch):
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    with TestClient(main.app) as client:
        resp = client.post("/api/complete", json={
            "messages": [{"role": "user", "content": "hello"}],
            "model_id": "ollama/test",
        })

    assert resp.status_code == 200
    assert '"phase": "context_budget"' in resp.text
    assert capture.request is not None


def test_paid_compact_model_requires_explicit_allow():
    with TestClient(main.app) as client:
        resp = client.post("/api/context/preflight", json={
            "messages": [{"role": "user", "content": "hello"}],
            "model_id": "ollama/test",
            "compact_model": "gpt-4o-mini",
        })
    assert resp.status_code == 400
    assert "paid compacting model" in resp.text


def test_context_compact_endpoint_summarizes_older_messages(monkeypatch):
    async def fake_summarize(model_id, prev_summary, new_msgs):
        assert model_id == "ollama/summarizer"
        return "earlier summary"

    monkeypatch.setattr(context, "_summarize", fake_summarize)
    messages = [
        {"role": "user", "content": f"turn {idx}"}
        for idx in range(6)
    ]

    with TestClient(main.app) as client:
        resp = client.post("/api/context/compact", json={
            "messages": messages,
            "model_id": "ollama/test",
            "compact_model": "ollama/summarizer",
            "memory_turns": 2,
        })

    assert resp.status_code == 200
    data = resp.json()
    assert data["report"]["manual_compaction"]["summarized_messages"] == 4
    assert data["messages"][0]["role"] == "system"
    assert "earlier summary" in data["messages"][0]["content"]
    assert [m["content"] for m in data["messages"][-2:]] == ["turn 4", "turn 5"]
