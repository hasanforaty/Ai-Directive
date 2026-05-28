"""Read-only local session dashboard for `aidir tui`.

Textual is intentionally optional for this phase. The CLI dependency set does
not include it yet, so this module renders a Rich dashboard over the local
session index without requiring the backend to be online.
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import backend, session_index


@dataclass
class RefreshResult:
    statuses: dict[int, str | None]
    warning: str | None = None


def _textual_available() -> bool:
    try:
        import textual  # noqa: F401
    except ImportError:
        return False
    return True


def _kind(rec: session_index.SessionRecord) -> str:
    return "team" if rec.team else "agent"


def _status(rec: session_index.SessionRecord, refreshed: dict[int, str | None] | None) -> str:
    if refreshed and rec.sid in refreshed:
        return refreshed[rec.sid] or "unknown"
    return rec.status or "unknown"


def refresh_statuses(records: list[session_index.SessionRecord]) -> RefreshResult:
    """Fetch current backend statuses without writing to the local index."""
    statuses: dict[int, str | None] = {}
    try:
        for rec in records:
            statuses[rec.sid] = backend.get_agent(rec.sid).get("status")
    except backend.BackendError as exc:
        return RefreshResult(statuses, f"backend refresh unavailable: {exc}")
    return RefreshResult(statuses)


def _sessions_table(records: list[session_index.SessionRecord],
                    refreshed: dict[int, str | None] | None,
                    selected_sid: int | None) -> Table:
    table = Table(title="Recent sessions", expand=True)
    table.add_column("sid", style="bold")
    table.add_column("status")
    table.add_column("kind")
    table.add_column("updated")
    table.add_column("mode")
    table.add_column("workspace")
    table.add_column("summary")

    for rec in records:
        marker = ">" if rec.sid == selected_sid else " "
        table.add_row(
            f"{marker} {rec.sid}",
            _status(rec, refreshed),
            _kind(rec),
            rec.updated_at,
            rec.mode,
            "on" if rec.workspace else "off",
            rec.summary,
        )
    return table


def _details_panel(rec: session_index.SessionRecord | None,
                   refreshed: dict[int, str | None] | None) -> Panel:
    if rec is None:
        return Panel(
            Text("Select a session id that exists in the local index.", style="yellow"),
            title="Details",
            border_style="yellow",
        )

    tools = ", ".join(rec.tools) if rec.tools else "backend default"
    details = (
        f"sid: {rec.sid}\n"
        f"status: {_status(rec, refreshed)}\n"
        f"type: {_kind(rec)}\n"
        f"created: {rec.created_at}\n"
        f"updated: {rec.updated_at}\n"
        f"mode: {rec.mode}\n"
        f"workspace: {'on' if rec.workspace else 'off'}\n"
        f"tools: {tools}\n\n"
        f"{rec.summary}"
    )
    return Panel(details, title="Details", border_style="cyan")


def render_dashboard(console, *, sid: int | None = None, refresh: bool = False,
                     limit: int = 12) -> None:
    loaded = session_index.load()
    if loaded.warning:
        console.print(f"[yellow]{loaded.warning}[/]")

    if not loaded.records:
        console.print(Panel(
            "No agent sessions remembered yet.\n\n"
            "Run `/agent` or `/team` from the REPL, or `aidir resume <sid>` "
            "for a known saved run.",
            title="AI Directive sessions",
            border_style="dim",
        ))
        return

    records = loaded.records[:limit]
    refresh_result = refresh_statuses(records) if refresh else RefreshResult({})
    if refresh_result.warning:
        console.print(f"[yellow]{refresh_result.warning}[/]")

    selected = next((rec for rec in records if rec.sid == sid), None) if sid else records[0]
    selected_sid = selected.sid if selected else sid
    subtitle = (
        "Rich read-only dashboard. Full Textual TUI is future work."
        if not _textual_available()
        else "Textual is installed, but this lightweight phase uses the stable Rich dashboard."
    )
    console.print(Panel(Text(subtitle, style="dim"), title="aidir tui", border_style="blue"))
    console.print(Group(
        _sessions_table(records, refresh_result.statuses, selected_sid),
        _details_panel(selected, refresh_result.statuses),
    ))
