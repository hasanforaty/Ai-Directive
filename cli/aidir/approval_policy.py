"""Local approval policy for CLI agent approvals.

The backend remains the source of truth for whether a tool call needs approval.
This file only remembers a small local preference for repeated CLI prompts.
"""

from __future__ import annotations

import json
import os
import platform
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal

ENV_PATH = "AIDIR_APPROVAL_POLICY"
Decision = Literal["allow", "ask", "deny"]

_VERSION = 1
_MAX_ACTION = 120
_MAX_TEXT = 4096
_BOUNDARIES = {"workspace", "no_workspace", "unknown"}
_DECISIONS = {"allow", "ask", "deny"}
_PERSISTABLE_ACTIONS = {"write_file", "run_command"}
_DANGEROUS_COMMAND_PATTERNS = [
    re.compile(r"(^|[;&|]\s*)sudo\b"),
    re.compile(r"\brm\s+[^;&|]*-[^\n;&|]*r[^\n;&|]*f[^\n;&|]*(/|~|\$HOME)(?:\s|$|[;&|])"),
    re.compile(r"\bmkfs(?:\.[\w-]+)?\b"),
    re.compile(r"\bdd\b[^;&|]*(\bof=/dev/|\bif=/dev/)"),
    re.compile(r"\bchmod\s+[^;&|]*-R[^;&|]*(777|a\+w)\s+(/|~|\$HOME)\b"),
    re.compile(r"\bchown\s+[^;&|]*-R[^;&|]*\s+(/|~|\$HOME)\b"),
    re.compile(r"(curl|wget)\b[^;&|]*(\||>)\s*(sh|bash)\b"),
    re.compile(r":\s*\(\s*\)\s*\{"),
]


@dataclass
class PolicyRecord:
    key: str
    action: str
    boundary: str
    decision: Decision
    updated_at: str


@dataclass
class LoadResult:
    records: list[PolicyRecord]
    warning: str | None = None


@dataclass
class Evaluation:
    decision: Decision
    record: PolicyRecord | None = None
    reason: str | None = None
    persistable: bool = False
    warning: str | None = None
    forced: bool = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def policy_path() -> Path:
    """Return the JSON policy path, overrideable for tests and scripts."""
    override = os.getenv(ENV_PATH)
    if override:
        return Path(override).expanduser()

    xdg = os.getenv("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "aidir" / "approval-policy.json"

    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "aidir" / "approval-policy.json"
    if system == "Windows":
        root = os.getenv("APPDATA")
        if root:
            return Path(root) / "aidir" / "approval-policy.json"
    return Path.home() / ".config" / "aidir" / "approval-policy.json"


def boundary_name(workspace: bool | None) -> str:
    if workspace is True:
        return "workspace"
    if workspace is False:
        return "no_workspace"
    return "unknown"


def policy_key(action: str | None, boundary: str) -> str | None:
    action = _clean_action(action)
    if not action or boundary not in _BOUNDARIES:
        return None
    return f"action={action}|boundary={boundary}"


def _clean_action(action: str | None) -> str | None:
    if not isinstance(action, str):
        return None
    action = action.strip()
    if not action or len(action) > _MAX_ACTION:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", action):
        return None
    return action


def _text(value: object) -> str | None:
    if not isinstance(value, str) or "\x00" in value:
        return None
    return value[:_MAX_TEXT]


def _path_crosses_boundary(path: str | None) -> bool:
    if not path:
        return False
    p = Path(path).expanduser()
    return p.is_absolute() or ".." in p.parts or path.startswith("~")


def _forced_deny_reason(action: str | None, args: object, boundary: str) -> str | None:
    if not isinstance(args, dict):
        return None
    if action == "write_file":
        path = _text(args.get("path"))
        if _path_crosses_boundary(path):
            return "write_file target crosses the workspace boundary"
    if action == "run_command":
        command = _text(args.get("command"))
        if command:
            for pattern in _DANGEROUS_COMMAND_PATTERNS:
                if pattern.search(command):
                    return "command matches the CLI dangerous-action deny set"
        if boundary != "workspace":
            return "run_command is only approvable when the CLI knows it is workspace-scoped"
    return None


def _is_persistable_allow(action: str | None, args: object, boundary: str) -> bool:
    if action not in _PERSISTABLE_ACTIONS:
        return False
    if boundary != "workspace":
        return False
    return _forced_deny_reason(action, args, boundary) is None


def _parse_record(raw: object) -> PolicyRecord | None:
    if not isinstance(raw, dict):
        return None
    action = _clean_action(raw.get("action"))
    boundary = str(raw.get("boundary") or "")
    decision = str(raw.get("decision") or "")
    if not action or boundary not in _BOUNDARIES or decision not in _DECISIONS:
        return None
    key = policy_key(action, boundary)
    if not key or raw.get("key") not in (None, key):
        return None
    return PolicyRecord(
        key=key,
        action=action,
        boundary=boundary,
        decision=decision,  # type: ignore[arg-type]
        updated_at=str(raw.get("updated_at") or _now()),
    )


def load(path: Path | None = None) -> LoadResult:
    path = path or policy_path()
    if not path.exists():
        return LoadResult([])
    try:
        raw = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return LoadResult([], f"approval policy at {path} is unreadable ({exc})")

    items = raw.get("rules") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return LoadResult([], f"approval policy at {path} has an unsupported format")
    records = [rec for item in items if (rec := _parse_record(item)) is not None]
    records.sort(key=lambda r: r.updated_at, reverse=True)
    return LoadResult(records)


def evaluate(action: str | None, args: object, *, workspace: bool | None,
             path: Path | None = None) -> Evaluation:
    """Return the local policy decision for a pending approval."""
    boundary = boundary_name(workspace)
    action = _clean_action(action)
    reason = _forced_deny_reason(action, args, boundary)
    if reason:
        return Evaluation("deny", reason=reason, forced=True)

    if not action:
        return Evaluation("ask", reason="unknown action", persistable=False)

    loaded = load(path)
    key = policy_key(action, boundary)
    rec = next((r for r in loaded.records if r.key == key), None) if key else None
    if rec:
        return Evaluation(
            rec.decision, record=rec, persistable=_is_persistable_allow(action, args, boundary),
            warning=loaded.warning,
        )
    return Evaluation(
        "ask", persistable=_is_persistable_allow(action, args, boundary), warning=loaded.warning,
    )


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


def _atomic_write(path: Path, records: list[PolicyRecord]) -> None:
    payload = {
        "version": _VERSION,
        "rules": [asdict(r) for r in sorted(records, key=lambda rec: rec.updated_at, reverse=True)],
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


def set_decision(action: str | None, *, workspace: bool | None, decision: Decision,
                 args: object | None = None, path: Path | None = None) -> str | None:
    """Persist a policy decision. Returns a warning when the decision is ignored."""
    boundary = boundary_name(workspace)
    action = _clean_action(action)
    if not action:
        return "approval policy was not saved because the action is unknown"
    if decision not in _DECISIONS:
        return f"approval policy decision {decision!r} is invalid"

    deny_reason = _forced_deny_reason(action, args or {}, boundary)
    if deny_reason and decision == "allow":
        return f"approval policy was not saved: {deny_reason}"
    if decision == "allow" and not _is_persistable_allow(action, args or {}, boundary):
        return "approval policy was not saved because this action is not safe to auto-approve"

    key = policy_key(action, boundary)
    if not key:
        return "approval policy was not saved because the policy key is invalid"

    target = path or policy_path()

    def write(result: LoadResult) -> None:
        by_key = {r.key: r for r in result.records}
        by_key[key] = PolicyRecord(
            key=key, action=action, boundary=boundary, decision=decision, updated_at=_now()
        )
        _atomic_write(target, list(by_key.values()))

    _locked(target, write)
    return None


def reset(path: Path | None = None) -> None:
    target = path or policy_path()

    def write(_result: LoadResult) -> None:
        _atomic_write(target, [])

    _locked(target, write)
