"""Small local JSON index of agent/team runs.

The backend owns the real run state. This file only remembers recent `sid`s so
the CLI can list and resume known runs across terminal sessions.
"""

from __future__ import annotations

import json
import os
import platform
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

ENV_PATH = "AIDIR_SESSION_INDEX"
_VERSION = 1
_MAX_SUMMARY = 90


@dataclass
class SessionRecord:
    sid: int
    created_at: str
    updated_at: str
    summary: str
    mode: str
    team: bool
    workspace: bool
    tools: list[str] = field(default_factory=list)
    status: str | None = None


@dataclass
class LoadResult:
    records: list[SessionRecord]
    warning: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def index_path() -> Path:
    """Return the JSON index path, overrideable in tests and scripts."""
    override = os.getenv(ENV_PATH)
    if override:
        return Path(override).expanduser()

    xdg = os.getenv("XDG_DATA_HOME")
    if xdg:
        return Path(xdg).expanduser() / "aidir" / "sessions.json"

    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "aidir" / "sessions.json"
    if system == "Windows":
        root = os.getenv("APPDATA")
        if root:
            return Path(root) / "aidir" / "sessions.json"
    return Path.home() / ".local" / "share" / "aidir" / "sessions.json"


def _summary(goal: str) -> str:
    one_line = " ".join(goal.split())
    if len(one_line) <= _MAX_SUMMARY:
        return one_line
    return one_line[: _MAX_SUMMARY - 3].rstrip() + "..."


def _parse_record(raw: object) -> SessionRecord | None:
    if not isinstance(raw, dict):
        return None
    try:
        sid = int(raw["sid"])
    except (KeyError, TypeError, ValueError):
        return None
    tools = raw.get("tools") or []
    if not isinstance(tools, list):
        tools = []
    return SessionRecord(
        sid=sid,
        created_at=str(raw.get("created_at") or raw.get("updated_at") or _now()),
        updated_at=str(raw.get("updated_at") or raw.get("created_at") or _now()),
        summary=str(raw.get("summary") or "(no prompt recorded)"),
        mode=str(raw.get("mode") or "approve"),
        team=bool(raw.get("team")),
        workspace=bool(raw.get("workspace")),
        tools=[str(t) for t in tools],
        status=str(raw["status"]) if raw.get("status") is not None else None,
    )


def load(path: Path | None = None) -> LoadResult:
    path = path or index_path()
    if not path.exists():
        return LoadResult([])
    try:
        raw = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return LoadResult([], f"session index at {path} is unreadable ({exc})")

    items = raw.get("sessions") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return LoadResult([], f"session index at {path} has an unsupported format")

    records = [rec for item in items if (rec := _parse_record(item)) is not None]
    records.sort(key=lambda r: r.updated_at, reverse=True)
    return LoadResult(records)


def get(sid: int, path: Path | None = None) -> SessionRecord | None:
    for rec in load(path).records:
        if rec.sid == sid:
            return rec
    return None


def _locked(path: Path, fn: Callable[[LoadResult], None]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a+") as lock:
        try:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        fn(load(path))
        try:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass


def _atomic_write(path: Path, records: list[SessionRecord]) -> None:
    payload = {
        "version": _VERSION,
        "sessions": [asdict(r) for r in sorted(records, key=lambda rec: rec.updated_at, reverse=True)],
    }
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def record_started(sid: int, goal: str, *, mode: str, team: bool, workspace: bool,
                   tools: list[str], status: str | None) -> None:
    """Add or update a run when `/api/agent/run` returns its `sid`."""
    path = index_path()

    def write(result: LoadResult) -> None:
        now = _now()
        by_sid = {r.sid: r for r in result.records}
        existing = by_sid.get(sid)
        by_sid[sid] = SessionRecord(
            sid=sid,
            created_at=existing.created_at if existing else now,
            updated_at=now,
            summary=_summary(goal) or "(empty goal)",
            mode=mode,
            team=team,
            workspace=workspace,
            tools=list(tools),
            status=status,
        )
        _atomic_write(path, list(by_sid.values()))

    _locked(path, write)


def update_status(sid: int, status: str | None) -> None:
    """Refresh the locally known status. Unknown ids are ignored."""
    path = index_path()

    def write(result: LoadResult) -> None:
        changed = False
        for rec in result.records:
            if rec.sid == sid:
                rec.status = status
                rec.updated_at = _now()
                changed = True
                break
        if changed:
            _atomic_write(path, result.records)

    _locked(path, write)
