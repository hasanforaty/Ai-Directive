"""Agent-in-terminal — run an agent, poll it, render steps, gate approvals.

The agent endpoint is poll-based (there is no agent SSE): `POST /api/agent/run`
starts a background run, then we poll `GET /api/agent/{sid}` and render the
growing `steps[]` append-only. In approve mode the run pauses
(status `await_approval`) on each mutating tool call; we show the pending action
and ask before POSTing the decision. Ctrl-C cancels the run server-side.
"""

from __future__ import annotations

import json
import time

from rich.markdown import Markdown
from rich.panel import Panel

from . import backend
from .render import console as _console

_POLL_SECONDS = 1.0
_STATUS_COLOR = {
    "done": "green", "ok": "green", "error": "red",
    "await_approval": "yellow", "running": "cyan", "cancelled": "yellow",
}


def _args_preview(action: str, args) -> str:
    if not isinstance(args, dict):
        return str(args)[:160]
    if action == "run_command":
        return (args.get("command") or "")[:200]
    if action == "write_file":
        lines = len((args.get("content") or "").splitlines())
        return f"{args.get('path', '?')}  ({lines} lines)"
    return ", ".join(f"{k}={json.dumps(v)[:40]}" for k, v in args.items())[:200]


def _obs_text(obs) -> str:
    if isinstance(obs, dict):
        if obs.get("error"):
            return f"error: {obs['error']}"
        for key in ("stdout", "result", "content", "output", "answer"):
            if obs.get(key):
                return f"{key}: {str(obs[key])[:300]}"
        return json.dumps(obs)[:300]
    return str(obs)[:300]


def _render_new(steps: list[dict], shown: dict[int, set], console) -> None:
    """Append-only: print each step's head + observation exactly once."""
    for i, st in enumerate(steps):
        marks = shown.setdefault(i, set())
        color = _STATUS_COLOR.get(st.get("status", "running"), "white")
        if "head" not in marks:
            action = st.get("action", "?")
            console.print(f"[{color}]▸[/] [bold]{st.get('step', i + 1)}[/] "
                          f"[{color}]{action}[/]([dim]{_args_preview(action, st.get('action_input'))}[/])")
            thought = (st.get("thought") or "").strip()
            if thought:
                console.print(f"   [dim]{thought}[/]")
            marks.add("head")
        obs = st.get("observation")
        if obs is not None and "obs" not in marks:
            tone = "red" if isinstance(obs, dict) and obs.get("error") else "dim"
            console.print(f"   [{tone}]{_obs_text(obs)}[/]")
            marks.add("obs")


def _ask_approval(action: str, args, console) -> str:
    console.print(Panel(f"[bold]{action}[/]\n[dim]{_args_preview(action, args)}[/]",
                        title="approve this action?", border_style="yellow"))
    try:
        import questionary
        choice = questionary.select(
            "", choices=["yes", "no", "always allow this tool"]).ask()
        return choice or "no"
    except Exception:
        raw = (input("  [y]es / [n]o / [a]lways: ").strip().lower() or "n")
        return {"y": "yes", "a": "always allow this tool", "n": "no"}.get(raw, "no")


def run_agent(goal: str, session, console=None, team: bool = False) -> None:
    console = console or _console
    goal = goal.strip()
    if not goal:
        console.print("[yellow]usage:[/] /agent <goal>   (or /team <goal>)")
        return

    body: dict = {
        "goal": goal, "model_id": session.model_id, "mode": session.agent_mode,
        "workspace": session.workspace or team, "team": team,
    }
    if session.tools:
        body["tools"] = session.tools
    try:
        row = backend.start_agent(body)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return

    sid = row["id"]
    console.print(f"[dim]{'team' if team else 'agent'} #{sid} · {session.model_id} · "
                  f"mode={session.agent_mode}{' · workspace' if body['workspace'] else ''}[/]")
    shown: dict[int, set] = {}
    auto_approve: set[str] = set()

    try:
        while row.get("status") in ("running", "await_approval"):
            _render_new(row.get("steps") or [], shown, console)
            if row.get("status") == "await_approval":
                pending = (row.get("steps") or [{}])[-1]
                action, args = pending.get("action"), pending.get("action_input")
                if action in auto_approve:
                    backend.approve_agent(sid, True)
                else:
                    answer = _ask_approval(action, args, console)
                    if answer == "always allow this tool":
                        auto_approve.add(action)
                        backend.approve_agent(sid, True)
                    elif answer == "yes":
                        backend.approve_agent(sid, True)
                    else:
                        backend.approve_agent(sid, False)
                        console.print("   [yellow]rejected[/]")
                row = backend.get_agent(sid)
                continue
            time.sleep(_POLL_SECONDS)
            row = backend.get_agent(sid)
    except KeyboardInterrupt:
        console.print("[yellow]— canceling —[/]")
        try:
            backend.cancel_agent(sid)
        except backend.BackendError:
            pass
        row = backend.get_agent(sid)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return

    _render_new(row.get("steps") or [], shown, console)
    _outcome(row, console)


def _outcome(row: dict, console) -> None:
    status = row.get("status")
    if status in ("ok", "done"):
        answer = (row.get("answer") or "").strip()
        if answer:
            console.print(Panel(Markdown(answer), title="answer", border_style="green"))
        else:
            console.print("[green]done[/]")
    elif status == "cancelled":
        console.print("[yellow]canceled[/]")
    else:
        console.print(f"[red]{status}: {row.get('error', 'failed')}[/]")
