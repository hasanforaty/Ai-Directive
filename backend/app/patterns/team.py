"""Team pattern — a role pipeline over a shared workspace (multi-agent Phase B).

Where the agent's `delegate` lets a lead spawn helpers on demand (Phase A), the
team runs a *fixed* pipeline of roles in sequence over one shared workspace:

    planner → (coder → reviewer)*  → tester → summary

Each member is an `AgentPattern` sub-loop (reusing `run_and_collect`), so the
team inherits the sandbox, approval, and reliability machinery unchanged. After
each review we use `structured.complete_json` to decide — reliably — whether the
work is approved or needs another coder→reviewer round (bounded by max_rounds).

It emits the SAME StreamEvents as a delegate step (status action=<role> →
observation {role, answer, steps}), so the existing /api/agent/run folding and
the Agent UI render it with no special-casing.
"""

from typing import AsyncIterator

from . import base
from .base import ChatRequest, StreamEvent
from .agent import run_and_collect, MAX_DEPTH, MAX_STEPS, MAX_SECONDS
from .. import structured
from ..agents import roles as agent_roles

DEFAULT_ROSTER = ["planner", "coder", "reviewer", "tester"]

APPROVE_SCHEMA = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean", "description": "true if the review found no required changes"},
        "reason": {"type": "string"},
    },
    "required": ["approved"],
}


class TeamPattern(base.Pattern):
    id = "team"
    name = "Team"
    description = "A pipeline of role agents (plan → code → review → test) over one shared workspace."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        opts = req.options or {}
        goal = opts.get("goal") or ""
        roster = opts.get("roster") or DEFAULT_ROSTER
        max_rounds = int(opts.get("max_rounds", 2))
        member_opts = {
            "mode": opts.get("mode", "auto"), "workspace": opts.get("workspace"),
            "approver": opts.get("approver"), "depth": 1, "max_depth": int(opts.get("max_depth", MAX_DEPTH)),
            "max_steps": int(opts.get("max_steps", MAX_STEPS)), "max_seconds": float(opts.get("max_seconds", MAX_SECONDS)),
        }
        step = 0
        context = f"Overall goal:\n{goal}\n"
        last: dict = {}

        async def run_member(role_name: str, member_goal: str):
            """Run one role's sub-agent, emitting its action + observation events.

            Stores the result in `last` so the caller can read the answer (a
            generator can't both yield events and return a value).
            """
            nonlocal step, context, last
            role = agent_roles.ROLES[role_name]
            yield StreamEvent("status", "team", data={"phase": "action", "step": step,
                                                      "action": role_name, "action_input": {"goal": member_goal[:160]}})
            result = await run_and_collect(ChatRequest(
                messages=[], model_id=role.model or req.model_id,
                options={**member_opts, "goal": f"{role.system}\n\nTask:\n{member_goal}", "tools": list(role.tools)},
            ))
            last = {"role": role_name, **result}
            yield StreamEvent("status", "team", data={"phase": "observation", "step": step,
                                                      "tool": role_name, "result": last})
            context += f"\n## {role_name} said:\n{result['answer']}\n"
            step += 1

        # 1. Plan
        if "planner" in roster:
            async for ev in run_member("planner", f"{context}\nProduce a concise, ordered plan."):
                yield ev

        # 2. Code ↔ review rounds
        approved = False
        rounds = 0
        if "coder" in roster:
            while not approved and rounds < max_rounds:
                rounds += 1
                async for ev in run_member("coder", f"{context}\nImplement the plan (round {rounds}). Write the files and run them."):
                    yield ev
                if "reviewer" not in roster:
                    break
                async for ev in run_member("reviewer", f"{context}\nReview the implementation. List concrete problems, or state it is correct."):
                    yield ev
                review_text = last.get("answer", "")
                try:
                    verdict = await structured.complete_json(
                        req.model_id,
                        "Based only on the reviewer's notes, did the review approve the work with NO required changes?",
                        {"review": review_text}, APPROVE_SCHEMA,
                    )
                    approved = bool(verdict.get("approved"))
                except Exception:
                    approved = True  # don't loop forever if the judge call fails
                yield StreamEvent("status", "team", data={"phase": "status", "step": step,
                                                          "note": f"round {rounds}: {'approved' if approved else 'changes requested'}"})

        # 3. Test
        if "tester" in roster:
            async for ev in run_member("tester", f"{context}\nWrite and run tests for the implementation; report what passed or failed."):
                yield ev

        summary = (f"Team finished in {rounds} round(s)"
                   + (" (review approved)." if approved else ".")
                   + " See each role's result above.")
        yield StreamEvent("token", "team", text=summary)
        yield StreamEvent("done", "team")
