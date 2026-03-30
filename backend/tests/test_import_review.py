from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, import_review, main, skills
from app.agents import roles


def test_normalize_github_url_accepts_blob_and_rejects_other_hosts():
    raw = import_review.normalize_github_url("https://github.com/acme/repo/blob/main/roles/reviewer.md")
    assert raw == "https://raw.githubusercontent.com/acme/repo/main/roles/reviewer.md"

    with pytest.raises(import_review.ImportReviewError, match="only github.com"):
        import_review.normalize_github_url("https://example.com/reviewer.md")


def test_role_import_preview_and_install_roundtrip(tmp_path: Path, monkeypatch):
    roles_dir = tmp_path / "roles"
    quarantine = tmp_path / "quarantine"
    monkeypatch.setattr(config, "AGENT_ROLES_DIR", roles_dir)
    monkeypatch.setattr(config, "IMPORT_QUARANTINE_DIR", quarantine)
    roles.reload_roles(custom_dir=roles_dir)

    async def fake_fetch(url: str):
        assert url == "https://github.com/acme/repo/blob/main/coder.md"
        return "https://raw.githubusercontent.com/acme/repo/main/coder.md", """---
name: github_coder
description: Codes from imported role.
tools:
  - read_file
  - write_file
---

You are imported from GitHub.
"""

    monkeypatch.setattr(import_review, "fetch_candidate_text", fake_fetch)

    try:
        client = TestClient(main.app)
        preview = client.post(
            "/api/agent/imports/preview",
            json={"kind": "role", "url": "https://github.com/acme/repo/blob/main/coder.md"},
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["kind"] == "role"
        assert body["name"] == "github_coder"
        assert body["tools"] == ["read_file", "write_file"]
        assert body["quarantine_path"].endswith("candidate.md")
        assert any("mutating tools" in warning for warning in body["warnings"])

        installed = client.post(
            "/api/agent/imports/install",
            json={"kind": "role", "candidate_id": body["id"]},
        )
        assert installed.status_code == 200
        assert (roles_dir / "github_coder.md").is_file()
        assert any(role["name"] == "github_coder" for role in installed.json()["roles"])
    finally:
        roles.reload_roles(custom_dir=tmp_path / "missing")


def test_skill_import_preview_and_install_roundtrip(tmp_path: Path, monkeypatch):
    skills_dir = tmp_path / "skills"
    quarantine = tmp_path / "quarantine"
    monkeypatch.setattr(config, "SKILLS_DIR", skills_dir)
    monkeypatch.setattr(config, "IMPORT_QUARANTINE_DIR", quarantine)
    skills.reload(custom_dir=skills_dir)

    async def fake_fetch(url: str):
        assert url == "https://raw.githubusercontent.com/acme/repo/main/SKILL.md"
        return url, """---
name: github_skill
description: Imported skill.
allowed_tools:
  - read_file
arguments:
  - scope
---

Inspect $scope.
"""

    monkeypatch.setattr(import_review, "fetch_candidate_text", fake_fetch)

    try:
        client = TestClient(main.app)
        preview = client.post(
            "/api/agent/imports/preview",
            json={"kind": "skill", "url": "https://raw.githubusercontent.com/acme/repo/main/SKILL.md"},
        )
        assert preview.status_code == 200
        body = preview.json()
        assert body["kind"] == "skill"
        assert body["arguments"] == ["scope"]
        assert body["diff"] is None

        installed = client.post(
            "/api/agent/imports/install",
            json={"kind": "skill", "candidate_id": body["id"]},
        )
        assert installed.status_code == 200
        assert (skills_dir / "github_skill" / "SKILL.md").is_file()
        assert any(skill["name"] == "github_skill" for skill in installed.json()["skills"])
    finally:
        skills.reload(custom_dir=tmp_path / "missing")
