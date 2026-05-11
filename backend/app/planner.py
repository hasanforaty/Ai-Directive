"""Workflow planner — the agent drafts a workflow; the proven engine runs it.

"Plan with the agent, run with the engine." A model turns a plain-English goal
into a typed workflow definition (the same shape WorkflowsPage edits and
`workflow.run_workflow` executes). Reliability comes from the usual core:
`structured.complete_json` constrains the output to WORKFLOW_SCHEMA, then we
normalize it (snap model ids to ones that actually exist, drop unknown step
types/tools, fill defaults) and repair on failure. The result is returned as a
draft for the user to review and run — we never auto-execute a generated plan.
"""

from . import structured

STEP_TYPES = ["ai", "code", "tool", "council", "map", "loop"]
TOOL_NAMES = ["read_file", "write_file", "list_dir"]

WORKFLOW_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": STEP_TYPES},
                    "label": {"type": "string"},
                    "config": {"type": "object"},
                    "input_schema": {"type": "object"},
                    "output_schema": {"type": "object"},
                },
                "required": ["type", "config"],
            },
        },
    },
    "required": ["name", "steps"],
}

STEP_GUIDE = """Step types and their config (each step's JSON output is piped to the next step):
- ai:      {model_id, instruction}  — a model call returning JSON (add an output_schema to shape it)
- code:    {source}                 — Python "def run(data): return {...}" (JSON in/out)
- tool:    {tool, params}           — tool one of read_file/write_file/list_dir; params {path, ...}
- council: {members:[model_id], judge, instruction}  — a panel + judge
- map:     {over, step}             — run a sub-step for each item of the `over` list field
- loop:    {model_id, instruction, criteria}  — generate → judge → revise until good"""


def _instruction(goal: str, model_ids: list[str]) -> str:
    return (
        "You design a workflow: an ordered list of typed steps that together achieve a goal. "
        "Each step's JSON output feeds the next step as its input.\n\n"
        f"{STEP_GUIDE}\n\n"
        f"Use ONLY these model ids for model steps: {model_ids}\n"
        f"Use ONLY these tools for tool steps: {TOOL_NAMES}\n\n"
        "For every step where the shape is knowable, include top-level JSON Schema "
        "`input_schema` and `output_schema` fields. Prefer typed schemas for ai, tool, "
        "code, map, and loop steps so each handoff is explicit. Only omit a schema "
        "when the step is intentionally free-form or the shape cannot be known yet. "
        "Do not put input_schema or output_schema inside config; they belong next to "
        "type, label, and config.\n\n"
        "Output a workflow with a short name and a concise list of steps (usually 2–5). "
        "Keep instructions specific. Prefer the simplest pipeline that achieves the goal.\n\n"
        f"Goal:\n{goal}"
    )


def _extract_schema(step: dict, cfg: dict, key: str) -> dict | None:
    schema = step.get(key)
    if schema is None:
        schema = cfg.pop(key, None)
    elif key in cfg:
        cfg.pop(key, None)
    return schema if isinstance(schema, dict) else None


def _normalize(wf: dict, default_model: str, model_ids: list[str]) -> list[dict]:
    """Make a generated workflow runnable: snap ids to real ones, drop junk."""
    steps: list[dict] = []
    ids = set(model_ids)
    for s in wf.get("steps", []):
        t = s.get("type")
        cfg = dict(s.get("config") or {})
        input_schema = _extract_schema(s, cfg, "input_schema")
        output_schema = _extract_schema(s, cfg, "output_schema")
        if t not in STEP_TYPES:
            continue
        if t in ("ai", "loop"):
            if cfg.get("model_id") not in ids:
                cfg["model_id"] = default_model
        if t == "council":
            members = [m for m in (cfg.get("members") or []) if m in ids] or [default_model]
            cfg["members"] = members
            if cfg.get("judge") not in ids:
                cfg["judge"] = members[0]
        if t == "tool" and cfg.get("tool") not in TOOL_NAMES:
            continue  # unknown tool — drop the step
        if t == "code" and not cfg.get("source"):
            continue
        if t == "code":
            cfg["generated_by"] = "ai_planner"
        if t == "map" and isinstance(cfg.get("step"), dict):
            sub = dict(cfg["step"])
            sub_cfg = dict(sub.get("config") or {})
            sub_input_schema = _extract_schema(sub, sub_cfg, "input_schema")
            sub_output_schema = _extract_schema(sub, sub_cfg, "output_schema")
            if sub.get("type") == "code" and sub_cfg.get("source"):
                sub_cfg["generated_by"] = "ai_planner"
            sub["config"] = sub_cfg
            sub["input_schema"] = sub_input_schema
            sub["output_schema"] = sub_output_schema
            cfg["step"] = sub
        steps.append({
            "type": t, "label": s.get("label") or t, "config": cfg,
            "input_schema": input_schema,
            "output_schema": output_schema,
        })
    return steps


async def plan_workflow(goal: str, model_id: str, model_ids: list[str], max_repairs: int = 2) -> dict:
    """Return a validated, runnable workflow draft {name, steps} for the goal."""
    base = _instruction(goal, model_ids)
    last_err = None
    for _ in range(max_repairs + 1):
        instr = base if not last_err else base + f"\n\nYour previous attempt was unusable: {last_err}. Try again."
        wf = await structured.complete_json(model_id, instr, None, WORKFLOW_SCHEMA)
        steps = _normalize(wf, model_id, model_ids)
        if steps:
            return {"name": wf.get("name") or "AI-built workflow", "steps": steps}
        last_err = "produced no usable steps"
    raise ValueError(f"planner could not produce a valid workflow: {last_err}")
