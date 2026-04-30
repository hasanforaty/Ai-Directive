"""Curated agent-skill catalog.

This is intentionally not arbitrary GitHub import. Entries here are reviewed,
project-authored SKILL.md instruction packs with provenance metadata. Installing
one copies its markdown into `AIDIR_SKILLS_DIR`, where it becomes a normal local
skill loaded by `skills.py`.
"""

from dataclasses import dataclass
from pathlib import Path
import shutil

from . import config, skills

CATALOG_DIR = config.BACKEND_DIR / "skill_catalog"


@dataclass(frozen=True)
class SkillCatalogEntry:
    key: str
    name: str
    description: str
    category: str
    allowed_tools: list[str]
    arguments: list[str]
    source_url: str
    license: str
    note: str = ""

    @property
    def path(self) -> Path:
        return CATALOG_DIR / self.key / "SKILL.md"


CATALOG: list[SkillCatalogEntry] = [
    SkillCatalogEntry(
        key="security_review",
        name="Security review",
        description="Finds security bugs, unsafe data flow, and missing guardrails in a scoped change.",
        category="review",
        allowed_tools=["read_file", "list_dir"],
        arguments=["scope"],
        source_url="https://github.com/OWASP/CheatSheetSeries",
        license="Project-authored; inspired by common OSS security-review checklists",
        note="Read-only. Use before enabling mutating tools or merging sensitive backend changes.",
    ),
    SkillCatalogEntry(
        key="frontend_ui_review",
        name="Frontend UI review",
        description="Checks UI changes for responsive layout, accessible controls, and design-system consistency.",
        category="frontend",
        allowed_tools=["read_file", "list_dir"],
        arguments=["surface"],
        source_url="https://github.com/shadcn-ui/ui",
        license="Project-authored; inspired by common OSS frontend review workflows",
        note="Read-only. Pair with browser screenshots when a human/operator can run the UI.",
    ),
    SkillCatalogEntry(
        key="test_writer",
        name="Test writer",
        description="Adds or tightens focused tests for a changed behavior.",
        category="testing",
        allowed_tools=["read_file", "list_dir", "write_file", "run_command"],
        arguments=["behavior"],
        source_url="https://github.com/pytest-dev/pytest",
        license="Project-authored; inspired by common OSS testing workflows",
        note="Can write/run tests only when the agent has a workspace.",
    ),
    SkillCatalogEntry(
        key="research_synthesis",
        name="Research synthesis",
        description="Turns research notes into decisions, tradeoffs, and next actions.",
        category="research",
        allowed_tools=["read_file", "list_dir"],
        arguments=["topic"],
        source_url="https://github.com/danielmiessler/fabric",
        license="Project-authored; inspired by MIT prompt-pattern libraries",
        note="Read-only. Good for digesting research markdown before planning implementation.",
    ),
    SkillCatalogEntry(
        key="eval_designer",
        name="Eval designer",
        description="Designs verifiable eval tasks and negative controls for model-orchestration claims.",
        category="evals",
        allowed_tools=["read_file", "list_dir", "write_file"],
        arguments=["claim"],
        source_url="https://github.com/openai/evals",
        license="Project-authored; inspired by common OSS eval-design patterns",
        note="Use before changing model orchestration or claiming council/team quality wins.",
    ),
    SkillCatalogEntry(
        key="api_contract_review",
        name="API contract review",
        description="Reviews one API surface for backend/frontend/docs drift.",
        category="api",
        allowed_tools=["read_file", "list_dir", "write_file", "run_command"],
        arguments=["endpoint"],
        source_url="https://github.com/tiangolo/fastapi",
        license="Project-authored; inspired by API contract review workflows",
        note="Use after adding/changing endpoints, typed clients, or API docs.",
    ),
    SkillCatalogEntry(
        key="provider_route_audit",
        name="Provider route audit",
        description="Audits model provider routes, duplicate upstream models, and picker metadata.",
        category="providers",
        allowed_tools=["read_file", "list_dir"],
        arguments=["provider"],
        source_url="https://github.com/BerriAI/litellm",
        license="Project-authored; inspired by multi-provider gateway workflows",
        note="Read-only. Good before provider or model-picker changes.",
    ),
    SkillCatalogEntry(
        key="rag_ingestion_review",
        name="RAG ingestion review",
        description="Reviews Knowledge/RAG ingestion behavior and retrieval proof paths.",
        category="knowledge",
        allowed_tools=["read_file", "list_dir", "write_file", "run_command"],
        arguments=["source_type"],
        source_url="https://github.com/langchain-ai/langchain",
        license="Project-authored; inspired by common RAG review patterns",
        note="Use after adding file types, chunking changes, or citation changes.",
    ),
    SkillCatalogEntry(
        key="bug_repro",
        name="Bug reproduction",
        description="Turns a user-reported bug into a focused reproduction and verification plan.",
        category="debug",
        allowed_tools=["read_file", "list_dir", "write_file", "run_command"],
        arguments=["symptom"],
        source_url="https://github.com/pytest-dev/pytest",
        license="Project-authored; inspired by common OSS debugging workflows",
        note="Use before fixing unclear bugs or UI/backend behavior reports.",
    ),
]


def get(key: str) -> SkillCatalogEntry:
    for entry in CATALOG:
        if entry.key == key:
            return entry
    raise KeyError(key)


def installed_names() -> set[str]:
    return set(skills.REGISTRY)


def list_entries() -> list[dict]:
    installed = installed_names()
    out = []
    for entry in CATALOG:
        out.append({
            "key": entry.key,
            "name": entry.name,
            "description": entry.description,
            "category": entry.category,
            "allowed_tools": entry.allowed_tools,
            "arguments": entry.arguments,
            "source_url": entry.source_url,
            "license": entry.license,
            "note": entry.note,
            "installed": entry.key in installed,
        })
    return out


def install(key: str, *, target_dir: Path | None = None) -> dict[str, skills.Skill]:
    entry = get(key)
    if not entry.path.is_file():
        raise FileNotFoundError(f"catalog skill file missing: {entry.path}")
    dest_dir = target_dir or config.SKILLS_DIR
    dest = dest_dir / entry.key / "SKILL.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(entry.path, dest)
    return skills.reload(custom_dir=dest_dir)
