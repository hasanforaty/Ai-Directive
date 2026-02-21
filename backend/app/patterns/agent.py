"""Single-agent ReAct loop — Phase 4b.

The agent reasons, picks a tool, runs it, observes the result, and repeats
until it produces a final answer. Reliability comes from reusing
`structured.complete_json`: every turn the model is forced to emit a JSON
decision that conforms to DECISION_SCHEMA, so the tool name is always one we
recognise and the arguments are always shaped right — the same constrain +
validate + retry discipline that makes the workflow engine dependable.

It is a Pattern, so it streams the same StreamEvents the API and UI already
render. Each reasoning step is a `status` event; the final answer is `token`s
followed by `done`.

Run modes (via req.options):
  mode="auto"     run tools without asking (read-only tools, or sandboxed)
  mode="approve"  pause before every mutating tool call for user approval
  workspace=Path  confine file tools / route run_command through the sandbox
  approver=async fn(step_info)->bool  how to ask for approval (set by the API)
"""

import asyncio
import json
import time
from typing import AsyncIterator

from jsonschema import ValidationError, validate

from . import base
from .base import ChatRequest, StreamEvent
from .. import structured, tools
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
    cur: dict | None = None
    async for ev in AgentPattern().stream(req):
        d = ev.data or {}
        phase = d.get("phase")
        if ev.type == "status" and phase == "action" and d.get("action") != "finish":
            cur = {"action": d.get("action"), "action_input": d.get("action_input"),
                   "thought": ev.text, "status": "running"}
            steps.append(cur)
        elif ev.type == "status" and phase == "observation" and cur is not None:
            res = d.get("result") or {}
            cur["status"] = "error" if isinstance(res, dict) and res.get("error") else "done"
        elif ev.type == "token":
            answer_parts.append(ev.text)
    return {"answer": "".join(answer_parts).strip(), "steps": steps}


DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string", "description": "brief reasoning about the next step"},
        "action": {"type": "string", "description": "a tool name, or 'finish'"},
        "action_input": {"type": "object", "description": "arguments for the action"},
    },
    "required": ["thought", "action", "action_input"],
}


def _tool_catalog(allowed: list[str]) -> str:
    lines = []
    for name in allowed:
        t = tools.get(name)
        if not t:
            continue
        entry = f"- {name}: {t.description}\n  input schema: {json.dumps(t.input_schema)}"
        if name == "delegate":
            entry += "\n  roles:\n" + agent_roles.role_catalog()
        lines.append(entry)
    lines.append('- finish: end the task. input: {"answer": "<your final answer to the user>"}')
    return "\n".join(lines)


def _instruction(goal: str, catalog: str) -> str:
    return (
        "You are an autonomous agent that completes a task by choosing one tool at a time.\n"
        "Think step by step. On each turn output a single decision: a short `thought`, "
        "the `action` to take (a tool name or 'finish'), and `action_input` for it.\n"
        "Only use a tool listed below; its action_input must match the tool's input schema.\n"
        "When the task is complete, use action 'finish' with your answer.\n\n"
        f"Available tools:\n{catalog}\n\n"
        f"Task:\n{goal}"
    )


class AgentPattern(base.Pattern):
    id = "agent"
    name = "Agent"
    description = "A single agent that reasons and uses tools step by step to complete a task."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        opts = req.options or {}
        goal = opts.get("goal") or (req.messages[-1]["content"] if req.messages else "")
        allowed = opts.get("tools") or ["read_file", "list_dir"]
        mode = opts.get("mode", "auto")
        workspace = opts.get("workspace")
        approver = opts.get("approver")
        max_steps = int(opts.get("max_steps", MAX_STEPS))
        max_seconds = float(opts.get("max_seconds", MAX_SECONDS))
        depth = int(opts.get("depth", 0))
        max_depth = int(opts.get("max_depth", MAX_DEPTH))
        started = time.monotonic()

        catalog = _tool_catalog(allowed)
        instruction = _instruction(goal, catalog)
        if workspace is not None:
            instruction += (
                "\n\nYou have a project workspace. All file paths are relative to its root "
                "(e.g. 'main.py', 'src/app.py'); you cannot read or write outside it. "
                "Use run_command to build, run, and test what you write."
            )
        scratchpad: list[dict] = []

        for step in range(max_steps):
            if time.monotonic() - started > max_seconds:
                yield StreamEvent("error", "agent", text=f"time limit reached ({max_seconds:.0f}s)")
                return
            yield StreamEvent("status", "agent", data={"phase": "thinking", "step": step})
            try:
                decision = await structured.complete_json(
                    req.model_id, instruction,
                    input_data={"history": scratchpad},
                    output_schema=DECISION_SCHEMA,
                    # Writing code into action_input JSON trips small models on
                    # escaping; give the decision a few extra repair attempts.
                    max_retries=4,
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

            tool = tools.get(action)
            if not tool or action not in allowed:
                obs = {"error": f"unknown tool '{action}'. Choose one of: {allowed} or finish."}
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
            try:
                obs = await asyncio.to_thread(tool.run, action_input, ctx)
            except Exception as exc:
                obs = {"error": str(exc)}
            scratchpad.append({**decision, "observation": obs})
            yield StreamEvent("status", "agent", data={"phase": "observation", "step": step,
                                                       "tool": action, "result": obs})

        yield StreamEvent("error", "agent", text=f"step limit reached ({max_steps}) without finishing")

    async def _run_subagent(self, parent: ChatRequest, role, subgoal, mode, workspace,
                            approver, depth, max_steps, max_seconds) -> dict:
        """Run a role's sub-agent to completion; return {role, answer, steps}.

        The sub-agent shares the workspace, mode, and approver (so its mutating
        calls still pause for approval), but gets the role's system prompt +
        tool set and a deeper depth. We collect its result rather than streaming
        its steps into the parent's log; they live in this step's observation.
        """
        sub_goal = f"{role.system}\n\nTask: {subgoal}"
        sub_req = ChatRequest(messages=[], model_id=parent.model_id, options={
            "goal": sub_goal, "tools": list(role.tools), "mode": mode, "workspace": workspace,
            "approver": approver, "depth": depth, "max_depth": int(parent.options.get("max_depth", MAX_DEPTH)),
            "max_steps": max_steps, "max_seconds": max_seconds,
        })
        result = await run_and_collect(sub_req)
        return {"role": role.name, **result}
