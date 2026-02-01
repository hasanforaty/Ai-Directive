"""FastAPI app — the model hub + unified streaming chat (Phase 1).

Endpoints:
  GET    /api/health
  GET    /api/models                 list local + cloud models
  GET    /api/patterns               available interaction patterns
  GET    /api/settings               current ollama host + which keys are set
  PUT    /api/settings               update ollama host
  GET    /api/conversations          list
  POST   /api/conversations          create
  GET    /api/conversations/{id}     one, with messages
  DELETE /api/conversations/{id}     delete
  POST   /api/chat                   SSE stream of a model reply (persists both messages)
"""

import json
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import config, db, registry
from .patterns import ChatRequest, get_pattern, list_patterns
from .providers import ollama

app = FastAPI(title="AI Directive — backend", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    db.init_db()


# --- request bodies ---------------------------------------------------------

class CreateConversation(BaseModel):
    title: str = "New chat"
    model_id: str | None = None


class UpdateSettings(BaseModel):
    ollama_host: str


class ChatBody(BaseModel):
    conversation_id: int
    model_id: str
    content: str
    pattern_id: str = "single_chat"
    # council-only: the panel + the judge. Ignored by single_chat.
    members: list[str] | None = None
    judge: str | None = None


# --- meta -------------------------------------------------------------------

@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "ollama_reachable": await ollama.is_reachable()}


@app.get("/api/models")
async def models() -> dict:
    return {"models": await registry.list_models()}


@app.get("/api/patterns")
async def patterns() -> dict:
    return {"patterns": list_patterns()}


@app.get("/api/settings")
async def get_settings() -> dict:
    keys = config.cloud_api_keys()
    return {
        "ollama_host": ollama.ollama_host(),
        "ollama_reachable": await ollama.is_reachable(),
        "providers": {name: (val is not None) for name, val in keys.items()},
    }


@app.put("/api/settings")
async def update_settings(body: UpdateSettings) -> dict:
    db.set_setting("ollama_host", body.ollama_host.rstrip("/"))
    return await get_settings()


# --- conversations ----------------------------------------------------------

@app.get("/api/conversations")
def conversations() -> dict:
    return {"conversations": db.list_conversations()}


@app.post("/api/conversations")
def new_conversation(body: CreateConversation) -> dict:
    return db.create_conversation(body.title, body.model_id)


@app.get("/api/conversations/{cid}")
def one_conversation(cid: int) -> dict:
    conv = db.get_conversation(cid)
    if conv is None:
        raise HTTPException(404, "conversation not found")
    return conv


@app.delete("/api/conversations/{cid}")
def remove_conversation(cid: int) -> dict:
    db.delete_conversation(cid)
    return {"ok": True}


# --- chat (SSE) -------------------------------------------------------------

def _sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


@app.post("/api/chat")
async def chat(body: ChatBody) -> StreamingResponse:
    conv = db.get_conversation(body.conversation_id)
    if conv is None:
        raise HTTPException(404, "conversation not found")

    pattern = get_pattern(body.pattern_id)
    if pattern is None:
        raise HTTPException(400, f"unknown pattern '{body.pattern_id}'")

    # Persist the user's message and remember the model on the conversation.
    db.add_message(body.conversation_id, "user", body.content, body.model_id)
    db.set_conversation_model(body.conversation_id, body.model_id)
    # Auto-title from the first user message.
    if not conv["messages"]:
        db.rename_conversation(body.conversation_id, body.content[:60])

    history = db.get_messages(body.conversation_id)
    req = ChatRequest(
        messages=history,
        model_id=body.model_id,
        options={"members": body.members, "judge": body.judge},
    )

    async def event_stream() -> AsyncIterator[str]:
        # Accumulate text per source so multi-source patterns (council) work too.
        by_source: dict[str, str] = {}
        async for ev in pattern.stream(req):
            if ev.type == "token":
                by_source[ev.source] = by_source.get(ev.source, "") + ev.text
            yield _sse({"type": ev.type, "source": ev.source, "text": ev.text, "data": ev.data})

        # Persist the canonical answer: the judge's for council, else the lone source.
        final = by_source.get("judge")
        final_model = body.judge or body.model_id
        if final is None and len(by_source) == 1:
            (only_source, final), = by_source.items()
            final_model = only_source
        if final:
            db.add_message(body.conversation_id, "assistant", final, final_model)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
