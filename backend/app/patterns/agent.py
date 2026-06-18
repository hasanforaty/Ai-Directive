"""Single-agent ReAct loop — Phase 4b.

The agent reasons, picks a tool, runs it, observes the result, and repeats
until it produces a final answer. Reliability comes from `structured.decide`:
each turn the model reasons and names its tool in natural language (reason-first
— small models select tools better in prose than as constrained JSON), then
`complete_json` fills only that tool's arguments against its schema, so the tool
name is always one we recognise and the args are always shaped right.

It is a Pattern, so it streams the same StreamEvents the API and UI already
render. Each reasoning step is a `status` event; the final answer is `token`s
followed by `done`.

Run modes (via req.options):
  mode="auto"     run tools without asking (read-only tools, or sandboxed)
  mode="approve"  pause before every mutating tool call for user approval
  workspace=Path  confine file tools / route run_command through the sandbox
  sensitive_tool_allowlist=list[str]  let specific sensitive reads run without approval
  approver=async fn(step_info)->bool  how to ask for approval (set by the API)
"""

import asyncio
import json
import time
from typing import AsyncIterator

from jsonschema import ValidationError, validate

from . import base
from .base import ChatRequest, StreamEvent
from .. import skills, structured, tools, usage
from ..agents import roles as agent_roles

MAX_STEPS = 12       # hard cap so a confused agent can't loop forever
MAX_SECONDS = 600    # wall-clock cap across the whole run
MAX_DEPTH = 2        # how deep delegation can nest (lead=0)


async def run_and_collect(req: ChatRequest) -> dict:
    """Run one agent loop to completion and collect {answer, steps}.

    Shared by delegation (a lead's `delegate` step) and the team pattern (each
    member's turn). Folds the loop's StreamEvents into a compact step list +
    final answer — the same shape the API persists.
    """
    steps: list[dict] = []
    answer_parts: list[str] = []
    error: str | None = None
    cur: dict | None = None
    model_started_at: float | None = None
    model_usage_input: dict | None = None
    async for ev in AgentPattern().stream(req):
        d = ev.data or {}
        phase = d.get("phase")
        if ev.type == "status" and phase == "thinking":
            model_started_at = time.perf_counter()
            model_usage_input = {
                "goal": req.options.get("goal") if req.options else "",
                "model_id": req.model_id,
                "previous_steps": steps,
                "step": d.get("step"),
            }
        elif ev.type == "status" and phase == "action" and d.get("action") != "finish":
            cur = {"action": d.get("action"), "action_input": d.get("action_input"),
                   "thought": ev.text, "status": "running"}
            if model_usage_input is not None:
                cur["usage"] = usage.estimated_usage(
                    model_usage_input,
                    {"thought": ev.text, "action": d.get("action"), "action_input": d.get("action_input")},
                    started_at=model_started_at,
                )
            steps.append(cur)
        elif ev.type == "status" and phase == "observation" and cur is not None:
            res = d.get("result") or {}
            cur["observation"] = res
            cur["status"] = "error" if isinstance(res, dict) and res.get("error") else "done"
        elif ev.type == "token":
            answer_parts.append(ev.text)
        elif ev.type == "error":
            error = ev.text or "agent failed"
    result = {"answer": "".join(answer_parts).strip(), "steps": steps}
    if error:
        result["error"] = error
    return result


# The synthetic `finish` action ends the run; its args are filled like any tool.
FINISH_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string", "description": "your final answer to the user"}},
    "required": ["answer"],
}


def _use_skill_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "skill": {
                "type": "string",
                "enum": sorted(skills.REGISTRY),
                "description": "the skill to load into this run",
            },
            "arguments": {
                "type": "object",
                "description": "optional skill arguments keyed by the skill's declared argument names",
                "additionalProperties": True,
            },
        },
        "required": ["skill"],
    }


def _action_schemas(allowed: list[str]) -> dict[str, dict]:
    """Map every selectable action name → its arg JSON Schema (for `decide`)."""
    schemas = {"finish": FINISH_SCHEMA}
    if skills.REGISTRY:
        schemas["use_skill"] = _use_skill_schema()
    for name in allowed:
        t = tools.get(name)
        if t:
            schemas[name] = t.input_schema
    return schemas


def _tool_catalog(allowed: list[str]) -> str:
    lines = []
    for name in allowed:
        t = tools.get(name)
        if not t:
            continue
        entry = f"- {name}: {t.description}\n  input schema: {json.dumps(t.input_schema)}"
        if name == "delegate":
            entry += (
                "\n  Copy the requested delegate goal exactly, especially when the user quoted it; "
                "do not replace a delegated goal with 'finish'."
                "\n  roles:\n" + agent_roles.role_catalog()
            )
        lines.append(entry)
    if skills.REGISTRY:
        lines.append(
            "- use_skill: load one reviewed SKILL.md instruction pack for this run. "
            "Loading a skill may narrow the available tools, but never grants new ones.\n"
            f"  skills:\n{skills.catalog()}\n"
            f"  input schema: {json.dumps(_use_skill_schema())}"
        )
    lines.append('- finish: end the task. input: {"answer": "<your final answer to the user>"}')
    return "\n".join(lines)


def _instruction(goal: str, catalog: str, skill_blocks: list[str] | None = None) -> str:
    text = (
        "You are an autonomous agent that completes a task one step at a time.\n"
        "Think step by step, then pick exactly one action from the list below (or 'finish').\n"
        "Only use a tool listed here. Use `use_skill` when a listed skill is directly relevant.\n"
        "When the task is complete, choose 'finish'.\n\n"
        f"Available tools:\n{catalog}\n\n"
        f"Task:\n{goal}"
    )
    if skill_blocks:
        text += "\n\nLoaded skills:\n" + "\n\n".join(skill_blocks)
    return text


def _partial_answer(reason: str, scratchpad: list[dict]) -> str:
    """Small user-visible fallback when an agent cannot reach `finish`."""
    completed = len(scratchpad)
    last = scratchpad[-1] if scratchpad else {}
    action = last.get("action")
    obs = last.get("observation")
    obs_text = json.dumps(obs, default=str) if obs is not None else "no tool observation"
    if len(obs_text) > 600:
        obs_text = obs_text[:600] + "...<truncated>"
    if action:
        return (
            f"I could not complete the agent run: {reason}. "
            f"I completed {completed} step(s). Last action: {action}. Last observation: {obs_text}"
        )
    return f"I could not complete the agent run: {reason}. No tool steps completed."


def _call_signature(action: str, action_input: dict) -> str:
    return json.dumps({"action": action, "action_input": action_input}, sort_keys=True, default=str)


def _repeated_successful_call(scratchpad: list[dict], signature: str) -> bool:
    if len(scratchpad) < 2:
        return False
    for step in scratchpad[-2:]:
        if _call_signature(step.get("action", ""), step.get("action_input") or {}) != signature:
            return False
        obs = step.get("observation")
        if isinstance(obs, dict) and obs.get("error"):
            return False
    return True


class AgentPattern(base.Pattern):
    id = "agent"
    name = "Agent"
    description = "A single agent that reasons and uses tools step by step to complete a task."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        opts = req.options or {}
        goal = opts.get("goal") or (req.messages[-1]["content"] if req.messages else "")
        allowed = list(opts.get("tools") or ["read_file", "list_dir"])
        mode = opts.get("mode", "auto")
        workspace = opts.get("workspace")
        approver = opts.get("approver")
        sensitive_tool_allowlist = set(opts.get("sensitive_tool_allowlist") or [])
        max_steps = int(opts.get("max_steps", MAX_STEPS))
        max_seconds = float(opts.get("max_seconds", MAX_SECONDS))
        tool_policy = str(opts.get("tool_policy") or "required")
        depth = int(opts.get("depth", 0))
        max_depth = int(opts.get("max_depth", MAX_DEPTH))
        started = time.monotonic()

        workspace_instruction = ""
        if workspace is not None:
            workspace_instruction = (
                "\n\nYou have a project workspace. All file paths are relative to its root "
                "(e.g. 'main.py', 'src/app.py'); you cannot read or write outside it. "
                "Use run_command to build, run, and test what you write."
            )
        elif any(name in allowed for name in ("read_file", "list_dir")):
            workspace_instruction = (
                "\n\nHost file access is restricted. Approved or explicitly allowlisted read tools may use "
                f"these paths: {tools.browse_root_summary()}. Use absolute paths under those roots, or "
                "relative paths from the default root. Never try credential folders or app internals."
            )
        scratchpad: list[dict] = []
        active_skill_blocks: list[str] = []
        active_skills: set[str] = set()

        for step in range(max_steps):
            if time.monotonic() - started > max_seconds:
                yield StreamEvent("error", "agent", text=f"time limit reached ({max_seconds:.0f}s)")
                return
            catalog = _tool_catalog(allowed)
            schemas = _action_schemas(allowed)
            instruction = _instruction(goal, catalog, active_skill_blocks) + workspace_instruction
            yield StreamEvent("status", "agent", data={"phase": "thinking", "step": step})
            try:
                # Reason-first: pick the tool in prose, then schema-fill its args.
                decision = await structured.decide(
                    req.model_id, instruction, scratchpad, schemas, tool_policy=tool_policy,
                )
            except Exception as exc:
                yield StreamEvent("error", "agent", text=f"agent could not decide: {exc}")
                return

            action = decision.get("action", "")
            action_input = decision.get("action_input") or {}
            yield StreamEvent("status", "agent", text=decision.get("thought", ""),
                              data={"phase": "action", "step": step, "action": action,
                                    "action_input": action_input})

            if action == "finish":
                answer = action_input.get("answer", "")
                if answer:
                    yield StreamEvent("token", "agent", text=answer)
                yield StreamEvent("done", "agent")
                return

            if action == "use_skill":
                try:
                    validate(action_input, _use_skill_schema())
                except ValidationError as exc:
                    obs = {"error": f"invalid input for use_skill: {exc.message}"}
                else:
                    skill_name = action_input.get("skill", "")
                    skill = skills.get(skill_name)
                    if skill is None:
                        obs = {"error": f"unknown skill '{skill_name}'. Choose one of: {list(skills.REGISTRY)}."}
                    elif skill.name in active_skills:
                        obs = {"error": f"skill '{skill.name}' is already loaded"}
                    else:
                        active_skill_blocks.append(skills.render(skill, action_input.get("arguments") or {}))
                        active_skills.add(skill.name)
                        if skill.allowed_tools:
                            allowed = [name for name in allowed if name in set(skill.allowed_tools)]
                        obs = {
                            "skill": skill.name,
                            "loaded": True,
                            "allowed_tools": allowed,
                            "source": skill.source,
                        }
                scratchpad.append({**decision, "observation": obs})
                yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                           "tool": action, "result": obs})
                continue

            tool = tools.get(action)
            if not tool or action not in allowed:
                choices = allowed + (["use_skill"] if skills.REGISTRY else [])
                obs = {"error": f"unknown tool '{action}'. Choose one of: {choices} or finish."}
                scratchpad.append({**decision, "observation": obs})
                yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                           "tool": action, "result": obs})
                continue

            # Validate the call shape before running it (constrain + validate).
            try:
                validate(action_input, tool.input_schema)
            except ValidationError as exc:
                obs = {"error": f"invalid input for {action}: {exc.message}"}
                scratchpad.append({**decision, "observation": obs})
                yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                           "tool": action, "result": obs})
                continue

            # Delegation: spawn a sub-agent (a role) in the same workspace and
            # use its answer as the observation. Handled here (not via tool.run)
            # because it runs another async ReAct loop.
            if action == "delegate":
                if depth >= max_depth:
                    obs = {"error": f"max delegation depth ({max_depth}) reached"}
                else:
                    role = agent_roles.ROLES.get(action_input.get("role", ""))
                    if not role:
                        obs = {"error": f"unknown role. Choose one of: {list(agent_roles.ROLES)}"}
                    else:
                        yield StreamEvent("status", "agent", data={
                            "phase": "delegating", "step": step, "role": role.name,
                            "goal": action_input.get("goal", ""), "depth": depth + 1})
                        obs = await self._run_subagent(req, role, action_input.get("goal", ""),
                                                       mode, workspace, approver, depth + 1,
                                                       max_steps, max_seconds)
                        if obs.get("error") or not str(obs.get("answer") or "").strip():
                            obs = {**obs, "error": obs.get("error") or "delegate returned no answer"}
                scratchpad.append({**decision, "observation": obs})
                yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                           "tool": action, "result": obs})
                continue

            # Human-in-the-loop: pause before a mutating call in approve mode.
            if tool.mutates and mode == "approve":
                yield StreamEvent("status", "agent", data={"phase": "await_approval", "step": step,
                                                           "tool": action, "action_input": action_input})
                ok = await approver(decision) if approver else True
                if not ok:
                    obs = {"error": "user rejected this action"}
                    scratchpad.append({**decision, "observation": obs})
                    yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                               "tool": action, "result": obs})
                    continue

            ctx = tools.ToolContext(data=scratchpad[-1]["observation"] if scratchpad else None,
                                    workspace=workspace)
            sensitive_issue = tools.sensitive_read_issue(tool, action_input, ctx)
            if sensitive_issue and action not in sensitive_tool_allowlist:
                if mode == "approve":
                    yield StreamEvent("status", "agent", data={
                        "phase": "await_approval", "step": step, "tool": action,
                        "action_input": action_input, "sensitive_read": True,
                        "reason": sensitive_issue,
                    })
                    ok = await approver(decision) if approver else False
                    if ok:
                        sensitive_issue = None
                if sensitive_issue:
                    obs = {"error": sensitive_issue}
                    scratchpad.append({**decision, "observation": obs})
                    yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                               "tool": action, "result": obs})
                    continue
            try:
                obs = await tools.run_tool(tool, action_input, ctx)
            except Exception as exc:
                obs = {"error": str(exc)}
            scratchpad.append({**decision, "observation": obs})
            yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                       "tool": action, "result": obs})
            if _repeated_successful_call(scratchpad, _call_signature(action, action_input)):
                reason = f"repeated the same successful {action} call instead of finishing"
                yield StreamEvent("token", "agent", text=_partial_answer(reason, scratchpad))
                yield StreamEvent("error", "agent", text=reason)
                return

        reason = f"step limit reached ({max_steps}) without finishing"
        yield StreamEvent("token", "agent", text=_partial_answer(reason, scratchpad))
        yield StreamEvent("error", "agent", text=reason)

    async def _run_subagent(self, parent: ChatRequest, role, subgoal, mode, workspace,
                            approver, depth, max_steps, max_seconds) -> dict:
        """Run a role's sub-agent to completion; return {role, answer, steps}.

        The sub-agent shares the workspace, mode, and approver (so its mutating
        calls still pause for approval), but gets the role's system prompt +
        tool set and a deeper depth. We collect its result rather than streaming
        its steps into the parent's log; they live in this step's observation.
        """
        sub_goal = f"{role.system}\n\nTask: {subgoal}"
        sub_req = ChatRequest(messages=[], model_id=role.model or parent.model_id, options={
            "goal": sub_goal, "tools": list(role.tools), "mode": mode, "workspace": workspace,
            "approver": approver, "depth": depth, "max_depth": int(parent.options.get("max_depth", MAX_DEPTH)),
            "max_steps": max_steps, "max_seconds": max_seconds,
        })
        result = await run_and_collect(sub_req)
        return {"role": role.name, **result}
