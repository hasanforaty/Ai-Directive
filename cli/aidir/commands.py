"""Slash commands + session state for the REPL.

Kept free of prompt-toolkit so it stays pure and unit-testable; the REPL loop
(`repl.py`) owns the interactive input. Commands map to existing backend
endpoints only — no new orchestration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import approval_policy, backend, session_index

# Chat patterns set by slash commands (applied to typed messages).
_PATTERNS = {
    "/single": "single_chat",
    "/solo": "solo_performance",
    "/refine": "self_refine",
    "/council": "council",
    "/debate": "debate",
    "/group": "group_chat",
}

COMMANDS = [
    "/help", "/model", "/models", "/single", "/solo", "/refine", "/council", "/debate", "/group",
    "/agent", "/team", "/mode", "/workspace", "/tools",
    "/panel", "/members", "/memory", "/sessions", "/resume", "/approvals",
    "/context", "/compact", "/status", "/clear", "/quit", "/exit",
]

# Short descriptions shown beside each command in the autocomplete menu.
COMMAND_META = {
    "/help": "show commands",
    "/model": "set the active model",
    "/models": "list available models",
    "/single": "one model answers",
    "/solo": "one model simulates an inner panel",
    "/refine": "draft, critique, revise",
    "/council": "many models + a judge",
    "/debate": "members answer, critique, judge",
    "/group": "models converse in turn",
    "/agent": "run an agent on a goal (tools + approval)",
    "/team": "run the planner→coder→reviewer team on a goal",
    "/mode": "agent approval mode: auto | approve",
    "/workspace": "agent sandbox workspace: on | off",
    "/tools": "choose which tools the agent may use",
    "/panel": "choose council/group members (+ judge)",
    "/members": "choose council/group members (+ judge)",
    "/memory": "Second Mind memory: on/off/project/list/search/add/forget",
    "/sessions": "list locally remembered agent/team runs",
    "/resume": "resume/poll a known agent/team run id",
    "/approvals": "list or reset local approval policy",
    "/context": "show current prompt budget",
    "/compact": "compact the current chat context",
    "/status": "show current model / pattern / agent config",
    "/clear": "forget the conversation so far",
    "/quit": "leave",
    "/exit": "leave",
}

_AT = re.compile(r"@([\w./~-]+)")


@dataclass
class Session:
    """Everything the REPL remembers across turns."""
    model_id: str
    pattern: str = "single_chat"          # single_chat | council | group_chat
    members: list[str] = field(default_factory=list)   # council/group panel
    judge: str | None = None
    messages: list[dict] = field(default_factory=list)
    # agent config (for /agent and /team)
    agent_mode: str = "approve"           # approve | auto
    workspace: bool = False               # sandboxed build/run workspace
    tools: list[str] = field(default_factory=list)     # [] → backend default set
    use_memory: bool = False
    memory_scope: str = "app"
    memory_project_path: str | None = None
    memory_tags: list[str] = field(default_factory=list)
    compact_model: str | None = None
    allow_paid_compaction: bool = False


def expand_files(text: str) -> tuple[str, list[str]]:
    """Expand `@path` mentions: append each existing file's content to the message.

    Returns (message_body, attached_paths). The visible text is unchanged; the
    file bodies are appended so the model sees them. Non-existent `@tokens` are
    left alone (they might just be prose).
    """
    attached: list[tuple[str, str]] = []
    for m in _AT.finditer(text):
        p = Path(m.group(1)).expanduser()
        if p.is_file():
            attached.append((str(p), p.read_text(errors="replace")))
    body = text
    if attached:
        body += "\n\nReferenced files:" + "".join(
            f"\n\n--- {path} ---\n{content}" for path, content in attached)
    return body, [path for path, _ in attached]


def detect_project_path(start: Path | None = None) -> Path:
    """Find the nearest project root for CLI project memory.

    Prefer an existing `.aidir/memory` store, then `.aidir`, then `.git`; fall
    back to the current directory so `/memory project on` can create a project
    memory store for a new repo-like folder.
    """
    current = (start or Path.cwd()).resolve()
    candidates = [current, *current.parents]
    for marker in (Path(".aidir") / "memory", Path(".aidir"), Path(".git")):
        for path in candidates:
            if (path / marker).exists():
                return path
    return current


def handle_command(line: str, session: Session, console) -> bool:
    """Run a slash command. Returns False to quit the REPL, True to continue."""
    parts = line.split()
    cmd = parts[0].lower()
    arg = line[len(parts[0]):].strip()

    if cmd in ("/quit", "/exit", "/q"):
        return False
    if cmd in ("/help", "/?"):
        _help(console)
    elif cmd == "/models":
        _list_models(console)
    elif cmd == "/model":
        _set_model(arg, session, console)
    elif cmd in _PATTERNS:
        session.pattern = _PATTERNS[cmd]
        if session.pattern in ("council", "debate", "group_chat") and not session.members:
            configure_panel(session, console)
        console.print(f"[dim]pattern → {session.pattern}[/]")
    elif cmd in ("/agent", "/team"):
        from . import agent
        agent.run_agent(arg, session, console, team=(cmd == "/team"))
    elif cmd == "/resume":
        from . import agent
        agent.resume_agent(arg, console)
    elif cmd == "/mode":
        _set_mode(arg, session, console)
    elif cmd == "/workspace":
        _set_workspace(arg, session, console)
    elif cmd == "/tools":
        configure_tools(session, console)
    elif cmd in ("/panel", "/members"):
        configure_panel(session, console)
    elif cmd == "/memory":
        _memory_command(arg, session, console)
    elif cmd == "/sessions":
        _list_sessions(console)
    elif cmd == "/approvals":
        _approval_policy(arg, console)
    elif cmd == "/context":
        _context_status(session, console)
    elif cmd == "/compact":
        _compact_session(arg, session, console)
    elif cmd == "/status":
        _status(session, console)
    elif cmd == "/clear":
        session.messages.clear()
        console.print("[dim]conversation cleared[/]")
    else:
        console.print(f"[yellow]unknown command {cmd}[/] — /help for the list")
    return True


def _set_mode(arg: str, session: Session, console) -> None:
    if arg not in ("auto", "approve"):
        console.print("[yellow]usage:[/] /mode auto | approve   "
                      "[dim](approve gates writes/commands; auto runs free in the sandbox)[/]")
        return
    session.agent_mode = arg
    console.print(f"[dim]agent mode → {arg}[/]")


def _set_workspace(arg: str, session: Session, console) -> None:
    if arg not in ("on", "off"):
        console.print("[yellow]usage:[/] /workspace on | off   "
                      "[dim](on = sandboxed folder the agent can write/run in)[/]")
        return
    session.workspace = arg == "on"
    console.print(f"[dim]agent workspace → {arg}[/]")


def configure_tools(session: Session, console) -> None:
    """Interactively choose which tools the agent may use (builtin + MCP)."""
    try:
        specs = backend.list_tools()
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    names = [t["name"] for t in specs]
    chosen = _pick_many("Agent tools:", [{"id": n} for n in names], session.tools or names)
    session.tools = chosen
    console.print(f"[dim]agent tools → {', '.join(session.tools) or '(backend default)'}[/]")


def _help(console) -> None:
    console.print(
        "[bold]Chat[/]\n"
        "  /model [name]        set the active model (no name → pick from a list)\n"
        "  /models              list available models\n"
        "  /single /solo /refine /council /debate /group   how your next message is answered\n"
        "  /panel /members      choose council/debate/group members (+ judge)\n"
        "[bold]Agent[/]\n"
        "  /agent <goal>        run an agent (tools + step-by-step approval)\n"
        "  /team <goal>         run the planner→coder→reviewer team\n"
        "  /mode auto|approve   approve gates writes/commands; auto runs free\n"
        "  /workspace on|off    give the agent a sandboxed build/run folder\n"
        "  /tools               choose which tools the agent may use\n"
        "  /sessions            list recent agent/team runs remembered locally\n"
        "  /resume <sid>        poll a known run without starting a new one\n"
        "  /approvals [reset]   list or clear the local approval policy\n"
        "[bold]Session[/]\n"
        "  /memory on|off|tags <tags>   use Second Mind recall for chat\n"
        "  /memory list|search|add|forget|proposals|apply|reject\n"
        "  /context            show prompt budget for the current session\n"
        "  /compact [model]    summarize older turns now (paid models need explicit policy later)\n"
        "  /status   show config    ·   /clear   forget conversation\n"
        "  /help     this help      ·   /quit    leave\n"
        "[dim]Type a message to chat. @path includes a file. Ctrl-C cancels a reply/run.[/]")


def _list_models(console) -> None:
    try:
        models = backend.get_models()
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    for m in models:
        flag = "[green]●[/]" if m.get("available") else "[dim]○[/]"
        console.print(f"  {flag} {m['id']}  [dim]({m['type']})[/]")


def _memory_command(arg: str, session: Session, console) -> None:
    parts = arg.split(maxsplit=1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if sub == "on":
            session.use_memory = True
            console.print("[dim]memory recall → on[/]")
        elif sub == "off":
            session.use_memory = False
            console.print("[dim]memory recall → off[/]")
        elif sub == "app":
            session.memory_scope = "app"
            session.memory_project_path = None
            console.print("[dim]memory scope → app[/]")
        elif sub == "project":
            action, _, path_arg = rest.partition(" ")
            action = action.lower()
            if action in ("", "on"):
                project = Path(path_arg).expanduser().resolve() if path_arg else detect_project_path()
                session.use_memory = True
                session.memory_scope = "project"
                session.memory_project_path = str(project)
                console.print(f"[dim]memory scope → project ({project})[/]")
            elif action == "off":
                session.memory_scope = "app"
                session.memory_project_path = None
                console.print("[dim]memory scope → app[/]")
            else:
                console.print("[yellow]usage:[/] /memory project on [path]|off")
        elif sub == "tags":
            session.memory_tags = [t.strip().lower() for t in rest.split(",") if t.strip()]
            console.print(f"[dim]memory tags → {', '.join(session.memory_tags) or '(all)'}[/]")
        elif sub == "list":
            notes = backend.list_memory_notes(session.memory_scope, session.memory_project_path)
            if not notes:
                console.print("[dim]no memory notes[/]")
            for n in notes:
                console.print(f"[bold]{n['id']}[/] {n['title']} [dim]{', '.join(n.get('tags') or [])}[/]")
        elif sub == "search":
            if not rest:
                console.print("[yellow]usage:[/] /memory search <query>")
                return
            hits = backend.search_memory(rest, session.memory_tags, session.memory_scope, session.memory_project_path)
            if not hits:
                console.print("[dim]no memory matches[/]")
            for h in hits:
                console.print(f"[bold]{h['id']}[/] {h['title']} [dim]score={h.get('score')}[/]\n  {h.get('body', '')[:180]}")
        elif sub == "add":
            if "|" not in rest:
                console.print("[yellow]usage:[/] /memory add <title> | <body>")
                return
            title, body = [p.strip() for p in rest.split("|", 1)]
            note = backend.add_memory_note(
                title, body, session.memory_tags, session.memory_scope, session.memory_project_path
            )
            console.print(f"[green]saved[/] {note['id']} {note['title']}")
        elif sub == "forget":
            if not rest:
                console.print("[yellow]usage:[/] /memory forget <note_id>")
                return
            console.print("[green]deleted[/]" if backend.delete_memory_note(rest) else "[yellow]not found[/]")
        elif sub == "proposals":
            proposals = backend.list_memory_proposals()
            if not proposals:
                console.print("[dim]no pending memory proposals[/]")
            for p in proposals:
                payload = p.get("payload") or {}
                console.print(f"[bold]{p['id']}[/] {p['operation']} · {payload.get('title', '')} [dim]{p.get('reason') or ''}[/]")
        elif sub == "apply":
            if not rest.isdigit():
                console.print("[yellow]usage:[/] /memory apply <proposal_id>")
                return
            applied = backend.apply_memory_proposal(int(rest))
            console.print(f"[green]applied[/] {applied['note']['id']}")
        elif sub == "reject":
            if not rest.isdigit():
                console.print("[yellow]usage:[/] /memory reject <proposal_id>")
                return
            proposal = backend.reject_memory_proposal(int(rest))
            console.print(f"[dim]rejected proposal {proposal['id']}[/]")
        else:
            console.print(
                "[yellow]usage:[/] /memory on|off|app|project on [path]|project off|tags <a,b>|list|search <q>|"
                "add <title> | <body>|forget <id>|proposals|apply <id>|reject <id>"
            )
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")


def _list_sessions(console, limit: int = 12) -> None:
    loaded = session_index.load()
    if loaded.warning:
        console.print(f"[yellow]{loaded.warning}[/]")
    if not loaded.records:
        console.print("[dim]no agent sessions remembered yet[/]")
        return
    for rec in loaded.records[:limit]:
        kind = "team" if rec.team else "agent"
        status = rec.status or "unknown"
        tools = ",".join(rec.tools) if rec.tools else "backend default"
        console.print(
            f"[bold]{rec.sid}[/]  {status}  [dim]{kind} · {rec.updated_at} · "
            f"mode={rec.mode} · workspace={'on' if rec.workspace else 'off'} · "
            f"tools={tools}[/]\n"
            f"     {rec.summary}"
        )


def _approval_policy(arg: str, console) -> None:
    if arg == "reset":
        approval_policy.reset()
        console.print("[dim]approval policy reset[/]")
        return
    if arg:
        console.print("[yellow]usage:[/] /approvals [reset]")
        return
    loaded = approval_policy.load()
    if loaded.warning:
        console.print(f"[yellow]{loaded.warning}[/]")
    if not loaded.records:
        console.print(f"[dim]no approval policy rules saved at {approval_policy.policy_path()}[/]")
        return
    console.print(f"[dim]approval policy: {approval_policy.policy_path()}[/]")
    for rec in loaded.records:
        console.print(
            f"[bold]{rec.decision}[/]  {rec.action}  "
            f"[dim]boundary={rec.boundary} · updated {rec.updated_at}[/]"
        )


def _set_model(arg: str, session: Session, console) -> None:
    try:
        if arg:
            session.model_id = backend.resolve_model(arg)
        else:
            session.model_id = _pick_one(
                "Model:", backend.available_models(), session.model_id) or session.model_id
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    console.print(f"[dim]model → {session.model_id}[/]")


def configure_panel(session: Session, console) -> None:
    """Interactively choose council members + judge (falls back if no TTY)."""
    try:
        models = backend.available_models()
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    ids = [m["id"] for m in models]
    chosen = _pick_many("Members:", models, session.members or ids[:3])
    if not chosen:
        chosen = ids[:3]
    session.members = chosen
    session.judge = _pick_one("Judge:", models, session.judge or chosen[0]) or chosen[0]
    console.print(f"[dim]panel → {', '.join(session.members)}  ·  judge {session.judge}[/]")


def _status(session: Session, console) -> None:
    console.print(
        f"[bold]model[/]      {session.model_id}\n"
        f"[bold]pattern[/]    {session.pattern}\n"
        f"[bold]panel[/]      {', '.join(session.members) or '(default: first 3 local)'}\n"
        f"[bold]judge[/]      {session.judge or '(default: active model)'}\n"
        f"[bold]agent[/]      mode={session.agent_mode} · "
        f"workspace={'on' if session.workspace else 'off'} · "
        f"tools={', '.join(session.tools) or '(backend default)'}\n"
        f"[bold]memory[/]     {'on' if session.use_memory else 'off'}"
        f" · scope={session.memory_scope}"
        f"{' (' + session.memory_project_path + ')' if session.memory_project_path else ''}"
        f"{' · tags=' + ', '.join(session.memory_tags) if session.memory_tags else ''}\n"
        f"[bold]compact[/]    model={session.compact_model or 'auto'} · "
        f"paid={'allowed' if session.allow_paid_compaction else 'blocked'}\n"
        f"[bold]turns[/]      {len(session.messages)}")


def _context_status(session: Session, console) -> None:
    try:
        report = backend.context_preflight(
            session.messages or [{"role": "user", "content": ""}],
            session.model_id,
            compact_model=session.compact_model,
            allow_paid_compaction=session.allow_paid_compaction,
        )
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    console.print(
        f"[bold]context[/] {report.get('input_tokens_after', report.get('input_tokens_before'))}/"
        f"{report.get('budget_tokens')} input tokens · window {report.get('window_tokens')} · "
        f"reserve {report.get('response_reserve_tokens')} · "
        f"{'compacted' if report.get('compacted') else 'fits'}"
    )
    for warning in report.get("warnings") or []:
        console.print(f"[yellow]• {warning}[/]")


def _compact_session(arg: str, session: Session, console) -> None:
    if arg:
        session.compact_model = arg.strip()
    try:
        result = backend.context_compact(
            session.messages,
            session.model_id,
            compact_model=session.compact_model,
            allow_paid_compaction=session.allow_paid_compaction,
        )
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    session.messages = result.get("messages") or session.messages
    report = result.get("report") or {}
    manual = report.get("manual_compaction") or {}
    console.print(
        f"[green]compacted[/] {manual.get('summarized_messages', 0)} older message(s), "
        f"kept {manual.get('kept_messages', len(session.messages))}; "
        f"input {report.get('input_tokens_after', report.get('input_tokens_before'))}/"
        f"{report.get('budget_tokens')} tokens"
    )


# --- questionary pickers (lazy import so the module stays dependency-light) ---

def _pick_one(prompt: str, models: list[dict], default: str | None) -> str | None:
    try:
        import questionary
    except ImportError:
        return default
    choices = [m["id"] for m in models]
    if not choices:
        return default
    return questionary.select(
        prompt, choices=choices,
        default=default if default in choices else choices[0]).ask()


def _pick_many(prompt: str, models: list[dict], preselected: list[str]) -> list[str]:
    try:
        import questionary
    except ImportError:
        return preselected
    choices = [
        questionary.Choice(m["id"], checked=m["id"] in preselected) for m in models
    ]
    return questionary.checkbox(prompt, choices=choices).ask() or []
