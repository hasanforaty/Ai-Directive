"""The interactive REPL — prompt-toolkit input loop tying the pieces together.

Launched by `aidir` (no args) or `aidir chat`. Input and streaming are
sequential (prompt → stream the reply → prompt again), so this stays plain
synchronous code: prompt-toolkit handles the line editing, rich handles the
live output. Ctrl-C cancels the current reply; Ctrl-D leaves.
"""

from __future__ import annotations

import re
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory

from . import backend, commands, render

_HISTORY = Path.home() / ".aidir_history"


class _Completer(Completer):
    """Completes /commands at line start, model ids after `/model `, and @paths."""

    def __init__(self, model_ids: list[str]):
        self.model_ids = model_ids

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        stripped = text.lstrip()
        if stripped.startswith("/") and " " not in stripped:
            for c in commands.COMMANDS:
                if c.startswith(stripped):
                    yield Completion(c, start_position=-len(stripped),
                                     display_meta=commands.COMMAND_META.get(c, ""))
            return
        if stripped.startswith("/model "):
            prefix = stripped[len("/model "):]
            for mid in self.model_ids:
                if prefix.lower() in mid.lower():
                    yield Completion(mid, start_position=-len(prefix))
            return
        word = document.get_word_before_cursor(pattern=re.compile(r"@[\w./~-]*"))
        if word.startswith("@"):
            frag = word[1:]
            base = Path(frag).expanduser()
            directory = base if base.is_dir() else base.parent
            try:
                for entry in sorted(directory.iterdir()):
                    name = str(entry) + ("/" if entry.is_dir() else "")
                    if name.startswith(frag) or str(entry.name).startswith(Path(frag).name):
                        yield Completion("@" + name, start_position=-len(word))
            except OSError:
                pass


def _prompt(session: commands.Session) -> HTML:
    tag = "" if session.pattern == "single_chat" else session.pattern.replace("_chat", "") + " "
    return HTML(f"<ansiblue>{tag}</ansiblue><ansimagenta>›</ansimagenta> ")


def _send(line: str, session: commands.Session) -> None:
    body, _files = commands.expand_files(line)
    session.messages.append({"role": "user", "content": body})
    is_panel = session.pattern in ("council", "debate")
    is_group = session.pattern == "group_chat"
    members = session.members or None if is_panel else None
    judge = session.judge or None if is_panel else None
    participants = session.members or None if is_group else None
    try:
        events = backend.stream_events(
            session.messages, session.model_id, session.pattern, members, judge, participants,
            use_memory=session.use_memory, memory_tags=session.memory_tags,
            memory_scope=session.memory_scope, memory_project_path=session.memory_project_path,
            compact_model=session.compact_model,
            allow_paid_compaction=session.allow_paid_compaction)
        final, canceled = render.render_stream(events, session.pattern)
    except backend.BackendError as exc:
        render.console.print(f"[red]{exc}[/]")
        session.messages.pop()                       # the turn didn't happen
        return
    if canceled or not final:
        session.messages.pop()                       # don't keep a partial/empty turn
        return
    session.messages.append({"role": "assistant", "content": final})


def run() -> None:
    console = render.console
    try:
        models = backend.available_models()
        model_id = backend.resolve_model(None, models)
    except backend.BackendError as exc:
        console.print(f"[red]{exc}[/]\n[dim]Start the app (and Ollama), then run `aidir` again.[/]")
        return

    session = commands.Session(model_id=model_id)
    pt = PromptSession(
        history=FileHistory(str(_HISTORY)),
        completer=_Completer([m["id"] for m in models]),
        complete_while_typing=True,        # pop the menu as you type (e.g. /he → /help)
        enable_open_in_editor=True,
        enable_history_search=True,
    )
    console.print(f"[bold]aidir[/] · {model_id} · [dim]/help for commands, Ctrl-D to quit[/]")

    while True:
        try:
            line = pt.prompt(_prompt(session))
        except KeyboardInterrupt:
            continue                                  # Ctrl-C at the prompt: fresh line
        except EOFError:
            break                                     # Ctrl-D: leave
        line = line.strip()
        if not line:
            continue
        if line.startswith("/"):
            if not commands.handle_command(line, session, console):
                break
            continue
        _send(line, session)

    console.print("[dim]bye[/]")
