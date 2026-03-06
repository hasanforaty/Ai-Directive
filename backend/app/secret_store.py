"""Encrypted secret storage helpers.

The encrypted payloads live in SQLite, but the encryption key deliberately does
not. Set AI_DIRECTIVE_SECRETS_KEY in the backend environment to enable writes
and decrypt stored keys.
"""

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

SECRETS_KEY_ENV = "AI_DIRECTIVE_SECRETS_KEY"


class SecretStoreError(RuntimeError):
    pass


class SecretKeyMissing(SecretStoreError):
    pass


class SecretDecryptError(SecretStoreError):
    pass


def key_configured() -> bool:
    return bool(os.getenv(SECRETS_KEY_ENV, "").strip())


def _fernet() -> Fernet:
    raw = os.getenv(SECRETS_KEY_ENV, "").strip()
    if not raw:
        raise SecretKeyMissing(f"{SECRETS_KEY_ENV} is not set")
    # Fernet requires a urlsafe base64-encoded 32-byte key. Derive that from the
    # env secret so operators can use any high-entropy env value.
    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except SecretKeyMissing:
        raise
    except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
        raise SecretDecryptError("stored secret could not be decrypted") from exc
