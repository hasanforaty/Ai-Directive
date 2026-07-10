"""OpenAI-compatible Connection Control gateway endpoints."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app import db, gateway, main


class _TokenEv:
    type, source, text, data = "token", "ollama/qwen", "hello", {}


class _DoneEv:
    type, source, text, data = "done", "ollama/qwen", "", {}


class _UsageEv:
    type, source, text = "status", "ollama/qwen", ""
    data = {"phase": "provider_usage", "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}}


class _ErrorEv:
    type, source, text, data = "error", "ollama/qwen", "upstream broke token=secret123456", {}


class _Ev:
    def __init__(self, type_: str, source: str, text: str = "", data: dict | None = None):
        self.type = type_
        self.source = source
        self.text = text
        self.data = data or {}


def _fresh_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "gateway-openai.db")
    db.init_db()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _connection(**kwargs):
    params = {
        "name": "Gateway chat",
        "api_style": "openai",
        "model_alias": "aidir-chat",
        "route_type": "chat",
        "route_config": {"model_id": "ollama/qwen"},
    }
    params.update(kwargs)
    return gateway.create_connection(**params)


def test_openai_models_requires_gateway_token(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    with TestClient(main.app) as client:
        missing = client.get("/v1/models")
        wrong = client.get("/v1/models", headers=_headers("wrong"))

    assert missing.status_code == 401
    assert missing.json()["error"]["type"] == "authentication_error"
    assert wrong.status_code == 401


def test_openai_models_returns_only_token_alias(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()
    _connection(name="Other", model_alias="other-alias")

    with TestClient(main.app) as client:
        resp = client.get("/v1/models", headers=_headers(created["token"]))

    assert resp.status_code == 200
    assert resp.json()["data"] == [
        {"id": "aidir-chat", "object": "model", "created": 0, "owned_by": "ai-directive"}
    ]


def test_openai_chat_completion_runs_single_chat_and_records_event(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            captured["model_id"] = req.model_id
            captured["options"] = req.options
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={
                "model": "aidir-chat",
                "messages": [{"role": "user", "content": "Hi"}],
            },
        )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["object"] == "chat.completion"
    assert payload["model"] == "aidir-chat"
    assert payload["choices"][0]["message"] == {"role": "assistant", "content": "hello"}
    assert payload["usage"] == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    assert captured == {
        "messages": [{"role": "user", "content": "Hi"}],
        "model_id": "ollama/qwen",
        "options": {},
    }
    events = db.list_api_connection_events()
    assert len(events) == 1
    assert events[0]["status"] == "ok"
    assert events[0]["model_alias"] == "aidir-chat"
    assert events[0]["usage"]["total_tokens"] == 10
    assert "Hi" not in str(events[0])


def test_openai_gateway_route_directive_is_prepended_as_system_message(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "system_instruction": "Only answer from hotel policy."})
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "What is checkout?"}]},
        )

    assert resp.status_code == 200
    assert captured["messages"][:2] == [
        {"role": "system", "content": "Only answer from hotel policy."},
        {"role": "user", "content": "What is checkout?"},
    ]


def test_openai_chat_completion_rejects_alias_mismatch(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "other-alias", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 401
    assert "model alias" in resp.json()["error"]["message"]


def test_openai_chat_completion_streams_final_text_and_audits(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()

    class _FakePattern:
        async def stream(self, req):
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "stream": True, "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 200
    assert "data: " in resp.text
    assert '"object": "chat.completion.chunk"' in resp.text
    assert '"content": "hello"' in resp.text
    assert "data: [DONE]" in resp.text
    events = db.list_api_connection_events()
    assert events[0]["status"] == "ok"
    assert events[0]["usage"]["total_tokens"] == 10


def test_openai_chat_completion_rejects_unsupported_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_type="agent", route_config={"model_id": "ollama/qwen"})

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 400
    assert "unsupported route type" in resp.json()["error"]["message"]
    events = db.list_api_connection_events()
    assert events[0]["status"] == "error"


def test_openai_chat_completion_records_redacted_route_errors(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()

    class _FakePattern:
        async def stream(self, req):
            yield _ErrorEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 502
    events = db.list_api_connection_events()
    assert events[0]["status"] == "error"
    assert "secret123456" not in events[0]["error"]
    assert "[REDACTED]" in events[0]["error"]


def test_openai_gateway_chat_applies_doc_tags_and_audits_bounded_sources(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={
        "model_id": "ollama/qwen",
        "use_docs": True,
        "doc_tags": ["project-x"],
        "grounding_verifier_mode": "strict",
        "grounding_verifier_model": "ollama/verifier",
    })
    captured: dict = {}

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        captured["grounding"] = {
            "query": query,
            "use_web": use_web,
            "use_docs": use_docs,
            "doc_tags": doc_tags,
            "fetch_urls": fetch_urls,
        }
        return (
            "Use retrieved context.\n\nFrom your documents tagged project-x:\n[1] Project note: secret detail",
            [{"kind": "doc", "n": 1, "title": "Project note", "source": "text", "text": "secret detail", "tags": doc_tags}],
        )

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _TokenEv()
            yield _DoneEv()

    async def fake_verify(model_id, question, draft_answer, sources):
        captured["verifier"] = {"model_id": model_id, "question": question, "draft_answer": draft_answer}
        return {
            "support_level": "direct",
            "direct_answer_supported": True,
            "related_info_supported": False,
            "unsupported_claims": [],
            "safe_final_answer": "verified secret answer",
            "reason": "The document directly supports the answer.",
        }

    monkeypatch.setattr(main.grounding, "gather", fake_gather)
    monkeypatch.setattr(main.grounding, "verify_answer", fake_verify)
    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "What is the secret?"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "verified secret answer"
    assert captured["grounding"] == {
        "query": "What is the secret?",
        "use_web": False,
        "use_docs": True,
        "doc_tags": ["project-x"],
        "fetch_urls": [],
    }
    assert captured["verifier"] == {
        "model_id": "ollama/verifier",
        "question": "What is the secret?",
        "draft_answer": "hello",
    }
    assert "From your documents" in captured["messages"][-1]["content"]
    assert "Question: What is the secret?" in captured["messages"][-1]["content"]
    event = db.list_api_connection_events()[0]
    assert event["status"] == "ok"
    assert event["usage"]["sources"] == [
        {"kind": "doc", "n": 1, "title": "Project note", "source": "text", "tags": ["project-x"]}
    ]
    assert event["usage"]["grounding_verifier"]["support_level"] == "direct"
    assert "secret detail" not in str(event["usage"]["sources"])


def test_openai_gateway_docs_route_does_not_verify_by_default(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "use_docs": True, "doc_tags": ["project-x"]})
    captured: dict = {"verified": False}

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        return (
            "Use retrieved context.\n\nFrom your documents tagged project-x:\n[1] Project note: secret detail",
            [{"kind": "doc", "n": 1, "title": "Project note", "source": "text", "text": "secret detail", "tags": doc_tags}],
        )

    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _DoneEv()

    async def fake_verify(*_args, **_kwargs):
        captured["verified"] = True
        raise AssertionError("verifier should not run unless the route enables it")

    monkeypatch.setattr(main.grounding, "gather", fake_gather)
    monkeypatch.setattr(main.grounding, "verify_answer", fake_verify)
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "What is the secret?"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "hello"
    assert captured["verified"] is False
    event = db.list_api_connection_events()[0]
    assert "grounding_verifier" not in event["usage"]


def test_openai_gateway_strict_grounding_rewrites_partial_answer(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={
        "model_id": "ollama/qwen",
        "use_docs": True,
        "doc_tags": ["hotel-demo"],
        "grounding_verifier_mode": "strict",
        "grounding_verifier_model": "ollama/verifier",
    })

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        return (
            "Use retrieved context.\n\nFrom your documents tagged hotel-demo:\n[1] Hotel: Rollaway beds are available only in King Harbor View rooms for $25/night.",
            [{"kind": "doc", "n": 1, "title": "Hotel", "source": "guide", "text": "Rollaway beds are available only in King Harbor View rooms for $25/night.", "tags": doc_tags}],
        )

    class _FakePattern:
        async def stream(self, req):
            yield _Ev("token", "ollama/qwen", "Yes, reserve a King Harbor room.")
            yield _DoneEv()

    async def fake_verify(model_id, question, draft_answer, sources):
        return {
            "support_level": "partial",
            "direct_answer_supported": False,
            "related_info_supported": True,
            "unsupported_claims": ["The guide does not state whether two-bed rooms can be reserved."],
            "safe_final_answer": (
                "I do not have direct information about reserving a two-bed room. "
                "Related: rollaway beds are available only in King Harbor View rooms for $25/night. [1]"
            ),
            "reason": "The source has related rollaway policy only.",
        }

    monkeypatch.setattr(main.grounding, "gather", fake_gather)
    monkeypatch.setattr(main.grounding, "verify_answer", fake_verify)
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Can I reserve a two-bed room?"}]},
        )

    assert resp.status_code == 200
    text = resp.json()["choices"][0]["message"]["content"]
    assert text.startswith("I do not have direct information")
    assert "Related: rollaway beds" in text
    event = db.list_api_connection_events()[0]
    assert event["usage"]["grounding_verifier"]["support_level"] == "partial"
    assert event["usage"]["grounding_verifier"]["direct_answer_supported"] is False


def test_openai_gateway_strict_grounding_requires_verifier_model(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={
        "model_id": "ollama/qwen",
        "use_docs": True,
        "grounding_verifier_mode": "strict",
    })

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        return (
            "Use retrieved context.\n\nFrom your documents:\n[1] Note: answer",
            [{"kind": "doc", "n": 1, "title": "Note", "source": "text", "text": "answer"}],
        )

    class _FakePattern:
        async def stream(self, req):
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main.grounding, "gather", fake_gather)
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "What is the answer?"}]},
        )

    assert resp.status_code == 400
    assert "verifier_model" in resp.json()["error"]["message"]


def test_openai_gateway_chat_applies_memory_route_config(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(
        route_config={
            "model_id": "ollama/qwen",
            "use_memory": True,
            "memory_scope": "project",
            "memory_project_path": "/tmp/project",
            "memory_tags": ["api"],
            "memory_mode": "last_n",
            "memory_turns": 1,
        }
    )
    captured: dict = {}

    def fake_memory(question, *, use_memory, memory_scope="app", memory_project_path=None, memory_tags=None):
        captured["memory"] = {
            "question": question,
            "use_memory": use_memory,
            "memory_scope": memory_scope,
            "memory_project_path": memory_project_path,
            "memory_tags": memory_tags,
        }
        return (
            "Relevant memory:\n[M1] API note",
            [{"kind": "memory", "n": "M1", "title": "API note", "id": "note-1", "text": "memory body"}],
        )

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_memory_recall_for_turn", fake_memory)
    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={
                "model": "aidir-chat",
                "messages": [
                    {"role": "user", "content": "old question"},
                    {"role": "assistant", "content": "old answer"},
                    {"role": "user", "content": "latest question"},
                ],
            },
        )

    assert resp.status_code == 200
    assert captured["memory"] == {
        "question": "latest question",
        "use_memory": True,
        "memory_scope": "project",
        "memory_project_path": "/tmp/project",
        "memory_tags": ["api"],
    }
    assert len(captured["messages"]) == 1
    assert "Relevant memory" in captured["messages"][0]["content"]
    assert "latest question" in captured["messages"][0]["content"]
    event = db.list_api_connection_events()[0]
    assert event["usage"]["sources"] == [{"kind": "memory", "title": "API note"}]


def test_openai_gateway_chat_web_failure_stops_and_audits_error(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "use_web": True})

    async def fake_gather(query, use_web, use_docs, k=None, doc_tags=None, fetch_urls=None):
        return "", [{"kind": "error", "title": "Web search failed", "text": "SearXNG timeout"}]

    monkeypatch.setattr(main.grounding, "gather", fake_gather)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Search now"}]},
        )

    assert resp.status_code == 502
    assert "Web search failed" in resp.json()["error"]["message"]
    event = db.list_api_connection_events()[0]
    assert event["status"] == "error"
    assert "SearXNG timeout" in event["error"]


def test_openai_gateway_council_route_returns_judge_answer(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(
        route_type="council",
        route_config={"members": ["ollama/a", "ollama/b"], "judge": "ollama/judge"},
    )
    captured: dict = {}

    class _FakeCouncil:
        async def stream(self, req):
            captured["req"] = req
            yield _Ev("token", "ollama/a", "member answer")
            yield _Ev("done", "ollama/a")
            yield _Ev("token", "judge", "judge answer")
            yield _Ev("done", "judge")

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakeCouncil() if pid == "council" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Decide"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "judge answer"
    assert captured["req"].model_id == "ollama/judge"
    assert captured["req"].options == {"members": ["ollama/a", "ollama/b"], "judge": "ollama/judge"}
    assert db.list_api_connection_events()[0]["route_type"] == "council"


def test_openai_gateway_group_route_returns_joined_participants(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(
        route_type="group",
        route_config={"participants": ["ollama/a", "ollama/b"]},
    )
    captured: dict = {}

    class _FakeGroup:
        async def stream(self, req):
            captured["req"] = req
            yield _Ev("token", "ollama/a", "A says hi")
            yield _Ev("done", "ollama/a")
            yield _Ev("token", "ollama/b", "B says hi")
            yield _Ev("done", "ollama/b")

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakeGroup() if pid == "group_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Talk"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "ollama/a: A says hi\n\nollama/b: B says hi"
    assert captured["req"].options["participants"] == ["ollama/a", "ollama/b"]
    assert captured["req"].options["transcript"] == [{"speaker": "User", "content": "Talk"}]
    assert db.list_api_connection_events()[0]["route_type"] == "group"


def test_openai_gateway_workflow_route_maps_prompt_and_output_path(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(
        route_type="workflow",
        route_config={"workflow_id": 42, "input_key": "question", "output_path": "answer.text"},
    )
    captured: dict = {}

    monkeypatch.setattr(main.db, "get_workflow", lambda wid: {"id": wid, "name": "Answer flow", "steps": []})
    monkeypatch.setattr(main.workflow, "mutating_tool_issues", lambda wf: [])

    async def fake_run_workflow(wf, on_progress=None, *, initial_data=None,
                                allow_host_generated_code=False,
                                allow_mutating_tools=False,
                                allow_trusted_mutating_tools=False):
        captured["wf"] = wf
        captured["initial_data"] = initial_data
        return "ok", [
            {
                "label": "answer",
                "status": "done",
                "output": {"answer": {"text": "workflow answer"}},
                "usage": {"input_tokens_est": 4, "output_tokens_est": 2, "total_tokens_est": 6},
            }
        ]

    monkeypatch.setattr(main.workflow, "run_workflow", fake_run_workflow)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Run it"}]},
        )

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "workflow answer"
    assert resp.json()["usage"] == {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}
    assert captured["initial_data"] == {"question": "Run it"}
    assert db.list_api_connection_events()[0]["route_type"] == "workflow"


def test_gateway_management_crud_and_token_rotation(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    with TestClient(main.app) as client:
        created = client.post(
            "/api/gateway/connections",
            json={
                "name": "Docs route",
                "api_style": "both",
                "model_alias": "docs-route",
                "route_type": "chat",
                "route_config": {"model_id": "ollama/qwen", "use_docs": True},
                "limits": {"max_runtime_seconds": 60},
            },
        )
        assert created.status_code == 200
        payload = created.json()
        token = payload["token"]
        cid = payload["connection"]["id"]
        assert token.startswith("aidir_")
        assert payload["connection"]["token_configured"] is True
        assert "token_hash" not in payload["connection"]

        listed = client.get("/api/gateway/connections")
        assert listed.status_code == 200
        assert listed.json()["connections"][0]["model_alias"] == "docs-route"
        assert token not in listed.text
        assert "token_hash" not in listed.text

        updated = client.put(
            f"/api/gateway/connections/{cid}",
            json={"enabled": False, "model_alias": "docs-route-v2"},
        )
        assert updated.status_code == 200
        assert updated.json()["enabled"] is False
        assert updated.json()["model_alias"] == "docs-route-v2"

        rotated = client.post(f"/api/gateway/connections/{cid}/rotate-token")
        assert rotated.status_code == 200
        assert rotated.json()["token"].startswith("aidir_")
        assert rotated.json()["token"] != token

        deleted = client.delete(f"/api/gateway/connections/{cid}")
        assert deleted.status_code == 200
        assert client.get("/api/gateway/connections").json()["connections"] == []


def test_gateway_management_rejects_invalid_contract_values(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/gateway/connections",
            json={"name": "Bad", "api_style": "raw", "model_alias": "../bad", "route_type": "chat"},
        )

    assert resp.status_code == 400


def test_gateway_test_route_runs_connection_and_returns_event(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection()
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            f"/api/gateway/connections/{created['connection']['id']}/test",
            json={"prompt": "Test the route"},
        )
        events = client.get("/api/gateway/events", params={"connection_id": created["connection"]["id"]})

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["response"] == "hello"
    assert payload["usage"] == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    assert payload["event"]["status"] == "ok"
    assert captured["messages"] == [{"role": "user", "content": "Test the route"}]
    assert events.status_code == 200
    assert events.json()["events"][0]["connection_id"] == created["connection"]["id"]
    assert "Test the route" not in events.text


def test_gateway_prompt_token_limit_blocks_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(limits={"max_prompt_tokens": 1})

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "this prompt is too long"}]},
        )

    assert resp.status_code == 400
    assert "prompt is too large" in resp.json()["error"]["message"]
    assert db.list_api_connection_events()[0]["status"] == "error"


def test_gateway_call_window_limit_blocks_after_recent_call(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(limits={"max_calls_per_window": 1, "window_seconds": 60})
    gateway.record_event(created["connection"], status="ok", usage={})

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 400
    assert "call window exhausted" in resp.json()["error"]["message"]


def test_gateway_runtime_limit_times_out_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(limits={"max_runtime_seconds": 0.1})

    class _SlowPattern:
        async def stream(self, req):
            await asyncio.sleep(0.3)
            yield _TokenEv()

    monkeypatch.setattr(main, "get_pattern", lambda pid: _SlowPattern() if pid == "single_chat" else None)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 502
    assert "timed out" in resp.json()["error"]["message"]


def test_gateway_paid_model_limit_blocks_explicit_paid_route(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "openai/gpt-paid"}, limits={"allow_paid": False})

    async def fake_models():
        return [{"id": "openai/gpt-paid", "paid": True, "available": True, "chat": True}]

    monkeypatch.setattr(main.registry, "list_models", fake_models)

    with TestClient(main.app) as client:
        resp = client.post(
            "/v1/chat/completions",
            headers=_headers(created["token"]),
            json={"model": "aidir-chat", "messages": [{"role": "user", "content": "Hi"}]},
        )

    assert resp.status_code == 400
    assert "paid model route is disabled" in resp.json()["error"]["message"]


# --- multimodal (image input) ----------------------------------------------

_DATA_IMG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1H"
             "AwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def _run_chat_capture(monkeypatch, token, body, *, vision=True):
    captured: dict = {}

    class _FakePattern:
        async def stream(self, req):
            captured["messages"] = req.messages
            yield _UsageEv()
            yield _TokenEv()
            yield _DoneEv()

    async def _vision_flag(_model_id):
        return vision

    monkeypatch.setattr(main, "_response_profile", lambda: "balanced")
    monkeypatch.setattr(main, "get_pattern", lambda pid: _FakePattern() if pid == "single_chat" else None)
    monkeypatch.setattr(main, "_model_is_vision", _vision_flag)
    with TestClient(main.app) as client:
        resp = client.post("/v1/chat/completions", headers=_headers(token), json=body)
    return resp, captured


def _image_body(url=_DATA_IMG, text="What is this?"):
    parts = [{"type": "text", "text": text}] if text else []
    parts.append({"type": "image_url", "image_url": {"url": url}})
    return {"model": "aidir-chat", "messages": [{"role": "user", "content": parts}]}


def test_openai_gateway_forwards_image_when_allowed_and_vision(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_images": True})
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _image_body())
    assert resp.status_code == 200
    content = captured["messages"][-1]["content"]
    assert isinstance(content, list)
    assert {"type": "text", "text": "What is this?"} in content
    assert any(p.get("type") == "image_url" and p["image_url"]["url"] == _DATA_IMG for p in content)
    assert "base64" not in str(db.list_api_connection_events())   # audit stays content-free


def test_openai_gateway_drops_image_when_route_not_opted_in(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen"})   # no allow_images
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _image_body())
    assert resp.status_code == 200
    assert captured["messages"][-1]["content"] == "What is this?"     # text only


def test_openai_gateway_drops_image_when_model_not_vision(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_images": True})
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _image_body(), vision=False)
    assert captured["messages"][-1]["content"] == "What is this?"     # downgraded to text


def test_openai_gateway_drops_remote_url_image(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_images": True})
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _image_body(url="https://x.example/a.png"))
    assert captured["messages"][-1]["content"] == "What is this?"     # non-data: url not forwarded


def test_openai_gateway_image_only_message(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_images": True})
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _image_body(text=None))
    assert resp.status_code == 200
    content = captured["messages"][-1]["content"]
    assert isinstance(content, list) and any(p.get("type") == "image_url" for p in content)


def _file_body(doc="Secret code is 4242.", filename="notes.txt", media="text/plain",
               user_text="Summarize the document."):
    import base64
    b64 = base64.b64encode(doc.encode()).decode()
    parts = [{"type": "text", "text": user_text}] if user_text else []
    parts.append({"type": "file", "file": {"filename": filename, "file_data": f"data:{media};base64,{b64}"}})
    return {"model": "aidir-chat", "messages": [{"role": "user", "content": parts}]}


def test_openai_gateway_extracts_file_text_when_allowed(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_files": True})
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _file_body())
    assert resp.status_code == 200
    content = captured["messages"][-1]["content"]
    assert isinstance(content, str)
    assert "Secret code is 4242." in content            # extracted doc text injected
    assert "Summarize the document." in content         # original user text kept
    assert "base64" not in str(db.list_api_connection_events())   # audit stays content-free


def test_openai_gateway_drops_file_when_not_opted_in(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen"})   # no allow_files
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _file_body())
    assert resp.status_code == 200
    assert captured["messages"][-1]["content"] == "Summarize the document."   # doc dropped


def test_openai_gateway_file_only_message(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_files": True})
    resp, captured = _run_chat_capture(monkeypatch, created["token"], _file_body(user_text=None))
    assert resp.status_code == 200
    assert "Secret code is 4242." in captured["messages"][-1]["content"]


def test_openai_gateway_pdf_file_uses_extractor(tmp_path, monkeypatch):
    _fresh_db(tmp_path, monkeypatch)
    created = _connection(route_config={"model_id": "ollama/qwen", "allow_files": True})
    monkeypatch.setattr(main, "_extract_rich_attachment", lambda p: "EXTRACTED PDF BODY")
    body = _file_body(doc="%PDF-1.4 not-a-real-pdf", filename="report.pdf", media="application/pdf")
    resp, captured = _run_chat_capture(monkeypatch, created["token"], body)
    assert resp.status_code == 200
    assert "EXTRACTED PDF BODY" in captured["messages"][-1]["content"]
