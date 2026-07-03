"""Pure-logic tests for the aidir CLI (no backend, no prompt-toolkit, no TTY)."""

import io
import json
import sys
import types
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from aidir import approval_policy, backend, commands, render, session_index, tui


def _console() -> Console:
    return Console(file=io.StringIO(), force_terminal=False)


# --- backend.resolve_model (pure when models are passed) ---------------------

MODELS = [
    {"id": "ollama/qwen2.5-coder:7b", "label": "qwen2.5-coder", "type": "local"},
    {"id": "openai/gpt-4o", "label": "gpt-4o", "type": "cloud"},
    {"id": "openrouter/meta-llama/llama-3.1-8b-instruct:free", "label": "Llama 3.1 8B Instruct", "type": "cloud"},
    {"id": "agentrouter/claude-sonnet-4-5-20250929", "label": "Claude Sonnet 4.5 (AgentRouter)", "type": "cloud"},
    {"id": "remote/studio-mac/ollama/qwen2.5-coder:7b", "label": "qwen2.5-coder", "type": "cloud"},
]


def test_resolve_model_defaults_to_first_local():
    assert backend.resolve_model(None, MODELS) == "ollama/qwen2.5-coder:7b"


def test_resolve_model_matches_suffix_and_label():
    assert backend.resolve_model("gpt-4o", MODELS) == "openai/gpt-4o"
    assert backend.resolve_model("7b", MODELS) == "ollama/qwen2.5-coder:7b"
    assert backend.resolve_model("llama-3.1-8b-instruct:free", MODELS) == "openrouter/meta-llama/llama-3.1-8b-instruct:free"
    assert backend.resolve_model("Llama 3.1 8B Instruct", MODELS) == "openrouter/meta-llama/llama-3.1-8b-instruct:free"
    assert backend.resolve_model("claude-sonnet-4-5-20250929", MODELS) == "agentrouter/claude-sonnet-4-5-20250929"
    assert backend.resolve_model("Claude Sonnet 4.5 (AgentRouter)", MODELS) == "agentrouter/claude-sonnet-4-5-20250929"
    assert backend.resolve_model("remote/studio-mac/ollama/qwen2.5-coder:7b", MODELS) == "remote/studio-mac/ollama/qwen2.5-coder:7b"
    assert backend.resolve_model("studio-mac/ollama/qwen2.5-coder:7b", MODELS) == "remote/studio-mac/ollama/qwen2.5-coder:7b"


def test_resolve_model_unknown_raises():
    with pytest.raises(backend.BackendError):
        backend.resolve_model("nope", MODELS)


def test_resolve_model_no_models_raises():
    with pytest.raises(backend.BackendError):
        backend.resolve_model(None, [])


# --- commands.expand_files ---------------------------------------------------

def test_expand_files_inlines_existing_file(tmp_path: Path):
    f = tmp_path / "note.txt"
    f.write_text("hello world")
    body, attached = commands.expand_files(f"summarize @{f}")
    assert attached == [str(f)]
    assert "hello world" in body and str(f) in body


def test_expand_files_leaves_unknown_mentions_alone():
    body, attached = commands.expand_files("ping @nonexistent.xyz")
    assert attached == []
    assert body == "ping @nonexistent.xyz"


# --- commands.handle_command -------------------------------------------------

def test_quit_returns_false():
    s = commands.Session(model_id="m")
    assert commands.handle_command("/quit", s, _console()) is False


def test_pattern_switch_and_clear():
    s = commands.Session(model_id="m", members=["a", "b"], messages=[{"role": "user", "content": "x"}])
    assert commands.handle_command("/single", s, _console()) is True
    assert s.pattern == "single_chat"
    commands.handle_command("/clear", s, _console())
    assert s.messages == []


def test_research_pattern_switches():
    s = commands.Session(model_id="m", members=["a", "b"], judge="j")
    assert commands.handle_command("/solo", s, _console()) is True
    assert s.pattern == "solo_performance"
    assert commands.handle_command("/refine", s, _console()) is True
    assert s.pattern == "self_refine"
    assert commands.handle_command("/debate", s, _console()) is True
    assert s.pattern == "debate"


def test_render_debate_returns_judge_answer():
    events = [
        {"type": "status", "source": "assistant", "text": "", "data": {"phase": "debate_answers", "members": ["a", "b"], "judge": "j"}},
        {"type": "token", "source": "a", "text": "answer a", "data": {}},
        {"type": "status", "source": "a", "text": "", "data": {"phase": "critique", "critique": "tighten a"}},
        {"type": "status", "source": "j", "text": "", "data": {"phase": "judge"}},
        {"type": "token", "source": "j", "text": "verdict", "data": {}},
    ]
    final, canceled = render.render_stream(events, "debate", _console())
    assert canceled is False
    assert final == "verdict"


def test_group_and_team_are_phase2_and_dont_switch():
    s = commands.Session(model_id="m")
    commands.handle_command("/team", s, _console())
    assert s.pattern == "single_chat"          # not switched — Phase 2


def test_unknown_command_continues():
    s = commands.Session(model_id="m")
    assert commands.handle_command("/bogus", s, _console()) is True


def test_detect_project_path_prefers_nearest_marker(tmp_path: Path):
    root = tmp_path / "repo"
    child = root / "src" / "pkg"
    child.mkdir(parents=True)
    (root / ".git").mkdir()

    assert commands.detect_project_path(child) == root


def test_memory_project_command_sets_scope(monkeypatch, tmp_path: Path):
    project = tmp_path / "repo"
    project.mkdir()
    monkeypatch.chdir(project)

    s = commands.Session(model_id="m")
    commands.handle_command("/memory project on", s, _console())

    assert s.use_memory is True
    assert s.memory_scope == "project"
    assert s.memory_project_path == str(project)

    commands.handle_command("/memory project off", s, _console())
    assert s.memory_scope == "app"
    assert s.memory_project_path is None


def test_memory_add_uses_active_project_scope(monkeypatch, tmp_path: Path):
    seen = {}

    def fake_add(title, body, tags, scope="app", project_path=None):
        seen.update({"title": title, "body": body, "tags": tags, "scope": scope, "project_path": project_path})
        return {"id": "mem_1", "title": title}

    monkeypatch.setattr(backend, "add_memory_note", fake_add)
    s = commands.Session(
        model_id="m",
        memory_scope="project",
        memory_project_path=str(tmp_path),
        memory_tags=["release"],
    )

    commands.handle_command("/memory add Plan | Ship it", s, _console())

    assert seen == {
        "title": "Plan",
        "body": "Ship it",
        "tags": ["release"],
        "scope": "project",
        "project_path": str(tmp_path),
    }


def test_stream_events_sends_project_memory_scope(monkeypatch):
    seen = {}

    class FakeResponse:
        def raise_for_status(self): pass
        def iter_lines(self):
            yield 'data: {"type":"done","source":"m","text":"","data":{}}'

    class FakeStream:
        def __enter__(self): return FakeResponse()
        def __exit__(self, *_args): return False

    def fake_stream(method, url, json, timeout):
        seen.update({"method": method, "url": url, "json": json, "timeout": timeout})
        return FakeStream()

    monkeypatch.setattr(backend.httpx, "stream", fake_stream)

    list(backend.stream_events(
        [{"role": "user", "content": "hi"}],
        "model",
        use_memory=True,
        memory_scope="project",
        memory_project_path="/repo",
        memory_tags=["release"],
    ))

    assert seen["json"]["memory_scope"] == "project"
    assert seen["json"]["memory_project_path"] == "/repo"
    assert seen["json"]["memory_tags"] == ["release"]


# --- Connection Control gateway CLI -----------------------------------------

def test_gateway_list_command(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_gateway_connections", lambda: [{
        "id": 7,
        "name": "Docs Route",
        "enabled": True,
        "api_style": "both",
        "model_alias": "project-docs",
        "route_type": "chat",
        "token_prefix": "aidir_abc",
    }])

    result = CliRunner().invoke(app, ["gateway", "list"])

    assert result.exit_code == 0
    assert "Docs Route" in result.output
    assert "project-docs" in result.output


def test_gateway_create_builds_default_chat_route(monkeypatch):
    from aidir.main import app

    seen = {}

    def fake_create_gateway_connection(**kwargs):
        seen.update(kwargs)
        return {
            "connection": {"id": 8, "model_alias": kwargs["model_alias"]},
            "token": "aidir_test_token",
        }

    monkeypatch.setattr(backend, "create_gateway_connection", fake_create_gateway_connection)

    result = CliRunner().invoke(app, [
        "gateway", "create", "Coder",
        "--alias", "aidir-coder",
        "--model", "ollama/qwen2.5-coder:7b",
        "--api-style", "openai",
    ])

    assert result.exit_code == 0
    assert seen["name"] == "Coder"
    assert seen["api_style"] == "openai"
    assert seen["model_alias"] == "aidir-coder"
    assert seen["route_type"] == "chat"
    assert seen["route_config"] == {"model_id": "ollama/qwen2.5-coder:7b"}
    assert seen["enabled"] is True
    assert "aidir_test_token" in result.output


def test_gateway_create_rejects_invalid_route_config():
    from aidir.main import app

    result = CliRunner().invoke(app, [
        "gateway", "create", "Broken",
        "--alias", "broken",
        "--route-config", "[1, 2]",
    ])

    assert result.exit_code == 1
    assert "route config must be a JSON object" in result.output


def test_gateway_claude_code_prints_env(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_gateway_connections", lambda: [{
        "id": 7,
        "name": "Claude Route",
        "enabled": True,
        "api_style": "both",
        "model_alias": "project-coder",
        "route_type": "chat",
        "token_prefix": "aidir_abc",
    }])

    result = CliRunner().invoke(app, ["gateway", "claude-code", "7", "--token", "aidir_test_token"])

    assert result.exit_code == 0
    assert "ANTHROPIC_BASE_URL" in result.output
    assert "ANTHROPIC_AUTH_TOKEN=aidir_test_token" in result.output
    assert "ANTHROPIC_MODEL=project-coder" in result.output
    assert "claude --model project-coder" in result.output


def test_claude_code_wrapper_selects_route_and_launches(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_gateway_connections", lambda: [
        {
            "id": 7,
            "name": "OpenAI Route",
            "enabled": True,
            "api_style": "openai",
            "model_alias": "openai-only",
            "route_type": "chat",
        },
        {
            "id": 8,
            "name": "Claude Route",
            "enabled": True,
            "api_style": "both",
            "model_alias": "project-coder",
            "route_type": "chat",
        },
    ])
    seen = {}

    def fake_run(args, env):
        seen["args"] = args
        seen["env"] = env
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    result = CliRunner().invoke(app, [
        "claude-code",
        "--route", "8",
        "--token", "aidir_test_token",
        "--command", "npx free-claude-code",
    ])

    assert result.exit_code == 0
    assert seen["args"] == ["npx", "free-claude-code", "--model", "project-coder"]
    assert seen["env"]["ANTHROPIC_BASE_URL"].endswith(":8000")
    assert seen["env"]["ANTHROPIC_API_KEY"] == "aidir_test_token"
    assert seen["env"]["ANTHROPIC_MODEL"] == "project-coder"


def test_claude_code_wrapper_prints_after_interactive_selection(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_gateway_connections", lambda: [
        {
            "id": 1,
            "name": "Docs",
            "enabled": True,
            "api_style": "anthropic",
            "model_alias": "docs-route",
            "route_type": "chat",
        },
        {
            "id": 2,
            "name": "Coder",
            "enabled": True,
            "api_style": "both",
            "model_alias": "coder-route",
            "route_type": "workflow",
        },
    ])

    result = CliRunner().invoke(app, ["claude-code", "--print"], input="2\n")

    assert result.exit_code == 0
    assert "Select Claude Code route" in result.output
    assert "ANTHROPIC_MODEL=coder-route" in result.output
    assert "claude --model coder-route" in result.output


def test_claude_code_wrapper_warns_for_web_enabled_routes(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_gateway_connections", lambda: [{
        "id": 7,
        "name": "Claude Web Route",
        "enabled": True,
        "api_style": "both",
        "model_alias": "project-coder",
        "route_type": "chat",
        "route_config": {"use_web": True},
    }])

    result = CliRunner().invoke(app, ["claude-code", "--print"])

    assert result.exit_code == 0
    assert "web search/fetch enabled" in result.output
    assert "ANTHROPIC_MODEL=project-coder" in result.output


def test_claude_code_wrapper_can_rotate_token(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_gateway_connections", lambda: [{
        "id": 7,
        "name": "Claude Route",
        "enabled": True,
        "api_style": "both",
        "model_alias": "project-coder",
        "route_type": "chat",
    }])
    monkeypatch.setattr(backend, "rotate_gateway_connection_token", lambda _id: {"token": "aidir_rotated"})
    seen = {}

    def fake_run(args, env):
        seen["args"] = args
        seen["env"] = env
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    result = CliRunner().invoke(app, ["claude-code", "--rotate-token"])

    assert result.exit_code == 0
    assert seen["args"] == ["claude", "--model", "project-coder"]
    assert seen["env"]["ANTHROPIC_AUTH_TOKEN"] == "aidir_rotated"


# --- local agent session index ----------------------------------------------

def test_session_index_path_env_override(monkeypatch, tmp_path: Path):
    target = tmp_path / "custom-sessions.json"
    monkeypatch.setenv(session_index.ENV_PATH, str(target))
    assert session_index.index_path() == target


def test_empty_session_list_command(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    console = _console()
    commands._list_sessions(console)
    assert "no agent sessions remembered yet" in console.file.getvalue()


def test_recording_agent_run_sid(monkeypatch, tmp_path: Path):
    from aidir import agent

    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    monkeypatch.setattr(agent.backend, "start_agent", lambda _body: {
        "id": 42, "status": "done", "answer": "finished", "steps": [],
    })
    session = commands.Session(
        model_id="m", agent_mode="approve", workspace=True, tools=["read_file", "write_file"]
    )

    agent.run_agent("build the small thing", session, _console())

    loaded = session_index.load()
    assert loaded.warning is None
    assert [r.sid for r in loaded.records] == [42]
    rec = loaded.records[0]
    assert rec.summary == "build the small thing"
    assert rec.mode == "approve"
    assert rec.team is False
    assert rec.workspace is True
    assert rec.tools == ["read_file", "write_file"]
    assert rec.status == "done"


def test_resume_known_sid_polls_without_starting(monkeypatch, tmp_path: Path):
    from aidir import agent

    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    session_index.record_started(
        7, "resume me", mode="auto", team=True, workspace=True,
        tools=["run_command"], status="running",
    )
    calls = []

    def fake_get_agent(sid):
        calls.append(sid)
        return {"id": sid, "status": "done", "answer": "ok", "steps": []}

    monkeypatch.setattr(agent.backend, "get_agent", fake_get_agent)
    monkeypatch.setattr(agent.backend, "start_agent", lambda _body: pytest.fail("started a new run"))
    console = _console()

    assert agent.resume_agent("7", console) is True

    assert calls == [7]
    assert "resuming team #7" in console.file.getvalue()
    assert session_index.get(7).status == "done"


def test_resume_unknown_sid_errors_without_backend(monkeypatch, tmp_path: Path):
    from aidir import agent

    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    monkeypatch.setattr(agent.backend, "get_agent", lambda _sid: pytest.fail("backend should not be called"))
    console = _console()

    assert agent.resume_agent("404", console) is False

    assert "unknown session id 404" in console.file.getvalue()


def test_corrupted_session_index_warns_and_recovers(monkeypatch, tmp_path: Path):
    target = tmp_path / "sessions.json"
    target.write_text("{not json")
    monkeypatch.setenv(session_index.ENV_PATH, str(target))

    loaded = session_index.load()
    assert loaded.records == []
    assert "unreadable" in loaded.warning

    session_index.record_started(
        9, "recover index", mode="approve", team=False, workspace=False,
        tools=[], status="running",
    )

    raw = json.loads(target.read_text())
    assert raw["sessions"][0]["sid"] == 9


# --- local session dashboard -------------------------------------------------

def test_tui_no_sessions_message(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    console = _console()

    tui.render_dashboard(console)

    out = console.file.getvalue()
    assert "No agent sessions remembered yet" in out
    assert "aidir resume" in out


def test_tui_renders_sessions_and_selected_details(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    session_index.record_started(
        1, "older task", mode="approve", team=False, workspace=False,
        tools=[], status="running",
    )
    session_index.record_started(
        2, "newer team task", mode="auto", team=True, workspace=True,
        tools=["run_command"], status="done",
    )
    console = Console(file=io.StringIO(), force_terminal=False, width=160)

    tui.render_dashboard(console, sid=1)

    out = console.file.getvalue()
    assert "Recent sessions" in out
    assert "older task" in out
    assert "newer team task" in out
    assert "sid: 1" in out
    assert "status: running" in out
    assert "workspace: off" in out


def test_tui_corrupted_session_index_warning(monkeypatch, tmp_path: Path):
    target = tmp_path / "sessions.json"
    target.write_text("{not json")
    monkeypatch.setenv(session_index.ENV_PATH, str(target))
    console = _console()

    tui.render_dashboard(console)

    out = console.file.getvalue()
    assert "unreadable" in out
    assert "No agent sessions remembered yet" in out


def test_tui_refresh_backend_offline_fallback_is_read_only(monkeypatch, tmp_path: Path):
    target = tmp_path / "sessions.json"
    monkeypatch.setenv(session_index.ENV_PATH, str(target))
    session_index.record_started(
        5, "offline check", mode="approve", team=False, workspace=False,
        tools=[], status="running",
    )
    before = target.read_text()
    monkeypatch.setattr(tui.backend, "get_agent", lambda _sid: (_ for _ in ()).throw(
        backend.BackendError("cannot reach backend at http://localhost:8000")
    ))
    console = _console()

    tui.render_dashboard(console, refresh=True)

    out = console.file.getvalue()
    assert "backend refresh unavailable" in out
    assert "offline check" in out
    assert target.read_text() == before


def test_tui_command_is_registered(monkeypatch, tmp_path: Path):
    from aidir.main import app

    monkeypatch.setenv(session_index.ENV_PATH, str(tmp_path / "sessions.json"))
    result = CliRunner().invoke(app, ["tui"])

    assert result.exit_code == 0
    assert "No agent sessions remembered yet" in result.output


# --- local approval policy ---------------------------------------------------

def test_approval_policy_path_env_override(monkeypatch, tmp_path: Path):
    target = tmp_path / "approval-policy.json"
    monkeypatch.setenv(approval_policy.ENV_PATH, str(target))
    assert approval_policy.policy_path() == target


def test_approval_policy_default_ask_for_missing_file(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    ev = approval_policy.evaluate(
        "write_file", {"path": "app.py", "content": "ok"}, workspace=True)
    assert ev.decision == "ask"
    assert ev.persistable is True


def test_approval_policy_corrupted_file_warns_and_recovers(monkeypatch, tmp_path: Path):
    target = tmp_path / "approval-policy.json"
    target.write_text("{not json")
    monkeypatch.setenv(approval_policy.ENV_PATH, str(target))

    ev = approval_policy.evaluate(
        "write_file", {"path": "app.py", "content": "ok"}, workspace=True)
    assert ev.decision == "ask"
    assert "unreadable" in ev.warning

    warning = approval_policy.set_decision(
        "write_file", workspace=True, decision="deny", args={"path": "app.py"})
    assert warning is None
    raw = json.loads(target.read_text())
    assert raw["rules"][0]["decision"] == "deny"


def test_approval_policy_unknown_action_fail_safe(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    ev = approval_policy.evaluate("mystery_tool", {"huge": "x" * 100_000}, workspace=True)
    assert ev.decision == "ask"
    assert ev.persistable is False
    warning = approval_policy.set_decision(
        "mystery_tool", workspace=True, decision="allow", args={"huge": "x" * 100_000})
    assert "not safe to auto-approve" in warning


def test_approval_policy_non_bypassable_dangerous_command(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    ev = approval_policy.evaluate("run_command", {"command": "rm -rf /"}, workspace=True)
    assert ev.decision == "deny"
    assert ev.forced is True
    warning = approval_policy.set_decision(
        "run_command", workspace=True, decision="allow", args={"command": "rm -rf /"})
    assert "was not saved" in warning


def test_approval_policy_list_and_reset_command(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    approval_policy.set_decision(
        "write_file", workspace=True, decision="deny", args={"path": "app.py"})
    console = _console()

    commands._approval_policy("", console)
    assert "deny" in console.file.getvalue()
    assert "write_file" in console.file.getvalue()

    commands._approval_policy("reset", console)
    assert approval_policy.load().records == []


def test_poll_persists_allow_from_always(monkeypatch, tmp_path: Path):
    from aidir import agent

    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    row = {
        "id": 1,
        "status": "await_approval",
        "steps": [{
            "step": 1, "action": "write_file", "action_input": {"path": "app.py", "content": "x"},
            "status": "await_approval",
        }],
    }
    approvals = []
    monkeypatch.setattr(agent, "_ask_approval", lambda _action, _args, _console: "always allow this tool")
    monkeypatch.setattr(agent.backend, "approve_agent", lambda _sid, approved: approvals.append(approved))
    monkeypatch.setattr(agent.backend, "get_agent", lambda _sid: {
        "id": 1, "status": "done", "answer": "ok", "steps": row["steps"],
    })
    monkeypatch.setattr(agent.session_index, "update_status", lambda _sid, _status: None)

    agent._poll_agent(1, row, _console(), workspace=True)

    assert approvals == [True]
    ev = approval_policy.evaluate(
        "write_file", {"path": "app.py", "content": "x"}, workspace=True)
    assert ev.decision == "allow"


def test_poll_honors_persisted_allow_without_prompt(monkeypatch, tmp_path: Path):
    from aidir import agent

    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    approval_policy.set_decision(
        "write_file", workspace=True, decision="allow", args={"path": "app.py", "content": "x"})
    row = {
        "id": 1, "status": "await_approval",
        "steps": [{"step": 1, "action": "write_file", "action_input": {"path": "app.py"}, "status": "await_approval"}],
    }
    approvals = []
    monkeypatch.setattr(agent, "_ask_approval", lambda *_args: pytest.fail("prompted despite allow policy"))
    monkeypatch.setattr(agent.backend, "approve_agent", lambda _sid, approved: approvals.append(approved))
    monkeypatch.setattr(agent.backend, "get_agent", lambda _sid: {
        "id": 1, "status": "done", "answer": "ok", "steps": row["steps"],
    })
    monkeypatch.setattr(agent.session_index, "update_status", lambda _sid, _status: None)

    agent._poll_agent(1, row, _console(), workspace=True)

    assert approvals == [True]


def test_poll_honors_persisted_deny_without_prompt(monkeypatch, tmp_path: Path):
    from aidir import agent

    monkeypatch.setenv(approval_policy.ENV_PATH, str(tmp_path / "approval-policy.json"))
    approval_policy.set_decision(
        "write_file", workspace=True, decision="deny", args={"path": "app.py"})
    row = {
        "id": 1, "status": "await_approval",
        "steps": [{"step": 1, "action": "write_file", "action_input": {"path": "app.py"}, "status": "await_approval"}],
    }
    approvals = []
    monkeypatch.setattr(agent, "_ask_approval", lambda *_args: pytest.fail("prompted despite deny policy"))
    monkeypatch.setattr(agent.backend, "approve_agent", lambda _sid, approved: approvals.append(approved))
    monkeypatch.setattr(agent.backend, "get_agent", lambda _sid: {
        "id": 1, "status": "done", "answer": "ok", "steps": row["steps"],
    })
    monkeypatch.setattr(agent.session_index, "update_status", lambda _sid, _status: None)

    agent._poll_agent(1, row, _console(), workspace=True)

    assert approvals == [False]


# --- repl completer (autocomplete menu) --------------------------------------

def test_completer_suggests_commands_with_meta():
    from prompt_toolkit.document import Document
    from aidir.repl import _Completer

    comps = list(_Completer([]).get_completions(Document("/he"), None))
    texts = [c.text for c in comps]
    assert "/help" in texts                                  # /he → /help
    help_c = next(c for c in comps if c.text == "/help")
    assert help_c.display_meta_text                          # description shown in the menu
    assert help_c.start_position == -3                       # replaces the typed "/he"


def test_completer_completes_model_after_slash_model():
    from prompt_toolkit.document import Document
    from aidir.repl import _Completer

    comps = list(_Completer(["ollama/qwen", "openai/gpt-4o"]).get_completions(
        Document("/model gpt"), None))
    assert any(c.text == "openai/gpt-4o" for c in comps)


# --- agent config commands ---------------------------------------------------

def test_mode_and_workspace_commands():
    s = commands.Session(model_id="m")
    commands.handle_command("/mode auto", s, _console())
    assert s.agent_mode == "auto"
    commands.handle_command("/mode bogus", s, _console())     # invalid → unchanged
    assert s.agent_mode == "auto"
    commands.handle_command("/workspace on", s, _console())
    assert s.workspace is True


def test_group_switches_pattern_when_members_set():
    s = commands.Session(model_id="m", members=["a", "b"])    # preset → no picker
    commands.handle_command("/group", s, _console())
    assert s.pattern == "group_chat"


# --- agent rendering helpers (pure) ------------------------------------------

def test_args_preview_for_common_tools():
    from aidir import agent
    assert "ls" in agent._args_preview("run_command", {"command": "ls -la"})
    prev = agent._args_preview("write_file", {"path": "a.py", "content": "x\ny\n"})
    assert "a.py" in prev and "2 lines" in prev


def test_obs_text_surfaces_error_and_stdout():
    from aidir import agent
    assert "error: boom" in agent._obs_text({"error": "boom"})
    assert "stdout: hi" in agent._obs_text({"stdout": "hi"})


def test_render_new_prints_each_step_once():
    from aidir import agent
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    shown: dict = {}
    steps = [{"step": 1, "action": "read_file", "action_input": {"path": "x"},
              "status": "done", "thought": "peek", "observation": {"content": "data"}}]
    agent._render_new(steps, shown, console)
    agent._render_new(steps, shown, console)                  # idempotent on re-poll
    out = console.file.getvalue()
    assert out.count("read_file") == 1


def test_approval_panel_renders_write_file_diff_preview():
    from aidir import agent
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    console.print(agent._approval_panel("write_file", {"path": "app.py", "content": "print('hi')\n"}))
    out = console.file.getvalue()
    assert "Diff preview" in out
    assert "--- /dev/null" in out
    assert "+++ app.py" in out
    assert "+print('hi')" in out


def test_approval_panel_uses_existing_diff_payload():
    from aidir import agent
    diff = "--- a.txt\n+++ a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    console.print(agent._approval_panel("mcp__fs__edit", {"diff": diff}))
    out = console.file.getvalue()
    assert "-old" in out and "+new" in out


def test_approval_panel_no_diff_fallback():
    from aidir import agent
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    console.print(agent._approval_panel("run_command", {"command": "pytest"}))
    out = console.file.getvalue()
    assert "pytest" in out
    assert "Diff preview" not in out


def test_diff_preview_truncates_huge_payload():
    from aidir import agent
    huge = "".join(f"line {i}\n" for i in range(1000))
    preview = agent._diff_preview("write_file", {"path": "big.txt", "content": huge})
    assert preview is not None
    text, truncated = preview
    assert truncated is True
    assert "[... diff preview truncated ...]" in text
    assert len(text.splitlines()) <= agent._DIFF_PREVIEW_MAX_LINES + 1
    assert len(text) <= agent._DIFF_PREVIEW_MAX_CHARS + 80


def test_diff_preview_ignores_malformed_or_non_text_payloads():
    from aidir import agent
    assert agent._diff_preview("mcp__fs__edit", {"diff": {"not": "text"}}) is None
    assert agent._diff_preview("mcp__fs__edit", {"diff": "not a unified diff"}) is None
    assert agent._diff_preview("write_file", {"path": "bin.dat", "content": "abc\x00def"}) is None


def test_ask_approval_keeps_questionary_choices(monkeypatch):
    from aidir import agent

    class FakeSelect:
        def __init__(self, choices):
            self.choices = choices

        def ask(self):
            assert self.choices == ["yes", "no", "always allow this tool", "always deny this tool"]
            return "always allow this tool"

    fake_questionary = types.SimpleNamespace(
        select=lambda _prompt, choices: FakeSelect(choices)
    )
    monkeypatch.setitem(sys.modules, "questionary", fake_questionary)
    assert agent._ask_approval("write_file", {"path": "x", "content": "y"}, _console()) == "always allow this tool"


def test_ask_approval_fallback_input_choices(monkeypatch):
    from aidir import agent
    monkeypatch.setitem(sys.modules, "questionary", None)
    monkeypatch.setattr("builtins.input", lambda _prompt: "a")
    assert agent._ask_approval("run_command", {"command": "echo ok"}, _console()) == "always allow this tool"


def test_ask_approval_fallback_input_deny(monkeypatch):
    from aidir import agent
    monkeypatch.setitem(sys.modules, "questionary", None)
    monkeypatch.setattr("builtins.input", lambda _prompt: "d")
    assert agent._ask_approval("run_command", {"command": "echo ok"}, _console()) == "always deny this tool"


# --- workflows CLI -------------------------------------------------------------

def test_workflows_list_command(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_workflows", lambda: [
        {"id": 1, "name": "Daily digest", "schedule": "0 8 * * *"},
        {"id": 2, "name": "Summarize URL", "schedule": None},
    ])
    monkeypatch.setattr(backend, "get_workflow", lambda wid: {
        "id": wid, "steps": [{"type": "ai"}] * (3 if wid == 1 else 2),
    })

    result = CliRunner().invoke(app, ["workflows", "list"])

    assert result.exit_code == 0
    assert "Daily digest" in result.output
    assert "0 8 * * *" in result.output
    assert "steps=3" in result.output
    assert "schedule=manual" in result.output
    assert "steps=2" in result.output


def test_workflows_run_polls_to_done(monkeypatch):
    from aidir import workflows
    from aidir.main import app

    seen = {}

    def fake_run_workflow(wid, allow_mutating_tools=False, allow_host_generated_code=False):
        seen["wid"] = wid
        seen["allow_mutating_tools"] = allow_mutating_tools
        return {"id": 9, "status": "running", "log": [
            {"label": "fetch", "type": "web", "status": "running", "input": None},
        ]}

    polls = iter([
        {"id": 9, "status": "running", "log": [
            {"label": "fetch", "type": "web", "status": "done", "output": "page text"},
            {"label": "summarize", "type": "ai", "status": "running", "input": "page text"},
        ]},
        {"id": 9, "status": "ok", "log": [
            {"label": "fetch", "type": "web", "status": "done", "output": "page text"},
            {"label": "summarize", "type": "ai", "status": "done", "output": "summary"},
        ]},
    ])

    monkeypatch.setattr(backend, "run_workflow", fake_run_workflow)
    monkeypatch.setattr(backend, "get_run", lambda _rid: next(polls))
    monkeypatch.setattr(workflows.time, "sleep", lambda _s: None)

    result = CliRunner().invoke(app, ["workflows", "run", "3", "--allow-mutating-tools"])

    assert result.exit_code == 0
    assert seen == {"wid": 3, "allow_mutating_tools": True}
    assert "run #9" in result.output
    assert result.output.count("fetch") == 1                  # append-only rendering
    assert result.output.count("summarize") == 1
    assert "output: summary" in result.output
    assert "done" in result.output


def test_workflows_run_error_exits_nonzero(monkeypatch):
    from aidir import workflows
    from aidir.main import app

    monkeypatch.setattr(backend, "run_workflow", lambda *_a, **_k: {
        "id": 4, "status": "error", "error": "step blew up",
        "log": [{"label": "fetch", "type": "web", "status": "error", "error": "step blew up"}],
    })
    monkeypatch.setattr(workflows.time, "sleep", lambda _s: None)

    result = CliRunner().invoke(app, ["workflows", "run", "1"])

    assert result.exit_code == 1
    assert "step blew up" in result.output


def test_workflows_watch_existing_run(monkeypatch):
    from aidir import workflows
    from aidir.main import app

    monkeypatch.setattr(backend, "get_run", lambda rid: {
        "id": rid, "status": "ok",
        "log": [{"label": "summarize", "type": "ai", "status": "done", "output": "summary"}],
    })
    monkeypatch.setattr(workflows.time, "sleep", lambda _s: None)

    result = CliRunner().invoke(app, ["workflows", "watch", "9"])

    assert result.exit_code == 0
    assert "watching run #9" in result.output
    assert "summarize" in result.output


def test_workflows_run_ctrl_c_cancels(monkeypatch):
    from aidir import workflows

    cancels = []
    polls = iter([
        KeyboardInterrupt(),
        {"id": 5, "status": "cancelled", "log": [], "error": "cancelled by user"},
    ])

    def fake_get_run(_rid):
        item = next(polls)
        if isinstance(item, KeyboardInterrupt):
            raise item
        return item

    monkeypatch.setattr(workflows.backend, "get_run", fake_get_run)
    monkeypatch.setattr(workflows.backend, "cancel_run", lambda rid: cancels.append(rid))
    monkeypatch.setattr(workflows.time, "sleep", lambda _s: None)
    console = _console()

    row = workflows._poll_run(5, {"id": 5, "status": "running", "log": []}, console)

    assert cancels == [5]
    assert row["status"] == "cancelled"
    assert "canceled" in console.file.getvalue()


def test_backend_run_workflow_posts_flags(monkeypatch):
    seen = {}

    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"id": 1, "status": "running", "log": []}

    def fake_post(url, json=None, timeout=None):
        seen.update({"url": url, "json": json})
        return FakeResponse()

    monkeypatch.setattr(backend.httpx, "post", fake_post)

    backend.run_workflow(7, allow_mutating_tools=True)

    assert seen["url"].endswith("/api/workflows/7/run")
    assert seen["json"] == {"allow_mutating_tools": True, "allow_host_generated_code": False}


# --- Knowledge/RAG CLI ----------------------------------------------------------

def test_rag_list_command_shows_tags_and_stale_count(monkeypatch):
    from aidir.main import app

    monkeypatch.setattr(backend, "list_rag_documents", lambda: {
        "documents": [
            {"id": 2, "title": "Release notes", "chunks": 5, "tags": ["release", "docs"]},
            {"id": 1, "title": "Old spec", "chunks": 3, "tags": []},
        ],
        "stale_documents": 1,
    })

    result = CliRunner().invoke(app, ["rag", "list"])

    assert result.exit_code == 0
    assert "Release notes" in result.output
    assert "release, docs" in result.output
    assert "chunks=5" in result.output
    assert "1 document(s) on a stale embedding scheme" in result.output


def test_rag_ingest_text_command(monkeypatch):
    from aidir.main import app

    seen = {}

    def fake_ingest(text, title=None, tags=None):
        seen.update({"text": text, "title": title, "tags": tags})
        return {"id": 11, "title": title or "Note", "chunks": 2, "dims": 768}

    monkeypatch.setattr(backend, "rag_ingest_text", fake_ingest)

    result = CliRunner().invoke(app, [
        "rag", "ingest", "--text", "hello corpus",
        "--title", "Note", "--tags", "a, b",
    ])

    assert result.exit_code == 0
    assert seen == {"text": "hello corpus", "title": "Note", "tags": ["a", "b"]}
    assert "ingested" in result.output
    assert "chunks=2" in result.output


def test_rag_ingest_file_command(monkeypatch, tmp_path: Path):
    from aidir.main import app

    doc = tmp_path / "spec.txt"
    doc.write_text("file body")
    seen = {}

    def fake_ingest_file(path, title=None, tags=None):
        seen.update({"path": path, "title": title, "tags": tags})
        return {"id": 12, "title": "spec", "chunks": 1, "dims": 768}

    monkeypatch.setattr(backend, "rag_ingest_file", fake_ingest_file)

    result = CliRunner().invoke(app, ["rag", "ingest", "--file", str(doc), "--tags", "specs"])

    assert result.exit_code == 0
    assert seen == {"path": str(doc), "title": None, "tags": ["specs"]}
    assert "ingested" in result.output


def test_rag_ingest_requires_exactly_one_source():
    from aidir.main import app

    none = CliRunner().invoke(app, ["rag", "ingest"])
    both = CliRunner().invoke(app, ["rag", "ingest", "--text", "x", "--url", "http://e.com"])

    assert none.exit_code == 1
    assert both.exit_code == 1
    assert "exactly one of" in none.output
    assert "exactly one of" in both.output


def test_rag_search_command(monkeypatch):
    from aidir.main import app

    seen = {}

    def fake_search(query, k=None, tags=None):
        seen.update({"query": query, "k": k, "tags": tags})
        return [
            {"citation": "spec.txt chunk 2", "score": 0.91, "text": "the ZX-991 needle"},
            {"citation": "notes chunk 1", "score": 0.42, "text": "background info"},
        ]

    monkeypatch.setattr(backend, "rag_search", fake_search)

    result = CliRunner().invoke(app, [
        "rag", "search", "needle", "--k", "5", "--tags", "specs",
    ])

    assert result.exit_code == 0
    assert seen == {"query": "needle", "k": 5, "tags": ["specs"]}
    assert "spec.txt chunk 2" in result.output
    assert "score=0.91" in result.output
    assert "the ZX-991 needle" in result.output


def test_backend_rag_ingest_file_sends_multipart(monkeypatch, tmp_path: Path):
    doc = tmp_path / "spec.txt"
    doc.write_text("file body")
    seen = {}

    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"id": 1, "title": "spec", "chunks": 1}

    def fake_post(url, data=None, files=None, timeout=None):
        seen.update({"url": url, "data": data, "files": files})
        return FakeResponse()

    monkeypatch.setattr(backend.httpx, "post", fake_post)

    backend.rag_ingest_file(str(doc), title="Spec", tags=["a", "b"])

    assert seen["url"].endswith("/api/rag/files")
    assert seen["data"] == {"title": "Spec", "tags": "a,b"}
    assert seen["files"]["file"][0] == "spec.txt"


# --- backend-down error handling ------------------------------------------------

def test_rag_list_backend_down_exits_with_friendly_error(monkeypatch):
    from aidir.main import app

    def fake_list():
        raise backend.BackendError("cannot reach backend at http://localhost:8000 (connect timeout)")

    monkeypatch.setattr(backend, "list_rag_documents", fake_list)

    result = CliRunner().invoke(app, ["rag", "list"])

    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert "cannot reach backend" in flat
    assert "Is the app running?" in flat


def test_workflows_list_backend_down_exits_with_friendly_error(monkeypatch):
    from aidir.main import app

    def fake_list():
        raise backend.BackendError("cannot reach backend at http://localhost:8000 (connect timeout)")

    monkeypatch.setattr(backend, "list_workflows", fake_list)

    result = CliRunner().invoke(app, ["workflows", "list"])

    assert result.exit_code == 1
    flat = " ".join(result.output.split())
    assert "cannot reach backend" in flat
    assert "Is the app running?" in flat
