"""Starter test suite — the load-bearing, non-flaky bits.

Pure logic + mocked-model control flow (no real model calls). The one Docker
test is skipped when no daemon is present, so the suite runs anywhere.
Run: cd backend && uv run pytest
"""

import tempfile
from pathlib import Path

import pytest

from app import catalog, structured, tools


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


def test_resolve_in_no_workspace_is_unconfined():
    # Classic workflow tools (no workspace) may use any path.
    assert tools._resolve_in(None, "/tmp/whatever").name == "whatever"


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


# --- catalog.fit: the "fits your machine" verdict ----------------------------

@pytest.mark.parametrize("need,host,expected", [
    (8, 16, "ok"), (16, 16, "tight"), (32, 16, "over"), (None, 16, "unknown"),
])
def test_catalog_fit(need, host, expected):
    assert catalog.fit(need, host) == expected


# --- the tool registry is wired ---------------------------------------------

def test_core_tools_registered():
    for name in ("read_file", "list_dir", "write_file", "run_command", "delegate"):
        assert tools.get(name) is not None
    assert tools.get("write_file").mutates is True
    assert tools.get("read_file").mutates is False
