"""Workflow planner tests — normalization + repair (mocked model)."""

from app import planner, structured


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
