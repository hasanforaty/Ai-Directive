"""Constrained structured output — the shared reliability layer.

Ask a model for JSON that conforms to a schema, then validate it and, on
failure, retry with the validation error fed back. This is what makes small
local models usable for workflows and (later) agent tool calls: the plumbing is
guaranteed valid even when the model is imperfect.
"""

import base64
import json
import mimetypes
import re
from pathlib import Path

import litellm
from jsonschema import ValidationError, validate

from . import registry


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
    """Pull a JSON value out of a model response (tolerant of fences/prose)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    # fall back to the outermost {...} or [...]
    for open_c, close_c in (("{", "}"), ("[", "]")):
        i, j = text.find(open_c), text.rfind(close_c)
        if i != -1 and j > i:
            return json.loads(text[i:j + 1])
    raise ValueError("no JSON found in response")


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
    params = registry.resolve(model_id)
    last_err = "unknown error"

    for _ in range(max_retries + 1):
        resp = await litellm.acompletion(
            messages=messages, stream=False, response_format={"type": "json_object"},
            timeout=180, **params,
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
