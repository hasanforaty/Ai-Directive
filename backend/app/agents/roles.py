"""Agent role presets for delegation (multi-agent Phase A).

A role is a system-prompt + an allowed tool set. A lead agent delegates a
sub-goal to a role via the `delegate` tool; the sub-agent runs its own ReAct
loop in the SAME workspace and returns its answer. Roles let one model play
focused parts (plan, code, review, test) without us hard-wiring a fixed team —
that structured team is Phase B (patterns/team.py).

Roles are file-backed personas: built-ins live in `agents/personas/*.md`, and
the optional `AIDIR_AGENT_ROLES_DIR` directory can override/add local roles.
Each file is frontmatter + body, matching the existing Role dataclass:

---
name: reviewer
description: Read code and report problems. Read-only; does not modify files.
tools:
  - read_file
  - list_dir
model: ollama/qwen2.5-coder:7b
---

Body text becomes the role's system prompt.
"""

from dataclasses import dataclass, field
from pathlib import Path

from .. import config


@dataclass
class Role:
    name: str
    description: str                 # shown to the lead so it knows when to delegate here
    system: str                      # prepended to the sub-agent's goal
    tools: list[str] = field(default_factory=list)
    model: str | None = None         # optional per-role model override
    source: str | None = None        # markdown file path, for debugging/listing


BUILTIN_ROLES_DIR = Path(__file__).resolve().parent / "personas"
ROLE_LOAD_ERRORS: dict[str, str] = {}


class RoleLoadError(ValueError):
    """A role markdown file could not be parsed or validated."""


def _split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---\n"):
        raise RoleLoadError("missing frontmatter block")
    end = text.find("\n---", 4)
    if end == -1:
        raise RoleLoadError("unterminated frontmatter block")
    return text[4:end].strip(), text[end + 4:].strip()


def _parse_scalar(value: str) -> str:
    value = value.strip()
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    return value


def _parse_frontmatter(raw: str) -> dict:
    """Parse the tiny YAML subset we use for role files.

    Supported shapes are `key: value` and block lists:

        tools:
          - read_file
          - list_dir

    This keeps role loading dependency-free and predictable.
    """
    data: dict[str, object] = {}
    current_list: str | None = None
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("  - ") or line.startswith("- "):
            if not current_list:
                raise RoleLoadError(f"list item without a key: {line.strip()}")
            data.setdefault(current_list, [])
            assert isinstance(data[current_list], list)
            data[current_list].append(_parse_scalar(line.split("-", 1)[1]))
            continue
        if ":" not in line:
            raise RoleLoadError(f"invalid frontmatter line: {line.strip()}")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise RoleLoadError("empty frontmatter key")
        current_list = None
        if value == "":
            data[key] = []
            current_list = key
        elif value.startswith("[") and value.endswith("]"):
            items = [v.strip() for v in value[1:-1].split(",") if v.strip()]
            data[key] = [_parse_scalar(v) for v in items]
        else:
            data[key] = _parse_scalar(value)
    return data


def load_role_file(path: Path) -> Role:
    frontmatter, body = _split_frontmatter(path.read_text(encoding="utf-8"))
    meta = _parse_frontmatter(frontmatter)
    name = meta.get("name")
    description = meta.get("description")
    tools = meta.get("tools", [])
    model = meta.get("model")
    if not isinstance(name, str) or not name.strip():
        raise RoleLoadError("frontmatter field `name` must be a non-empty string")
    if not isinstance(description, str) or not description.strip():
        raise RoleLoadError("frontmatter field `description` must be a non-empty string")
    if not isinstance(tools, list) or not all(isinstance(t, str) and t.strip() for t in tools):
        raise RoleLoadError("frontmatter field `tools` must be a list of strings")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise RoleLoadError("frontmatter field `model` must be a string when present")
    if not body:
        raise RoleLoadError("role body must not be empty")
    return Role(
        name=name.strip(),
        description=description.strip(),
        system=body,
        tools=[t.strip() for t in tools],
        model=model.strip() if isinstance(model, str) and model.strip() else None,
        source=str(path),
    )


def load_roles(*, custom_dir: Path | None = None) -> tuple[dict[str, Role], dict[str, str]]:
    """Load built-in roles plus optional local overrides.

    Built-ins are strict: a broken checked-in persona should fail fast. Custom
    files are quarantined into `errors` so one bad local role does not break app
    startup.
    """
    roles: dict[str, Role] = {}
    errors: dict[str, str] = {}

    for path in sorted(BUILTIN_ROLES_DIR.glob("*.md")):
        role = load_role_file(path)
        roles[role.name] = role

    local_dir = custom_dir if custom_dir is not None else config.AGENT_ROLES_DIR
    if local_dir.is_dir():
        for path in sorted(local_dir.glob("*.md")):
            try:
                role = load_role_file(path)
            except Exception as exc:
                errors[str(path)] = str(exc)
                continue
            roles[role.name] = role

    return roles, errors


ROLES, ROLE_LOAD_ERRORS = load_roles()


def reload_roles(*, custom_dir: Path | None = None) -> dict[str, Role]:
    """Reload role files, primarily for tests and future UI reload hooks."""
    global ROLES, ROLE_LOAD_ERRORS
    ROLES, ROLE_LOAD_ERRORS = load_roles(custom_dir=custom_dir)
    return ROLES


def role_catalog() -> str:
    """A short menu of roles for the lead agent's prompt."""
    return "\n".join(f"  - {r.name}: {r.description}" for r in ROLES.values())
