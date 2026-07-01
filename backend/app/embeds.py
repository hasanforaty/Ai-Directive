"""Public embedded-chat keys bound to Connection Control routes.

Embed keys are intentionally separate from gateway tokens. A browser widget gets
an `embed_...` public key that can call only its configured route, while the
underlying gateway token remains private to AI Directive.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from urllib.parse import urlparse

from . import db

TOKEN_PREFIX = "embed_"
TOKEN_HASH_PREFIX = "pbkdf2_sha256"
TOKEN_HASH_ITERATIONS = 120_000


class EmbedConfigError(ValueError):
    """Raised when an embedded chat definition is invalid."""


def generate_key() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def key_prefix(key: str) -> str:
    key = str(key or "")
    return key[:16] + "..." if len(key) > 20 else key


def hash_key(key: str) -> str:
    key = str(key or "")
    if not key.startswith(TOKEN_PREFIX) or len(key) < len(TOKEN_PREFIX) + 24:
        raise EmbedConfigError("embed key has an invalid format")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", key.encode("utf-8"), salt, TOKEN_HASH_ITERATIONS)
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"{TOKEN_HASH_PREFIX}${TOKEN_HASH_ITERATIONS}${salt_b64}${digest_b64}"


def verify_key(key: str, encoded_hash: str) -> bool:
    try:
        prefix, iterations, salt_b64, digest_b64 = str(encoded_hash or "").split("$", 3)
        if prefix != TOKEN_HASH_PREFIX:
            return False
        salt = base64.urlsafe_b64decode(salt_b64 + "=" * (-len(salt_b64) % 4))
        expected = base64.urlsafe_b64decode(digest_b64 + "=" * (-len(digest_b64) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", str(key or "").encode("utf-8"), salt, int(iterations))
    except Exception:
        return False
    return hmac.compare_digest(actual, expected)


def validate_origins(origins: list[str] | None) -> list[str]:
    out: list[str] = []
    for raw in origins or []:
        origin = str(raw or "").strip().rstrip("/")
        if not origin:
            continue
        parsed = urlparse(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EmbedConfigError("allowed origins must be http(s) origins like https://example.com")
        normalized = f"{parsed.scheme}://{parsed.netloc}"
        if normalized not in out:
            out.append(normalized)
    return out


def create_chat(*, name: str, connection_id: int,
                allowed_origins: list[str] | None = None,
                widget_config: dict | None = None,
                limits: dict | None = None,
                enabled: bool = True) -> dict:
    if not db.get_api_connection(connection_id):
        raise EmbedConfigError("gateway connection not found")
    key = generate_key()
    chat = db.create_embed_chat(
        name=str(name or "").strip() or "Embedded chat",
        public_key_hash=hash_key(key),
        public_key_prefix=key_prefix(key),
        connection_id=connection_id,
        allowed_origins=validate_origins(allowed_origins),
        widget_config=widget_config or {},
        limits=limits or {},
        enabled=enabled,
    )
    return {"chat": chat, "key": key}


def rotate_chat_key(chat_id: int) -> dict:
    key = generate_key()
    chat = db.rotate_embed_chat_key(
        chat_id,
        public_key_hash=hash_key(key),
        public_key_prefix=key_prefix(key),
    )
    if chat is None:
        raise EmbedConfigError("embedded chat not found")
    return {"chat": chat, "key": key}


def authenticate_key(key: str) -> dict | None:
    for row in db.list_embed_chat_auth_rows():
        if not row.get("enabled"):
            continue
        if verify_key(key, row.get("public_key_hash", "")):
            row.pop("public_key_hash", None)
            row["public_key_configured"] = bool(row.get("public_key_prefix"))
            return row
    return None
