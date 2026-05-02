"""Declarative custom cloud provider profiles.

Provider profiles are JSON, not executable plugins. V1 supports
OpenAI-compatible providers only: a base URL, bearer-token auth, and either a
static model list or a basic OpenAI-style `/models` catalog.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from . import db

BUILTIN_PROVIDER_IDS = {"openai", "anthropic", "gemini", "ollama", "openrouter", "agentrouter"}
PROFILE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,200}$")
ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{2,80}$")
SUPPORTED_KINDS = {"openai_compatible"}
_CACHE_TTL_SECONDS = 300
_live_cache: dict[str, tuple[float, list[dict]]] = {}


class ProviderProfileError(ValueError):
    pass


def _stripped(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _default_env_name(provider_id: str) -> str:
    clean = re.sub(r"[^A-Z0-9]+", "_", provider_id.upper()).strip("_")
    return f"AIDIR_PROVIDER_{clean}_API_KEY"


def _validate_base_url(raw: Any) -> str:
    url = _stripped(raw).rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
        raise ProviderProfileError("base_url must be an http(s) origin/path without query or fragment")
    return url


def _normalize_model(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ProviderProfileError("models entries must be objects")
    model_id = _stripped(raw.get("id"))
    if not MODEL_ID_RE.match(model_id):
        raise ProviderProfileError(f"invalid model id: {model_id or '(blank)'}")
    label = _stripped(raw.get("label")) or model_id
    free = _bool(raw.get("free"), False)
    paid = _bool(raw.get("paid"), not free)
    if free and paid:
        raise ProviderProfileError(f"model {model_id} cannot be both free and paid")
    vision = _bool(raw.get("vision"), False)
    tools = _bool(raw.get("tools"), False)
    default_enabled = raw.get("default_enabled")
    if not isinstance(default_enabled, bool):
        default_enabled = bool(free and not vision)
    return {
        "id": model_id,
        "label": label,
        "upstream_provider": _stripped(raw.get("upstream_provider")) or None,
        "free": free,
        "paid": paid,
        "vision": vision,
        "tools": tools,
        "context_length": _int_or_none(raw.get("context_length")),
        "default_enabled": default_enabled,
    }


def normalize_profile(raw: Any, *, allow_builtin: bool = False) -> dict:
    if not isinstance(raw, dict):
        raise ProviderProfileError("profile must be a JSON object")
    version = raw.get("schema_version")
    if version != 1:
        raise ProviderProfileError("schema_version must be 1")
    provider_id = _stripped(raw.get("id")).lower()
    if not PROFILE_ID_RE.match(provider_id):
        raise ProviderProfileError("id must be lowercase letters, numbers, _ or -, starting with a letter")
    if not allow_builtin and provider_id in BUILTIN_PROVIDER_IDS:
        raise ProviderProfileError(f"{provider_id} is a built-in provider id")
    kind = _stripped(raw.get("kind"))
    if kind not in SUPPORTED_KINDS:
        raise ProviderProfileError("kind must be openai_compatible")
    label = _stripped(raw.get("label")) or provider_id
    base_url = _validate_base_url(raw.get("base_url"))

    auth = raw.get("auth") if isinstance(raw.get("auth"), dict) else {}
    auth_type = _stripped(auth.get("type")) or "bearer"
    if auth_type != "bearer":
        raise ProviderProfileError("auth.type must be bearer")
    env_name = _stripped(auth.get("env_name")) or _default_env_name(provider_id)
    if not ENV_RE.match(env_name):
        raise ProviderProfileError("auth.env_name must look like an environment variable name")
    auth_display_name = _stripped(auth.get("display_name")) or f"{label} API key"

    models_endpoint = _stripped(raw.get("models_endpoint"))
    if models_endpoint and not models_endpoint.startswith("/"):
        raise ProviderProfileError("models_endpoint must start with /")
    models = [_normalize_model(item) for item in (raw.get("models") or [])]
    if not models and not models_endpoint:
        raise ProviderProfileError("profile must include models or models_endpoint")

    hint = _stripped(raw.get("hint")) or f"{label} OpenAI-compatible provider profile."
    return {
        "schema_version": 1,
        "id": provider_id,
        "label": label,
        "kind": kind,
        "base_url": base_url,
        "auth": {"type": "bearer", "env_name": env_name, "display_name": auth_display_name},
        "models_endpoint": models_endpoint or None,
        "models": models,
        "hint": hint,
    }


def install_profile(raw: Any, *, allow_builtin: bool = False) -> dict:
    profile = normalize_profile(raw, allow_builtin=allow_builtin)
    db.set_provider_profile(profile["id"], profile["label"], json.dumps(profile, sort_keys=True))
    return profile


def delete_profile(provider_id: str) -> None:
    db.delete_provider_profile(provider_id)


def _decode(row: dict) -> dict | None:
    try:
        return normalize_profile(json.loads(row["profile_json"]), allow_builtin=True)
    except Exception:
        return None


def list_profiles() -> list[dict]:
    return [profile for row in db.list_provider_profiles() if (profile := _decode(row))]


def get_profile(provider_id: str) -> dict | None:
    row = db.get_provider_profile(provider_id)
    return _decode(row) if row else None


def env_name(provider_id: str) -> str | None:
    profile = get_profile(provider_id)
    return profile["auth"]["env_name"] if profile else None


def label(provider_id: str) -> str | None:
    profile = get_profile(provider_id)
    return profile["label"] if profile else None


def provider_metadata() -> dict[str, dict]:
    return {
        profile["id"]: {
            "label": profile["label"],
            "hint": profile["hint"],
            "env_name": profile["auth"]["env_name"],
            "custom": True,
        }
        for profile in list_profiles()
    }


def is_custom_model_id(model_id: str) -> bool:
    return model_id.startswith("custom/")


def split_model_id(model_id: str) -> tuple[str, str]:
    parts = model_id.split("/", 2)
    if len(parts) != 3 or parts[0] != "custom":
        raise ValueError("not a custom provider model id")
    return parts[1], parts[2]


def _model_row(profile: dict, model: dict) -> dict:
    tags = ["cloud", "gateway" if profile["kind"] == "openai_compatible" else "direct"]
    if model["free"]:
        tags.append("free")
    if model["paid"]:
        tags.append("paid")
    if model["tools"]:
        tags.append("tools")
    if model["vision"]:
        tags.append("vision")
    if (model.get("context_length") or 0) >= 100_000:
        tags.append("high-context")
    return {
        "id": f"custom/{profile['id']}/{model['id']}",
        "label": model["label"],
        "provider": profile["id"],
        "provider_label": profile["label"],
        "type": "cloud",
        "available": True,
        "chat": True,
        "free": model["free"],
        "paid": model["paid"],
        "vision": model["vision"],
        "tools": model["tools"],
        "context_length": model.get("context_length"),
        "upstream_provider": model.get("upstream_provider"),
        "route_tags": tags,
        "default_enabled": model["default_enabled"],
        "source": "provider-profile",
    }


async def _live_models(profile: dict, api_key: str, *, force: bool = False) -> list[dict]:
    endpoint = profile.get("models_endpoint")
    if not endpoint:
        return []
    cache_key = profile["id"]
    now = time.monotonic()
    cached = _live_cache.get(cache_key)
    if not force and cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    headers = {"Authorization": f"Bearer {api_key}"}
    url = urljoin(profile["base_url"].rstrip("/") + "/", endpoint.lstrip("/"))
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.get(url, headers=headers)
        res.raise_for_status()
        payload = res.json()
    raw_models = payload.get("data") if isinstance(payload, dict) else None
    rows: list[dict] = []
    if isinstance(raw_models, list):
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            model_id = _stripped(item.get("id"))
            if not MODEL_ID_RE.match(model_id):
                continue
            rows.append(_model_row(profile, _normalize_model({
                "id": model_id,
                "label": item.get("name") or item.get("label") or model_id,
                "paid": True,
                "default_enabled": False,
            })))
    _live_cache[cache_key] = (now, rows)
    return rows


async def list_models(keys: dict[str, str | None]) -> list[dict]:
    rows: list[dict] = []
    for profile in list_profiles():
        key = keys.get(profile["id"])
        if not key:
            continue
        rows.extend(_model_row(profile, model) for model in profile["models"])
        try:
            rows.extend(await _live_models(profile, key))
        except Exception:
            # The Dev smoke path should surface provider failures. Model listing
            # stays resilient so one bad custom profile does not hide others.
            pass
    rows.sort(key=lambda m: (m["paid"], not m["default_enabled"], m["provider"], m["label"].lower()))
    return rows


def resolve(model_id: str, api_key: str | None) -> dict:
    provider_id, upstream_id = split_model_id(model_id)
    profile = get_profile(provider_id)
    if not profile:
        raise ValueError(f"unknown custom provider '{provider_id}'")
    return {
        "model": f"openai/{upstream_id}",
        "api_base": profile["base_url"],
        **({"api_key": api_key} if api_key else {}),
    }
