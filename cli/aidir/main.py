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
import os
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
app.add_typer(memory_app, name="memory")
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
