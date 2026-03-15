"""Slash commands + session state for the REPL.

Kept free of prompt-toolkit so it stays pure and unit-testable; the REPL loop
(`repl.py`) owns the interactive input. Commands map to existing backend
endpoints only — no new orchestration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import backend

# pattern_id values the REPL can drive via /single, /council (Phase 1).
# /group and /team need the Phase-2 plumbing (participants / agent poll loop).
_PATTERNS = {"/single": "single_chat", "/council": "council"}
_PHASE2 = {"/group", "/team"}

COMMANDS = [
    "/help", "/model", "/models", "/single", "/council", "/group", "/team",
    "/panel", "/members", "/status", "/clear", "/quit", "/exit",
]

# Short descriptions shown beside each command in the autocomplete menu.
COMMAND_META = {
    "/help": "show commands",
    "/model": "set the active model",
    "/models": "list available models",
    "/single": "one model answers",
    "/council": "many models + a judge",
    "/group": "(arrives in Phase 2)",
    "/team": "(arrives in Phase 2)",
    "/panel": "choose council members + judge",
    "/members": "choose council members + judge",
    "/status": "show current model / pattern / panel",
    "/clear": "forget the conversation so far",
    "/quit": "leave",
    "/exit": "leave",
}

_AT = re.compile(r"@([\w./~-]+)")


@dataclass
class Session:
    """Everything the REPL remembers across turns."""
    model_id: str
    pattern: str = "single_chat"          # single_chat | council
    members: list[str] = field(default_factory=list)
    judge: str | None = None
    messages: list[dict] = field(default_factory=list)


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
        if session.pattern == "council" and not session.members:
            configure_panel(session, console)
        console.print(f"[dim]pattern → {session.pattern}[/]")
    elif cmd in _PHASE2:
        console.print(f"[yellow]{cmd[1:]} arrives in CLI Phase 2[/] "
                      "(needs the group/agent plumbing). Use /single or /council for now.")
    elif cmd in ("/panel", "/members"):
        configure_panel(session, console)
    elif cmd == "/status":
        _status(session, console)
    elif cmd == "/clear":
        session.messages.clear()
        console.print("[dim]conversation cleared[/]")
    else:
        console.print(f"[yellow]unknown command {cmd}[/] — /help for the list")
    return True


def _help(console) -> None:
    console.print(
        "[bold]Commands[/]\n"
        "  /model [name]     set the active model (no name → pick from a list)\n"
        "  /models           list available models\n"
        "  /single /council  switch how your next message is answered\n"
        "  /panel /members   choose council members + judge\n"
        "  /status           show the current model, pattern, panel\n"
        "  /clear            forget the conversation so far\n"
        "  /help  /quit      this help · leave\n"
        "[dim]Type a message to chat. @path includes a file. Ctrl-C cancels a reply.[/]")


def _list_models(console) -> None:
    try:
        models = backend.get_models()
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]")
        return
    for m in models:
        flag = "[green]●[/]" if m.get("available") else "[dim]○[/]"
        console.print(f"  {flag} {m['id']}  [dim]({m['type']})[/]")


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
    chosen = _pick_many("Council members:", models, session.members or ids[:3])
    if not chosen:
        chosen = ids[:3]
    session.members = chosen
    session.judge = _pick_one("Judge:", models, session.judge or chosen[0]) or chosen[0]
    console.print(f"[dim]panel → {', '.join(session.members)}  ·  judge {session.judge}[/]")


def _status(session: Session, console) -> None:
    console.print(
        f"[bold]model[/]   {session.model_id}\n"
        f"[bold]pattern[/] {session.pattern}\n"
        f"[bold]panel[/]   {', '.join(session.members) or '(default: first 3 local)'}\n"
        f"[bold]judge[/]   {session.judge or '(default: active model)'}\n"
        f"[bold]turns[/]   {len(session.messages)}")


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
