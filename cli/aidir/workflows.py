"""Workflow-in-terminal — start/watch a workflow run, render step progress.

Like the agent endpoint, workflow runs are poll-based (there is no run SSE):
`POST /api/workflows/{wid}/run` starts a background run, then we poll
`GET /api/runs/{run_id}` and render the growing `log[]` append-only. Ctrl-C
cancels the run server-side via `POST /api/runs/{run_id}/cancel`.
"""

from __future__ import annotations

import time

from rich.console import Console

from . import backend
from .render import console as _console

_POLL_SECONDS = 1.0
_STATUS_COLOR = {
    "ok": "green", "done": "green", "error": "red",
    "cancelled": "yellow", "running": "cyan",
}
_TERMINAL_STATUSES = ("ok", "done", "error", "cancelled")


def _step_summary(entry: dict) -> str:
    if entry.get("output") is not None:
        return f"output: {str(entry['output'])[:300]}"
    if entry.get("input") is not None:
        return f"input: {str(entry['input'])[:200]}"
    return ""


def _render_new(log: list[dict], shown: dict[int, set], console: Console) -> None:
    """Append-only: print each step's head + error/output exactly once."""
    for i, entry in enumerate(log):
        marks = shown.setdefault(i, set())
        color = "red" if entry.get("error") else "green"
        if "head" not in marks:
            label = entry.get("label") or entry.get("type") or f"step {i + 1}"
            console.print(f"[{color}]▸[/] [bold]{i + 1}[/] [{color}]{label}[/] [dim]({entry.get('type', '?')})[/]")
            marks.add("head")
        if entry.get("error") is not None and "error" not in marks:
            console.print(f"   [red]error: {entry['error']}[/]")
            marks.add("error")
        elif "output" not in marks and entry.get("output") is not None:
            summary = _step_summary(entry)
            if summary:
                console.print(f"   [dim]{summary}[/]")
            marks.add("output")


def _poll_run(run_id: int, row: dict, console: Console) -> dict:
    shown: dict[int, set] = {}
    try:
        while row.get("status") not in _TERMINAL_STATUSES:
            _render_new(row.get("log") or [], shown, console)
            time.sleep(_POLL_SECONDS)
            row = backend.get_run(run_id)
    except KeyboardInterrupt:
        console.print("[yellow]— canceling —[/]")
        try:
            backend.cancel_run(run_id)
        except backend.BackendError:
            pass
        row = backend.get_run(run_id)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return row

    _render_new(row.get("log") or [], shown, console)
    _outcome(row, console)
    return row


def _outcome(row: dict, console: Console) -> None:
    status = row.get("status")
    color = _STATUS_COLOR.get(status, "white")
    if status in ("ok", "done"):
        console.print(f"[{color}]done[/]")
    elif status == "cancelled":
        console.print(f"[{color}]canceled[/]")
    else:
        console.print(f"[{color}]{status}: {row.get('error') or 'failed'}[/]")


def run_workflow(wid: int, allow_mutating_tools: bool = False, console: Console | None = None) -> dict:
    """Start a workflow run and poll it to completion. Returns the final run row."""
    console = console or _console
    try:
        row = backend.run_workflow(wid, allow_mutating_tools=allow_mutating_tools)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return {"status": "error", "error": str(exc)}

    run_id = row["id"]
    console.print(f"[dim]run #{run_id} · workflow {wid}[/]")
    return _poll_run(int(run_id), row, console)


def watch_run(run_id: int, console: Console | None = None) -> dict:
    """Poll an existing run id to completion without starting a new run."""
    console = console or _console
    try:
        row = backend.get_run(run_id)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return {"status": "error", "error": str(exc)}
    console.print(f"[dim]watching run #{run_id}[/]")
    return _poll_run(run_id, row, console)
