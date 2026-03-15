# aidir — terminal client

Chat and **safely edit code** in your current directory using your AI Directive
backend (local models or the council). Edits are always **diff-reviewed and
git-checkpointed** — never applied blind.

## Install

The app backend must be running (`./dev.sh` or the backend on `:8000`).

```bash
# install once as a global command you can run from any directory
uv tool install --editable /path/to/Ai-Directive/cli
#   → gives you `aidir` everywhere (--editable = code changes apply, no reinstall)

# if the shell can't find `aidir` afterwards, add uv's bin dir to PATH:
uv tool update-shell        # then restart the shell

# or run without installing (from the cli/ dir)
cd /path/to/Ai-Directive/cli && uv run aidir ...
```

Update or remove the global command later with `uv tool upgrade aidir-cli` /
`uv tool uninstall aidir-cli`. Point at a non-default backend with
`AIDIR_API=http://host:8000`.

## Use

### Interactive REPL (default)

```bash
aidir            # or: aidir chat
```

Drops you into a streaming chat. Type a message; the reply renders as live
markdown. `@path` inlines a file. `Ctrl-C` cancels a reply, `Ctrl-D` quits.
Type `/` and a menu of commands pops up as you type (arrow keys to pick, Enter to
accept). Slash commands:

```text
/model [name]     pick the active model (tab-completes)
/single /council  how the next message is answered (council = many models + judge)
/panel            choose council members + judge
/status           show the current model / pattern / panel
/clear  /help  /quit
```

(`/group` and `/team` arrive in Phase 2.) History persists in `~/.aidir_history`.

### One-shot commands (scripting)

```bash
aidir models                              # list available models

aidir ask "what does this file do?" app.py
aidir ask "explain monads" --council      # many models + a judge

# safe code edits — shows a diff, asks before writing, checkpoints git first
aidir edit "add type hints" utils.py
aidir edit "fix the off-by-one bug" loop.py --model qwen2.5-coder-7b:latest
aidir edit "refactor for readability" a.py b.py --yes   # skip the prompt
```

## Safety

- **Diff-first:** every change is shown as a colored diff; nothing is written
  until you confirm (or pass `--yes`).
- **Revertable:** in a git repo it checkpoints before editing — undo with
  `git checkout -- <files>`. Outside git it writes `<file>.aidir.bak` backups.
- **Atomic + verified:** edits use exact search/replace that must match the file
  uniquely (ambiguous or not-found edits are skipped, never guessed), and files
  are written via a temp file + rename so they're never left half-written.

Local 7–8B coder models are good but not perfect — the diff review is your
safety net. For tougher edits, try `--council`.
