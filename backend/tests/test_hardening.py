"""Step 3 hardening — concurrency PRAGMAs and sandbox isolation flags.

Pure/fast checks: a real SQLite connection's PRAGMAs and the docker argv the
sandbox builds. No Docker daemon or model calls needed.
"""

import tempfile
from pathlib import Path

import pytest

from app import db, sandbox


# --- db._connect: WAL + busy_timeout + synchronous ---------------------------

def test_connect_sets_concurrency_pragmas(monkeypatch):
    tmp = Path(tempfile.mkdtemp()) / "t.db"
    monkeypatch.setattr(db, "DB_PATH", tmp)
    conn = db._connect()
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        # NORMAL == 1
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
    finally:
        conn.close()


# --- sandbox._docker_cmd: isolation flags ------------------------------------

def _argv(monkeypatch, user=""):
    monkeypatch.setattr(sandbox.config, "SANDBOX_USER", user)
    return sandbox._docker_cmd(Path("/tmp/ws"), ["python", "x.py"],
                               network=False, image="python:3.11-slim")


def test_docker_cmd_drops_caps_and_privileges(monkeypatch):
    argv = _argv(monkeypatch)
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    assert argv[argv.index("--security-opt") + 1] == "no-new-privileges"
    assert argv[argv.index("--network") + 1] == "none"
    assert "--read-only" in argv


def test_docker_cmd_no_user_by_default(monkeypatch):
    assert "--user" not in _argv(monkeypatch, user="")


def test_docker_cmd_user_when_configured(monkeypatch):
    argv = _argv(monkeypatch, user="1000:1000")
    assert argv[argv.index("--user") + 1] == "1000:1000"


def test_docker_cmd_network_bridge_when_enabled(monkeypatch):
    monkeypatch.setattr(sandbox.config, "SANDBOX_USER", "")
    argv = sandbox._docker_cmd(Path("/tmp/ws"), ["echo", "hi"], network=True, image="x")
    assert argv[argv.index("--network") + 1] == "bridge"


def test_docker_cmd_tmpfs_noexec_and_ulimits(monkeypatch):
    argv = _argv(monkeypatch)
    tmpfs = argv[argv.index("--tmpfs") + 1]
    assert "noexec" in tmpfs and "nosuid" in tmpfs and "size=" in tmpfs
    assert "--ulimit" in argv


# --- main.py validators: SSRF host + model-pull name -------------------------

def test_validate_ollama_host_allows_local_and_lan():
    from app import main
    assert main._validate_ollama_host("http://localhost:11434/") == "http://localhost:11434"
    assert main._validate_ollama_host("http://192.168.1.50:11434") == "http://192.168.1.50:11434"


def test_validate_ollama_host_blocks_metadata_and_bad_scheme():
    from fastapi import HTTPException

    from app import main
    for bad in ("http://169.254.169.254/latest/meta-data",  # cloud metadata (link-local)
                "file:///etc/passwd",
                "gopher://x",
                "not-a-url"):
        with pytest.raises(HTTPException):
            main._validate_ollama_host(bad)


def test_valid_model_name():
    from app import main
    for ok in ("llama3.1:8b", "library/qwen2.5-coder:7b", "hf.co/user/repo:Q4_K_M"):
        assert main._valid_model_name(ok)
    for bad in ("", "a b", "../etc/passwd", "http://evil/x", "a\nb"):
        assert not main._valid_model_name(bad)
