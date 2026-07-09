"""Connection Control / API Gateway route primitives.

Phase 1 only owns durable connection records, token hashing, and audit rows.
Provider-compatible `/v1` execution endpoints are later phases and should build
on these helpers rather than storing plaintext tokens or ad-hoc route configs.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

from . import db

TOKEN_PREFIX = "aidir_"
TOKEN_HASH_PREFIX = "pbkdf2_sha256"
TOKEN_HASH_ITERATIONS = 120_000
_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{1,127}$")
_ALLOWED_API_STYLES = {"openai", "anthropic", "both"}
_ALLOWED_ROUTE_TYPES = {"chat", "council", "group", "workflow", "agent", "tts"}


class GatewayConfigError(ValueError):
    """Raised when a connection route definition is invalid."""


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def token_prefix(token: str) -> str:
    token = str(token or "")
    return token[:16] + "..." if len(token) > 20 else token


def hash_token(token: str) -> str:
    token = str(token or "")
    if not token.startswith(TOKEN_PREFIX) or len(token) < len(TOKEN_PREFIX) + 24:
        raise GatewayConfigError("gateway token has an invalid format")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", token.encode("utf-8"), salt, TOKEN_HASH_ITERATIONS)
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"{TOKEN_HASH_PREFIX}${TOKEN_HASH_ITERATIONS}${salt_b64}${digest_b64}"


def verify_token(token: str, encoded_hash: str) -> bool:
    try:
        prefix, iterations, salt_b64, digest_b64 = str(encoded_hash or "").split("$", 3)
        if prefix != TOKEN_HASH_PREFIX:
            return False
        salt = base64.urlsafe_b64decode(salt_b64 + "=" * (-len(salt_b64) % 4))
        expected = base64.urlsafe_b64decode(digest_b64 + "=" * (-len(digest_b64) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", str(token or "").encode("utf-8"), salt, int(iterations))
    except Exception:
        return False
    return hmac.compare_digest(actual, expected)


def validate_api_style(api_style: str) -> str:
    style = str(api_style or "").strip().lower()
    if style not in _ALLOWED_API_STYLES:
        raise GatewayConfigError("api_style must be openai, anthropic, or both")
    return style


def validate_route_type(route_type: str) -> str:
    route = str(route_type or "").strip().lower()
    if route not in _ALLOWED_ROUTE_TYPES:
        raise GatewayConfigError("route_type must be chat, council, group, workflow, agent, or tts")
    return route


def validate_model_alias(model_alias: str) -> str:
    alias = str(model_alias or "").strip()
    if not _ALIAS_RE.match(alias):
        raise GatewayConfigError(
            "model_alias must be 2-128 chars and contain only letters, numbers, _, ., :, or -"
        )
    return alias


def create_connection(*, name: str, api_style: str = "openai",
                      model_alias: str, route_type: str = "chat",
                      route_config: dict | None = None,
                      limits: dict | None = None,
                      enabled: bool = True) -> dict:
    """Create a connection and return `{connection, token}`.

    The plaintext token is returned once. Normal DB helpers only expose the
    display prefix and never return the token hash.
    """
    token = generate_token()
    connection = db.create_api_connection(
        name=str(name or "").strip() or "API connection",
        token_hash=hash_token(token),
        token_prefix=token_prefix(token),
        api_style=validate_api_style(api_style),
        model_alias=validate_model_alias(model_alias),
        route_type=validate_route_type(route_type),
        route_config=route_config or {},
        limits=limits or {},
        enabled=enabled,
    )
    return {"connection": connection, "token": token}


def rotate_connection_token(connection_id: int) -> dict:
    token = generate_token()
    connection = db.rotate_api_connection_token(
        connection_id,
        token_hash=hash_token(token),
        token_prefix=token_prefix(token),
    )
    if connection is None:
        raise GatewayConfigError("connection not found")
    return {"connection": connection, "token": token}


def authenticate_token(token: str, *, api_style: str | None = None,
                       model_alias: str | None = None) -> dict | None:
    requested_style = validate_api_style(api_style) if api_style else None
    for row in db.list_api_connection_auth_rows():
        if not row.get("enabled"):
            continue
        if requested_style and row.get("api_style") not in {requested_style, "both"}:
            continue
        if model_alias and row.get("model_alias") != model_alias:
            continue
        if verify_token(token, row.get("token_hash", "")):
            row.pop("token_hash", None)
            row["token_configured"] = bool(row.get("token_prefix"))
            return row
    return None


def record_event(connection: dict | None, *, status: str,
                 error: str | None = None, latency_ms: int | None = None,
                 usage: dict | None = None) -> dict:
    return db.add_api_connection_event(
        connection_id=connection.get("id") if connection else None,
        connection_name=connection.get("name") if connection else None,
        model_alias=connection.get("model_alias") if connection else None,
        route_type=connection.get("route_type") if connection else None,
        status=status,
        error=error,
        latency_ms=latency_ms,
        usage=usage or {},
    )
