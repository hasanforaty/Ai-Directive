"""Constrained structured output — the shared reliability layer.

Ask a model for JSON that conforms to a schema, then validate it and, on
failure, retry with the validation error fed back. This is what makes small
local models usable for workflows and agent tool calls: the plumbing is
guaranteed valid even when the model is imperfect.

Two entry points:
  * `complete_json` — get one schema-valid JSON value (workflow steps, council
    verdicts, planner output, and the agent's final *argument* fill).
  * `decide` — the agent's per-turn choice. **Reason-first**: the model reasons
    and names its tool in natural language (small models pick tools better in
    prose than when forced to emit a whole decision as constrained JSON), then
    `complete_json` fills *only* that tool's arguments against its schema. This
    is the research-backed split — constrain the arg-fill, not the reasoning.
"""

import base64
import json
import mimetypes
import re
from pathlib import Path

import json_repair
from jsonschema import ValidationError, validate

from . import model_runtime, security


def image_to_url(src: str) -> str:
    """Turn an image source into something LiteLLM accepts as an image_url.

    Pass through http(s) and existing data: URIs; read a local file path into a
    base64 data URI (works for Ollama vision models and cloud APIs alike).
    """
    if src.startswith(("http://", "https://", "data:")):
        return src
    p = Path(src).expanduser()
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def user_content(text: str, images: list[str] | None):
    """Build a chat user-message content: plain text, or multimodal if images."""
    if not images:
        return text
    parts: list[dict] = [{"type": "text", "text": text}]
    for src in images:
        parts.append({"type": "image_url", "image_url": {"url": image_to_url(src)}})
    return parts


def _extract_json(text: str):
    """Pull a JSON value out of a model response (tolerant of fences/prose/breakage)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    # Narrow to the outermost {...} or [...] and try strict parse again.
    candidate = text
    for open_c, close_c in (("{", "}"), ("[", "]")):
        i, j = text.find(open_c), text.rfind(close_c)
        if i != -1 and j > i:
            candidate = text[i:j + 1]
            try:
                return json.loads(candidate)
            except Exception:
                break
    # Last resort: repair the common small-model breakage (trailing commas,
    # single quotes, Python literals, truncated/unterminated structures) instead
    # of failing the whole turn. json_repair returns "" when nothing is parseable.
    repaired = json_repair.loads(candidate)
    if repaired == "":
        raise ValueError("no JSON found in response")
    return repaired


async def complete_json(
    model_id: str,
    instruction: str,
    input_data=None,
    output_schema: dict | None = None,
    max_retries: int = 2,
    images: list[str] | None = None,
) -> dict:
    """Return a JSON object from the model, validated against output_schema.

    If `images` is given (file paths / URLs / data URIs), they're attached to
    the user turn as a multimodal message for vision models.

    Raises ValueError if the model can't produce valid output after retries.
    """
    system = "You output ONLY a single JSON value — no prose, no markdown, no code fences."
    if output_schema:
        system += " It MUST conform to this JSON Schema:\n" + json.dumps(output_schema, indent=2)

    user = instruction
    if input_data is not None:
        user += "\n\nInput data:\n" + json.dumps(input_data, indent=2, default=str)

    messages = [{"role": "system", "content": system}, {"role": "user", "content": user_content(user, images)}]
    last_err = "unknown error"

    for _ in range(max_retries + 1):
        resp = await model_runtime.acompletion(
            model_id,
            messages=messages, stream=False, response_format={"type": "json_object"},
            # Deterministic: sampling noise only adds schema-retry round-trips here.
            temperature=0,
            timeout=180,
        )
        text = resp.choices[0].message.content or ""
        try:
            data = _extract_json(text)
        except Exception as exc:
            last_err = f"not valid JSON ({exc})"
        else:
            if not output_schema:
                return data
            try:
                validate(data, output_schema)
                return data
            except ValidationError as exc:
                last_err = f"schema mismatch: {exc.message}"
        # feed the failure back and try again
        messages.append({"role": "assistant", "content": text})
        messages.append({"role": "user", "content": f"That was invalid: {last_err}. Output only corrected JSON."})

    raise ValueError(f"model did not produce valid JSON after {max_retries + 1} attempts: {last_err}")


# --- reason-first tool selection (the agent's per-turn decision) -------------

_ACTION_RE = re.compile(r"action\s*:\s*[`'\"]?([a-zA-Z_][a-zA-Z0-9_]*)", re.IGNORECASE)


def _parse_action(text: str, valid: set[str]) -> tuple[str, str]:
    """Pull (thought, action) out of a free-form ReAct response.

    Prefer an explicit `Action: <tool>` line (use the LAST one — models often
    restate it after reasoning). Fall back to the first valid tool name that
    appears anywhere. Returns action="" when nothing recognisable is found so
    the agent loop's existing unknown-tool recovery can handle it. The thought
    is the reasoning with any trailing `Action:` line stripped.
    """
    action = ""
    matches = _ACTION_RE.findall(text)
    for cand in reversed(matches):           # last stated action wins
        if cand in valid:
            action = cand
            break
    if not action:                            # no explicit/valid Action line
        for name in valid:
            if re.search(rf"\b{re.escape(name)}\b", text):
                action = name
                break
    thought = _ACTION_RE.sub("", text).strip() or text.strip()
    return thought, action


async def decide(
    model_id: str,
    instruction: str,
    scratchpad: list[dict],
    schemas: dict[str, dict],
    max_retries: int = 2,
    tool_policy: str = "required",
) -> dict:
    """Pick the next agent action reason-first, then fill its args schema-constrained.

    `schemas` maps every selectable action name (tools + `finish`) to its JSON
    Schema. Returns `{thought, action, action_input}` — the same shape the agent
    loop consumes. Phase 1 reasons + names a tool in natural language (NOT
    JSON-constrained — that selection is more reliable in prose for small
    models); phase 2 reuses `complete_json` to fill ONLY the chosen tool's
    arguments. An unknown/empty action is returned verbatim so the caller's
    recovery path handles it; an arg-fill that can't be made valid degrades to
    `{}` (the caller validates and feeds the error back).

    Past tool observations are shown to the model through `security`'s
    spotlighting envelope so a poisoned tool result can't hijack the next
    decision (tool-output prompt injection).
    """
    valid = set(schemas)
    history = security.render_scratchpad(scratchpad)
    if tool_policy == "optional":
        policy = (
            "Tools are optional. If the task can be answered from the conversation, "
            "the task text, or the available-tool catalog itself, choose 'finish' immediately. "
            "Do not call a tool just because tools are enabled."
        )
    else:
        policy = "Use a tool from the allowed list, or 'finish' when the task is done."
    system = (
        "You are an autonomous agent that solves a task one step at a time.\n"
        "Think briefly about the single best next step. Then, on the FINAL line, "
        "name the one action to use exactly as:\nAction: <tool_name>\n"
        f"{policy}\n\n"
        + security.UNTRUSTED_TOOL_DIRECTIVE
    )
    user = instruction
    if history:
        user += "\n\n" + history + "\n\n" + security.CLOSING_REMINDER
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    resp = await model_runtime.acompletion(
        model_id, messages=messages, stream=False, temperature=0, timeout=180
    )
    text = resp.choices[0].message.content or ""
    thought, action = _parse_action(text, valid)

    schema = schemas.get(action)
    if not schema or not schema.get("properties"):
        return {"thought": thought, "action": action, "action_input": {}}

    # Arg-fill: the chosen tool's args may depend on what earlier observations
    # contained (a path, an id), so include the spotlighted history + directive.
    arg_instruction = f"You chose the tool '{action}'. Your reasoning:\n{thought}\n\n"
    if history:
        arg_instruction = f"{security.UNTRUSTED_TOOL_DIRECTIVE}\n\n{arg_instruction}{history}\n\n"
    arg_instruction += f"Produce ONLY the JSON arguments for '{action}', matching its schema."
    try:
        action_input = await complete_json(
            model_id, arg_instruction, None, schema, max_retries=max_retries,
        )
    except ValueError:
        action_input = {}     # caller validates → feeds the error back as an observation
    return {"thought": thought, "action": action, "action_input": action_input}
