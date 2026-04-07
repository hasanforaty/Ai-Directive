"""Optional LLM observability — route every LiteLLM call to Langfuse.

Opt-in and non-fatal. When `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` resolve
(env var or OS keychain), we register Langfuse as a LiteLLM success/failure
callback. Normal local/cloud model calls route through LiteLLM via
`model_runtime.acompletion`, so one global callback traces them all (tokens,
latency, cost) with NO per-call-site changes. Remote AI Directive node calls use
the node SSE protocol instead and are not Langfuse-traced by this callback. When
the keys are unset this is a no-op, so the local-first default is unchanged.

Self-host Langfuse (default host http://localhost:3000) or point `LANGFUSE_HOST`
at Langfuse Cloud. See docs/backend/core.md.
"""

from __future__ import annotations

import logging
import os

from . import config

log = logging.getLogger("aidir.observability")

_initialized = False


def init_observability() -> bool:
    """Wire Langfuse into LiteLLM if configured. Idempotent; never raises.

    Returns True when tracing is active, False when disabled or on any error
    (telemetry must never break a chat).
    """
    global _initialized
    if _initialized:
        return True
    if not config.observability_enabled():
        log.info("observability: Langfuse not configured (set LANGFUSE_* to enable)")
        return False
    try:
        import litellm

        s = config.langfuse_settings()
        # LiteLLM's Langfuse logger reads credentials from the environment.
        os.environ["LANGFUSE_PUBLIC_KEY"] = s["LANGFUSE_PUBLIC_KEY"] or ""
        os.environ["LANGFUSE_SECRET_KEY"] = s["LANGFUSE_SECRET_KEY"] or ""
        os.environ["LANGFUSE_HOST"] = s["LANGFUSE_HOST"] or "http://localhost:3000"

        # Append "langfuse" without clobbering any callbacks already registered.
        for attr in ("success_callback", "failure_callback"):
            current = list(getattr(litellm, attr, []) or [])
            if "langfuse" not in current:
                current.append("langfuse")
                setattr(litellm, attr, current)

        _initialized = True
        log.info("observability: Langfuse enabled (host=%s)", os.environ["LANGFUSE_HOST"])
        return True
    except Exception as e:  # pragma: no cover - defensive; telemetry is best-effort
        log.warning("observability: failed to enable Langfuse: %s", e)
        return False
