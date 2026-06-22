"""Workflow engine — runs a chain of typed steps, piping JSON A -> B -> C.

Step types:
  ai    — a model call constrained to the step's output JSON schema (structured.py)
  code  — the user's Python (def run(data): -> dict) in an isolated subprocess
  tool  — built-in side-effects: read_file / write_file (typed)

Every step's output is validated against its output_schema, so the next step
always receives well-formed data. Each step is stateless: input -> output, no
conversation context needed.
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import signal
from pathlib import Path

from jsonschema import validate

from . import config, model_runtime, sandbox, structured, tools, usage

CODE_TIMEOUT = 30  # seconds a code step may run


# --- code steps -------------------------------------------------------------

def code_safety_status() -> dict:
    """Current workflow-code execution posture for API/UI diagnostics."""
    sandbox_available = sandbox.available()
    return {
        "sandbox_code_step_enabled": config.SANDBOX_CODE_STEP,
        "sandbox_available": sandbox_available,
        "code_steps_sandboxed": config.SANDBOX_CODE_STEP and sandbox_available,
        "generated_code_requires_approval": True,
    }


async def _run_code(source: str, data, *, generated: bool = False, allow_host_generated_code: bool = False) -> dict:
    """Run user Python with `def run(data)`: JSON in, JSON out.

    Prefer the Docker sandbox when it's enabled and available (AIDIR_SANDBOX_
    CODE_STEP=1); otherwise fall back to a local subprocess. The fallback runs
    user-authored code on the host. AI-planned code steps fail closed unless the
    sandbox is active or the caller explicitly allows generated code on the host
    for this run.
    """
    if config.SANDBOX_CODE_STEP and sandbox.available():
        return await sandbox.run_python_step_async(source, data, timeout=CODE_TIMEOUT)
    if generated and not allow_host_generated_code:
        raise RuntimeError(
            "AI-generated workflow code is blocked because the workflow code sandbox is not active. "
            "Enable AIDIR_SANDBOX_CODE_STEP=1 with Docker available, or explicitly allow this run to execute generated code on the host."
        )
    return await _run_code_subprocess(source, data)


async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except Exception:
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), 2)
    except asyncio.TimeoutError:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            proc.kill()
        await proc.wait()


async def _run_code_subprocess(source: str, data) -> dict:
    """Run user Python with `def run(data)` in a subprocess: JSON in, JSON out."""
    wrapper = source + (
        "\n\nif __name__ == '__main__':\n"
        "    import sys, json\n"
        "    _in = json.load(sys.stdin)\n"
        "    print(json.dumps(run(_in)))\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(wrapper)
        path = f.name
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        payload = json.dumps(data, default=str).encode()
        communicate_task = asyncio.create_task(proc.communicate(payload))
        try:
            stdout_b, stderr_b = await asyncio.wait_for(asyncio.shield(communicate_task), CODE_TIMEOUT)
        except asyncio.TimeoutError as exc:
            await _terminate_process(proc)
            stdout_b, stderr_b = await communicate_task
            raise RuntimeError(f"code step timed out after {CODE_TIMEOUT}s") from exc
        except asyncio.CancelledError:
            await _terminate_process(proc)
            communicate_task.cancel()
            raise
    finally:
        Path(path).unlink(missing_ok=True)
    stdout = stdout_b.decode()
    stderr = stderr_b.decode()
    if proc.returncode != 0:
        raise RuntimeError(f"code step failed: {stderr.strip()[-500:]}")
    try:
        return json.loads(stdout.strip())
    except Exception as exc:
        raise RuntimeError(f"code step did not print valid JSON ({exc}): {stdout.strip()[:300]}")


# --- council step (a panel of models + a judge, as one step) ----------------

def _short(model_id: str) -> str:
    return model_id.split("/")[-1].split(":")[0]


def _collect_images(cfg: dict, data) -> list[str] | None:
    """Resolve a step's `images_from` field path against its input data.

    The value may be a single image path/URL or a list of them; returns a flat
    list of strings (or None when there's nothing to attach).
    """
    field = cfg.get("images_from")
    if not field:
        return None
    val = data
    for part in str(field).split("."):
        val = val.get(part) if isinstance(val, dict) else None
        if val is None:
            return None
    if isinstance(val, str):
        return [val]
    if isinstance(val, list):
        return [v for v in val if isinstance(v, str)]
    return None


async def _run_council(cfg: dict, data, schema: dict | None) -> dict:
    """Run a panel of models, then have the judge synthesize a typed result."""
    members = cfg.get("members") or []
    judge = cfg.get("judge") or (members[0] if members else None)
    instruction = cfg.get("instruction", "")
    if not judge:
        raise ValueError("council step needs at least one member / a judge")

    images = _collect_images(cfg, data)
    suffix = f"\n\nInput:\n{json.dumps(data, default=str)}" if data is not None else ""

    async def ask(m: str) -> tuple[str, str]:
        try:
            resp = await model_runtime.acompletion(
                m,
                messages=[{"role": "user", "content": structured.user_content(instruction + suffix, images)}],
                stream=False, timeout=180,
            )
            return _short(m), (resp.choices[0].message.content or "").strip()
        except Exception as exc:
            return _short(m), f"(error: {exc})"

    answers = await asyncio.gather(*[ask(m) for m in members]) if members else []
    panel = "\n\n".join(f"### {name}\n{txt}" for name, txt in answers)
    judge_instruction = (
        f"{instruction}\n\nSeveral models answered this. Synthesize the single best "
        f"answer, keeping what they agree on and discarding anything unsupported.\n\n"
        f"Panel answers:\n{panel}"
    )
    return await structured.complete_json(judge, judge_instruction, data, schema, images=images)


async def _run_ai_text(cfg: dict, data, images) -> dict:
    """A model call that returns plain text as {"text": ...} (no JSON constraint)."""
    resp = await model_runtime.acompletion(
        cfg["model_id"],
        messages=[{"role": "user", "content": structured.user_content(cfg.get("instruction", ""), images)}],
        stream=False, timeout=180,
    )
    return {"text": (resp.choices[0].message.content or "").strip()}


_VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean", "description": "true if the draft meets the criteria"},
        "score": {"type": "number", "description": "quality 0-10"},
        "feedback": {"type": "string", "description": "what to improve (empty if approved)"},
    },
    "required": ["approved", "feedback"],
}


async def _run_loop(cfg: dict, data, schema: dict | None) -> dict:
    """Evaluator-optimizer: generate -> judge -> revise until good or max rounds.

    config: {instruction, model_id, judge?, criteria, max_rounds?, content_schema?}.
    The draft is structured (content_schema) or plain text; a judge model scores
    it against `criteria` and either approves or feeds back improvements. Returns
    {result, approved, rounds, feedback} — `result` pipes onward like any step.
    """
    model = cfg["model_id"]
    judge = cfg.get("judge") or model
    instruction = cfg.get("instruction", "")
    criteria = cfg.get("criteria", "the task is fully and correctly addressed")
    max_rounds = max(1, int(cfg.get("max_rounds", 3)))
    content_schema = cfg.get("content_schema")

    async def generate(feedback: str | None):
        instr = instruction
        if feedback:
            instr += f"\n\nA reviewer asked you to improve your previous answer:\n{feedback}\n\nProduce a better answer."
        if content_schema:
            return await structured.complete_json(model, instr, data, content_schema)
        resp = await model_runtime.acompletion(
            model,
            messages=[{"role": "user", "content": instr + (f"\n\nInput:\n{json.dumps(data, default=str)}" if data is not None else "")}],
            stream=False, timeout=180,
        )
        return {"text": (resp.choices[0].message.content or "").strip()}

    async def judge_draft(draft):
        ji = (f"Task:\n{instruction}\n\nQuality criteria:\n{criteria}\n\n"
              f"Draft to evaluate:\n{json.dumps(draft, default=str)}\n\n"
              "Approve only if the draft meets the criteria; otherwise give specific feedback.")
        return await structured.complete_json(judge, ji, None, _VERDICT_SCHEMA)

    draft = await generate(None)
    rounds = 1
    verdict = await judge_draft(draft)
    while not verdict.get("approved") and rounds < max_rounds:
        draft = await generate(verdict.get("feedback"))
        rounds += 1
        verdict = await judge_draft(draft)

    return {"result": draft, "approved": bool(verdict.get("approved")),
            "rounds": rounds, "feedback": verdict.get("feedback", "")}


async def _run_map(
    cfg: dict,
    data,
    *,
    allow_host_generated_code: bool = False,
    allow_mutating_tools: bool = False,
    allow_trusted_mutating_tools: bool = False,
) -> dict:
    """Run a sub-step once per item of a list, collecting the outputs."""
    over = cfg.get("over")
    if over and isinstance(data, dict) and isinstance(data.get(over), list):
        items = data[over]
    elif isinstance(data, list):
        items = data
    else:
        items = []
    sub = cfg.get("step") or {}
    results = []
    for item in items:
        out = await run_step(
            sub,
            item,
            allow_host_generated_code=allow_host_generated_code,
            allow_mutating_tools=allow_mutating_tools,
            allow_trusted_mutating_tools=allow_trusted_mutating_tools,
        )
        # Merge the source item into the result so the original fields (e.g. a
        # file's path) survive — the sub-step's output wins on key clashes.
        if isinstance(item, dict) and isinstance(out, dict):
            out = {**item, **out}
        results.append(out)
    return {"results": results, "count": len(results)}


# --- step dispatch ----------------------------------------------------------

def _is_ai_generated_code_step(step: dict, cfg: dict) -> bool:
    return step.get("type") == "code" and cfg.get("generated_by") == "ai_planner"


def _tool_name(step: dict) -> str | None:
    cfg = step.get("config") or {}
    name = cfg.get("tool")
    return name if isinstance(name, str) else None


def _step_label(step: dict, index: int | None = None) -> str:
    label = step.get("label") or step.get("type") or "step"
    return f"{index + 1}:{label}" if index is not None else str(label)


def _mutating_tool_issue(step: dict, *, index: int | None = None, allow_trusted: bool = False) -> str | None:
    if step.get("type") != "tool":
        return None
    tool_name = _tool_name(step)
    tool = tools.get(tool_name or "")
    if not tool or not tool.mutates:
        return None
    cfg = step.get("config") or {}
    if allow_trusted and cfg.get("trust_mutation") is True:
        return None
    return f"{_step_label(step, index)} uses mutating tool '{tool.name}'"


def mutating_tool_issues(workflow: dict, *, allow_trusted: bool = False) -> list[str]:
    """Return mutating workflow tool steps that are not covered by trust.

    Manual runs may bypass this with an explicit per-run confirmation. Scheduled
    runs have no human at launch time, so they may only use steps whose config
    carries `trust_mutation: true`.
    """
    issues: list[str] = []

    def visit(step: dict, *, index: int | None = None, prefix: str = "") -> None:
        issue = _mutating_tool_issue(step, index=index, allow_trusted=allow_trusted)
        if issue:
            issues.append(f"{prefix}{issue}")
        if step.get("type") == "map":
            sub = (step.get("config") or {}).get("step")
            if isinstance(sub, dict):
                visit(sub, prefix=f"{prefix}{_step_label(step, index)} > ")

    for i, step in enumerate(workflow.get("steps", [])):
        if isinstance(step, dict):
            visit(step, index=i)
    return issues


def _model_usage_input(step: dict, data) -> dict | None:
    stype = step.get("type")
    cfg = step.get("config") or {}
    if stype in {"ai", "council", "loop"}:
        return {
            "type": stype,
            "config": {k: v for k, v in cfg.items() if k != "source"},
            "schema": step.get("output_schema"),
            "input": data,
        }
    if stype == "map":
        sub = cfg.get("step") or {}
        sub_input = _model_usage_input(sub, data)
        if sub_input is not None:
            return {"type": "map", "over": cfg.get("over"), "sub_step": sub_input, "input": data}
    return None


async def run_step(
    step: dict,
    data,
    *,
    allow_host_generated_code: bool = False,
    allow_mutating_tools: bool = False,
    allow_trusted_mutating_tools: bool = False,
) -> dict:
    cfg = step.get("config") or {}
    schema = step.get("output_schema")
    stype = step["type"]

    if stype == "ai":
        images = _collect_images(cfg, data)
        # Raw-text mode: return the model's plain output as {"text": ...} instead
        # of forcing JSON. Use for transcription/OCR, where cramming long free
        # text into a constrained JSON string breaks escaping.
        if cfg.get("raw_text"):
            return await _run_ai_text(cfg, data, images)
        return await structured.complete_json(
            cfg["model_id"], cfg.get("instruction", ""), data, schema, images=images,
        )

    if stype == "council":
        return await _run_council(cfg, data, schema)

    if stype == "loop":
        return await _run_loop(cfg, data, schema)

    if stype == "tool":
        tool = tools.get(cfg.get("tool"))
        if not tool:
            raise ValueError(f"unknown tool '{cfg.get('tool')}'")
        if tool.mutates and not (
            allow_mutating_tools
            or (allow_trusted_mutating_tools and cfg.get("trust_mutation") is True)
        ):
            raise RuntimeError(
                f"workflow tool step '{tool.name}' mutates state. "
                "Run with allow_mutating_tools=true, or mark the step config with "
                "trust_mutation=true for reviewed scheduled workflows."
            )
        ctx = tools.ToolContext(data=data)
        out = await tools.run_tool(tool, cfg.get("params") or {}, ctx)
    elif stype == "code":
        out = await _run_code(
            cfg.get("source", ""),
            data,
            generated=_is_ai_generated_code_step(step, cfg),
            allow_host_generated_code=allow_host_generated_code,
        )
    elif stype == "map":
        out = await _run_map(
            cfg,
            data,
            allow_host_generated_code=allow_host_generated_code,
            allow_mutating_tools=allow_mutating_tools,
            allow_trusted_mutating_tools=allow_trusted_mutating_tools,
        )
    else:
        raise ValueError(f"unknown step type '{stype}'")

    if schema:
        validate(out, schema)  # raises on mismatch
    return out


async def run_workflow(
    workflow: dict,
    on_progress=None,
    *,
    initial_data=None,
    allow_host_generated_code: bool = False,
    allow_mutating_tools: bool = False,
    allow_trusted_mutating_tools: bool = False,
):
    """Run all steps in order. Returns (status, log). Stops at the first error.

    Each log entry carries started_at / status / duration so the UI can show
    live and historical timing. The running step is added to the log (status
    'running') before it executes, then updated on completion.
    """
    log: list[dict] = []
    data = initial_data

    async def emit() -> None:
        if on_progress:
            await on_progress([dict(e) for e in log])

    for step in workflow.get("steps", []):
        entry = {
            "label": step.get("label") or step["type"], "type": step["type"],
            "input": data, "status": "running", "started_at": time.time(),
        }
        log.append(entry)
        await emit()
        usage_input = _model_usage_input(step, data)
        try:
            data = await run_step(
                step,
                data,
                allow_host_generated_code=allow_host_generated_code,
                allow_mutating_tools=allow_mutating_tools,
                allow_trusted_mutating_tools=allow_trusted_mutating_tools,
            )
            entry["output"] = data
            entry["status"] = "done"
        except Exception as exc:
            entry["error"] = str(exc)
            entry["status"] = "error"
        entry["duration"] = round(time.time() - entry["started_at"], 2)
        if entry["status"] == "done" and usage_input is not None:
            entry["usage"] = usage.estimated_usage(
                usage_input,
                {"output": entry.get("output")},
                duration_ms=round(entry["duration"] * 1000),
            )
        await emit()
        if entry["status"] == "error":
            return "error", log
    return "ok", log
