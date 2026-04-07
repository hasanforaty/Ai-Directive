"""Pure-logic tests for the aidir CLI (no backend, no prompt-toolkit, no TTY)."""

import io
from pathlib import Path

import pytest
from rich.console import Console

from aidir import backend, commands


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


def test_group_and_team_are_phase2_and_dont_switch():
    s = commands.Session(model_id="m")
    commands.handle_command("/team", s, _console())
    assert s.pattern == "single_chat"          # not switched — Phase 2


def test_unknown_command_continues():
    s = commands.Session(model_id="m")
    assert commands.handle_command("/bogus", s, _console()) is True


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
