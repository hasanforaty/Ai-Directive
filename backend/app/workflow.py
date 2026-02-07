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
import subprocess
import sys
import tempfile
from pathlib import Path

from jsonschema import validate

from . import structured

CODE_TIMEOUT = 30  # seconds a code step may run


# --- built-in tools ---------------------------------------------------------

def _tool_read_file(params: dict, data) -> dict:
    p = Path(params["path"]).expanduser()
    return {"path": str(p), "content": p.read_text()}


def _tool_write_file(params: dict, data) -> dict:
    p = Path(params["path"]).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    if params.get("mode", "json") == "text" and isinstance(data, dict) and "content" in data:
        content = str(data["content"])
    else:
        content = json.dumps(data, indent=2, default=str)
    p.write_text(content)
    return {"path": str(p), "bytes": len(content)}


TOOLS = {"read_file": _tool_read_file, "write_file": _tool_write_file}


# --- code steps -------------------------------------------------------------

def _run_code(source: str, data) -> dict:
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
        proc = subprocess.run(
            [sys.executable, path],
            input=json.dumps(data, default=str),
            capture_output=True, text=True, timeout=CODE_TIMEOUT,
        )
    finally:
        Path(path).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"code step failed: {proc.stderr.strip()[-500:]}")
    try:
        return json.loads(proc.stdout.strip())
    except Exception as exc:
        raise RuntimeError(f"code step did not print valid JSON ({exc}): {proc.stdout.strip()[:300]}")


# --- step dispatch ----------------------------------------------------------

async def run_step(step: dict, data) -> dict:
    cfg = step.get("config") or {}
    schema = step.get("output_schema")
    stype = step["type"]

    if stype == "ai":
        return await structured.complete_json(cfg["model_id"], cfg.get("instruction", ""), data, schema)

    if stype == "tool":
        fn = TOOLS.get(cfg.get("tool"))
        if not fn:
            raise ValueError(f"unknown tool '{cfg.get('tool')}'")
        out = await asyncio.to_thread(fn, cfg.get("params") or {}, data)
    elif stype == "code":
        out = await asyncio.to_thread(_run_code, cfg.get("source", ""), data)
    else:
        raise ValueError(f"unknown step type '{stype}'")

    if schema:
        validate(out, schema)  # raises on mismatch
    return out


async def run_workflow(workflow: dict):
    """Run all steps in order. Returns (status, log). Stops at the first error."""
    log: list[dict] = []
    data = None
    for step in workflow.get("steps", []):
        entry = {"label": step.get("label") or step["type"], "type": step["type"], "input": data}
        try:
            data = await run_step(step, data)
            entry["output"] = data
        except Exception as exc:
            entry["error"] = str(exc)
            log.append(entry)
            return "error", log
        log.append(entry)
    return "ok", log
