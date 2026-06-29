#!/usr/bin/env python3
"""Desktop-style launcher for local, no-Docker-first app startup.

This is intentionally standard-library only: it should work before the backend
virtualenv exists. It installs missing app dependencies, starts native Ollama
when available, then runs FastAPI + Vite and opens the browser.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"


def log(message: str) -> None:
    print(f"→ {message}", flush=True)


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def require(command: str, install_hint: str) -> None:
    if shutil.which(command) is None:
        fail(f"`{command}` was not found. {install_hint}")


def run_step(label: str, command: list[str], cwd: Path) -> None:
    log(label)
    subprocess.run(command, cwd=cwd, check=True)


def http_ok(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 500
    except Exception:
        return False


def port_busy(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def wait_for(url: str, label: str, timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if http_ok(url):
            log(f"{label} ready")
            return True
        time.sleep(0.5)
    return False


def ensure_dependencies(skip_install: bool) -> None:
    require("uv", "Install uv from https://docs.astral.sh/uv/getting-started/installation/")
    require("npm", "Install Node 20+ from https://nodejs.org/")
    if skip_install:
        return

    if not (BACKEND / ".venv").exists():
        run_step("install backend dependencies", ["uv", "sync"], BACKEND)

    vite_bin = FRONTEND / "node_modules" / ".bin" / "vite"
    if not vite_bin.exists():
        run_step("install frontend dependencies", ["npm", "install", "--cache", ".npm-cache"], FRONTEND)


def start_ollama(processes: list[subprocess.Popen]) -> None:
    if http_ok("http://127.0.0.1:11434/api/tags"):
        log("ollama already reachable at http://localhost:11434")
        return
    if shutil.which("ollama") is None:
        log("ollama not found; local models will be unavailable until Ollama is installed or cloud keys are added")
        return

    env = os.environ.copy()
    env.setdefault("OLLAMA_FLASH_ATTENTION", "1")
    env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")
    log("start ollama serve")
    processes.append(subprocess.Popen(["ollama", "serve"], cwd=str(ROOT), env=env))
    wait_for("http://127.0.0.1:11434/api/tags", "ollama", timeout=20)


def maybe_start_search(with_search: bool, env: dict[str, str], search_url: str | None = None) -> None:
    if search_url:
        env["AIDIR_SEARXNG_URL"] = search_url.rstrip("/")
        log(f"web search uses {env['AIDIR_SEARXNG_URL']}")
        return
    if env.get("AIDIR_SEARXNG_URL"):
        log(f"web search uses {env['AIDIR_SEARXNG_URL']}")
        return
    if not with_search:
        env.setdefault("AIDIR_WEB_ENABLED", "0")
        log("web search disabled for no-Docker launch; pass --with-search to start bundled SearXNG")
        return
    if shutil.which("docker") is None:
        env.setdefault("AIDIR_WEB_ENABLED", "0")
        log("docker not found; web search disabled")
        return
    try:
        subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        run_step("start bundled SearXNG", ["docker", "compose", "up", "-d", "searxng"], ROOT)
        env["AIDIR_SEARXNG_URL"] = "http://localhost:8888"
        wait_for("http://127.0.0.1:8888/", "searxng", timeout=20)
    except subprocess.CalledProcessError:
        env.setdefault("AIDIR_WEB_ENABLED", "0")
        log("docker is not running; web search disabled")


def start_server(
    *,
    label: str,
    ready_url: str,
    port: int,
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    processes: list[subprocess.Popen],
) -> None:
    if http_ok(ready_url):
        log(f"{label} already running at {ready_url}")
        return
    if port_busy("127.0.0.1", port):
        fail(f"port {port} is already in use but {ready_url} is not responding")
    log(f"start {label} on :{port}")
    processes.append(subprocess.Popen(command, cwd=str(cwd), env=env))


def stop_processes(processes: list[subprocess.Popen]) -> None:
    for proc in reversed(processes):
        if proc.poll() is None:
            proc.terminate()
    deadline = time.time() + 5
    for proc in reversed(processes):
        if proc.poll() is not None:
            continue
        remaining = max(0.1, deadline - time.time())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            proc.kill()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Launch AI Directive locally without requiring Docker.")
    parser.add_argument("--backend-port", type=int, default=8000)
    parser.add_argument("--frontend-port", type=int, default=5173)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--skip-install", action="store_true", help="do not run uv/npm dependency install")
    parser.add_argument("--with-search", action="store_true", help="start bundled SearXNG via Docker Compose")
    parser.add_argument("--search-url", help="use an existing SearXNG base URL, e.g. http://localhost:8888")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    processes: list[subprocess.Popen] = []
    env = os.environ.copy()

    def shutdown(_signum=None, _frame=None):
        stop_processes(processes)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    ensure_dependencies(args.skip_install)
    start_ollama(processes)
    maybe_start_search(args.with_search, env, args.search_url)

    backend_ready = f"http://127.0.0.1:{args.backend_port}/api/health"
    frontend_url = f"http://127.0.0.1:{args.frontend_port}/"
    env.setdefault("AIDIR_BACKEND_PROXY", f"http://127.0.0.1:{args.backend_port}")

    start_server(
        label="backend",
        ready_url=backend_ready,
        port=args.backend_port,
        command=["uv", "run", "uvicorn", "app.main:app", "--port", str(args.backend_port), "--reload"],
        cwd=BACKEND,
        env=env,
        processes=processes,
    )
    start_server(
        label="frontend",
        ready_url=frontend_url,
        port=args.frontend_port,
        command=["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", str(args.frontend_port)],
        cwd=FRONTEND,
        env=env,
        processes=processes,
    )

    wait_for(backend_ready, "backend")
    if wait_for(frontend_url, "frontend") and not args.no_open:
        webbrowser.open(frontend_url)

    log(f"app ready at {frontend_url}")
    log("press Ctrl-C to stop processes started by this launcher")
    try:
        while any(proc.poll() is None for proc in processes):
            time.sleep(0.5)
    finally:
        stop_processes(processes)


if __name__ == "__main__":
    main()
