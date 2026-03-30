"""Quarantined GitHub import review for roles and skills.

This module fetches a single markdown file from GitHub/raw.githubusercontent.com,
validates it with the normal role/skill parsers, writes the exact candidate to a
local quarantine folder, and installs only from that quarantined candidate id.
It never clones a repository and never executes imported content.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlparse

import httpx

from . import config, skills, tools
from .agents import roles

ImportKind = Literal["role", "skill"]

MAX_IMPORT_BYTES = 200_000
ALLOWED_RAW_HOSTS = {"raw.githubusercontent.com"}
ALLOWED_GITHUB_HOSTS = {"github.com", "www.github.com"}


class ImportReviewError(ValueError):
    """A candidate could not be fetched, parsed, or installed safely."""


def _slug(value: str, *, fallback: str = "imported") -> str:
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", value.strip()).strip("._-").lower()
    return slug or fallback


def normalize_github_url(url: str) -> str:
    """Return a raw GitHub URL for a supported GitHub markdown URL."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise ImportReviewError("only https GitHub URLs are supported")
    host = parsed.netloc.lower()
    path = parsed.path
    if host in ALLOWED_RAW_HOSTS:
        if not path.endswith(".md"):
            raise ImportReviewError("import URL must point to a markdown file")
        return parsed.geturl()
    if host not in ALLOWED_GITHUB_HOSTS:
        raise ImportReviewError("only github.com and raw.githubusercontent.com URLs are supported")

    parts = [unquote(p) for p in path.split("/") if p]
    if len(parts) >= 5 and parts[2] == "blob" and parts[-1].endswith(".md"):
        owner, repo, branch = parts[0], parts[1], parts[3]
        file_path = "/".join(quote(p, safe="") for p in parts[4:])
        return f"https://raw.githubusercontent.com/{quote(owner, safe='')}/{quote(repo, safe='')}/{quote(branch, safe='')}/{file_path}"
    raise ImportReviewError("GitHub import URL must be a markdown blob URL or raw markdown URL")


async def fetch_candidate_text(url: str) -> tuple[str, str]:
    """Fetch a markdown candidate with strict size and status checks."""
    raw_url = normalize_github_url(url)
    async with httpx.AsyncClient(follow_redirects=True, timeout=10) as client:
        async with client.stream("GET", raw_url) as res:
            if res.status_code != 200:
                raise ImportReviewError(f"GitHub returned HTTP {res.status_code}")
            chunks: list[bytes] = []
            total = 0
            async for chunk in res.aiter_bytes():
                total += len(chunk)
                if total > MAX_IMPORT_BYTES:
                    raise ImportReviewError("candidate markdown is too large")
                chunks.append(chunk)
    text = b"".join(chunks).decode("utf-8")
    if not text.strip():
        raise ImportReviewError("candidate markdown is empty")
    return raw_url, text


def _candidate_paths(candidate_id: str) -> tuple[Path, Path, Path]:
    root = config.IMPORT_QUARANTINE_DIR / candidate_id
    return root, root / "candidate.md", root / "meta.json"


def _read_existing(kind: ImportKind, name: str) -> tuple[str | None, str | None]:
    if kind == "role":
        existing = roles.ROLES.get(name)
    else:
        existing = skills.REGISTRY.get(name)
    if not existing or not existing.source:
        return None, None
    path = Path(existing.source)
    try:
        return str(path), path.read_text(encoding="utf-8")
    except OSError:
        return str(path), None


def _diff(existing: str | None, candidate: str) -> str | None:
    if existing is None:
        return None
    lines = difflib.unified_diff(
        existing.splitlines(),
        candidate.splitlines(),
        fromfile="installed",
        tofile="candidate",
        lineterm="",
    )
    return "\n".join(lines)


def _warnings(kind: ImportKind, parsed: roles.Role | skills.Skill) -> list[str]:
    warnings = [
        "External GitHub imports are unreviewed. Read the full candidate before installing.",
        "License/provenance are not verified automatically.",
    ]
    allowed = set(tools.REGISTRY)
    tool_names = parsed.tools if kind == "role" else parsed.allowed_tools
    unknown = sorted(t for t in tool_names if t not in allowed)
    mutating = sorted(t for t in tool_names if tools.REGISTRY.get(t) and tools.REGISTRY[t].mutates)
    if unknown:
        warnings.append(f"Unknown tools will not work until implemented: {', '.join(unknown)}.")
    if mutating:
        warnings.append(f"Candidate can request mutating tools: {', '.join(mutating)}.")
    if kind == "skill" and not tool_names:
        warnings.append("Skill does not narrow tools; it can influence any tools the run already allowed.")
    return warnings


def _parse_candidate(kind: ImportKind, path: Path) -> roles.Role | skills.Skill:
    if kind == "role":
        return roles.load_role_file(path)
    return skills.load_skill_file(path)


def _summary(kind: ImportKind, parsed: roles.Role | skills.Skill) -> dict:
    if kind == "role":
        assert isinstance(parsed, roles.Role)
        return {
            "name": parsed.name,
            "description": parsed.description,
            "tools": parsed.tools,
            "model": parsed.model,
            "arguments": [],
        }
    assert isinstance(parsed, skills.Skill)
    return {
        "name": parsed.name,
        "description": parsed.description,
        "tools": parsed.allowed_tools,
        "model": None,
        "arguments": parsed.arguments,
    }


async def preview(kind: ImportKind, url: str) -> dict:
    raw_url, text = await fetch_candidate_text(url)
    digest = hashlib.sha256(f"{kind}\0{raw_url}\0{text}".encode("utf-8")).hexdigest()[:24]
    root, candidate_path, meta_path = _candidate_paths(digest)
    root.mkdir(parents=True, exist_ok=True)
    candidate_path.write_text(text, encoding="utf-8")

    try:
        parsed = _parse_candidate(kind, candidate_path)
    except Exception as exc:
        raise ImportReviewError(str(exc)) from exc

    summary = _summary(kind, parsed)
    existing_source, existing_text = _read_existing(kind, summary["name"])
    meta = {
        "id": digest,
        "kind": kind,
        "source_url": raw_url,
        "original_url": url,
        "name": summary["name"],
        "description": summary["description"],
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        **meta,
        "tools": summary["tools"],
        "arguments": summary["arguments"],
        "model": summary["model"],
        "body_chars": len(text),
        "quarantine_path": str(candidate_path),
        "existing_source": existing_source,
        "diff": _diff(existing_text, text),
        "warnings": _warnings(kind, parsed),
    }


def install(kind: ImportKind, candidate_id: str) -> dict:
    root, candidate_path, meta_path = _candidate_paths(candidate_id)
    if not candidate_path.is_file() or not meta_path.is_file():
        raise ImportReviewError("unknown or expired import candidate")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("kind") != kind:
        raise ImportReviewError("candidate kind does not match install request")
    parsed = _parse_candidate(kind, candidate_path)

    if kind == "role":
        assert isinstance(parsed, roles.Role)
        config.AGENT_ROLES_DIR.mkdir(parents=True, exist_ok=True)
        dest = config.AGENT_ROLES_DIR / f"{_slug(parsed.name)}.md"
        shutil.copyfile(candidate_path, dest)
        roles.reload_roles()
        return {"installed": True, "path": str(dest), "name": parsed.name}

    assert isinstance(parsed, skills.Skill)
    dest_dir = config.SKILLS_DIR / _slug(parsed.name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "SKILL.md"
    shutil.copyfile(candidate_path, dest)
    skills.reload()
    return {"installed": True, "path": str(dest), "name": parsed.name}
