"""Keep secrets out of REST API responses.

The configuration holds credentials such as access tokens and API keys of forecast and
price providers or a Home Assistant long-lived token. The REST API has no
authentication, so it must never hand them out: every configuration response is
redacted, and a masked value that comes back (AEOZdash export/import, a client that
writes back what it read) leaves the stored secret unchanged.

Secrets are set through environment variables, the configuration file or a PUT with
the real value.
"""

import re
from typing import Any

MASK = "***"

_SECRET_NAMES = {
    "token",
    "access_token",
    "api_key",
    "apikey",
    "password",
    "passwd",
    "secret",
    "dsn",
    "sesskey",
    "eosdash_sesskey",
}
_SECRET_SUFFIXES = ("_token", "_password", "_secret", "_api_key", "_apikey", "_sesskey")
_DSN_PASSWORDS = (
    re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*://[^:/@]*:)([^@]*)(?=@)"),
    re.compile(r"([?&](?:password|pwd)=)([^&#]*)", re.IGNORECASE),
    re.compile(r"(?<!\S)((?:password|pwd)\s*=\s*)('(?:\\.|[^'\\])*'|\S+)", re.IGNORECASE),
)


def is_secret_key(name: str) -> bool:
    """Tell whether a configuration key names a secret.

    Args:
        name (str): The configuration key, e.g. ``access_token``.

    Returns:
        bool: True if the key is a secret name or ends with a secret suffix.
    """
    lowered = str(name).lower()
    return lowered in _SECRET_NAMES or lowered.endswith(_SECRET_SUFFIXES)


def mask_value(key: str, value: Any) -> Any:
    """Mask a secret value, preserving empty values and non-password parts of DSNs.

    Args:
        key (str): The configuration key of the value.
        value (Any): The secret value.

    Returns:
        Any: The value unchanged if empty, the DSN with its passwords masked, or ``MASK``.
    """
    if value is None or value == "":
        return value
    if key.lower() == "dsn" and isinstance(value, str):
        for pattern in _DSN_PASSWORDS:
            value = pattern.sub(lambda match: match.group(1) + MASK, value)
        return value
    return MASK


def redact(obj: Any) -> Any:
    """Copy a JSON-like structure with every secret value masked.

    Args:
        obj (Any): A JSON-like structure of dicts, lists and values.

    Returns:
        Any: A copy of ``obj`` with the values of secret keys masked.
    """
    if isinstance(obj, dict):
        return {
            key: (
                mask_value(key, value)
                if is_secret_key(key) and not isinstance(value, (dict, list))
                else redact(value)
            )
            for key, value in obj.items()
        }
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    return obj


def is_masked(key: str, value: Any) -> bool:
    """Check whether a secret value is the placeholder emitted by the API.

    Args:
        key (str): The configuration key of the value.
        value (Any): The value to check.

    Returns:
        bool: True if the value is ``MASK`` or a DSN with a masked password.
    """
    return value == MASK or (
        key.lower() == "dsn"
        and isinstance(value, str)
        and any(
            match.group(2) == MASK
            for pattern in _DSN_PASSWORDS
            for match in pattern.finditer(value)
        )
    )


def strip_masked(obj: Any) -> Any:
    """Copy a JSON-like structure without the secret entries whose value is still masked.

    Used for configuration imports: a masked value that comes back keeps the stored secret.

    Args:
        obj (Any): A JSON-like structure of dicts, lists and values.

    Returns:
        Any: A copy of ``obj`` without the masked secret entries.
    """
    if isinstance(obj, dict):
        result = {}
        for key, value in obj.items():
            if is_secret_key(key) and is_masked(key, value):
                continue
            result[key] = strip_masked(value)
        return result
    if isinstance(obj, list):
        return [strip_masked(item) for item in obj]
    return obj
