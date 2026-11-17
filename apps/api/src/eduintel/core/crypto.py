"""Field-level encryption for secrets at rest (TOTP secrets).

Values are stored as ``enc:v1:<Fernet token>``. Values without the prefix are legacy
plaintext and are still readable, so encryption can be rolled out without downtime;
``eduintel encrypt-secrets`` converts them.
"""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from eduintel.core.config import Settings

PREFIX = "enc:v1:"


class DecryptionError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _fernet(key_material: str) -> Fernet:
    return Fernet(key_material.encode())


def _key(settings: Settings) -> str:
    if settings.data_encryption_key is not None:
        return settings.data_encryption_key.get_secret_value()
    # Non-production only (enforced in Settings): derive from the JWT secret.
    digest = hashlib.sha256(b"eduintel-data-key:" + settings.jwt_secret.get_secret_value().encode())
    return base64.urlsafe_b64encode(digest.digest()).decode()


def encrypt(settings: Settings, plaintext: str) -> str:
    return PREFIX + _fernet(_key(settings)).encrypt(plaintext.encode()).decode()


def decrypt(settings: Settings, stored: str | None) -> str | None:
    if stored is None or not stored.startswith(PREFIX):
        return stored
    try:
        return _fernet(_key(settings)).decrypt(stored[len(PREFIX) :].encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError(
            "Encrypted value could not be decrypted with the current key"
        ) from exc


def is_encrypted(stored: str | None) -> bool:
    return stored is not None and stored.startswith(PREFIX)
