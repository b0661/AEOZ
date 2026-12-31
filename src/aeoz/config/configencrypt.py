"""Encrypt configuration backups with a user supplied password."""

import base64
import json
import os
import threading
import unicodedata
from typing import Any

FORMAT = "aeoz-config-encrypted-1"
PASSWORD_MIN_LENGTH = 8
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**16, 8, 2
_KEY_LOCK = threading.Lock()


def is_encrypted(data: dict[str, Any]) -> bool:
    """Return whether the object uses an AEOZ encrypted backup format."""
    return str(data.get("format", "")).startswith("aeoz-config-encrypted-")


def _key(password: str, salt: bytes) -> bytes:
    """Derive a Fernet key from a Unicode-normalized password and salt."""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    kdf = Scrypt(salt=salt, length=32, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    with _KEY_LOCK:
        return base64.urlsafe_b64encode(kdf.derive(unicodedata.normalize("NFC", password).encode()))


def encrypt_config(content: str, password: str) -> str:
    """Encrypt a configuration string into a JSON backup document."""
    from cryptography.fernet import Fernet

    salt = os.urandom(16)
    token = Fernet(_key(password, salt)).encrypt(content.encode("utf-8"))
    return json.dumps(
        {
            "format": FORMAT,
            "salt": base64.b64encode(salt).decode("ascii"),
            "data": token.decode("ascii"),
        },
        indent=4,
    )


def decrypt_config(encrypted: dict[str, Any], password: str) -> dict[str, Any]:
    """Decrypt a backup document, rejecting unknown formats and damaged data."""
    from cryptography.fernet import Fernet, InvalidToken

    if encrypted.get("format") != FORMAT:
        raise ValueError("The backup uses an unsupported AEOZ encryption format.")
    if not password:
        raise ValueError("The backup is encrypted and requires its password.")
    try:
        salt = base64.b64decode(encrypted["salt"], validate=True)
        content = Fernet(_key(password, salt)).decrypt(encrypted["data"])
        result = json.loads(content)
    except (InvalidToken, KeyError, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError("The password is wrong, or the backup is damaged.") from exc
    if not isinstance(result, dict):
        raise ValueError("The decrypted backup must contain a configuration object.")
    return result
