from pathlib import Path
import asyncio
import json
import os
import time

from fastapi.testclient import TestClient

from app import config, db, grounding, main


def _async_gather(block, sources):
    async def fake(query, use_web, use_docs, **_kwargs):
        return block, sources
    return fake
from app.patterns.base import StreamEvent


def test_text_from_docx_attachment(tmp_path: Path):
    from docx import Document

    path = tmp_path / "note.docx"
    doc = Document()
    doc.add_paragraph("DOCX_ATTACHMENT_VALUE: silver pine")
    doc.save(path)

    text = main._text_from_attachment({
        "path": str(path),
        "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    })
    assert text is not None
    assert "DOCX_ATTACHMENT_VALUE: silver pine" in text


def test_text_from_xlsx_attachment(tmp_path: Path):
    from openpyxl import Workbook

    path = tmp_path / "sheet.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Values"
    ws.append(["key", "value"])
    ws.append(["XLSX_ATTACHMENT_VALUE", "amber river"])
    wb.save(path)

    text = main._text_from_attachment({
        "path": str(path),
        "type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    })
    assert text is not None
    assert "XLSX_ATTACHMENT_VALUE\tamber river" in text


def test_attachment_content_endpoint_serves_confined_file(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(config, "CHAT_ATTACHMENTS_DIR", tmp_path)
    aid = "abc123"
    stored = tmp_path / f"{aid}.txt"
    stored.write_text("served attachment")
    (tmp_path / f"{aid}.json").write_text(json.dumps({
        "id": aid,
        "name": "served.txt",
        "size": stored.stat().st_size,
        "type": "text/plain",
        "kind": "file",
        "path": str(stored),
    }))

    res = TestClient(main.app).get(f"/api/chat/attachments/{aid}/content")
    assert res.status_code == 200
    assert res.text == "served attachment"
    assert res.headers["content-type"].startswith("text/plain")


def test_hydrate_image_attachment_gets_reload_url():
    msg = db._hydrate_message({
        "role": "user",
        "content": "look",
        "meta": json.dumps({
            "attachments": [{
                "id": "img1",
                "name": "chart.png",
                "size": 10,
                "type": "image/png",
                "kind": "image",
            }],
        }),
    })
    assert msg["attachments"][0]["url"] == "/api/chat/attachments/img1/content"


class CapturePattern:
    def __init__(self):
        self.request = None

    async def stream(self, req):
        self.request = req
        yield StreamEvent("done", source=req.model_id)


class FakeAgentPattern:
    def __init__(self):
        self.request = None

    async def stream(self, req):
        self.request = req
        yield StreamEvent(
            "status",
            source="agent",
            data={"phase": "action", "step": 0, "action": "web_search", "action_input": {"query": "status"}},
        )
        yield StreamEvent(
            "status",
            source="agent",
            data={"phase": "observation", "step": 0, "tool": "web_search", "result": {"results": [{"title": "OK"}]}},
        )
        yield StreamEvent("token", source="agent", text="final answer")
        yield StreamEvent("done", source="agent")


class ErrorPattern:
    async def stream(self, req):
        yield StreamEvent("error", source=req.model_id, text="provider exploded")


class SlowTokenPattern:
    async def stream(self, req):
        await asyncio.sleep(0.01)
        yield StreamEvent("token", source=req.model_id, text="background answer")
        yield StreamEvent("done", source=req.model_id)


class DisconnectedRequest:
    async def is_disconnected(self):
        return True


def _prepare_chat_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "CHAT_ATTACHMENTS_DIR", tmp_path / "attachments")
    db.init_db()


def _write_attachment(name: str, text: str) -> str:
    aid = "att-" + name.replace(".", "-")
    root = config.CHAT_ATTACHMENTS_DIR
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(text)
    (root / f"{aid}.json").write_text(json.dumps({
        "id": aid,
        "name": name,
        "size": path.stat().st_size,
        "type": "text/plain",
        "kind": "file",
        "path": str(path),
    }))
    return aid


def test_chat_rejects_empty_message_without_attachments(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation(kind="chat")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "some-model",
        "content": "   ",
    })
    assert res.status_code == 400
    # Nothing was persisted for the rejected turn.
    assert db.get_conversation(conv["id"])["messages"] == []


def test_council_chat_receives_attachment_text(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    conv = db.create_conversation(kind="council")
    aid = _write_attachment("council.txt", "COUNCIL_ATTACHMENT_VALUE: cedar")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "judge-model",
        "content": "Read the attachment.",
        "pattern_id": "council",
        "members": ["member-a"],
        "judge": "judge-model",
        "attachments": [aid],
    })

    assert res.status_code == 200
    assert capture.request is not None
    assert "COUNCIL_ATTACHMENT_VALUE: cedar" in capture.request.messages[-1]["content"]


def test_group_chat_transcript_receives_attachment_text(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    conv = db.create_conversation(kind="group")
    aid = _write_attachment("group.txt", "GROUP_ATTACHMENT_VALUE: willow")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "member-a",
        "content": "Read the attachment.",
        "pattern_id": "group_chat",
        "participants": ["member-a"],
        "attachments": [aid],
    })

    assert res.status_code == 200
    assert capture.request is not None
    transcript = capture.request.options["transcript"]
    assert "GROUP_ATTACHMENT_VALUE: willow" in transcript[-1]["content"]


def test_group_chat_transcript_receives_shared_grounding(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)
    monkeypatch.setattr(
        grounding,
        "gather",
        _async_gather(
            "From your documents:\n[1] Team Notes: GROUP_GROUNDING_VALUE",
            [{"kind": "doc", "n": 1, "title": "Team Notes", "text": "GROUP_GROUNDING_VALUE"}],
        ),
    )

    conv = db.create_conversation(kind="group")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "member-a",
        "content": "Use docs.",
        "pattern_id": "group_chat",
        "participants": ["member-a", "member-b"],
        "use_docs": True,
    })

    assert res.status_code == 200
    assert capture.request is not None
    transcript = capture.request.options["transcript"]
    assert "GROUP_GROUNDING_VALUE" in transcript[-1]["content"]
    assert "Question: Use docs." in transcript[-1]["content"]
    assert '"phase": "sources"' in res.text


def test_web_grounding_failure_stops_before_model_call(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)
    monkeypatch.setattr(
        grounding,
        "gather",
        _async_gather(
            "",
            [{"kind": "error", "title": "Web search failed", "text": "no search provider configured"}],
        ),
    )

    conv = db.create_conversation()
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "model-a",
        "content": "Search the web.",
        "use_web": True,
    })

    assert res.status_code == 200
    assert capture.request is None
    assert '"phase": "sources"' in res.text
    assert '"type": "error"' in res.text
    assert "Web search failed" in res.text


def test_chat_memory_off_sends_only_current_turn(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    conv = db.create_conversation()
    db.add_message(conv["id"], "user", "old user", "model-a")
    db.add_message(conv["id"], "assistant", "old assistant", "model-a")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "model-a",
        "content": "current turn",
        "memory_mode": "off",
    })

    assert res.status_code == 200
    assert capture.request is not None
    assert capture.request.messages == [{"role": "user", "content": "current turn"}]


def test_agentic_chat_streams_and_persists_tool_calls(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    single = CapturePattern()
    agent = FakeAgentPattern()

    def fake_pattern(pattern_id: str):
        return agent if pattern_id == "agent" else single

    monkeypatch.setattr(main, "get_pattern", fake_pattern)
    monkeypatch.setattr(grounding, "gather", _async_gather("", []))
    monkeypatch.setattr(grounding, "web_failure_message", lambda _sources: None)

    conv = db.create_conversation()
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "model-a",
        "content": "Use a tool.",
        "tool_calling": True,
        "tool_mode": "read_only",
        "tool_calling_max_steps": 3,
        "use_web": True,
    })

    assert res.status_code == 200
    assert agent.request is not None
    allowed_tools = agent.request.options["tools"]
    assert {"web_fetch", "web_search"}.issubset(set(allowed_tools))
    assert all(main.tools.get(name) and not main.tools.get(name).mutates for name in allowed_tools)
    assert agent.request.options["tool_policy"] == "optional"
    assert agent.request.options["max_steps"] == 3
    assert '"phase": "tool_calls"' in res.text
    assert '"tool": "web_search"' in res.text

    saved = db.get_conversation(conv["id"])
    assistant = saved["messages"][-1]
    assert assistant["content"] == "final answer"
    assert assistant["model_id"] == "model-a"
    assert assistant["tool_calls"][0]["tool"] == "web_search"
    assert assistant["tool_calls"][0]["status"] == "done"


def test_agentic_chat_mcp_tool_subset(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    agent = FakeAgentPattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: agent)
    monkeypatch.setattr(grounding, "gather", _async_gather("", []))
    monkeypatch.setattr(grounding, "web_failure_message", lambda _sources: None)

    main.tools.register(main.tools.Tool(
        name="mcp__srv__readonly", description="d",
        input_schema={"type": "object"}, run=lambda p, c: {}, mutates=False,
    ))
    main.tools.register(main.tools.Tool(
        name="mcp__srv__mutating", description="d",
        input_schema={"type": "object"}, run=lambda p, c: {}, mutates=True,
    ))
    try:
        conv = db.create_conversation()

        # mcp_tools absent -> current behavior: all read-only mcp tools included.
        res = TestClient(main.app).post("/api/chat", json={
            "conversation_id": conv["id"],
            "model_id": "model-a",
            "content": "Use a tool.",
            "tool_calling": True,
            "tool_mode": "read_only",
        })
        assert res.status_code == 200
        assert "mcp__srv__readonly" in agent.request.options["tools"]

        # explicit subset -> only that tool included.
        conv2 = db.create_conversation()
        res = TestClient(main.app).post("/api/chat", json={
            "conversation_id": conv2["id"],
            "model_id": "model-a",
            "content": "Use a tool.",
            "tool_calling": True,
            "tool_mode": "read_only",
            "mcp_tools": ["mcp__srv__readonly"],
        })
        assert res.status_code == 200
        allowed = agent.request.options["tools"]
        mcp_allowed = [n for n in allowed if n.startswith("mcp__")]
        assert mcp_allowed == ["mcp__srv__readonly"]

        # empty list -> no mcp tools at all, but web_search still available.
        conv3 = db.create_conversation()
        res = TestClient(main.app).post("/api/chat", json={
            "conversation_id": conv3["id"],
            "model_id": "model-a",
            "content": "Use a tool.",
            "tool_calling": True,
            "tool_mode": "read_only",
            "use_web": True,
            "mcp_tools": [],
        })
        assert res.status_code == 200
        allowed = agent.request.options["tools"]
        assert not any(n.startswith("mcp__") for n in allowed)
        assert "web_search" in allowed

        # security: mutating tool name + bogus name in the subset must have NO
        # effect — the registry filter (mcp__* and not mutates) runs first, so
        # neither can be smuggled in. Narrow-never-widen.
        conv4 = db.create_conversation()
        res = TestClient(main.app).post("/api/chat", json={
            "conversation_id": conv4["id"],
            "model_id": "model-a",
            "content": "Use a tool.",
            "tool_calling": True,
            "tool_mode": "read_only",
            "use_web": True,
            "mcp_tools": ["mcp__srv__mutating", "mcp__fake__nonexistent"],
        })
        assert res.status_code == 200
        allowed = agent.request.options["tools"]
        assert "mcp__srv__mutating" not in allowed
        assert "mcp__fake__nonexistent" not in allowed
        assert not any(n.startswith("mcp__") for n in allowed)
    finally:
        main.tools.REGISTRY.pop("mcp__srv__readonly", None)
        main.tools.REGISTRY.pop("mcp__srv__mutating", None)


def test_chat_persists_stream_errors(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: ErrorPattern())

    conv = db.create_conversation()
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "model-a",
        "content": "fail",
        "memory_mode": "off",
    })

    assert res.status_code == 200
    assert "provider exploded" in res.text

    saved = db.get_conversation(conv["id"])
    assistant = saved["messages"][-1]
    assert assistant["role"] == "assistant"
    assert assistant["model_id"] == "__error__"
    assert assistant["content"] == "⚠ provider exploded"
    assert not assistant.get("pending")


async def test_chat_background_task_persists_without_stream_reader(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: SlowTokenPattern())

    conv = db.create_conversation()
    await main.chat(
        main.ChatBody(
            conversation_id=conv["id"],
            model_id="model-a",
            content="keep running",
            memory_mode="off",
        ),
        DisconnectedRequest(),
    )

    tasks = list(main.CHAT_RUN_TASKS)
    assert tasks
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)

    saved = db.get_conversation(conv["id"])
    assistant = saved["messages"][-1]
    assert assistant["role"] == "assistant"
    assert assistant["model_id"] == "model-a"
    assert assistant["content"] == "background answer"
    assert not assistant.get("pending")


def test_agentic_chat_rejects_unsupported_tool_mode(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    conv = db.create_conversation()
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "model-a",
        "content": "Use tools.",
        "tool_calling": True,
        "tool_mode": "fusion",
        "use_web": True,
    })

    assert res.status_code == 400
    assert "only read_only" in res.text
    assert capture.request is None


def test_running_chat_message_hydrates_as_pending(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)

    conv = db.create_conversation()
    db.add_message(conv["id"], "assistant", "", "model-a", meta=json.dumps({"status": "running"}))

    saved = db.get_conversation(conv["id"])
    assistant = saved["messages"][-1]
    assert assistant["pending"] is True


def test_agentic_chat_rejects_group_pattern(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    conv = db.create_conversation(kind="group")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "member-a",
        "content": "Use tools.",
        "pattern_id": "group_chat",
        "participants": ["member-a"],
        "tool_calling": True,
    })

    assert res.status_code == 400
    assert "single chat" in res.text
    assert capture.request is None


def test_group_chat_last_n_memory_trims_transcript(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pattern_id: capture)

    conv = db.create_conversation(kind="group")
    db.add_message(conv["id"], "user", "old user", "model-a")
    db.add_message(conv["id"], "assistant", "old assistant", "model-a")
    db.add_message(conv["id"], "user", "recent user", "model-a")
    db.add_message(conv["id"], "assistant", "recent assistant", "model-a")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "member-a",
        "content": "current room turn",
        "pattern_id": "group_chat",
        "participants": ["member-a"],
        "memory_mode": "last_n",
        "memory_turns": 3,
    })

    assert res.status_code == 200
    assert capture.request is not None
    transcript = capture.request.options["transcript"]
    assert [m["content"] for m in transcript] == [
        "recent user",
        "recent assistant",
        "current room turn",
    ]


def test_delete_conversation_removes_unreferenced_attachments(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation()
    aid = _write_attachment("delete-me.txt", "cleanup")
    db.add_message(conv["id"], "user", "attached", "model", meta=json.dumps({
        "attachments": [{"id": aid, "name": "delete-me.txt", "size": 7, "type": "text/plain", "kind": "file"}],
    }))

    res = TestClient(main.app).delete(f"/api/conversations/{conv['id']}")
    assert res.status_code == 200
    assert not (config.CHAT_ATTACHMENTS_DIR / f"{aid}.json").exists()
    assert not (config.CHAT_ATTACHMENTS_DIR / "delete-me.txt").exists()


def test_cleanup_removes_old_orphaned_attachments(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    aid = _write_attachment("orphan.txt", "old")
    old = time.time() - (config.CHAT_ATTACHMENT_RETENTION_DAYS + 1) * 86400
    os.utime(config.CHAT_ATTACHMENTS_DIR / f"{aid}.json", (old, old))
    os.utime(config.CHAT_ATTACHMENTS_DIR / "orphan.txt", (old, old))

    main._cleanup_orphaned_chat_attachments(now=time.time())
    assert not (config.CHAT_ATTACHMENTS_DIR / f"{aid}.json").exists()
    assert not (config.CHAT_ATTACHMENTS_DIR / "orphan.txt").exists()


class AnswerPattern:
    """Streams a fixed answer so regenerate tests can assert persistence."""

    def __init__(self, text: str):
        self.text = text
        self.request = None

    async def stream(self, req):
        self.request = req
        yield StreamEvent("token", source=req.model_id, text=self.text)
        yield StreamEvent("done", source=req.model_id)


def test_regenerate_replaces_last_answer(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    pattern = AnswerPattern("second answer")
    monkeypatch.setattr(main, "get_pattern", lambda _pid: pattern)

    conv = db.create_conversation(kind="chat")
    db.add_message(conv["id"], "user", "What is the plan?", "m")
    db.add_message(conv["id"], "assistant", "first answer", "m")

    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "some-model",
        "content": "What is the plan?",
        "regenerate": True,
    })
    assert res.status_code == 200

    msgs = db.get_conversation(conv["id"])["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]   # no duplicate user row
    assert msgs[-1]["content"] == "second answer"                # old answer replaced
    # The model never saw the discarded answer.
    assert all("first answer" not in str(m.get("content")) for m in pattern.request.messages)


def test_regenerate_rejected_for_group_and_empty(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation(kind="group")
    db.add_message(conv["id"], "user", "hello", "m")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"], "model_id": "m", "content": "hello",
        "pattern_id": "group_chat", "participants": ["m"], "regenerate": True,
    })
    assert res.status_code == 400

    empty = db.create_conversation(kind="chat")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": empty["id"], "model_id": "m", "content": "hello", "regenerate": True,
    })
    assert res.status_code == 400


def test_edit_last_replaces_user_turn_in_place(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    pattern = AnswerPattern("all about quokkas")
    monkeypatch.setattr(main, "get_pattern", lambda _pid: pattern)

    conv = db.create_conversation(kind="chat")
    user_row = db.add_message(conv["id"], "user", "tell me about mangosteens", "m")
    db.add_message(conv["id"], "assistant", "all about mangosteens", "m")

    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"],
        "model_id": "some-model",
        "content": "tell me about quokkas",
        "edit_last": True,
    })
    assert res.status_code == 200

    msgs = db.get_conversation(conv["id"])["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]   # same shape, no extra rows
    assert msgs[0]["id"] == user_row["id"]                      # user row updated in place
    assert msgs[0]["content"] == "tell me about quokkas"
    assert msgs[-1]["content"] == "all about quokkas"           # replacement answer persisted
    # The model saw only the edited turn — never the old text or the old answer.
    sent = " ".join(str(m.get("content")) for m in pattern.request.messages)
    assert "quokkas" in sent
    assert "mangosteens" not in sent
    # Full-text search follows the edit: new text found, old text gone.
    assert any(hit["conversation_id"] == conv["id"] for hit in db.search_conversations("quokkas"))
    assert not db.search_conversations("mangosteens")


def test_edit_last_rejected_for_group_and_empty(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation(kind="group")
    db.add_message(conv["id"], "user", "hello", "m")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"], "model_id": "m", "content": "edited",
        "pattern_id": "group_chat", "participants": ["m"], "edit_last": True,
    })
    assert res.status_code == 400

    empty = db.create_conversation(kind="chat")
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": empty["id"], "model_id": "m", "content": "edited", "edit_last": True,
    })
    assert res.status_code == 400


async def test_auto_title_renames_first_exchange(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from app import model_runtime
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation(kind="chat")
    db.rename_conversation(conv["id"], "what is the plan for tom")

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content='"Tomorrow planning"\n'))])

    monkeypatch.setattr(model_runtime, "acompletion", fake_acompletion)
    await main._auto_title_conversation(conv["id"], "m", "what is the plan for tom", "here it is",
                                        placeholder="what is the plan for tom")
    assert db.get_conversation(conv["id"])["title"] == "Tomorrow planning"


async def test_auto_title_never_clobbers_changed_titles_or_fails(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from app import model_runtime
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation(kind="chat")
    db.rename_conversation(conv["id"], "My manual title")

    async def fake_acompletion(model_id, messages, stream=False, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Generated"))])

    monkeypatch.setattr(model_runtime, "acompletion", fake_acompletion)
    # Placeholder no longer matches → keep the user's title.
    await main._auto_title_conversation(conv["id"], "m", "q", "a", placeholder="old placeholder")
    assert db.get_conversation(conv["id"])["title"] == "My manual title"

    async def boom(*a, **k):
        raise RuntimeError("model down")

    monkeypatch.setattr(model_runtime, "acompletion", boom)
    # Failures are silent — the title stays.
    await main._auto_title_conversation(conv["id"], "m", "q", "a", placeholder="My manual title")
    assert db.get_conversation(conv["id"])["title"] == "My manual title"


def test_conversation_search_finds_content(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    a = db.create_conversation(kind="chat")
    db.add_message(a["id"], "user", "how do I configure the zeppelin cluster?", "m")
    db.add_message(a["id"], "assistant", "Set the zeppelin flag in config.", "m")
    b = db.create_conversation(kind="council")
    db.add_message(b["id"], "user", "unrelated question about cats", "m")

    res = TestClient(main.app).get("/api/conversations/search", params={"q": "zeppelin"})
    hits = res.json()["results"]
    assert len(hits) == 1 and hits[0]["conversation_id"] == a["id"]
    assert "zeppelin" in hits[0]["snippet"].lower()

    # kind scoping + no stale hits after delete
    assert db.search_conversations("zeppelin", kind="council") == []
    db.delete_conversation(a["id"])
    assert db.search_conversations("zeppelin") == []


def test_conversation_search_reflects_updates(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    conv = db.create_conversation(kind="chat")
    row = db.add_message(conv["id"], "assistant", "first draft answer", "m")
    db.update_message(row["id"], content="final quokka answer")
    assert db.search_conversations("quokka")[0]["conversation_id"] == conv["id"]
    assert db.search_conversations("draft") == []


def test_conversation_settings_apply_to_chat(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pid: capture)
    conv = db.create_conversation(kind="chat")

    res = TestClient(main.app).put(f"/api/conversations/{conv['id']}", json={
        "system_prompt": "You are a pirate. Answer in pirate speak.",
        "temperature": 0.3,
    })
    assert res.status_code == 200 and res.json()["temperature"] == 0.3

    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"], "model_id": "m", "content": "hello",
    })
    assert res.status_code == 200
    assert capture.request.messages[0] == {"role": "system", "content": "You are a pirate. Answer in pirate speak."}
    assert capture.request.options.get("temperature") == 0.3

    # Clearing restores defaults.
    TestClient(main.app).put(f"/api/conversations/{conv['id']}", json={"system_prompt": "", "temperature": None})
    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"], "model_id": "m", "content": "again",
    })
    assert res.status_code == 200
    assert capture.request.messages[0]["role"] != "system"
    assert "temperature" not in capture.request.options

    # Validation
    bad = TestClient(main.app).put(f"/api/conversations/{conv['id']}", json={"temperature": 9})
    assert bad.status_code == 400


class SeatPanelPattern:
    """Council-shaped stream where a duplicated member answers on two seats."""

    async def stream(self, req):
        yield StreamEvent("token", source="m", text="answer one")
        yield StreamEvent("done", source="m")
        yield StreamEvent("token", source="m #2", text="answer two")
        yield StreamEvent("done", source="m #2")
        yield StreamEvent("token", source="judge", text="verdict")
        yield StreamEvent("done", source="judge")


def test_duplicate_member_panel_persists_both_seats(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "get_pattern", lambda _pid: SeatPanelPattern())
    conv = db.create_conversation(kind="council")

    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"], "model_id": "m", "content": "q",
        "pattern_id": "council", "members": ["m", "m"], "judge": "m",
    })
    assert res.status_code == 200

    msgs = db.get_conversation(conv["id"])["messages"]
    council = msgs[-1]["council"]           # hydrated from persisted meta
    assert council["memberOrder"] == ["m", "m #2"]
    assert {seat: m["text"] for seat, m in council["members"].items()} == {
        "m": "answer one", "m #2": "answer two",
    }


def test_persona_replaces_concise_profile_as_single_system_message(tmp_path: Path, monkeypatch):
    _prepare_chat_db(tmp_path, monkeypatch)
    capture = CapturePattern()
    monkeypatch.setattr(main, "get_pattern", lambda _pid: capture)
    monkeypatch.setattr(main, "_response_profile", lambda: "concise")
    conv = db.create_conversation(kind="chat")
    db.update_conversation_settings(conv["id"], system_prompt="Answer in ALL CAPS.")

    res = TestClient(main.app).post("/api/chat", json={
        "conversation_id": conv["id"], "model_id": "m", "content": "hello",
    })
    assert res.status_code == 200
    system_msgs = [m for m in capture.request.messages if m["role"] == "system"]
    assert len(system_msgs) == 1                                  # never stacked
    assert "ALL CAPS" in system_msgs[0]["content"]                # persona wins
    assert main.CONCISE_SYSTEM_MESSAGE not in system_msgs[0]["content"]  # profile replaced
