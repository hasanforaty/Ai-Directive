#!/usr/bin/env python3
"""Stop everything AI Directive started — the counterpart to launch.py.

Standard-library only, macOS/Linux/Windows. In order:
  1. Backend (uvicorn) and frontend (Vite) processes — matched by command line
     (this repo's paths), so foreign servers on the same ports are left alone.
  2. App Docker containers: bundled SearXNG and any running sandbox containers.
  3. Ollama: unloads loaded models (frees RAM/VRAM) but leaves the daemon
     running — it's a shared system service. `--with-ollama` also stops the
     daemon itself.

Safe to run when nothing is running; every step reports what it found.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = platform.system() == "Windows"

# Command-line fragments that identify OUR processes and nothing else.
APP_PATTERNS = [
    "uvicorn app.main:app",                 # backend (parent + reload worker)
    str(ROOT / "frontend"),                 # vite / node started from this repo
]


def log(message: str) -> None:
    print(f"→ {message}", flush=True)


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def our_pids() -> dict[int, str]:
    """pid -> command line for processes matching APP_PATTERNS (never ourselves)."""
    me = os.getpid()
    found: dict[int, str] = {}
    if WINDOWS:
        out = run(["powershell", "-NoProfile", "-Command",
                   "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"])
        try:
            rows = json.loads(out.stdout or "[]")
        except json.JSONDecodeError:
            rows = []
        if isinstance(rows, dict):
            rows = [rows]
        for row in rows:
            commandline = row.get("CommandLine") or ""
            pid = int(row.get("ProcessId") or 0)
            if pid and pid != me and any(p in commandline for p in APP_PATTERNS):
                found[pid] = commandline
    else:
        out = run(["ps", "-axo", "pid=,command="])
        for line in out.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            pid_text, _, commandline = line.partition(" ")
            try:
                pid = int(pid_text)
            except ValueError:
                continue
            if pid != me and "stop.py" not in commandline and any(p in commandline for p in APP_PATTERNS):
                found[pid] = commandline
    return found


def kill_pids(pids: dict[int, str]) -> None:
    if not pids:
        log("backend/frontend: nothing running")
        return
    for pid, commandline in pids.items():
        label = "backend" if "uvicorn" in commandline else "frontend"
        log(f"stopping {label} (pid {pid})")
        if WINDOWS:
            run(["taskkill", "/PID", str(pid), "/T", "/F"])
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    if not WINDOWS:
        # Grace period, then force anything that ignored SIGTERM.
        deadline = time.time() + 4
        while time.time() < deadline and any(_alive(pid) for pid in pids):
            time.sleep(0.2)
        for pid in pids:
            if _alive(pid):
                log(f"pid {pid} ignored SIGTERM — sending SIGKILL")
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def stop_docker_containers() -> None:
    if shutil.which("docker") is None:
        return
    stopped = 0
    for filt in ("name=searxng", "ancestor=aidir-sandbox"):
        out = run(["docker", "ps", "-q", "--filter", filt])
        ids = [c for c in out.stdout.split() if c]
        for cid in ids:
            run(["docker", "stop", cid])
            stopped += 1
    log(f"docker: stopped {stopped} app container(s)" if stopped else "docker: no app containers running")


def ollama_host() -> str:
    return os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


def unload_ollama_models() -> None:
    host = ollama_host()
    try:
        with urllib.request.urlopen(f"{host}/api/ps", timeout=3) as resp:
            models = json.load(resp).get("models") or []
    except Exception:
        log("ollama: not reachable (nothing to unload)")
        return
    if not models:
        log("ollama: no models loaded")
        return
    for m in models:
        name = m.get("name")
        if not name:
            continue
        body = json.dumps({"model": name, "keep_alive": 0}).encode()
        # keep_alive 0 unloads immediately; endpoint depends on model type.
        for endpoint in ("/api/generate", "/api/embed"):
            try:
                req = urllib.request.Request(f"{host}{endpoint}", data=body,
                                             headers={"content-type": "application/json"})
                urllib.request.urlopen(req, timeout=15)
                break
            except Exception:
                continue
        log(f"ollama: unloaded {name}")


def stop_ollama_daemon() -> None:
    if WINDOWS:
        for image in ("ollama app.exe", "ollama.exe"):
            run(["taskkill", "/IM", image, "/F"])
        log("ollama: daemon stopped")
        return
    if shutil.which("brew") and "started" in run(["brew", "services", "info", "ollama"]).stdout:
        run(["brew", "services", "stop", "ollama"])
        log("ollama: brew service stopped")
        return
    run(["pkill", "-f", "ollama serve"])
    log("ollama: daemon stopped (if it was running)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Stop all locally running AI Directive services.")
    parser.add_argument("--with-ollama", action="store_true",
                        help="also stop the Ollama daemon itself (default: just unload its models)")
    args = parser.parse_args()

    kill_pids(our_pids())
    stop_docker_containers()
    if args.with_ollama:
        stop_ollama_daemon()
    else:
        unload_ollama_models()
    log("done")


if __name__ == "__main__":
    main()
