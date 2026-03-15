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
]


def test_resolve_model_defaults_to_first_local():
    assert backend.resolve_model(None, MODELS) == "ollama/qwen2.5-coder:7b"


def test_resolve_model_matches_suffix_and_label():
    assert backend.resolve_model("gpt-4o", MODELS) == "openai/gpt-4o"
    assert backend.resolve_model("7b", MODELS) == "ollama/qwen2.5-coder:7b"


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
