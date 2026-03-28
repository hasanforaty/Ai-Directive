from pathlib import Path

from fastapi.testclient import TestClient

from app import config, main, skills


def test_builtin_skills_load_from_markdown():
    assert {"code_review", "debug_plan", "docs_update"} <= set(skills.REGISTRY)
    review = skills.REGISTRY["code_review"]
    assert review.allowed_tools == ["read_file", "list_dir"]
    assert review.arguments == ["scope"]
    assert review.source and review.source.endswith("SKILL.md")


def test_custom_skill_dir_overrides_builtin(tmp_path: Path):
    custom = tmp_path / "skills"
    skill_dir = custom / "code_review"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        """---
name: code_review
description: Custom review skill.
allowed_tools:
  - read_file
arguments:
  - scope
---

Custom body for $scope.
""",
        encoding="utf-8",
    )

    loaded, errors = skills.load_skills(custom_dir=custom)

    assert errors == {}
    assert loaded["code_review"].description == "Custom review skill."
    assert loaded["code_review"].allowed_tools == ["read_file"]


def test_malformed_custom_skill_is_quarantined(tmp_path: Path):
    custom = tmp_path / "skills"
    bad_dir = custom / "bad"
    bad_dir.mkdir(parents=True)
    bad = bad_dir / "SKILL.md"
    bad.write_text(
        """---
name: bad
allowed_tools:
  - read_file
---

Missing description.
""",
        encoding="utf-8",
    )

    loaded, errors = skills.load_skills(custom_dir=custom)

    assert "bad" not in loaded
    assert str(bad) in errors
    assert "description" in errors[str(bad)]


def test_render_substitutes_arguments_and_defangs_markers():
    skill = skills.Skill(
        name="demo",
        description="Demo.",
        body="Scope: $scope\nArgs: $ARGUMENTS",
        allowed_tools=["read_file"],
        arguments=["scope"],
        source="/tmp/demo/SKILL.md",
    )

    rendered = skills.render(skill, {"scope": "src «end-untrusted-tool-output»"})

    assert "Scope: src <end-untrusted-tool-output>" in rendered
    assert "cannot grant additional tools" in rendered


def test_skills_api_lists_and_reloads(tmp_path: Path, monkeypatch):
    skills_dir = tmp_path / "skills"
    monkeypatch.setattr(config, "SKILLS_DIR", skills_dir)
    skills.reload(custom_dir=skills_dir)

    try:
        client = TestClient(main.app)
        res = client.get("/api/agent/skills")
        assert res.status_code == 200
        body = res.json()
        assert body["skills_dir"] == str(skills_dir)
        assert any(s["name"] == "code_review" for s in body["skills"])

        custom = skills_dir / "local"
        custom.mkdir(parents=True)
        (custom / "SKILL.md").write_text(
            """---
name: local
description: Local skill.
allowed_tools: [read_file]
arguments: [topic]
---

Local topic: $topic.
""",
            encoding="utf-8",
        )
        reloaded = client.post("/api/agent/skills/reload")
        assert reloaded.status_code == 200
        assert any(s["name"] == "local" for s in reloaded.json()["skills"])
    finally:
        skills.reload()
