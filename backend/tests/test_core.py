"""Starter test suite — the load-bearing, non-flaky bits.

Pure logic + mocked-model control flow (no real model calls). The one Docker
test is skipped when no daemon is present, so the suite runs anywhere.
Run: cd backend && uv run pytest
"""

import tempfile
from pathlib import Path

import pytest

from app import catalog, config, model_runtime, structured, tools


# --- tools._resolve_in: the workspace-confinement security guard -------------

def test_resolve_in_allows_paths_inside_workspace():
    ws = Path(tempfile.mkdtemp())
    p = tools._resolve_in(ws, "sub/a.txt")
    assert str(p).startswith(str(ws.resolve()))


@pytest.mark.parametrize("bad", ["../escape.txt", "../../x", "/etc/passwd", "a/../../b"])
def test_resolve_in_blocks_escapes(bad):
    ws = Path(tempfile.mkdtemp())
    with pytest.raises(ValueError):
        tools._resolve_in(ws, bad)


def test_resolve_in_workflow_allows_scratch_and_blocks_app_internals():
    # Workflow tools (no workspace) may use scratch/user paths...
    assert tools._resolve_in(None, "/tmp/whatever").name == "whatever"
    # ...but NOT the app's own tree (would be RCE / DB / key exfil)...
    with pytest.raises(ValueError):
        tools._resolve_in(None, str(config.BACKEND_DIR / "data" / "app.db"))
    with pytest.raises(ValueError):
        tools._resolve_in(None, str(config.BACKEND_DIR / "app" / "main.py"))
    # ...nor arbitrary system paths outside the allowed roots.
    with pytest.raises(ValueError):
        tools._resolve_in(None, "/etc/passwd")


# --- structured._extract_json: tolerant JSON extraction ----------------------

def test_extract_json_plain():
    assert structured._extract_json('{"a": 1}') == {"a": 1}


def test_extract_json_fenced():
    assert structured._extract_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_extract_json_with_prose():
    assert structured._extract_json('Sure! {"a": 1, "b": 2} done') == {"a": 1, "b": 2}


def test_extract_json_raises_when_absent():
    with pytest.raises(ValueError):
        structured._extract_json("no json here")


# --- model_runtime.provider_usage_from_chunk --------------------------------

def test_provider_usage_from_chunk_normalizes_stream_usage():
    class Usage:
        prompt_tokens = 3
        completion_tokens = 4
        total_tokens = 7

    class Chunk:
        usage = Usage()

    assert model_runtime.provider_usage_from_chunk(Chunk()) == {
        "input_tokens": 3,
        "output_tokens": 4,
        "total_tokens": 7,
        "source": "provider",
    }


def test_provider_usage_from_chunk_ignores_empty_usage():
    assert model_runtime.provider_usage_from_chunk({"usage": None}) is None


# --- structured._extract_json: json-repair fallback for small-model breakage --

@pytest.mark.parametrize("broken,expected", [
    ('{"a": 1, "b": 2,}', {"a": 1, "b": 2}),               # trailing comma
    ("{'action': 'finish', 'n': 3}", {"action": "finish", "n": 3}),  # single quotes
    ('{"a": 1, "b": [1, 2', {"a": 1, "b": [1, 2]}),        # truncated/unterminated
])
def test_extract_json_repairs_broken(broken, expected):
    assert structured._extract_json(broken) == expected


# --- structured._parse_action: reason-first NL tool selection ----------------

def test_parse_action_takes_last_explicit_action():
    thought, action = structured._parse_action(
        "I should read it first.\nActually let me list.\nAction: list_dir",
        {"list_dir", "read_file", "finish"})
    assert action == "list_dir"
    assert "Action:" not in thought                        # the action line is stripped


def test_parse_action_falls_back_to_named_tool():
    _, action = structured._parse_action(
        "The best move is to finish now.", {"list_dir", "finish"})
    assert action == "finish"


def test_parse_action_unknown_returns_empty():
    # An action the agent doesn't allow → "" so the loop's recovery handles it.
    _, action = structured._parse_action("Action: rm_rf", {"list_dir", "finish"})
    assert action == ""


# --- structured.decide: reason-first select, then schema-constrained arg-fill -

async def test_decide_reasons_then_fills_args(monkeypatch):
    schemas = {
        "finish": {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
        "list_dir": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    }

    class _Msg:  # minimal model_runtime response stub
        content = "I'll list the directory.\nAction: list_dir"
    class _Resp:
        choices = [type("C", (), {"message": _Msg()})()]

    async def fake_acompletion(*a, **k):
        return _Resp()

    async def fake_complete_json(model_id, instruction, data, schema, max_retries=2):
        assert schema is schemas["list_dir"]              # only the chosen tool's schema
        return {"path": "."}

    monkeypatch.setattr(structured.model_runtime, "acompletion", fake_acompletion)
    monkeypatch.setattr(structured, "complete_json", fake_complete_json)

    decision = await structured.decide("ollama/dummy", "do it", [], schemas)
    assert decision["action"] == "list_dir"
    assert decision["action_input"] == {"path": "."}
    assert decision["thought"]                            # reasoning preserved


async def test_decide_optional_tool_policy_does_not_force_tool(monkeypatch):
    schemas = {
        "finish": {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
        "list_dir": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    }
    seen = {}

    class _Msg:
        content = "I can answer directly.\nAction: finish"
    class _Resp:
        choices = [type("C", (), {"message": _Msg()})()]

    async def fake_acompletion(_model_id, *, messages, **_kwargs):
        seen["system"] = messages[0]["content"]
        return _Resp()

    async def fake_complete_json(model_id, instruction, data, schema, max_retries=2):
        assert schema is schemas["finish"]
        return {"answer": "direct answer"}

    monkeypatch.setattr(structured.model_runtime, "acompletion", fake_acompletion)
    monkeypatch.setattr(structured, "complete_json", fake_complete_json)

    decision = await structured.decide("ollama/dummy", "do it", [], schemas, tool_policy="optional")

    assert "Tools are optional" in seen["system"]
    assert "Do not call a tool just because tools are enabled" in seen["system"]
    assert decision["action"] == "finish"
    assert decision["action_input"] == {"answer": "direct answer"}


# --- catalog.fit: the "fits your machine" verdict ----------------------------

@pytest.mark.parametrize("need,host,expected", [
    (8, 16, "ok"), (16, 16, "tight"), (32, 16, "over"), (None, 16, "unknown"),
])
def test_catalog_fit(need, host, expected):
    assert catalog.fit(need, host) == expected


# --- embedding-only models are flagged non-chat -----------------------------

@pytest.mark.parametrize("name,details,is_embed", [
    ("nomic-embed-text:latest", {"family": "nomic-bert"}, True),
    ("mxbai-embed-large:latest", {"family": "bert"}, True),
    ("snowflake-arctic-embed:latest", {"families": ["bert"]}, True),
    ("nomic-embed-text", {}, True),                 # matches config.RAG_EMBED_MODEL
    ("llama3.1:8b", {"family": "llama"}, False),
    ("qwen2.5-coder:7b", {"family": "qwen2"}, False),
])
def test_is_embedding_model(name, details, is_embed):
    from app.providers import ollama
    assert ollama._is_embedding_model(name, details) is is_embed


# --- the tool registry is wired ---------------------------------------------

def test_core_tools_registered():
    for name in ("read_file", "list_dir", "write_file", "run_command", "delegate"):
        assert tools.get(name) is not None
    assert tools.get("write_file").mutates is True
    assert tools.get("read_file").mutates is False
