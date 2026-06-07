"""Terminal rendering for the REPL — streaming markdown + council attribution.

Single chat streams as one live-updating Markdown block. Council streams each
member's answer into its own colored panel, with the judge's synthesis below —
the per-`source` events the backend already emits, finally shown (the old CLI
buffered them but only printed the final one).
"""

from __future__ import annotations

from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel

console = Console()

# Distinct colors cycled across council members (judge is always bold white).
_MEMBER_COLORS = ["cyan", "yellow", "blue", "magenta", "green", "bright_cyan"]


def render_stream(events, pattern: str, console: Console = console) -> tuple[str, bool]:
    """Consume the SSE event iterator, render it live, return (final_text, canceled).

    `final_text` is the judge's answer for council/debate, the joined transcript
    for a group chat, else the single model's. The caller stores it as the
    assistant turn (unless canceled via Ctrl-C). Council/debate and group render
    as per-source colored panels; only council/debate have a judge.
    """
    is_judged = pattern in ("council", "debate")
    is_multi = is_judged or pattern == "group_chat"
    by_source: dict[str, str] = {}
    errors: dict[str, str] = {}
    order: list[str] = []
    judge_id: str | None = None
    usage: dict | None = None

    def member_color(src: str) -> str:
        idx = order.index(src) if src in order else len(by_source)
        return _MEMBER_COLORS[idx % len(_MEMBER_COLORS)]

    def view():
        if not is_multi:
            text = errors.get(_only(by_source)) or _only_text(by_source)
            return Markdown(text or "…")
        blocks = []
        for src in order or [s for s in by_source if s != judge_id]:
            if src == judge_id:
                continue
            color = member_color(src)
            body = errors.get(src) or by_source.get(src, "…")
            blocks.append(Panel(Markdown(body), title=f"[{color}]{src}[/]", border_style=color))
        if judge_id and (judge_id in by_source or judge_id in errors):
            body = errors.get(judge_id) or by_source.get(judge_id, "…")
            blocks.append(Panel(Markdown(body), title="[bold]judge[/]", border_style="bold white"))
        return Group(*blocks) if blocks else Markdown("…")

    canceled = False
    with Live(view(), console=console, refresh_per_second=8, vertical_overflow="visible") as live:
        try:
            for ev in events:
                kind = ev.get("type")
                if kind == "token":
                    by_source[ev["source"]] = by_source.get(ev["source"], "") + ev["text"]
                elif kind == "status":
                    data = ev.get("data") or {}
                    if data.get("phase") in ("members", "debate_answers"):
                        order = data.get("members", order)
                        judge_id = data.get("judge", judge_id)
                    elif data.get("phase") == "critique" and ev.get("source") in by_source:
                        critique = str(data.get("critique") or "").strip()
                        if critique:
                            src = ev["source"]
                            by_source[src] = by_source.get(src, "") + f"\n\nCritique:\n{critique}"
                    elif data.get("phase") == "usage":
                        usage = data.get("usage")
                elif kind == "error":
                    errors[ev.get("source", "?")] = f"⚠ {ev.get('text', 'error')}"
                live.update(view())
        except KeyboardInterrupt:
            canceled = True
            live.update(view())

    if canceled:
        console.print("[dim]— canceled —[/]")
    elif usage:
        console.print(
            f"[dim]~{usage.get('total_tokens_est')} tokens "
            f"(in {usage.get('input_tokens_est')} · out {usage.get('output_tokens_est')}) "
            f"· {usage.get('duration_ms')}ms[/]"
        )
    if is_judged and judge_id:
        return by_source.get(judge_id, ""), canceled
    if pattern == "group_chat":
        transcript = "\n\n".join(f"{src}: {text}" for src, text in by_source.items() if text)
        return transcript, canceled
    return _only_text(by_source), canceled


def _only(d: dict[str, str]) -> str:
    return next(iter(d), "")


def _only_text(d: dict[str, str]) -> str:
    return next((v for v in d.values() if v), "")
