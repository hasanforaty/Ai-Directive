"""Sandbox smoke test — skipped when Docker isn't available, so the suite is portable."""

import tempfile
from pathlib import Path

import pytest

from app import sandbox

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="Docker not available")


def test_sandbox_runs_and_sees_only_workspace():
    ws = Path(tempfile.mkdtemp())
    (ws / "note.txt").write_text("hi")
    res = sandbox.run_in_sandbox(ws, ["sh", "-c", "ls /work"])
    assert res["exit_code"] == 0
    assert "note.txt" in res["stdout"]


def test_sandbox_has_no_network():
    ws = Path(tempfile.mkdtemp())
    res = sandbox.run_in_sandbox(
        ws, ["python", "-c", "import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)"])
    assert res["exit_code"] != 0  # network is blocked


def test_sandbox_root_is_read_only():
    ws = Path(tempfile.mkdtemp())
    res = sandbox.run_in_sandbox(
        ws, ["sh", "-c", "echo x > /rootfile 2>/dev/null && echo WRITABLE || echo readonly"])
    assert "readonly" in res["stdout"]
