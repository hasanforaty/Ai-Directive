"""Curated agent-role catalog.

This is intentionally not arbitrary GitHub import. Entries here are reviewed,
project-authored markdown personas with provenance metadata. Installing one
copies its markdown into `AIDIR_AGENT_ROLES_DIR`, where it becomes a normal local
role loaded by `roles.py`.
"""

from dataclasses import dataclass
from pathlib import Path
import shutil

from .. import config
from . import roles

CATALOG_DIR = Path(__file__).resolve().parent / "role_catalog"


@dataclass(frozen=True)
class RoleCatalogEntry:
    key: str
    name: str
    description: str
    category: str
    tools: list[str]
    source_url: str
    license: str
    note: str = ""

    @property
    def path(self) -> Path:
        return CATALOG_DIR / f"{self.key}.md"


CATALOG: list[RoleCatalogEntry] = [
    RoleCatalogEntry(
        key="security_reviewer",
        name="Security reviewer",
        description="Reviews code for security bugs, unsafe data flows, and missing guardrails.",
        category="review",
        tools=["read_file", "list_dir"],
        source_url="https://github.com/modelcontextprotocol/servers",
        license="Project-authored; inspired by common OSS security-review role patterns",
        note="Read-only role. Good for agent delegation and team review passes.",
    ),
    RoleCatalogEntry(
        key="frontend_reviewer",
        name="Frontend reviewer",
        description="Checks UI code for layout, state, accessibility, and design-system issues.",
        category="frontend",
        tools=["read_file", "list_dir"],
        source_url="https://github.com/shadcn-ui/ui",
        license="Project-authored; inspired by common OSS frontend-review role patterns",
        note="Read-only role. Pair with browser verification when used by a human/operator.",
    ),
    RoleCatalogEntry(
        key="qa_debugger",
        name="QA debugger",
        description="Reproduces bugs, isolates likely causes, and proposes focused verification.",
        category="testing",
        tools=["read_file", "list_dir", "write_file", "run_command"],
        source_url="https://github.com/pytest-dev/pytest",
        license="Project-authored; inspired by common OSS QA/debug role patterns",
        note="Can write/run focused repro scripts in a workspace.",
    ),
    RoleCatalogEntry(
        key="docs_writer",
        name="Docs writer",
        description="Updates concise technical docs to match code behavior and API contracts.",
        category="docs",
        tools=["read_file", "list_dir", "write_file"],
        source_url="https://github.com/agents-md/agents.md",
        license="Project-authored; inspired by AGENTS.md-style repo guidance",
        note="Can edit docs when the agent has a workspace.",
    ),
    RoleCatalogEntry(
        key="prompt_engineer",
        name="Prompt engineer",
        description="Tightens prompts, tool descriptions, schemas, and role instructions for small models.",
        category="prompts",
        tools=["read_file", "list_dir", "write_file"],
        source_url="https://github.com/danielmiessler/fabric",
        license="Project-authored; inspired by MIT prompt-pattern libraries",
        note="Use for prompt hygiene passes before adding more agent machinery.",
    ),
    RoleCatalogEntry(
        key="product_reviewer",
        name="Product reviewer",
        description="Reviews workflows from a user-value, onboarding, and product clarity angle.",
        category="product",
        tools=["read_file", "list_dir"],
        source_url="https://github.com/open-webui/open-webui",
        license="Project-authored; inspired by OSS product-feedback workflows",
        note="Read-only role. Good for council/group perspective diversity.",
    ),
]


def get(key: str) -> RoleCatalogEntry:
    for entry in CATALOG:
        if entry.key == key:
            return entry
    raise KeyError(key)


def installed_names() -> set[str]:
    return set(roles.ROLES)


def list_entries() -> list[dict]:
    installed = installed_names()
    out = []
    for entry in CATALOG:
        out.append({
            "key": entry.key,
            "name": entry.name,
            "description": entry.description,
            "category": entry.category,
            "tools": entry.tools,
            "source_url": entry.source_url,
            "license": entry.license,
            "note": entry.note,
            "installed": entry.key in installed,
        })
    return out


def install(key: str, *, target_dir: Path | None = None) -> dict[str, roles.Role]:
    entry = get(key)
    if not entry.path.is_file():
        raise FileNotFoundError(f"catalog role file missing: {entry.path}")
    dest_dir = target_dir or config.AGENT_ROLES_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(entry.path, dest_dir / f"{entry.key}.md")
    return roles.reload_roles(custom_dir=dest_dir)
