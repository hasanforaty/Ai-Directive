"""Docker-backed sandbox — the isolation boundary for agent-run code.

Phase 4's build/run workspace lets an agent *write and execute* code. That code
is untrusted, so it must not run on the host. Every command goes through
`run_in_sandbox`, which executes it in a throwaway container with:

  * no network            (--network none)
  * a CPU / memory / pid ceiling
  * only the session's workspace mounted (read-write) at /work
  * a hard wall-clock timeout

The host filesystem, the network, and (crucially) the API keys in the backend
process are all out of reach. If Docker isn't available we refuse rather than
silently falling back to running on the host — `available()` lets callers check
first and choose a safe behaviour.
"""

import json
import asyncio
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import config

_available: bool | None = None
_default_image: str | None = None
DATA_IMAGE = "aidir-sandbox"  # built from sandbox/Dockerfile: pandas/numpy/matplotlib/scipy


def available() -> bool:
    """True if a Docker daemon is reachable. Cached after the first check."""
    global _available
    if _available is None:
        try:
            r = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"],
                               capture_output=True, text=True, timeout=8)
            _available = r.returncode == 0 and bool(r.stdout.strip())
        except Exception:
            _available = False
    return _available


def _image_exists(name: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", name],
                              capture_output=True, timeout=8).returncode == 0
    except Exception:
        return False


def default_image() -> str:
    """Which image to run when a caller doesn't specify one.

    An explicit AIDIR_SANDBOX_IMAGE always wins. Otherwise, if the data-capable
    `aidir-sandbox` image has been built (sandbox/build.sh) prefer it so data
    analysis works out of the box; else fall back to the slim default.
    """
    global _default_image
    if _default_image is None:
        if config.SANDBOX_IMAGE != "python:3.11-slim":
            _default_image = config.SANDBOX_IMAGE
        elif _image_exists(DATA_IMAGE):
            _default_image = DATA_IMAGE
        else:
            _default_image = config.SANDBOX_IMAGE
    return _default_image


def _docker_cmd(mount: Path, cmd: list[str], *, network: bool, image: str | None,
                name: str | None = None) -> list[str]:
    argv = [
        "docker", "run", "--rm", "--interactive",
        *(["--name", name] if name else []),
        "--network", "bridge" if network else "none",
        "--cpus", config.SANDBOX_CPUS,
        "--memory", config.SANDBOX_MEMORY,
        "--pids-limit", config.SANDBOX_PIDS,
        # Drop ALL Linux capabilities and block privilege escalation (setuid). Code
        # we run is just Python; it needs no caps. Defense-in-depth on top of the
        # network/fs/pid limits below.
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        # Lock the root fs; only the mounted /work and a tmpfs /tmp are writable.
        # /tmp is noexec+nosuid (can't drop & run a dropper) and size-capped (no
        # disk-fill DoS); ulimits bound fds/processes.
        "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
        "--ulimit", "nofile=1024:1024",
        "--ulimit", "nproc=512:512",
        "--volume", f"{mount.resolve()}:/work:rw",
        "--workdir", "/work",
    ]
    # Optional non-root user (e.g. "1000:1000"). Off by default: forcing a uid can
    # break writes to the bind-mounted /work on Linux when the host owner differs.
    if config.SANDBOX_USER:
        argv += ["--user", config.SANDBOX_USER]
    argv += [image or default_image(), *cmd]
    return argv


def _decode(data) -> str:
    return data.decode() if isinstance(data, bytes) else (data or "")


async def _kill_container(name: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        "docker", "kill", name,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.communicate()


def run_in_sandbox(mount: Path, cmd: list[str], *, stdin: str | None = None,
                   timeout: int | None = None, image: str | None = None,
                   network: bool = False) -> dict:
    """Run `cmd` in a container with `mount` bound at /work. Returns a result dict.

    {exit_code, stdout, stderr, duration, timed_out}. Raises RuntimeError only
    if Docker itself is unavailable — a non-zero exit from the command is data,
    not an exception (the agent needs to see compiler/test failures).
    """
    if not available():
        raise RuntimeError("Docker is not available; cannot run code safely in a sandbox")
    timeout = timeout or config.SANDBOX_TIMEOUT
    argv = _docker_cmd(Path(mount), cmd, network=network, image=image)
    started = time.time()
    try:
        proc = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
        timed_out = False
        exit_code, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = (exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")) \
            + f"\n(timed out after {timeout}s)"
    return {
        "exit_code": exit_code,
        "stdout": out,
        "stderr": err,
        "duration": round(time.time() - started, 2),
        "timed_out": timed_out,
    }


async def run_in_sandbox_async(mount: Path, cmd: list[str], *, stdin: str | None = None,
                               timeout: int | None = None, image: str | None = None,
                               network: bool = False) -> dict:
    """Async/cancellable sandbox command runner.

    It mirrors `run_in_sandbox`, but gives the caller's asyncio cancellation a
    real container to kill instead of waiting for a worker thread to finish.
    """
    if not available():
        raise RuntimeError("Docker is not available; cannot run code safely in a sandbox")
    timeout = timeout or config.SANDBOX_TIMEOUT
    name = f"aidir-sandbox-{uuid.uuid4().hex[:12]}"
    argv = _docker_cmd(Path(mount), cmd, network=network, image=image, name=name)
    started = time.time()
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    communicate_task = asyncio.create_task(proc.communicate(stdin.encode() if stdin is not None else None))
    timed_out = False
    try:
        out_b, err_b = await asyncio.wait_for(asyncio.shield(communicate_task), timeout)
    except asyncio.TimeoutError:
        timed_out = True
        await _kill_container(name)
        out_b, err_b = await communicate_task
    except asyncio.CancelledError:
        await _kill_container(name)
        if proc.returncode is None:
            proc.kill()
        try:
            await asyncio.wait_for(proc.wait(), 2)
        except asyncio.TimeoutError:
            pass
        communicate_task.cancel()
        raise
    exit_code = 124 if timed_out else proc.returncode
    err = _decode(err_b)
    if timed_out:
        err += f"\n(timed out after {timeout}s)"
    return {
        "exit_code": exit_code,
        "stdout": _decode(out_b),
        "stderr": err,
        "duration": round(time.time() - started, 2),
        "timed_out": timed_out,
    }


def run_python_step(source: str, data, *, timeout: int | None = None) -> dict:
    """Run a workflow `code` step (def run(data)) inside the sandbox.

    Mirrors the subprocess runner's contract: JSON in on stdin, the dict that
    `run()` returns printed as JSON on stdout. Used when Docker is available and
    the sandboxed code step is enabled.
    """
    wrapper = source + (
        "\n\nif __name__ == '__main__':\n"
        "    import sys, json\n"
        "    _in = json.load(sys.stdin)\n"
        "    print(json.dumps(run(_in)))\n"
    )
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "_step.py").write_text(wrapper)
        res = run_in_sandbox(Path(d), ["python", "/work/_step.py"],
                             stdin=json.dumps(data, default=str), timeout=timeout)
    if res["timed_out"]:
        raise RuntimeError(f"code step timed out after {timeout or config.SANDBOX_TIMEOUT}s")
    if res["exit_code"] != 0:
        raise RuntimeError(f"code step failed: {res['stderr'].strip()[-500:]}")
    try:
        return json.loads(res["stdout"].strip())
    except Exception as exc:
        raise RuntimeError(f"code step did not print valid JSON ({exc}): {res['stdout'].strip()[:300]}")


async def run_python_step_async(source: str, data, *, timeout: int | None = None) -> dict:
    """Cancellable async variant of `run_python_step`."""
    wrapper = source + (
        "\n\nif __name__ == '__main__':\n"
        "    import sys, json\n"
        "    _in = json.load(sys.stdin)\n"
        "    print(json.dumps(run(_in)))\n"
    )
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "_step.py").write_text(wrapper)
        res = await run_in_sandbox_async(Path(d), ["python", "/work/_step.py"],
                                         stdin=json.dumps(data, default=str), timeout=timeout)
    if res["timed_out"]:
        raise RuntimeError(f"code step timed out after {timeout or config.SANDBOX_TIMEOUT}s")
    if res["exit_code"] != 0:
        raise RuntimeError(f"code step failed: {res['stderr'].strip()[-500:]}")
    try:
        return json.loads(res["stdout"].strip())
    except Exception as exc:
        raise RuntimeError(f"code step did not print valid JSON ({exc}): {res['stdout'].strip()[:300]}")
