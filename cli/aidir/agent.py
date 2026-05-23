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

from rich.console import Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

from . import approval_policy, backend, session_index
from .render import console as _console

_POLL_SECONDS = 1.0
_DIFF_PREVIEW_MAX_CHARS = 12_000
_DIFF_PREVIEW_MAX_LINES = 220
_STATUS_COLOR = {
    "done": "green", "ok": "green", "error": "red",
    "await_approval": "yellow", "running": "cyan", "cancelled": "yellow",
}
_DIFF_KEYS = ("diff", "patch", "unified_diff")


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


def _safe_text(value) -> str | None:
    if not isinstance(value, str) or "\x00" in value:
        return None
    return value


def _looks_like_diff(text: str) -> bool:
    lines = text.splitlines()
    if not lines:
        return False
    head = lines[:40]
    return (
        any(line.startswith(("diff --git ", "--- ", "+++ ", "@@ ")) for line in head)
        and any(line.startswith(("+", "-")) and not line.startswith(("+++", "---")) for line in lines)
    )


def _truncate_diff(text: str) -> tuple[str, bool]:
    out: list[str] = []
    used = 0
    truncated = False
    for line in text.splitlines():
        projected = used + len(line) + 1
        if len(out) >= _DIFF_PREVIEW_MAX_LINES or projected > _DIFF_PREVIEW_MAX_CHARS:
            truncated = True
            break
        out.append(line)
        used = projected
    if truncated:
        out.append("[... diff preview truncated ...]")
    return "\n".join(out), truncated


def _write_file_diff(path: str, content: str) -> str:
    lines = content.splitlines()
    count = len(lines)
    target_range = f"+1,{count}" if count else "+0,0"
    header = [
        "--- /dev/null",
        f"+++ {path or 'write_file content'}",
        f"@@ -0,0 {target_range} @@",
    ]
    return "\n".join(header + [f"+{line}" for line in lines])


def _diff_preview(action: str | None, args) -> tuple[str, bool] | None:
    """Return a bounded display-only unified diff preview, if one is available."""
    if not isinstance(args, dict):
        return None

    for key in _DIFF_KEYS:
        text = _safe_text(args.get(key))
        if text and _looks_like_diff(text):
            return _truncate_diff(text)

    if action == "write_file":
        content = _safe_text(args.get("content"))
        if content is None:
            return None
        return _truncate_diff(_write_file_diff(str(args.get("path") or "?"), content))

    return None


def _approval_panel(action: str, args) -> Panel:
    summary = Text.assemble(
        (str(action), "bold"), "\n",
        (_args_preview(action, args), "dim"),
    )
    preview = _diff_preview(action, args)
    if not preview:
        return Panel(summary, title="approve this action?", border_style="yellow")

    diff_text, _truncated = preview
    return Panel(
        Group(
            summary,
            Text("\nDiff preview", style="bold cyan"),
            Syntax(diff_text, "diff", theme="ansi_dark", word_wrap=False),
        ),
        title="approve this action?",
        border_style="yellow",
    )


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
    console.print(_approval_panel(action, args))
    try:
        import questionary
        choice = questionary.select(
            "", choices=["yes", "no", "always allow this tool", "always deny this tool"]).ask()
        return choice or "no"
    except Exception:
        raw = (input("  [y]es / [n]o / [a]lways / always [d]eny: ").strip().lower() or "n")
        return {
            "y": "yes",
            "a": "always allow this tool",
            "n": "no",
            "d": "always deny this tool",
        }.get(raw, "no")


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
    session_index.record_started(
        int(sid), goal, mode=session.agent_mode, team=team,
        workspace=body["workspace"], tools=session.tools, status=row.get("status"),
    )
    console.print(f"[dim]{'team' if team else 'agent'} #{sid} · {session.model_id} · "
                  f"mode={session.agent_mode}{' · workspace' if body['workspace'] else ''}[/]")
    _poll_agent(int(sid), row, console, workspace=bool(body["workspace"]))


def resume_agent(arg: str, console=None) -> bool:
    """Resume/poll a locally indexed agent session without starting a new run."""
    console = console or _console
    arg = arg.strip()
    if not arg:
        console.print("[yellow]usage:[/] /resume <sid>")
        return False
    try:
        sid = int(arg)
    except ValueError:
        console.print(f"[yellow]invalid session id:[/] {arg}")
        return False

    loaded = session_index.load()
    if loaded.warning:
        console.print(f"[yellow]{loaded.warning}[/]")
    rec = next((r for r in loaded.records if r.sid == sid), None)
    if rec is None:
        console.print(f"[yellow]unknown session id {sid}[/]  [dim]run /sessions to see known runs[/]")
        return False

    try:
        row = backend.get_agent(sid)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return False
    session_index.update_status(sid, row.get("status"))
    kind = "team" if rec.team else "agent"
    console.print(f"[dim]resuming {kind} #{sid} · {rec.summary}[/]")
    _poll_agent(sid, row, console, workspace=rec.workspace)
    return True


def _poll_agent(sid: int, row: dict, console, *, workspace: bool | None = None) -> None:
    shown: dict[int, set] = {}

    try:
        while row.get("status") in ("running", "await_approval"):
            _render_new(row.get("steps") or [], shown, console)
            if row.get("status") == "await_approval":
                pending = (row.get("steps") or [{}])[-1]
                action, args = pending.get("action"), pending.get("action_input")
                policy = approval_policy.evaluate(action, args, workspace=workspace)
                if policy.warning:
                    console.print(f"[yellow]{policy.warning}[/]")
                if policy.decision == "allow":
                    console.print(f"   [dim]approved by local policy: {action} ({policy.record.boundary if policy.record else 'current boundary'})[/]")
                    backend.approve_agent(sid, True)
                elif policy.decision == "deny":
                    reason = f" ({policy.reason})" if policy.reason else ""
                    console.print(f"   [yellow]rejected by local policy: {action}{reason}[/]")
                    backend.approve_agent(sid, False)
                else:
                    answer = _ask_approval(action, args, console)
                    if answer == "always allow this tool":
                        warning = approval_policy.set_decision(
                            action, workspace=workspace, decision="allow", args=args)
                        if warning:
                            console.print(f"   [yellow]{warning}[/]")
                        backend.approve_agent(sid, True)
                    elif answer == "always deny this tool":
                        warning = approval_policy.set_decision(
                            action, workspace=workspace, decision="deny", args=args)
                        if warning:
                            console.print(f"   [yellow]{warning}[/]")
                        backend.approve_agent(sid, False)
                        console.print("   [yellow]rejected[/]")
                    elif answer == "yes":
                        backend.approve_agent(sid, True)
                    else:
                        backend.approve_agent(sid, False)
                        console.print("   [yellow]rejected[/]")
                row = backend.get_agent(sid)
                session_index.update_status(sid, row.get("status"))
                continue
            time.sleep(_POLL_SECONDS)
            row = backend.get_agent(sid)
            session_index.update_status(sid, row.get("status"))
    except KeyboardInterrupt:
        console.print("[yellow]— canceling —[/]")
        try:
            backend.cancel_agent(sid)
        except backend.BackendError:
            pass
        row = backend.get_agent(sid)
        session_index.update_status(sid, row.get("status"))
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return

    _render_new(row.get("steps") or [], shown, console)
    session_index.update_status(sid, row.get("status"))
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
