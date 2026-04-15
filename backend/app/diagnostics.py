"""First-run diagnostics — answer "why can't I chat yet?" with a fix.

The #1 first-run support topic across local-AI tools is the **blank model list**:
the user opens the app, sees no models, and doesn't know whether Ollama is down,
empty, or (in Docker) being looked for in the wrong place. `collect()` turns the
raw health signals into an ordered list of human-facing checks, each with a plain
fix — and, where we can, a machine-actionable `fix_action` the UI can apply in
one click (e.g. repoint a Dockerised app at `host.docker.internal`).
"""

import os
from pathlib import Path

from . import config, registry
from .providers import agentrouter, ollama


def running_in_docker() -> bool:
    """Best-effort: are we running inside a container? Drives the localhost fix."""
    if os.getenv("AIDIR_IN_DOCKER"):
        return True
    return Path("/.dockerenv").exists()


def _check(level: str, id: str, title: str, detail: str,
           fix: str | None = None, fix_action: dict | None = None) -> dict:
    return {"id": id, "level": level, "title": title, "detail": detail,
            "fix": fix, "fix_action": fix_action}


def _targets_localhost(host: str) -> bool:
    return "localhost" in host or "127.0.0.1" in host or "://[::1]" in host


async def collect() -> dict:
    """Gather first-run diagnostics. `ok` is True iff the user can actually chat."""
    host = ollama.ollama_host()
    reachable = await ollama.is_reachable()
    local = await ollama.list_local_models() if reachable else []
    in_docker = running_in_docker()

    all_models = await registry.list_models()
    cloud_ok = [m for m in all_models if m["type"] == "cloud" and m["available"]]
    usable = bool(local) or bool(cloud_ok)

    checks: list[dict] = []

    # --- Ollama (local models) ---
    if not reachable:
        if in_docker and _targets_localhost(host):
            checks.append(_check(
                "error", "ollama_unreachable_docker", "Ollama isn't reachable",
                f"The app runs in Docker and is looking for Ollama at {host} — that "
                "is the container itself, not your machine.",
                "Point the app at the host running Ollama.",
                {"kind": "set_ollama_host", "host": "http://host.docker.internal:11434",
                 "label": "Use host.docker.internal"},
            ))
        else:
            checks.append(_check(
                "error", "ollama_unreachable", "Ollama isn't reachable",
                f"No response from {host}.",
                "Start the Ollama daemon (`ollama serve`), or set the correct host "
                "in Settings if it runs elsewhere.",
            ))
    elif not local:
        checks.append(_check(
            "warn", "ollama_no_models", "Ollama is running but has no models",
            f"Connected to {host}, but no models are installed.",
            "Install one from the Models page, e.g. `ollama pull llama3.2:3b`.",
        ))
    else:
        checks.append(_check(
            "ok", "ollama_ready", "Ollama is ready",
            f"{len(local)} local model(s) available at {host}.",
        ))

    # --- Cloud models ---
    if cloud_ok:
        checks.append(_check(
            "ok", "cloud_ready", "Cloud models available",
            f"{len(cloud_ok)} cloud model(s) ready to use.",
        ))
    elif not local:
        # Only worth flagging when there is no local fallback either.
        checks.append(_check(
            "warn", "no_cloud_keys", "No cloud API keys set",
            "No cloud provider keys are configured.",
            "Add a key in Settings to chat with cloud models (e.g. Anthropic, OpenAI).",
        ))

    # --- Provider auth preflights for known client-gated gateways ---
    keys = config.cloud_api_keys()
    agentrouter_key = keys.get("agentrouter")
    if agentrouter_key:
        auth = await agentrouter.check_auth(agentrouter_key)
        if auth.ok:
            checks.append(_check(
                "ok", "agentrouter_auth_ready", "AgentRouter token accepted",
                "AgentRouter accepted the saved token during a no-cost /models preflight.",
            ))
        else:
            if auth.error_type == "unauthorized_client_error":
                detail = "AgentRouter returned 401 unauthorized_client_error during the /models preflight."
                fix = (
                    "This means the token is saved, but AgentRouter rejected this app/client before any model call. "
                    "Use OpenRouter or a direct provider route for now, or contact AgentRouter support to allow this client."
                )
            else:
                suffix = f" ({auth.error_type})" if auth.error_type else ""
                status = f"HTTP {auth.status_code}" if auth.status_code else "network error"
                detail = f"AgentRouter token preflight failed: {status}{suffix}."
                fix = "Check the token in Settings, retry later, or use another provider route."
            checks.append(_check(
                "warn", "agentrouter_auth_rejected", "AgentRouter is not usable",
                detail,
                fix,
            ))

    return {
        "ok": usable,
        "running_in_docker": in_docker,
        "ollama": {"host": host, "reachable": reachable, "model_count": len(local)},
        "cloud": {"available_model_count": len(cloud_ok)},
        "checks": checks,
    }
