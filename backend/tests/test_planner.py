"""Workflow planner tests — normalization + repair (mocked model)."""

from app import db, planner, structured


def test_normalize_snaps_bad_model_and_drops_junk():
    wf = {"name": "t", "steps": [
        {"type": "ai", "config": {"model_id": "bogus", "instruction": "x"}},
        {"type": "tool", "config": {"tool": "evil", "params": {}}},      # unknown tool → dropped
        {"type": "frobnicate", "config": {}},                            # unknown type → dropped
        {"type": "code", "config": {"source": "def run(d): return d"}},
        {"type": "code", "config": {}},                                  # no source → dropped
    ]}
    steps = planner._normalize(wf, "ollama/real", ["ollama/real"])
    assert [s["type"] for s in steps] == ["ai", "code"]
    assert steps[0]["config"]["model_id"] == "ollama/real"  # snapped to a real id
    assert steps[1]["config"]["generated_by"] == "ai_planner"


def test_normalize_marks_nested_generated_code_steps():
    wf = {"name": "t", "steps": [
        {
            "type": "map",
            "config": {
                "over": "items",
                "step": {
                    "type": "code",
                    "config": {"source": "def run(data):\n    return data"},
                },
            },
        },
    ]}
    steps = planner._normalize(wf, "ollama/real", ["ollama/real"])
    assert steps[0]["config"]["step"]["config"]["generated_by"] == "ai_planner"


def test_normalize_moves_misplaced_schemas_to_step_contracts():
    input_schema = {"type": "object", "properties": {"topic": {"type": "string"}}}
    output_schema = {"type": "object", "properties": {"summary": {"type": "string"}}}
    wf = {"name": "t", "steps": [
        {
            "type": "ai",
            "config": {
                "model_id": "ollama/real",
                "instruction": "summarize",
                "input_schema": input_schema,
                "output_schema": output_schema,
            },
        },
    ]}
    steps = planner._normalize(wf, "ollama/real", ["ollama/real"])
    assert steps[0]["input_schema"] == input_schema
    assert steps[0]["output_schema"] == output_schema
    assert "input_schema" not in steps[0]["config"]
    assert "output_schema" not in steps[0]["config"]


def test_normalize_preserves_nested_map_step_schemas():
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}}}
    output_schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    wf = {"name": "t", "steps": [
        {
            "type": "map",
            "config": {
                "over": "files",
                "step": {
                    "type": "code",
                    "config": {
                        "source": "def run(data):\n    return {'ok': True}",
                        "input_schema": input_schema,
                    },
                    "output_schema": output_schema,
                },
            },
        },
    ]}
    steps = planner._normalize(wf, "ollama/real", ["ollama/real"])
    sub = steps[0]["config"]["step"]
    assert sub["input_schema"] == input_schema
    assert sub["output_schema"] == output_schema
    assert "input_schema" not in sub["config"]


def test_normalize_council_defaults_judge():
    wf = {"name": "t", "steps": [
        {"type": "council", "config": {"members": ["x", "ollama/real"], "instruction": "q"}},
    ]}
    steps = planner._normalize(wf, "ollama/real", ["ollama/real"])
    assert steps[0]["config"]["members"] == ["ollama/real"]   # bad member filtered
    assert steps[0]["config"]["judge"] == "ollama/real"       # judge defaulted


async def test_plan_workflow_repairs_then_succeeds(monkeypatch):
    calls = {"i": 0}

    async def fake(model, instruction, data=None, schema=None, **k):
        calls["i"] += 1
        if calls["i"] == 1:
            return {"name": "bad", "steps": [{"type": "nope", "config": {}}]}  # no usable steps
        return {"name": "good", "steps": [{"type": "ai", "config": {"model_id": "m", "instruction": "go"}}]}

    monkeypatch.setattr(structured, "complete_json", fake)
    out = await planner.plan_workflow("do a thing", "m", ["m"])
    assert out["name"] == "good" and out["steps"][0]["type"] == "ai"
    assert calls["i"] == 2  # repaired once


async def test_plan_workflow_prompt_prefers_input_and_output_schemas(monkeypatch):
    seen = {}

    async def fake(model, instruction, data=None, schema=None, **k):
        seen["instruction"] = instruction
        seen["schema"] = schema
        return {
            "name": "typed",
            "steps": [{
                "type": "ai",
                "config": {"model_id": "m", "instruction": "go"},
                "input_schema": {"type": "object"},
                "output_schema": {"type": "object"},
            }],
        }

    monkeypatch.setattr(structured, "complete_json", fake)
    out = await planner.plan_workflow("do a typed thing", "m", ["m"])
    assert "input_schema" in seen["instruction"]
    assert "output_schema" in seen["instruction"]
    assert "Do not put input_schema or output_schema inside config" in seen["instruction"]
    assert "input_schema" in seen["schema"]["properties"]["steps"]["items"]["properties"]
    assert "output_schema" in seen["schema"]["properties"]["steps"]["items"]["properties"]
    assert out["steps"][0]["input_schema"] == {"type": "object"}
    assert out["steps"][0]["output_schema"] == {"type": "object"}


def test_workflow_step_input_and_output_schemas_survive_save_load(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "workflow-schema.db")
    db.init_db()
    wf = db.create_workflow("typed")
    input_schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    output_schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    db.set_steps(wf["id"], [{
        "type": "ai",
        "label": "answer",
        "config": {"model_id": "m", "instruction": "answer"},
        "input_schema": input_schema,
        "output_schema": output_schema,
    }])

    loaded = db.get_workflow(wf["id"])
    assert loaded["steps"][0]["input_schema"] == input_schema
    assert loaded["steps"][0]["output_schema"] == output_schema
