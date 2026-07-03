"""aidir — terminal client for AI Directive.

Talks to your running backend (default http://localhost:8000) and uses your
local models (or the council) to answer questions and edit code in the current
directory. Edits are always diff-reviewed and git-checkpointed — never blind.

Commands:
  aidir models                     list available models
  aidir ask "<question>" [files]   answer, optionally with file context
  aidir edit "<instruction>" files safely edit the given files
Flags: --council, --model ID, --judge ID, --yes (skip confirm)
"""

from __future__ import annotations

import difflib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel

from . import approval_policy, backend, commands

API = backend.API
app = typer.Typer(add_completion=False, help="AI Directive terminal client.")
memory_app = typer.Typer(help="Manage Second Mind memory notes.")
gateway_app = typer.Typer(help="Manage Connection Control API gateway routes.")
workflows_app = typer.Typer(help="Run and inspect workflows.")
rag_app = typer.Typer(help="Manage the Knowledge/RAG corpus.")
app.add_typer(memory_app, name="memory")
app.add_typer(gateway_app, name="gateway")
app.add_typer(workflows_app, name="workflows")
app.add_typer(rag_app, name="rag")
console = Console()

EDIT_SYSTEM = (
    "You are a precise coding assistant. Apply the user's instruction by editing the "
    "given files. Respond ONLY with edit blocks — no prose, no explanations. For each "
    "change output the file path on its own line, then:\n"
    "<<<<<<< SEARCH\n<exact lines copied verbatim from the file>\n=======\n"
    "<the replacement lines>\n>>>>>>> REPLACE\n\n"
    "Rules: the SEARCH text must match the file EXACTLY including whitespace and be "
    "unique within that file. Keep edits minimal. Use several small blocks rather than "
    "one large one. Do not include code outside these blocks."
)


# --- backend (one-shot commands; the REPL uses backend.py directly) ----------

def _exit_on_error(exc: backend.BackendError):
    console.print(f"[red]{exc}.[/] Is the app running?")
    raise typer.Exit(1)


def _get(path: str) -> dict:
    try:
        return backend.get_json(path)
    except backend.BackendError as exc:
        _exit_on_error(exc)


def _parse_json_option(raw: str | None, label: str) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        console.print(f"[red]Invalid {label} JSON:[/] {exc}")
        raise typer.Exit(1)
    if not isinstance(parsed, dict):
        console.print(f"[red]{label} must be a JSON object.[/]")
        raise typer.Exit(1)
    return parsed


def available_models() -> list[dict]:
    try:
        return backend.available_models()
    except backend.BackendError as exc:
        _exit_on_error(exc)


def resolve_model(model: str | None) -> str:
    try:
        return backend.resolve_model(model)
    except backend.BackendError as exc:
        _exit_on_error(exc)


def _auto_memory_scope() -> tuple[str, str | None]:
    project = commands.detect_project_path()
    has_project_marker = any(
        (project / marker).exists()
        for marker in (Path(".aidir") / "memory", Path(".aidir"), Path(".git"))
    )
    return ("project", str(project)) if has_project_marker else ("app", None)


def stream_complete(messages: list[dict], model_id: str, council: bool,
                    members: list[str] | None, judge: str | None,
                    live: bool, use_memory: bool = False,
                    memory_tags: list[str] | None = None,
                    memory_scope: str = "app",
                    memory_project_path: str | None = None,
                    compact_now: bool = False,
                    compact_model: str | None = None,
                    allow_paid_compaction: bool = False) -> str:
    """POST /api/complete; return the final (judge for council) text.

    If live, print the streaming answer to the terminal as it arrives. (Used by
    the one-shot `ask`/`edit` commands; the REPL streams via render.py instead.)
    """
    pattern = "council" if council else "single_chat"
    mem = members or ([m["id"] for m in available_models() if m["type"] == "local"][:3]
                      if council else None)
    final_source = "judge" if council else model_id
    by_source: dict[str, str] = {}
    usage: dict | None = None
    try:
        for ev in backend.stream_events(messages, model_id, pattern, mem,
                                        judge or (model_id if council else None),
                                        use_memory=use_memory, memory_tags=memory_tags,
                                        memory_scope=memory_scope,
                                        memory_project_path=memory_project_path,
                                        compact_now=compact_now, compact_model=compact_model,
                                        allow_paid_compaction=allow_paid_compaction):
            if ev["type"] == "token":
                by_source[ev["source"]] = by_source.get(ev["source"], "") + ev["text"]
                if live and ev["source"] == final_source:
                    sys.stdout.write(ev["text"]); sys.stdout.flush()
            elif ev["type"] == "status":
                data = ev.get("data") or {}
                if data.get("phase") == "usage":
                    usage = data.get("usage")
                elif live and data.get("phase") == "context_budget" and data.get("compacted"):
                    before = data.get("input_tokens_before")
                    after = data.get("input_tokens_after")
                    console.print(f"[dim]context compacted: {before} → {after} input tokens[/]")
                elif council and live and data.get("phase") == "judge":
                    sys.stdout.write("\n\n— judge —\n"); sys.stdout.flush()
            elif ev["type"] == "error":
                console.print(f"\n[red]error ({ev['source']}):[/] {ev['text']}")
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    if live:
        sys.stdout.write("\n")
        if usage:
            exact = usage.get("estimated") is False and usage.get("total_tokens") is not None
            total = usage.get("total_tokens") if exact else usage.get("total_tokens_est")
            input_tokens = usage.get("input_tokens") if exact else usage.get("input_tokens_est")
            output_tokens = usage.get("output_tokens") if exact else usage.get("output_tokens_est")
            prefix = "" if exact else "~"
            console.print(
                f"[dim]{prefix}{total} tokens "
                f"(in {input_tokens} · out {output_tokens}) "
                f"· {usage.get('usage_source', 'provider' if exact else 'estimate')} "
                f"· {usage.get('duration_ms')}ms[/]"
            )
    return by_source.get(final_source) or next(iter(by_source.values()), "")


# --- git safety ------------------------------------------------------------

def in_git_repo() -> bool:
    return subprocess.run(["git", "rev-parse", "--is-inside-work-tree"],
                          capture_output=True).returncode == 0


def git_checkpoint(files: list[str]) -> None:
    """Commit a restore point so edits are always revertable."""
    subprocess.run(["git", "add", *files], capture_output=True)
    subprocess.run(["git", "commit", "-m", "aidir: checkpoint before edit", "--no-verify"],
                   capture_output=True)


# --- edit parsing / applying ----------------------------------------------

def parse_edits(text: str, known: set[str]) -> list[tuple[str, str, str]]:
    """Pull (path, search, replace) triples out of the model's edit blocks.

    Tolerant of how models format the path line (e.g. `--- calc.py ---`); when
    only one file is in scope, blocks default to it.
    """
    edits: list[tuple[str, str, str]] = []
    lines = text.splitlines()
    known_list = list(known)
    by_base = {Path(p).name: p for p in known}
    last_path: str | None = known_list[0] if len(known_list) == 1 else None
    i = 0
    while i < len(lines):
        if "<<<<<<< SEARCH" in lines[i]:
            i += 1
            search = []
            while i < len(lines) and not lines[i].strip().startswith("======="):
                search.append(lines[i]); i += 1
            i += 1  # skip =======
            replace = []
            while i < len(lines) and ">>>>>>> REPLACE" not in lines[i]:
                replace.append(lines[i]); i += 1
            i += 1  # skip >>>>>>> REPLACE
            if last_path:
                edits.append((last_path, "\n".join(search), "\n".join(replace)))
        else:
            cand = lines[i].strip().strip("`").strip()
            if cand in known:
                last_path = cand
            elif cand in by_base:
                last_path = by_base[cand]
            else:  # path mentioned within a noisier line, e.g. "--- calc.py ---"
                for p in known_list:
                    if p in cand or Path(p).name in cand:
                        last_path = p
                        break
            i += 1
    return edits


def apply_edit(content: str, search: str, replace: str) -> tuple[str | None, str]:
    """Return (new_content, status). new_content is None when it can't apply."""
    if not search.strip():
        return None, "empty SEARCH (new files not supported yet)"
    n = content.count(search)
    if n == 0:
        return None, "SEARCH text not found"
    if n > 1:
        return None, f"SEARCH text is ambiguous (matches {n}×)"
    return content.replace(search, replace, 1), "ok"


def show_diff(path: str, old: str, new: str) -> None:
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(),
                                fromfile=path, tofile=path, lineterm="")
    out = []
    for line in diff:
        if line.startswith("+") and not line.startswith("+++"):
            out.append(f"[green]{line}[/]")
        elif line.startswith("-") and not line.startswith("---"):
            out.append(f"[red]{line}[/]")
        elif line.startswith("@@"):
            out.append(f"[cyan]{line}[/]")
        else:
            out.append(line)
    console.print(Panel("\n".join(out), title=path, border_style="dim"))


# --- commands --------------------------------------------------------------

@app.command()
def models() -> None:
    """List available models."""
    for m in _get("/api/models")["models"]:
        flag = "[green]●[/]" if m.get("available") else "[dim]○[/]"
        console.print(f"  {flag} {m['id']}  [dim]({m['type']})[/]")


@app.command()
def sessions() -> None:
    """List recent agent/team runs remembered by this machine."""
    commands._list_sessions(console)


@gateway_app.command("list")
def gateway_list() -> None:
    """List Connection Control gateway routes."""
    try:
        connections = backend.list_gateway_connections()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not connections:
        console.print("[dim]no gateway routes configured[/]")
        return
    for row in connections:
        flag = "[green]●[/]" if row.get("enabled") else "[dim]○[/]"
        console.print(
            f"{flag} [bold]{row['id']}[/] {row['name']} "
            f"[dim]alias={row['model_alias']} style={row['api_style']} "
            f"route={row['route_type']} token={row.get('token_prefix') or 'not generated'}[/]"
        )


@gateway_app.command("create")
def gateway_create(
    name: str,
    alias: str = typer.Option(..., "--alias", help="External model alias exposed to clients."),
    model: str = typer.Option(None, "--model", help="Internal model id for a chat route."),
    api_style: str = typer.Option("both", "--api-style", help="openai, anthropic, or both."),
    route_type: str = typer.Option("chat", "--route-type", help="chat, council, group, or workflow."),
    route_config: str = typer.Option(None, "--route-config", help="JSON object overriding the route config."),
    limits: str = typer.Option(None, "--limits", help="JSON object with gateway limits."),
    disabled: bool = typer.Option(False, "--disabled", help="Create the route disabled."),
) -> None:
    """Create a gateway route and print its one-time token."""
    config = _parse_json_option(route_config, "route config")
    if route_type == "chat":
        if model:
            config.setdefault("model_id", model)
        if not config.get("model_id"):
            console.print("[red]chat routes need --model or route_config.model_id[/]")
            raise typer.Exit(1)
    limit_config = _parse_json_option(limits, "limits")
    try:
        result = backend.create_gateway_connection(
            name=name,
            api_style=api_style,
            model_alias=alias,
            route_type=route_type,
            route_config=config,
            limits=limit_config,
            enabled=not disabled,
        )
    except backend.BackendError as exc:
        _exit_on_error(exc)
    connection = result["connection"]
    console.print(f"[green]created[/] {connection['id']} {connection['model_alias']}")
    console.print("[bold]Token, shown once:[/]")
    console.print(result["token"])


@gateway_app.command("test")
def gateway_test(connection_id: int, prompt: str) -> None:
    """Run a local test through one gateway route."""
    try:
        result = backend.test_gateway_connection(connection_id, prompt)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(Panel(result.get("response") or "", title=f"gateway {connection_id} response"))
    usage = result.get("usage") or {}
    if usage:
        console.print(f"[dim]usage: {json.dumps(usage, sort_keys=True)}[/]")
    sources = result.get("sources") or []
    if sources:
        console.print(f"[dim]sources: {json.dumps(sources, sort_keys=True)}[/]")


@gateway_app.command("events")
def gateway_events(
    connection_id: int | None = typer.Option(None, "--connection-id", help="Filter by route id."),
    limit: int = typer.Option(20, "--limit", min=1, max=200),
) -> None:
    """Show recent redacted gateway call events."""
    try:
        events = backend.list_gateway_events(connection_id=connection_id, limit=limit)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not events:
        console.print("[dim]no gateway events[/]")
        return
    for ev in events:
        error = f" [red]{ev.get('error_class')}: {ev.get('error_message')}[/]" if ev.get("status") == "error" else ""
        console.print(
            f"[bold]{ev['id']}[/] {ev.get('created_at')} "
            f"{ev.get('connection_name') or ev.get('connection_id')} "
            f"[dim]{ev.get('model_alias')} {ev.get('route_type')} {ev.get('status')} "
            f"{ev.get('latency_ms')}ms[/]{error}"
        )


@gateway_app.command("snippet")
def gateway_snippet(connection_id: int | None = typer.Argument(None)) -> None:
    """Print OpenAI and Anthropic client snippets for a gateway route."""
    try:
        connections = backend.list_gateway_connections()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    rows = [c for c in connections if connection_id is None or c.get("id") == connection_id]
    if connection_id is not None and not rows:
        console.print(f"[red]gateway route {connection_id} not found[/]")
        raise typer.Exit(1)
    if not rows:
        console.print("[dim]no gateway routes configured[/]")
        return
    for row in rows:
        alias = row["model_alias"]
        console.print(f"\n[bold]{row['id']} {row['name']}[/] [dim]{row['api_style']} · {alias}[/]")
        if row["api_style"] in ("openai", "both"):
            console.print(
                "OpenAI base URL: "
                f"[bold]{API}/v1[/]\n"
                "curl:\n"
                f"  curl {API}/v1/chat/completions \\\n"
                "    -H 'Authorization: Bearer <gateway-token>' \\\n"
                "    -H 'Content-Type: application/json' \\\n"
                f"    -d '{{\"model\":\"{alias}\",\"messages\":[{{\"role\":\"user\",\"content\":\"Hello\"}}]}}'"
            )
        if row["api_style"] in ("anthropic", "both"):
            console.print(
                "Anthropic base URL: "
                f"[bold]{API}[/]\n"
                "curl:\n"
                f"  curl {API}/v1/messages \\\n"
                "    -H 'x-api-key: <gateway-token>' \\\n"
                "    -H 'anthropic-version: 2023-06-01' \\\n"
                "    -H 'Content-Type: application/json' \\\n"
                f"    -d '{{\"model\":\"{alias}\",\"max_tokens\":256,\"messages\":[{{\"role\":\"user\",\"content\":\"Hello\"}}]}}'"
            )


def _claude_code_rows(connections: list[dict]) -> list[dict]:
    return [
        row for row in connections
        if row.get("enabled") and row.get("api_style") in ("anthropic", "both")
    ]


def _select_claude_code_row(rows: list[dict], route_id: int | None) -> dict:
    if route_id is not None:
        row = next((r for r in rows if r.get("id") == route_id), None)
        if row is None:
            console.print(f"[red]Anthropic-enabled gateway route {route_id} not found[/]")
            raise typer.Exit(1)
        return row
    if not rows:
        console.print("[red]No enabled Anthropic-compatible gateway routes found.[/]")
        console.print("[dim]Create one in Settings → API gateway with API style Anthropic or Both.[/]")
        raise typer.Exit(1)
    if len(rows) == 1:
        return rows[0]
    console.print("[bold]Select Claude Code route[/]")
    for index, row in enumerate(rows, 1):
        console.print(
            f"  {index}. [bold]{row.get('name')}[/] "
            f"[dim]id={row.get('id')} alias={row.get('model_alias')} route={row.get('route_type')}[/]"
        )
    choice = typer.prompt("Route", type=int)
    if choice < 1 or choice > len(rows):
        console.print("[red]Invalid route selection[/]")
        raise typer.Exit(1)
    return rows[choice - 1]


def _claude_code_exports(row: dict, token: str | None) -> dict[str, str]:
    alias = str(row["model_alias"])
    visible_token = token or "<gateway-token>"
    return {
        "ANTHROPIC_BASE_URL": API,
        "ANTHROPIC_AUTH_TOKEN": visible_token,
        "ANTHROPIC_API_KEY": visible_token,
        "ANTHROPIC_MODEL": alias,
        "ANTHROPIC_SMALL_FAST_MODEL": alias,
    }


def _warn_claude_code_route(row: dict) -> None:
    route_config = row.get("route_config") or {}
    if route_config.get("use_web") or route_config.get("fetch_urls"):
        console.print(
            "[yellow]Warning:[/] this route has web search/fetch enabled. "
            "Claude Code sends ordinary planning turns too; if search returns no results, "
            "the Anthropic request can fail. Use a docs/memory-only route for coding unless web is required."
        )


def _print_claude_code_env(row: dict, token: str | None, command: str) -> None:
    alias = str(row["model_alias"])
    exports = _claude_code_exports(row, token)
    console.print(f"[bold]{row['id']} {row['name']}[/] [dim]Claude Code / Free Claude Code[/]")
    _warn_claude_code_route(row)
    for key, value in exports.items():
        console.print(f"export {key}={shlex.quote(value)}")
    console.print(f"{command} --model {shlex.quote(alias)}")
    console.print("[dim]The gateway token is shown once when you create or rotate a route; pass it with --token or AIDIR_GATEWAY_TOKEN.[/]")


def _run_claude_code(row: dict, token: str, command: str) -> None:
    alias = str(row["model_alias"])
    env = os.environ.copy()
    env.update(_claude_code_exports(row, token))
    args = shlex.split(command)
    if not args:
        console.print("[red]--command cannot be empty.[/]")
        raise typer.Exit(1)
    _warn_claude_code_route(row)
    console.print(f"[dim]Launching {command} with model {alias} via AI Directive.[/]")
    try:
        raise typer.Exit(subprocess.run([*args, "--model", alias], env=env).returncode)
    except FileNotFoundError:
        console.print(f"[red]command not found:[/] {args[0]}")
        raise typer.Exit(1)


@gateway_app.command("claude-code")
def gateway_claude_code(
    connection_id: int = typer.Argument(..., help="Gateway route id to expose to Claude Code."),
    token: str | None = typer.Option(None, "--token", envvar="AIDIR_GATEWAY_TOKEN", help="One-time gateway token. Can also be set as AIDIR_GATEWAY_TOKEN."),
    run: bool = typer.Option(False, "--run", help="Launch the Claude Code command after exporting env."),
    command: str = typer.Option("claude", "--command", help="Claude Code command to run, e.g. 'claude' or 'npx free-claude-code'."),
) -> None:
    """Print or run Claude Code / Free Claude Code env for a gateway route."""
    try:
        connections = backend.list_gateway_connections()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    row = next((c for c in connections if c.get("id") == connection_id), None)
    if row is None:
        console.print(f"[red]gateway route {connection_id} not found[/]")
        raise typer.Exit(1)
    if row.get("api_style") not in ("anthropic", "both"):
        console.print("[yellow]This route is not Anthropic-enabled. Update it to api_style 'anthropic' or 'both'.[/]")
    _print_claude_code_env(row, token, command)

    if not run:
        return
    if not token:
        console.print("[red]--run needs --token or AIDIR_GATEWAY_TOKEN.[/]")
        raise typer.Exit(1)
    _run_claude_code(row, token, command)


@app.command("claude-code")
def claude_code(
    route_id: int | None = typer.Option(None, "--route", "-r", help="Gateway route id. Omit to select interactively."),
    token: str | None = typer.Option(None, "--token", envvar="AIDIR_GATEWAY_TOKEN", help="Gateway token. Can also be set as AIDIR_GATEWAY_TOKEN."),
    rotate_token: bool = typer.Option(False, "--rotate-token", help="Rotate the selected route token before launching."),
    command: str = typer.Option("claude", "--command", help="Command to launch, e.g. 'claude' or 'npx free-claude-code'."),
    print_only: bool = typer.Option(False, "--print", help="Print environment exports instead of launching."),
) -> None:
    """Select an AI Directive route and launch Claude Code / Free Claude Code."""
    try:
        connections = backend.list_gateway_connections()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    row = _select_claude_code_row(_claude_code_rows(connections), route_id)
    if rotate_token:
        try:
            token = backend.rotate_gateway_connection_token(int(row["id"]))["token"]
        except backend.BackendError as exc:
            _exit_on_error(exc)
    if print_only:
        _print_claude_code_env(row, token, command)
        return
    if not token:
        token = typer.prompt("Gateway token", hide_input=True)
    _run_claude_code(row, token, command)


@gateway_app.command("rotate")
def gateway_rotate(connection_id: int) -> None:
    """Rotate a route token and print the new one-time token."""
    try:
        result = backend.rotate_gateway_connection_token(connection_id)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(f"[green]rotated[/] {result['connection']['id']} {result['connection']['model_alias']}")
    console.print("[bold]Token, shown once:[/]")
    console.print(result["token"])


@gateway_app.command("delete")
def gateway_delete(
    connection_id: int,
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask for confirmation."),
) -> None:
    """Delete/revoke one gateway route."""
    if not yes and not typer.confirm(f"Delete gateway route {connection_id}?"):
        console.print("Aborted.")
        raise typer.Exit()
    try:
        ok = backend.delete_gateway_connection(connection_id)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print("[green]deleted[/]" if ok else "[yellow]not found[/]")


@memory_app.command("list")
def memory_list() -> None:
    """List memory notes."""
    try:
        notes = backend.list_memory_notes()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not notes:
        console.print("[dim]no memory notes[/]")
        return
    for note in notes:
        console.print(f"[bold]{note['id']}[/] {note['title']} [dim]{', '.join(note.get('tags') or [])}[/]")


@memory_app.command("search")
def memory_search(query: str, tag: list[str] = typer.Option(None, "--tag")) -> None:
    """Search memory notes."""
    try:
        hits = backend.search_memory(query, tag or None)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not hits:
        console.print("[dim]no memory matches[/]")
        return
    for hit in hits:
        console.print(f"[bold]{hit['id']}[/] {hit['title']} [dim]score={hit.get('score')}[/]\n{hit.get('body', '')[:400]}\n")


@memory_app.command("add")
def memory_add(
    title: str,
    body: str,
    tag: list[str] = typer.Option(None, "--tag"),
) -> None:
    """Add a memory note."""
    try:
        note = backend.add_memory_note(title, body, tag or None)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(f"[green]saved[/] {note['id']} {note['title']}")


@memory_app.command("forget")
def memory_forget(note_id: str) -> None:
    """Delete a memory note."""
    try:
        ok = backend.delete_memory_note(note_id)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print("[green]deleted[/]" if ok else "[yellow]not found[/]")


@memory_app.command("proposals")
def memory_proposals() -> None:
    """List pending memory proposals."""
    try:
        proposals = backend.list_memory_proposals()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not proposals:
        console.print("[dim]no pending memory proposals[/]")
        return
    for proposal in proposals:
        payload = proposal.get("payload") or {}
        console.print(f"[bold]{proposal['id']}[/] {proposal['operation']} · {payload.get('title', '')} [dim]{proposal.get('reason') or ''}[/]")


@memory_app.command("apply")
def memory_apply(proposal_id: int) -> None:
    """Apply a pending memory proposal."""
    try:
        applied = backend.apply_memory_proposal(proposal_id)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(f"[green]applied[/] {applied['note']['id']}")


@memory_app.command("reject")
def memory_reject(proposal_id: int) -> None:
    """Reject a pending memory proposal."""
    try:
        proposal = backend.reject_memory_proposal(proposal_id)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(f"[dim]rejected proposal {proposal['id']}[/]")


@workflows_app.command("list")
def workflows_list() -> None:
    """List saved workflows."""
    try:
        rows = backend.list_workflows()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not rows:
        console.print("[dim]no workflows saved[/]")
        return
    for row in rows:
        try:
            wf = backend.get_workflow(row["id"])
            step_count = len(wf.get("steps") or [])
        except backend.BackendError:
            step_count = "?"
        schedule = row.get("schedule") or "manual"
        console.print(
            f"[bold]{row['id']}[/] {row['name']} "
            f"[dim]schedule={schedule} steps={step_count}[/]"
        )


@workflows_app.command("run")
def workflows_run(
    wid: int,
    allow_mutating_tools: bool = typer.Option(
        False, "--allow-mutating-tools", help="Allow steps that call mutating tools."
    ),
) -> None:
    """Start a workflow run and watch its step progress until it finishes."""
    from . import workflows as workflows_runner

    row = workflows_runner.run_workflow(wid, allow_mutating_tools=allow_mutating_tools, console=console)
    if row.get("status") not in ("ok", "done"):
        raise typer.Exit(1)


@workflows_app.command("watch")
def workflows_watch(run_id: int) -> None:
    """Poll an existing run id and render its progress until it finishes."""
    from . import workflows as workflows_runner

    row = workflows_runner.watch_run(run_id, console=console)
    if row.get("status") not in ("ok", "done"):
        raise typer.Exit(1)


@rag_app.command("list")
def rag_list() -> None:
    """List ingested Knowledge/RAG documents."""
    try:
        data = backend.list_rag_documents()
    except backend.BackendError as exc:
        _exit_on_error(exc)
    documents = data.get("documents") or []
    stale = data.get("stale_documents", 0)
    if not documents:
        console.print("[dim]no documents ingested[/]")
    for doc in documents:
        tags = ", ".join(doc.get("tags") or [])
        console.print(
            f"[bold]{doc['id']}[/] {doc['title']} "
            f"[dim]chunks={doc.get('chunks', 0)} tags={tags or '-'}[/]"
        )
    if stale:
        console.print(f"[yellow]{stale} document(s) on a stale embedding scheme — run a reindex.[/]")


@rag_app.command("ingest")
def rag_ingest(
    text: str = typer.Option(None, "--text", help="Ingest raw text."),
    file: Path = typer.Option(None, "--file", help="Ingest a local file."),
    url: str = typer.Option(None, "--url", help="Fetch and ingest a URL."),
    title: str = typer.Option(None, "--title", help="Document title."),
    tags: str = typer.Option(None, "--tags", help="Comma-separated tags."),
) -> None:
    """Ingest a document into the Knowledge/RAG corpus from text, a file, or a URL."""
    sources = [s for s in (text, file, url) if s]
    if len(sources) != 1:
        console.print("[red]provide exactly one of --text, --file, or --url[/]")
        raise typer.Exit(1)
    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    try:
        if file:
            if not file.is_file():
                console.print(f"[red]not found:[/] {file}")
                raise typer.Exit(1)
            result = backend.rag_ingest_file(str(file), title=title, tags=tag_list)
        elif url:
            result = backend.rag_ingest_url(url, title=title, tags=tag_list)
        else:
            result = backend.rag_ingest_text(text, title=title, tags=tag_list)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(
        f"[green]ingested[/] {result.get('id')} {result.get('title')} "
        f"[dim]chunks={result.get('chunks', 0)}[/]"
    )


@rag_app.command("search")
def rag_search(
    query: str,
    k: int = typer.Option(None, "--k", help="Number of results to return."),
    tags: str = typer.Option(None, "--tags", help="Comma-separated tags to scope the search."),
) -> None:
    """Search the Knowledge/RAG corpus."""
    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    try:
        results = backend.rag_search(query, k=k, tags=tag_list or None)
    except backend.BackendError as exc:
        _exit_on_error(exc)
    if not results:
        console.print("[dim]no matches[/]")
        return
    for hit in results:
        console.print(
            f"[bold]{hit.get('citation', hit.get('doc_id'))}[/] "
            f"[dim]score={hit.get('score')}[/]\n{(hit.get('text') or '')[:400]}\n"
        )


@app.command()
def tui(
    sid: int | None = typer.Option(None, "--sid", help="Show details for a specific local session id."),
    refresh: bool = typer.Option(False, "--refresh", help="Fetch current statuses when the backend is reachable."),
) -> None:
    """Read-only local session dashboard."""
    from . import tui as tui_dashboard

    tui_dashboard.render_dashboard(console, sid=sid, refresh=refresh)


@app.command()
def resume(sid: int) -> None:
    """Resume/poll a known agent/team run id without starting a new run."""
    from . import agent

    if not agent.resume_agent(str(sid), console):
        raise typer.Exit(1)


@app.command()
def approvals(
    reset: bool = typer.Option(False, "--reset", help="Clear the local approval policy."),
) -> None:
    """List or reset local agent approval policy rules."""
    if reset:
        approval_policy.reset()
        console.print("[dim]approval policy reset[/]")
        return
    commands._approval_policy("", console)


@app.command()
def ask(
    prompt: str,
    files: list[Path] = typer.Argument(None, help="Optional files to include as context."),
    council: bool = typer.Option(False, "--council", help="Use the council (many models + judge)."),
    model: str = typer.Option(None, "--model", help="Model id (default: first local)."),
    judge: str = typer.Option(None, "--judge", help="Council judge model id."),
    memory: bool = typer.Option(False, "--memory", help="Use explicit Second Mind recall."),
    memory_tag: list[str] = typer.Option(None, "--memory-tag", help="Restrict memory recall to a tag."),
    compact_now: bool = typer.Option(False, "--compact-now", help="Compact context before sending."),
    compact_model: str = typer.Option(None, "--compact-model", help="Model id to use for context compaction."),
    allow_paid_compaction: bool = typer.Option(False, "--allow-paid-compaction", help="Allow a paid model to compact context."),
) -> None:
    """Ask a question, optionally with file context."""
    ctx = ""
    for f in files or []:
        if f.is_file():
            ctx += f"\n\n--- {f} ---\n{f.read_text()}"
    model_id = resolve_model(model)
    messages = [{"role": "user", "content": prompt + (f"\n\nFiles:{ctx}" if ctx else "")}]
    try:
        report = backend.context_preflight(
            messages,
            model_id,
            compact_now=compact_now,
            compact_model=compact_model,
            allow_paid_compaction=allow_paid_compaction,
        )
        console.print(
            f"[dim]context: {report.get('input_tokens_after', report.get('input_tokens_before'))}/"
            f"{report.get('budget_tokens')} input tokens"
            f"{' · compacted' if report.get('compacted') else ''}[/]"
        )
    except backend.BackendError as exc:
        _exit_on_error(exc)
    console.print(f"[dim]{'council' if council else model_id}[/]\n")
    memory_scope, memory_project_path = _auto_memory_scope() if memory else ("app", None)
    stream_complete(messages, model_id, council, None, resolve_model(judge) if judge else None,
                    live=True, use_memory=memory, memory_tags=memory_tag or None,
                    memory_scope=memory_scope, memory_project_path=memory_project_path,
                    compact_now=compact_now, compact_model=compact_model,
                    allow_paid_compaction=allow_paid_compaction)


@app.command()
def edit(
    instruction: str,
    files: list[Path] = typer.Argument(..., help="Files to edit."),
    council: bool = typer.Option(False, "--council", help="Use the council."),
    model: str = typer.Option(None, "--model", help="Model id (default: first local)."),
    judge: str = typer.Option(None, "--judge"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Apply without confirming."),
) -> None:
    """Edit files per an instruction — diff-reviewed and git-checkpointed."""
    paths = [str(f) for f in files]
    missing = [p for p in paths if not Path(p).is_file()]
    if missing:
        console.print(f"[red]Not found:[/] {', '.join(missing)}")
        raise typer.Exit(1)

    contents = {p: Path(p).read_text() for p in paths}
    blob = "\n\n".join(f"--- {p} ---\n{c}" for p, c in contents.items())
    messages = [
        {"role": "system", "content": EDIT_SYSTEM},
        {"role": "user", "content": f"Instruction: {instruction}\n\nFiles:\n{blob}"},
    ]
    model_id = resolve_model(model)
    console.print(f"[dim]thinking with {'council' if council else model_id}…[/]")
    answer = stream_complete(messages, model_id, council, None,
                             resolve_model(judge) if judge else None, live=False)

    edits = parse_edits(answer, set(paths))
    if not edits:
        console.print("[yellow]No edit blocks returned.[/] Raw response:")
        console.print(answer, markup=False)
        raise typer.Exit(1)

    # Compute + show diffs.
    new_contents = dict(contents)
    applied = 0
    for path, search, replace in edits:
        result, status = apply_edit(new_contents.get(path, ""), search, replace)
        if result is None:
            console.print(f"[yellow]skip {path}: {status}[/]")
            continue
        show_diff(path, new_contents[path], result)
        new_contents[path] = result
        applied += 1

    if applied == 0:
        console.print("[yellow]Nothing could be applied cleanly.[/]")
        raise typer.Exit(1)

    if not yes and not typer.confirm(f"\nApply {applied} change(s) to disk?"):
        console.print("Aborted. Nothing written.")
        raise typer.Exit()

    # Safety: checkpoint (git) or back up (.bak) before writing.
    changed = [p for p in paths if new_contents[p] != contents[p]]
    if in_git_repo():
        git_checkpoint(changed)
        undo = "git checkout -- " + " ".join(changed)
    else:
        for p in changed:
            Path(p + ".aidir.bak").write_text(contents[p])
        undo = "restore the .aidir.bak files"

    for p in changed:
        # atomic write: temp file then replace
        d = os.path.dirname(os.path.abspath(p)) or "."
        fd, tmp = tempfile.mkstemp(dir=d)
        with os.fdopen(fd, "w") as fh:
            fh.write(new_contents[p])
        os.replace(tmp, p)

    console.print(f"[green]Applied {applied} change(s) to {len(changed)} file(s).[/]")
    console.print(f"[dim]Review: git diff   ·   Undo: {undo}[/]")


@app.callback(invoke_without_command=True)
def _entry(ctx: typer.Context) -> None:
    """Run the interactive REPL when called with no subcommand."""
    if ctx.invoked_subcommand is None:
        from . import repl
        repl.run()


@app.command()
def chat() -> None:
    """Start the interactive REPL (streaming chat, council, slash-commands)."""
    from . import repl
    repl.run()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
